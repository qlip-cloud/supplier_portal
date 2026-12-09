# -*- coding: utf-8 -*-
"""
revert_reject.py (documenteme) - recursos
=========================================
Revierte en lote (o individual) rechazos locales que NO viajaron a documenteme
y devuelve las facturas a "E" (En Validación / analisis) para reprocesarlas.

Solo aplica a rechazos que no notificaron eventos 030/032/031:

- Rechazo manual con el check "Es un error de factura?" desmarcado.
- Rechazo de contado (`nvfac_conv="1"`), que nunca notifica.

Un rechazo que ya viajo a documenteme (o que proviene de un estado final de
documenteme) NO se puede revertir: se informa como omitido y no se toca.

Roles permitidos: `can_see_all_documenteme` (Administrator y Administrador
Documenteme). El rechazo limpia la asignacion, por lo que los roles de sede
restringidos ya no ven la factura.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
    RealTimelineAdapter,
)
from qp_supplier_front.resources.documenteme.revert_common import (
    has_revert_permission,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.uses_cases.documenteme.revert_common import (
    clean_motive,
)
from qp_supplier_front.uses_cases.documenteme.revert_reject import (
    build_revert_fields,
    can_revert_rejection,
    revert_skip_reason,
)

DOCUMENT_DETAIL = "qp_SP_DocumentDetail"
DOCUMENT_EVENT_LOG = "qp_SP_EventLog"


def _has_permission(user_roles):
    return has_revert_permission(user_roles)


def _clean_motive(motive):
    return clean_motive(motive)


def _unique(values):
    seen = set()
    result = []
    for value in (values or []):
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _normalize_doc_names(raw):
    """Normaliza `doc_names` (JSON list o nombre unico) a una lista unica."""
    if raw is None:
        return []
    try:
        value = parse_json(raw)
    except Exception:
        value = raw
    if isinstance(value, (list, tuple)):
        names = [str(name) for name in value if name]
    elif isinstance(value, str) and value:
        names = [value]
    else:
        names = []
    return _unique(names)


def _has_event_logs(doc_name):
    """True si la factura tiene eventos enviados/conocidos por documenteme."""
    return bool(frappe.db.exists(
        DOCUMENT_EVENT_LOG,
        {"parent": doc_name, "parenttype": DOCUMENT_DETAIL},
    ))


def _history(doc_name, message):
    RealTimelineAdapter(frappe_module=frappe).add_assignment(
        doc_name, message, user=frappe.session.user
    )


def _skip_entry(doc, reason):
    return {
        "name": doc.name,
        "nvfac_nume": doc.get("nvfac_nume"),
        "state": doc.get("nvfac_esta"),
        "reason": reason,
    }


def _build_message(reverted, skipped):
    if not skipped:
        return "Rechazo revertido para {} factura(s)".format(len(reverted))
    numbers = ", ".join(
        str(item.get("nvfac_nume") or item.get("name"))
        for item in skipped
    )
    if not reverted:
        return (
            "Ninguna de las facturas seleccionadas se puede revertir: {}"
            .format(numbers)
        )
    return (
        "Se revirtieron {} factura(s). No se revirtieron: {} (no son "
        "reversibles o no estan rechazadas)."
        .format(len(reverted), numbers)
    )


@frappe.whitelist()
def validate(doc_names=None, doc_name=None):
    """Pre-valida un revertir por lote: reversibles vs omitidas (con motivo)."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para revertir rechazos")
            return

        names = _normalize_doc_names(doc_names)
        if not names and doc_name:
            names = [doc_name]
        if not names:
            response(400, "Debe seleccionar al menos una factura")
            return

        revertible = []
        skipped = []
        for name in names:
            doc = frappe.get_doc(DOCUMENT_DETAIL, name)
            reason = revert_skip_reason(
                doc.get("nvfac_esta"),
                doc.get("nvfac_ueve"),
                doc.get("qp_event_sequence"),
                doc.get("qp_is_event_completed"),
                _has_event_logs(doc.name),
            )
            entry = {
                "name": doc.name,
                "nvfac_nume": doc.get("nvfac_nume"),
                "state": doc.get("nvfac_esta"),
            }
            if reason:
                entry["reason"] = reason
                skipped.append(entry)
                continue
            revertible.append(entry)

        response(200, "ok", {
            "revertible": revertible,
            "skipped": skipped,
        })

    except Exception as error:
        frappe.db.rollback()
        response(
            500,
            "Error al validar la reversion: {}".format(str(error)),
        )


@frappe.whitelist()
def revert_reject(doc_names=None, motive=None, doc_name=None):
    """Revierte a "E" los rechazos seleccionados que no viajaron a documenteme."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para revertir rechazos")
            return

        names = _normalize_doc_names(doc_names)
        if not names and doc_name:
            names = [doc_name]
        if not names:
            response(400, "Debe seleccionar al menos una factura")
            return

        motive = _clean_motive(motive)
        if not motive:
            response(400, "El motivo de la reversion es obligatorio")
            return

        reverted = []
        skipped = []
        for name in names:
            doc = frappe.get_doc(DOCUMENT_DETAIL, name)
            has_logs = _has_event_logs(doc.name)
            reason = revert_skip_reason(
                doc.get("nvfac_esta"),
                doc.get("nvfac_ueve"),
                doc.get("qp_event_sequence"),
                doc.get("qp_is_event_completed"),
                has_logs,
            )
            if reason:
                skipped.append(_skip_entry(doc, reason))
                continue

            fields = build_revert_fields()
            for field, value in fields.items():
                setattr(doc, field, value)
            doc.save()
            _history(
                doc.name,
                "Rechazo revertido a analisis: {}".format(motive),
            )
            reverted.append(doc.name)

        frappe.db.commit()

        data = {"reverted": reverted, "skipped": skipped}
        message = _build_message(reverted, skipped)
        status = 200 if reverted else 400
        response(status, message, data)

    except Exception as error:
        frappe.db.rollback()
        response(
            500,
            "Error al revertir el rechazo: {}".format(str(error)),
        )
