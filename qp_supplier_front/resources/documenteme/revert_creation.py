# -*- coding: utf-8 -*-
"""
revert_creation.py (documenteme) - recursos
===========================================
Revierte una factura en "BCC" (Creada en BC) a "E" (En Validación) desde la
vista del portal.

Dos caminos:

- **local**: la factura quedo en "BCC" porque BC reporto "ya existe" pero no
  hay creacion local (`qp_SP_PurchaseInvoice`/`qp_SP_PurchaseInvoiceBC`).
  No hay nada que reversar en BC: se devuelve a "E" localmente.
- **requires_bc**: la factura la creamos nosotros. Se intenta eliminar en BC
  (DELETE OData) via `bc_reversal_adapter`; solo un 2xx permite revertir
  automaticamente. 404/error omiten la factura salvo que un Administrator
  fuerce (`force=1`). Al revertir se desvincula lo derivado y la factura
  queda marcada como "solo accion manual" y el pipeline automatico la ignora.

En ambos casos la factura solo puede aprobarse o rechazarse manualmente.

Roles permitidos: `can_see_all_documenteme` (Administrator y Administrador
Documenteme). Solo un `BCC` es revertible.

No se borra traza: el cambio de estado queda en el timeline (hook
`before_save`) y se agrega una entrada de historial con el motivo y el usuario.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
    claimed_receipt_names,
    release_receipts,
)
from qp_supplier_front.infrastructure.adapters.receipt_consumption_adapter import (
    release_invoice_consumptions,
)
from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
    RealTimelineAdapter,
)
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.documenteme._approve_base import (
    clear_document_assignment,
)
from qp_supplier_front.resources.documenteme.revert_common import (
    has_revert_permission,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.documenteme.revert_common import (
    clean_motive,
)
from qp_supplier_front.uses_cases.documenteme.revert_creation import (
    BC_OUTCOME_DELETED,
    BC_PENDING_MESSAGE,
    MODE_LOCAL,
    MODE_REQUIRES_BC,
    MODE_REQUIRES_GP,
    backend_label,
    build_blocked_bc_reason,
    build_created_history_message,
    build_history_message,
    build_local_revert_fields,
    build_pending_message,
    can_force_revert,
    classify_revert,
    requires_force,
    reversal_outcome,
    revert_skip_reason,
)

DOCUMENT_DETAIL = "qp_SP_DocumentDetail"
PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
PURCHASE_INVOICE_BC = "qp_SP_PurchaseInvoiceBC"


def _has_permission(user_roles):
    return has_revert_permission(user_roles)


def _resolve_backend(doc_name):
    """Backend de la factura (qp_sync_flow de la PI) o el configurado global."""
    flow = frappe.db.get_value(PURCHASE_INVOICE, doc_name, "qp_sync_flow")
    flow = str(flow or "").strip().upper()
    if flow in ("BC", "GP"):
        return flow
    return get_sync_backend()


def _clean_motive(motive):
    return clean_motive(motive)


def _has_creation(doc_name):
    """True si la factura tiene algun artefacto de creacion en BC.

    Criterio fail-safe: ante cualquier PI o PIBC se considera creada por
    nosotros y no se revierte localmente.
    """
    if frappe.db.exists(PURCHASE_INVOICE, doc_name):
        return True
    # Ojo: en esta version de Frappe `db.exists(doctype, dict)` no acepta un
    # dict de filtros (lo trata como `name` y falla con "'dict' object has no
    # attribute 'strip'"). Se usa get_value con filtros.
    return bool(frappe.db.get_value(
        PURCHASE_INVOICE_BC, {"purchase_invoice": doc_name}, "name"
    ))


def _history(doc_name, message):
    RealTimelineAdapter(frappe_module=frappe).add_assignment(
        doc_name, message, user=frappe.session.user
    )


def _unique(values):
    """Elimina duplicados conservando el orden de seleccion."""
    seen = set()
    result = []
    for value in (values or []):
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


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


def _skip_entry(doc, reason):
    return {
        "name": doc.name,
        "nvfac_nume": doc.get("nvfac_nume"),
        "state": doc.get("nvfac_esta"),
        "reason": reason,
    }


def _build_message(reverted, skipped, backend="BC"):
    if not skipped:
        return "Creacion en {} revertida para {} factura(s)".format(
            backend_label(backend), len(reverted)
        )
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
        "Se revirtieron {} factura(s). No se revirtieron: {}."
        .format(len(reverted), numbers)
    )


def _apply_local_revert(doc):
    """Persiste la vuelta a "E" y limpia la asignacion operativa.

    `doc.save()` dispara el hook `before_save` que registra la transicion
    BCC -> E en el timeline. Las alertas, event logs y demas traza no se tocan.
    """
    for field, value in build_local_revert_fields().items():
        setattr(doc, field, value)
    doc.save()
    clear_document_assignment(doc)


def _apply_created_unlink(doc):
    """Desvincula (sin borrar) lo derivado de la creacion en BC.

    Se ejecuta cuando BC confirmo la eliminacion (2xx) o cuando un
    Administrator forzo la reversion. Conserva las filas:
    - PI: quita `invoice_id`/`confirmation_id` (el numero viejo queda en la
      PIBC y en el historial).
    - PIBC: quita el link `purchase_invoice`.
    - Recepciones: libera `qp_invoice` para que vuelvan al banco.

    Retorna el numero BC viejo para el historial.
    """
    old_bc_number = ""
    if frappe.db.exists(PURCHASE_INVOICE, doc.get("name")):
        old_bc_number = frappe.db.get_value(
            PURCHASE_INVOICE, doc.get("name"), "invoice_id"
        ) or ""
        frappe.db.set_value(
            PURCHASE_INVOICE,
            doc.get("name"),
            {"invoice_id": None, "confirmation_id": None},
        )

    pibc_names = frappe.get_all(
        PURCHASE_INVOICE_BC,
        filters={"purchase_invoice": doc.get("name")},
        pluck="name",
    ) or []
    for pibc_name in pibc_names:
        frappe.db.set_value(
            PURCHASE_INVOICE_BC, pibc_name, "purchase_invoice", None
        )

    receipt_names = claimed_receipt_names(
        doc.get("nvfac_nume"), frappe_module=frappe
    )
    if receipt_names:
        release_receipts(doc, receipt_names, frappe_module=frappe)
    # Banco por producto: el vinculo vive en qp_SP_ReceiptLineConsumption.
    # Al revertir una creacion esa factura deja de retener sus lineas.
    release_invoice_consumptions(doc, frappe_module=frappe)

    return old_bc_number


@frappe.whitelist()
def validate(doc_names=None, doc_name=None):
    """Pre-valida un revertir creacion por lote: BCC revertibles vs omitidas."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(
                403,
                "No tiene permisos para revertir la creacion en {}".format(
                    backend_label(get_sync_backend())
                ),
            )
            return

        names = _normalize_doc_names(doc_names)
        if not names and doc_name:
            names = [doc_name]
        if not names:
            response(400, "Debe seleccionar al menos una factura")
            return

        revertible = []
        skipped = []
        bc_pending = False
        pending_message = ""

        for name in names:
            doc = frappe.get_doc(DOCUMENT_DETAIL, name)
            flow = _resolve_backend(doc.get("name"))
            reason = revert_skip_reason(doc.get("nvfac_esta"), flow)
            entry = {
                "name": doc.name,
                "nvfac_nume": doc.get("nvfac_nume"),
                "state": doc.get("nvfac_esta"),
            }
            if reason:
                entry["reason"] = reason
                skipped.append(entry)
                continue

            mode = classify_revert(_has_creation(doc.get("name")), flow)
            entry["mode"] = mode
            if mode == MODE_REQUIRES_BC:
                bc_pending = True
                pending_message = BC_PENDING_MESSAGE
            elif mode == MODE_REQUIRES_GP:
                pending_message = build_pending_message("GP")
            revertible.append(entry)

        data = {
            "revertible": revertible,
            "skipped": skipped,
            "bc_pending": bc_pending,
        }
        if pending_message:
            data["message"] = pending_message
        response(200, "ok", data)

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al validar la reversion: {}".format(str(error)))


