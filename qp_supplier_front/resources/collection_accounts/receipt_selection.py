# -*- coding: utf-8 -*-
"""
receipt_selection.py (collection) — infraestructura
===================================================
Seleccion manual del banco de recepciones para una factura de cuentas de
cobro (qp_SP_PurchaseInvoice, qp_sync_flow="COLLECTION").

Reutiliza el nucleo puro de documenteme
(`uses_cases/documenteme/receipt_selection.py`) sin modificarlo.

- get_bank(doc_name): banco visible para la factura (recibos no reclamados +
  los reclamados por ella) + clasificacion de la seleccion actual.
- apply(doc_name, receipt_names): reclama/libera recibos y los vincula a la
  factura (queda NO definitiva). NUNCA aprueba: la aprobacion es siempre
  manual, para que el usuario pueda revisar, cambiar los recibos o decidir no
  aprobar.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.resources.collection_accounts import (
    _collection_invoice_base as base,
)
from qp_supplier_front.resources.collection_accounts import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.uses_cases.documenteme.receipt_bank import DEFAULT_EPSILON
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    classify_selection,
    is_definitive,
    is_locked_for_user,
    select_claim_release,
    sum_selected,
    validate_apply,
)


def _components():
    return runtime.resolve()


def _has_permission():
    return base._has_permission(frappe.get_roles())


def _resolve_doc(doc_name, components):
    if not doc_name:
        return None
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", base.get_docs)
    docs = get_docs_fn([doc_name]) or []
    for doc in docs:
        if doc.get("name") == doc_name:
            return doc
    return docs[0] if docs else None


def _parse_receipt_names(receipt_names):
    if isinstance(receipt_names, (list, tuple)):
        return list(receipt_names)
    if not receipt_names:
        return []
    return parse_json(receipt_names) or []


def _banco_response(doc, bank):
    claimed_names = [
        row.get("name") for row in bank if row.get("claimed_by_me")
    ]
    current_sum = sum_selected(
        bank, claimed_names, doc.get("nvfac_stot")
    )
    return {
        "stot": doc.get("nvfac_stot") or 0,
        "current_sum": current_sum,
        "classification": classify_selection(
            doc.get("nvfac_stot"), current_sum, DEFAULT_EPSILON
        ),
        "receipts": bank,
    }


@frappe.whitelist()
def get_bank(doc_name):
    components = _components()
    data = components.get("data")
    try:
        if not _has_permission():
            response(403, "No tiene permisos para ver el banco de recepciones")
            return

        doc = _resolve_doc(doc_name, components)
        if not doc:
            response(404, "Factura no encontrada")
            return

        bank = components["receipt_bank_for_invoice_fn"](
            doc.get("nvfac_orde"), doc.get("nvfac_nume")
        )
        if is_locked_for_user(doc.get("nvfac_esta"), is_super=False):
            bank = [dict(row, selectable=False) for row in (bank or [])]
        response(200, "ok", _banco_response(doc, bank))

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al consultar el banco de recepciones: {}".format(str(error)))


@frappe.whitelist()
def apply(doc_name, receipt_names=None):
    components = _components()
    data = components.get("data")
    try:
        if not _has_permission():
            response(403, "No tiene permisos para aplicar recibos")
            return

        receipt_names = _parse_receipt_names(receipt_names)

        doc = _resolve_doc(doc_name, components)
        if not doc:
            response(404, "Factura no encontrada")
            return

        # BCC/PA/PR/A/R/FE no admiten ni aplicar ni liberar recibos.
        if is_definitive(doc.get("nvfac_esta")):
            response(
                400,
                "La factura está en un estado definitivo ({}); no se puede "
                "aplicar ni desmarcar recibos".format(
                    doc.get("nvfac_esta") or ""),
            )
            return

        if is_locked_for_user(doc.get("nvfac_esta"), is_super=False):
            response(
                403,
                "La factura está pendiente de autorización; solo un "
                "superaprobador puede aplicar o desmarcar recibos",
            )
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
            ok, error, classification = validate_apply(
                doc, receipt_names, bank, DEFAULT_EPSILON, is_super=False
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
