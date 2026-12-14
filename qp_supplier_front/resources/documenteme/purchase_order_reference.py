# -*- coding: utf-8 -*-
"""
purchase_order_reference.py (documenteme) — infraestructura
==========================================================
Asignacion manual de la(s) OC de una factura de credito.

La factura puede haber llegado sin OC o con una OC del origen. En ambos casos
el usuario puede ajustar la seleccion: agregar OC o quitar la que vino mal
desde el origen (p. ej. un numero equivocado en el envio).

Flujo:
- get_purchase_order_candidates: OC del proveedor de la factura, con su tipo,
  sede y estado de recepciones, para que el usuario elija una o varias. Las OC
  actuales de la factura se devuelven preseleccionadas (aunque no existan como
  PO valida) para que se puedan quitar.
- assign_purchase_order: valida la seleccion completa, la persiste en
  nvfac_orde como la seleccion vigente, reasigna al grupo (oc_type,
  headquarter) de la OC y dispara la asignacion. Para facturas de CREDITO
  ademas dispara la aprobacion automatica (encolada, atada al flag global
  auto_approve y a las reglas vigentes). El CONTADO solo asigna la OC: no
  entra al flujo de aprobacion automatica y queda para aprobacion manual.
  El parametro `approve` (no expuesto en la UI) conserva la aprobacion
  manual directa solo para credito.

Reutiliza: parse_purchase_orders, po_supplier_match, get_oc_context, el banco
de recepciones y el patron de nc_reference.py.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.resources.documenteme._approve_base import (
    _has_permission,
    approve_documents_core,
    get_supplier_by_tax_id,
    is_service_supplier_doc,
    make_delivery_order_predicate,
    po_supplier_match,
)
from qp_supplier_front.resources.documenteme.approve import resolve_backend
from qp_supplier_front.resources.documenteme.auto_approve import (
    run_auto_approve,
)
from qp_supplier_front.resources.documenteme.auto_assign import (
    get_oc_context,
    get_receipt_bank,
    reassign_to_oc_group,
    run_auto_assign,
)
from qp_supplier_front.resources.documenteme.auto_reject import po_exists
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.uses_cases.documenteme.conversion import (
    is_cash_invoice,
    is_credit_note,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)

ASSIGNABLE_STATES = ("E", "SO")


def _is_true(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "1", "yes", "si")


def _parse_orders(value):
    """Acepta lista, JSON array o string separado por comas."""
    if isinstance(value, (list, tuple)):
        return parse_purchase_orders(value)
    text = str(value or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            return parse_purchase_orders(parse_json(text))
        except Exception:
            return []
    return parse_purchase_orders(text)


def _get_doc(doc_name):
    return frappe.get_doc("qp_SP_DocumentDetail", doc_name)


def _validate_scope(doc):
    """Devuelve un mensaje de error o vacio si la factura es asignable.

    Una factura que ya trae OC tambien se puede ajustar: el usuario puede
    agregar OC o quitar las que vinieron mal desde el origen.
    """
    if is_credit_note(doc.get("nvtip_docu")):
        return "Las notas de credito usan la referencia de factura"
    if is_service_supplier_doc(doc):
        return "Un proveedor de servicio no requiere orden de compra"
    if make_delivery_order_predicate()(doc):
        return "Una factura de delivery no requiere orden de compra"
    if doc.get("nvfac_esta") not in ASSIGNABLE_STATES:
        return "La factura no esta pendiente de orden de compra"
    return ""


def _receipt_summary(purchase_order):
    bank = get_receipt_bank(purchase_order) or []
    unclaimed = [row for row in bank if not row.get("qp_invoice")]
    total = sum(float(row.get("amount") or 0) for row in bank)
    unclaimed_total = sum(float(row.get("amount") or 0) for row in unclaimed)
    return {
        "has_receipts": bool(bank),
        "receipt_count": len(bank),
        "receipt_total": total,
        "unclaimed_count": len(unclaimed),
        "unclaimed_total": unclaimed_total,
    }


def _order_row(purchase_order):
    summary = _receipt_summary(purchase_order.get("name"))
    return {
        "name": purchase_order.get("name"),
        "supplier": purchase_order.get("supplier"),
        "transaction_date": str(purchase_order.get("transaction_date") or ""),
        "grand_total": purchase_order.get("grand_total"),
        "oc_type": purchase_order.get("qp_oc_type"),
        "headquarter": purchase_order.get("qp_headquarter"),
        "status": purchase_order.get("status"),
    }, summary


def _with_current_orders(orders, current, doc):
    """Incluye las OC actuales de la factura aunque no sean candidatas.

    El origen puede venir mal escrito (no existir o no pertenecer al
    proveedor). Para que el usuario pueda quitarlo desde el modal, se agrega
    una fila sintetica con solo el numero.
    """
    seen = set(order.get("name") for order in orders)
    rows = []
    for name in current:
        if name in seen:
            continue
        rows.append({
            "name": name,
            "supplier": doc.get("nvpro_ndoc"),
            "transaction_date": "",
            "grand_total": None,
            "oc_type": "",
            "headquarter": "",
            "status": "Actual",
            "is_current": True,
            "has_receipts": False,
            "receipt_count": 0,
            "receipt_total": 0,
            "unclaimed_count": 0,
            "unclaimed_total": 0,
        })
    return rows + orders


@frappe.whitelist()
def get_purchase_order_candidates(doc_name, search=None, start=None, end=None,
                                  limit=50):
    """OC candidatas del proveedor de la factura, con sus recepciones."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para asignar la orden de compra")
            return

        doc = _get_doc(doc_name)
        error = _validate_scope(doc)
        if error:
            response(400, error)
            return

        # OC actuales de la factura (las del origen y las que el usuario haya
        # dejado). El modal las preselecciona para que se puedan ajustar:
        # agregar nuevas o quitar las que llegaron mal desde el origen.
        current = parse_purchase_orders(doc.get("nvfac_orde"))

        supplier = get_supplier_by_tax_id(doc.get("nvpro_ndoc"))
        if not supplier:
            response(200, "ok", {
                "orders": _with_current_orders([], current, doc),
                "declared_purchase_orders": current,
                "manual_purchase_orders": current,
            })
            return

        # El flujo normal (get_oc_context) acepta la OC por nombre aunque siga
        # en borrador: las POs sincronizadas desde BC llegan sin submitir.
        # Solo se excluyen las canceladas.
        filters = {"supplier": supplier, "docstatus": ["<", 2]}
        if start:
            filters["transaction_date"] = [">=", str(start)]
        if end:
            if "transaction_date" in filters:
                filters["transaction_date"] = ["between", [str(start), str(end)]]
            else:
                filters["transaction_date"] = ["<=", str(end)]
        if search:
            filters["name"] = ["like", "%{0}%".format(str(search).strip())]

        rows = frappe.get_all(
            "Purchase Order",
            filters=filters,
            fields=[
                "name",
                "supplier",
                "transaction_date",
                "grand_total",
                "qp_oc_type",
                "qp_headquarter",
                "qp_order_confirmation_no",
                "status",
            ],
            order_by="transaction_date desc, name desc",
            limit=int(limit or 50),
        )

        orders = []
        for row in (rows or []):
            # El flujo normal solo reconoce la OC cuando su nombre es el
            # order_confirmation_no (get_oc_context).
            if (row.get("qp_order_confirmation_no") or "") != row.get("name"):
                continue
            if (row.get("status") or "") == "Cancelled":
                continue
            order, summary = _order_row(row)
            order.update(summary)
            orders.append(order)

        response(200, "ok", {
            "orders": _with_current_orders(orders, current, doc),
            "declared_purchase_orders": current,
            "manual_purchase_orders": current,
        })

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener ordenes de compra: {}".format(
            str(error)))