@frappe.whitelist()
def preview(doc_name):
    """Pre-valida la accion y devuelve el modo (local | requires_bc)."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(
                403,
                "No tiene permisos para revertir la creacion en {}".format(
                    backend_label(get_sync_backend())
                ),
            )
            return

        if not doc_name:
            response(400, "Falta el documento")
            return

        doc = frappe.get_doc(DOCUMENT_DETAIL, doc_name)
        flow = _resolve_backend(doc.get("name"))
        reason = revert_skip_reason(doc.get("nvfac_esta"), flow)
        if reason:
            response(400, reason)
            return

        mode = classify_revert(_has_creation(doc.get("name")), flow)
        data = {"mode": mode, "state": doc.get("nvfac_esta")}
        if mode in (MODE_REQUIRES_BC, MODE_REQUIRES_GP):
            data["message"] = build_pending_message(flow)
        response(200, "ok", data)

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al validar la reversion: {}".format(str(error)))


@frappe.whitelist()
def revert_creation(doc_name=None, motive=None, doc_names=None, force=None):
    """Revierte una o varias facturas BCC a E.

    Acepta `doc_name` (accion individual) o `doc_names` (JSON list o nombre
    unico) para el lote desde el dropdown. Cada factura se valida de nuevo:
    las que ya no estan en BCC se informan como omitidas sin abortar el lote.

    Fail-closed ante BC: solo una respuesta 2xx permite revertir una factura
    creada por nosotros. Con BC en error o 404, la factura se omite salvo que
    un Administrator envie `force=1`.
    """
    try:
        user_roles = frappe.get_roles()
        if not _has_permission(user_roles):
            response(
                403,
                "No tiene permisos para revertir la creacion en {}".format(
                    backend_label(get_sync_backend())
                ),
            )
            return

        force_requested = _as_bool(force)
        if force_requested and not can_force_revert(user_roles):
            response(403, "Solo Administrator puede forzar la reversion")
            return
        force_allowed = force_requested and can_force_revert(user_roles)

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
        modes = {}

        for name in names:
            doc = frappe.get_doc(DOCUMENT_DETAIL, name)
            flow = _resolve_backend(doc.get("name"))
            reason = revert_skip_reason(doc.get("nvfac_esta"), flow)
            if reason:
                skipped.append(_skip_entry(doc, reason))
                continue

            mode = classify_revert(_has_creation(doc.get("name")), flow)
            modes[doc.get("name")] = mode

            if mode == MODE_REQUIRES_BC:
                # Aviso de reversion a BC (unico punto de integracion externo
                # del flujo). Solo 2xx permite revertir; error o 404 omiten la
                # factura salvo que un Administrator fuerce.
                notifier = runtime.resolve().get("reversal_notifier_fn")
                result = (
                    notifier(doc, motive)
                    if callable(notifier)
                    else None
                )
                outcome = reversal_outcome(result)
                bc_forced = False

                if requires_force(outcome):
                    if not force_allowed:
                        skipped.append(_skip_entry(
                            doc, build_blocked_bc_reason(result)
                        ))
                        continue
                    bc_forced = True

                bc_notified = outcome == BC_OUTCOME_DELETED
                old_bc_number = _apply_created_unlink(doc)
                _apply_local_revert(doc)
                _history(
                    doc.get("name"),
                    build_created_history_message(
                        old_bc_number,
                        motive,
                        bc_notified=bc_notified,
                        bc_forced=bc_forced,
                        backend="BC",
                    ),
                )
            elif mode == MODE_REQUIRES_GP:
                old_number = _apply_created_unlink(doc)
                _apply_local_revert(doc)
                _history(
                    doc.get("name"),
                    build_created_history_message(
                        old_number,
                        motive,
                        backend="GP",
                    ),
                )
            else:
                _apply_local_revert(doc)
                _history(
                    doc.get("name"),
                    build_history_message(motive, backend=flow),
                )

            reverted.append(doc.get("name"))

        frappe.db.commit()

        data = {
            "reverted": reverted,
            "skipped": skipped,
            "modes": modes,
            "performed": bool(reverted),
        }
        if len(names) == 1 and reverted:
            data["mode"] = modes.get(reverted[0], MODE_LOCAL)

        message_backend = (
            _resolve_backend(reverted[0]) if reverted else get_sync_backend()
        )
        message = _build_message(reverted, skipped, backend=message_backend)
        # Compatibilidad del flujo individual: si la unica factura no es
        # revertible, conservar el motivo puntual en lugar del mensaje de lote.
        if not reverted and len(names) == 1 and skipped:
            message = skipped[0].get("reason") or message

        status = 200 if reverted else 400
        response(status, message, data)

    except Exception as error:
        frappe.db.rollback()
        response(
            500,
            "Error al revertir la creacion en {}: {}".format(
                backend_label(get_sync_backend()), str(error)
            ),
        )
