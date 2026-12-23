# -*- coding: utf-8 -*-
"""
receipt_selection.py (documenteme) — infraestructura
====================================================
Seleccion manual del banco de recepciones para una factura documenteme.

- get_bank(doc_name): banco visible para la factura (recibos no reclamados +
  los reclamados por ella) + clasificacion de la seleccion actual.
- apply(doc_name, receipt_names): reclama/libera recibos y los vincula a la
  factura (queda NO definitiva). NUNCA aprueba: la aprobacion es siempre
  manual, para que el usuario pueda revisar, cambiar los recibos o decidir no
  aprobar.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.infrastructure.adapters import (
    receipt_consumption_adapter,
)
from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
    get_homologation_map,
    get_invoice_detail_lines,
    resolve_supplier,
)
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.documenteme._approve_base import (
    _has_permission,
    _product_bank_selected,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.documenteme_access import (
    can_super_approve_for_bundle,
)
from qp_supplier_front.uses_cases.documenteme.product_bank import (
    consolidate_invoice_lines,
    homologate_invoice_lines,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import DEFAULT_EPSILON
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    classify_product_selection,
    classify_selection,
    is_definitive,
    is_locked_for_user,
    select_claim_release,
    sum_selected,
    validate_apply,
    validate_product_apply,
)

DOC_FIELDS = [
    "name",
    "nvfac_nume",
    "nvfac_orde",
    "nvfac_stot",
    "nvfac_esta",
    "nvfac_conv",
    "nvpro_ndoc",
    "nvtip_docu",
]


def _components():
    return runtime.resolve()


def _resolve_doc(doc_name, data):
    if not doc_name:
        return None
    if data is not None:
        docs = data.get_all(
            "qp_SP_DocumentDetail",
            filters={"name": doc_name},
            fields=DOC_FIELDS,
        )
        return docs[0] if docs else None
    docs = frappe.get_all(
        "qp_SP_DocumentDetail",
        filters={"name": doc_name},
        fields=DOC_FIELDS,
    )
    return docs[0] if docs else None


def _margin_epsilon_resolver(components):
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )
    return ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME,
        data=components.get("data"),
        frappe_module=frappe,
    )


def _banco_response(doc, bank, margin_epsilon=None):
    claimed_names = [
        row.get("name") for row in bank if row.get("claimed_by_me")
    ]
    current_sum = sum_selected(
        bank, claimed_names, doc.get("nvfac_stot")
    )
    tolerance = DEFAULT_EPSILON
    if margin_epsilon is not None and margin_epsilon > tolerance:
        tolerance = margin_epsilon
    return {
        "stot": doc.get("nvfac_stot") or 0,
        "current_sum": current_sum,
        "classification": classify_selection(
            doc.get("nvfac_stot"), current_sum, DEFAULT_EPSILON,
            margin_epsilon=margin_epsilon,
        ),
        "tolerance": tolerance,
        "receipts": bank,
    }


def _document_invoice_lines(doc):
    """Lineas de la factura homologadas y consolidadas + faltantes."""
    supplier = resolve_supplier(doc.get("nvpro_ndoc"))
    homologation = get_homologation_map(supplier)
    detail = get_invoice_detail_lines(doc.get("name"))
    lines, missing = homologate_invoice_lines(detail, homologation)
    return consolidate_invoice_lines(lines), missing


def _product_rows(doc, selectable=True):
    """Filas por producto con disponibilidad y lo reclamado por la factura."""
    lines = receipt_consumption_adapter.available_lines(
        doc.get("nvfac_orde"), frappe_module=frappe)
    claimed = receipt_consumption_adapter.list_for_invoice(
        doc.get("name"), frappe_module=frappe)
    claimed_by = {}
    for row in claimed:
        key = row.get("receipt_item")
        claimed_by[key] = claimed_by.get(key, 0.0) + float(
            row.get("qty") or 0)

    rows = []
    for line in lines:
        key = line.get("receipt_item")
        mine = claimed_by.get(key, 0.0)
        free = float(line.get("available_qty") or 0)
        rows.append({
            "receipt_item": key,
            "receipt": line.get("receipt") or "",
            "oc": line.get("oc") or "",
            "item_code": line.get("item_code") or "",
            "rate": line.get("rate") or 0,
            "received_qty": line.get("qty") or 0,
            "available_qty": free,
            "claimed_qty": mine,
            "max_qty": free + mine,
            "idx": line.get("idx") or 0,
            "uom": line.get("uom") or "",
            "claimed_by_me": mine > 0,
            "selectable": bool(selectable and (free > 0 or mine > 0)),
        })
    return rows


def _lines_by_row(rows):
    return {
        row.get("receipt_item"): dict(
            row, available_qty=row.get("max_qty") or 0)
        for row in rows
    }


def _product_banco_response(doc, selectable=True):
    rows = _product_rows(doc, selectable=selectable)
    selections = [
        {"receipt_item": row.get("receipt_item"), "qty": row.get("claimed_qty")}
        for row in rows if row.get("claimed_qty")
    ]
    invoice_lines, missing = _document_invoice_lines(doc)
    info = classify_product_selection(
        invoice_lines, selections, _lines_by_row(rows), DEFAULT_EPSILON)
    return {
        "mode": "product",
        "stot": doc.get("nvfac_stot") or 0,
        "current_sum": info["selected_amount"],
        "classification": info["classification"],
        "covered": info["covered"],
        "missing": info["missing"] + missing,
        "products": rows,
    }


def _product_apply_message(classification):
    if classification == "parcial":
        return (
            "La seleccion no cubre todos los productos/cantidades de la "
            "factura. Los productos quedaron aplicados."
        )
    if classification == "excede":
        return (
            "La seleccion excede el total de la factura. Los productos "
            "quedaron aplicados."
        )
    return "Productos aplicados a la factura."


def _apply_products(doc, selections, data, is_super=False):
    # Seleccion vacia = liberar lo ya aplicado (desmarcar y aplicar).
    if not selections:
        current = receipt_consumption_adapter.list_for_invoice(
            doc.get("name"), frappe_module=frappe)
        if not current:
            response(400, "Seleccione al menos un producto para aplicar")
            return
        receipt_consumption_adapter.release_lines(
            doc, frappe_module=frappe)
        _commit(data)
        response(
            200,
            "Se liberaron los productos aplicados a la factura.",
            {"mode": "product", "classification": "parcial", "selections": []},
        )
        return

    invoice_lines, missing = _document_invoice_lines(doc)
    if missing:
        response(400, (
            "Faltan homologaciones de producto: {}"
        ).format(", ".join(sorted(set(missing)))))
        return

    rows = _product_rows(doc)
    ok, error, info = validate_product_apply(
        doc, selections, _lines_by_row(rows), invoice_lines,
        DEFAULT_EPSILON, is_super=is_super)
    if not ok:
        response(400, error)
        return

    # Reconciliar: liberar reservas previas y reservar la nueva seleccion en
    # la misma transaccion.
    receipt_consumption_adapter.release_lines(doc, frappe_module=frappe)
    result = receipt_consumption_adapter.reserve_lines(
        doc, selections, frappe_module=frappe)
    if not result.get("ok"):
        frappe.db.rollback()
        response(409, result.get("error") or "No se pudo aplicar la seleccion")
        return

    _commit(data)
    response(200, _product_apply_message(info["classification"]), {
        "mode": "product",
        "classification": info["classification"],
        "selections": selections,
    })


@frappe.whitelist()
def get_bank(doc_name):
    components = _components()
    data = components.get("data")
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para ver el banco de recepciones")
            return

        doc = _resolve_doc(doc_name, data)
        if not doc:
            response(404, "Factura no encontrada")
            return

        is_super = can_super_approve_for_bundle(components)
        locked = is_locked_for_user(
            doc.get("nvfac_esta"), is_super=is_super)

        if _product_bank_selected(data):
            response(
                200, "ok",
                _product_banco_response(doc, selectable=not locked))
            return

        bank = components["receipt_bank_for_invoice_fn"](
            doc.get("nvfac_orde"), doc.get("nvfac_nume")
        )
        if locked:
            bank = [dict(row, selectable=False) for row in (bank or [])]
        margin_epsilon = _margin_epsilon_resolver(components).epsilon_for(doc)
        response(200, "ok", _banco_response(doc, bank, margin_epsilon))

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al consultar el banco de recepciones: {}".format(str(error)))


@frappe.whitelist()
def apply(doc_name, receipt_names=None, selections=None):
    components = _components()
    data = components.get("data")
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para aplicar recibos")
            return

        receipt_names = parse_json(receipt_names) or []
        selections = parse_json(selections) or []

        doc = _resolve_doc(doc_name, data)
        if not doc:
            response(404, "Factura no encontrada")
            return

        # FE (y cualquier definitivo) no admite ni aplicar ni liberar recibos.
        if is_definitive(doc.get("nvfac_esta")):
            response(
                400,
                "La factura está en un estado definitivo ({}); no se puede "
                "aplicar ni desmarcar recibos".format(
                    doc.get("nvfac_esta") or ""),
            )
            return

        is_super = can_super_approve_for_bundle(components)
        if is_locked_for_user(doc.get("nvfac_esta"), is_super=is_super):
            response(
                403,
                "La factura está pendiente de autorización; solo un "
                "superaprobador puede aplicar o desmarcar recibos",
            )
            return

        if _product_bank_selected(data):
            _apply_products(doc, selections, data, is_super=is_super)
            return

        bank = components["receipt_bank_for_invoice_fn"](
            doc.get("nvfac_orde"), doc.get("nvfac_nume")
        )
        claimed_names = [
            row.get("name") for row in bank if row.get("claimed_by_me")
        ]

        # Liberar todo: sin seleccion pero con recibos previamente vinculados
        # (el usuario los desmarca y aplica para dejarlos de nuevo al pool).
        release_only = (not receipt_names and bool(claimed_names))
        if release_only:
            classification = "parcial"
        else:
            margin_epsilon = _margin_epsilon_resolver(components).epsilon_for(doc)
            ok, error, classification = validate_apply(
                doc, receipt_names, bank, DEFAULT_EPSILON,
                margin_epsilon=margin_epsilon, is_super=is_super,
            )
            if not ok:
                response(400, error, {"classification": classification})
                return

        to_claim, to_release = select_claim_release(claimed_names, receipt_names)

        failed = []
        if to_claim:
            failed = components["claim_receipts_fn"](doc, to_claim) or []
        if failed:
            response(
                409,
                (
                    "Algunos recibos ya fueron tomados por otra factura y no "
                    "se aplico nada: {}".format(", ".join(failed))
                ),
            )
            return

        if to_release:
            components["release_receipts_fn"](doc, to_release)

        _commit(data)

        if release_only:
            response(
                200,
                "Se liberaron los recibos asociados a la factura.",
                {"classification": classification, "claimed": receipt_names},
            )
            return

        # Aplicar SOLO vincula los recibos a la factura (queda NO definitiva).
        if classification == "parcial":
            message = (
                "El monto seleccionado no cubre el total de la factura. Los "
                "recibos quedaron aplicados."
            )
        elif classification == "excede":
            message = (
                "El monto seleccionado excede el total de la factura. Los "
                "recibos quedaron aplicados completos."
            )
        else:
            message = "Recibos aplicados a la factura."
        response(
            200,
            message,
            {"classification": classification, "claimed": receipt_names},
        )

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al aplicar los recibos: {}".format(str(error)))


def _commit(data):
    if data is not None and data.is_in_memory:
        data.commit()
    else:
        frappe.db.commit()