@frappe.whitelist()
def assign_purchase_order(doc_name, purchase_orders, approve="false"):
    """Asigna una o varias OC y dispara el flujo normal de la factura."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para asignar la orden de compra")
            return

        selected = _parse_orders(purchase_orders)

        doc = _get_doc(doc_name)
        error = _validate_scope(doc)
        if error:
            response(400, error)
            return

        from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
            RealTimelineAdapter,
        )

        timeline = RealTimelineAdapter(frappe_module=frappe)
        user = frappe.session.user

        # Sin OC seleccionadas: se quitan todas y la factura queda Sin OC de
        # inmediato (p. ej. la OC del origen vino mal en el envio).
        if not selected:
            is_cash = is_cash_invoice(doc.get("nvfac_conv"))
            # En credito, quitar todas las OC deja la factura "Sin OC" (SO).
            # En contado no existe "Sin OC": vuelve a "En Validacion" (E) y
            # queda para aprobacion manual.
            target_state = "E" if is_cash else "SO"
            old_state = doc.get("nvfac_esta")
            frappe.db.set_value("qp_SP_DocumentDetail", doc_name, {
                "qp_manual_purchase_order": "",
                "nvfac_orde": "",
                "qp_manual_po_assigned_by": user,
                "qp_manual_po_assigned_at": frappe.utils.now(),
                "nvfac_esta": target_state,
            })
            timeline.set_state(doc_name, target_state, old_state=old_state)
            timeline.add_assignment(
                doc_name, _build_clear_message(user, is_cash), user=user)
            run_auto_assign(doc_names=[doc_name])
            frappe.db.commit()
            response(
                200,
                "Orden de compra desasociada; la factura queda para "
                "aprobacion manual"
                if is_cash
                else "Orden de compra desasociada; factura marcada como Sin OC",
                {"orders": [], "cleared": True},
            )
            return

        # La seleccion del usuario es la que manda: puede agregar OC o quitar
        # la que vino mal desde el origen.
        for order in selected:
            if not po_exists(order):
                response(400, "La orden de compra {} no existe".format(order))
                return
            probe = {
                "nvfac_orde": order,
                "nvpro_ndoc": doc.get("nvpro_ndoc"),
            }
            if not po_supplier_match(probe):
                response(
                    400,
                    "La orden de compra {} no pertenece al proveedor".format(
                        order),
                )
                return
            if get_oc_context(order) is None:
                response(
                    400,
                    "La orden de compra {} no es valida para el flujo".format(
                        order),
                )
                return

        frappe.db.set_value("qp_SP_DocumentDetail", doc_name, {
            "qp_manual_purchase_order": ", ".join(selected),
            "nvfac_orde": ", ".join(selected),
            "qp_manual_po_assigned_by": user,
            "qp_manual_po_assigned_at": frappe.utils.now(),
            "nvfac_esta": "E",
        })

        timeline.set_state(doc_name, "E")

        reassign = reassign_to_oc_group(doc_name)
        timeline.add_assignment(
            doc_name, _build_message(selected, user, reassign), user=user)

        run_auto_assign(doc_names=[doc_name])

        payload = {
            "orders": selected,
            "reassign": reassign,
        }

        is_cash = is_cash_invoice(doc.get("nvfac_conv"))
        if not _is_true(approve) or is_cash:
            # El contado puede agregar la OC, pero no entra al flujo de
            # aprobacion automatica: queda para aprobacion manual.
            payload["result"] = (
                {"skipped": True, "reason": "cash_manual_approval"}
                if is_cash
                else run_auto_approve(enqueue=True, doc_names=[doc_name])
            )
            frappe.db.commit()
            message = (
                "Orden de compra asignada; la factura queda pendiente de "
                "aprobacion manual"
                if is_cash
                else "Orden de compra asignada"
            )
            response(200, message, payload)
            return

        # La OC ya quedo persistida y reasignada: se confirma antes de
        # aprobar para no perderla si la aprobacion requiere accion manual.
        frappe.db.commit()
        result = approve_documents_core(
            [doc_name], backend=resolve_backend())
        frappe.db.commit()
        payload["result"] = result

        errors = (result or {}).get("errors") or []
        if errors:
            detail = ", ".join(
                "{}: {}".format(err.get("nvfac_nume"), err.get("error"))
                for err in errors
            )
            response(500, "OC asignada; error al aprobar: {}".format(detail),
                     payload)
            return

        response(200, "Orden de compra asignada", payload)

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al asignar la orden de compra: {}".format(
            str(error)))


def _build_clear_message(user, is_cash=False):
    if is_cash:
        return (
            "OC desasociada manualmente por {0}. La factura de contado queda "
            "para aprobacion manual.".format(user)
        )
    return "OC desasociada manualmente por {0}. Factura marcada como Sin OC.".format(
        user)


def _build_message(orders, user, reassign):
    message = "OC asignada manualmente: {0} por {1}.".format(
        ", ".join(orders), user)
    if not reassign.get("reassigned"):
        return message + (
            " No se encontro grupo para la OC; se conservan los asignados "
            "actuales.")
    previous = ", ".join(reassign.get("previous") or []) or "-"
    current = ", ".join(reassign.get("users") or []) or "-"
    return message + " Reasignado de: {0} a: {1}.".format(previous, current)
