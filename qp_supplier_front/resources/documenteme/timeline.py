# -*- coding: utf-8 -*-
"""timeline.py (documenteme) - recursos
========================================
Servicios entrantes del timeline de facturas documenteme:

  - get_timeline(doc_name): lista el historial (creacion, cambios de estado,
    comentarios y eventos documenteme) de una factura, de la mas reciente a la
    mas antigua.
  - add_comment(doc_name, comment): agrega un comentario a una factura.
  - add_batch_comment(doc_names, comment): agrega la misma observacion a
    varias facturas en una sola transaccion.
  - on_document_before_save(doc, method): hook before_save de
    qp_SP_DocumentDetail que registra la creacion del documento y los cambios
    de estado que se persisten via doc.save() (modo real).

La persistencia va por el adaptador de timeline (real o in-memory segun el
flag de simulacion). El hook usa SIEMPRE el adaptador real porque solo se
dispara ante saves reales de Frappe.
"""

import json

import frappe

from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
    RealTimelineAdapter,
    _user_name,
    _now_str,
)
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.documenteme.event_logs import (
    notification_summary,
    notification_timeline,
    resolve_sequence,
)
from qp_supplier_front.uses_cases.documenteme.timeline import (
    build_creation_entry,
    build_state_entry,
)
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    current_origin,
)

DOCUMENT_DETAIL = "qp_SP_DocumentDetail"
DOCUMENT_EVENT_LOG = "qp_SP_EventLog"
DOCUMENT_ALERT = "qp_SP_Alert"

# Estados en los que la factura aun puede enviarse a BC: mientras esta
# registrada/lista para registro o sin OC asignada (SO). Al crearse en BC (BCC
# y posteriores) el check "Enviar a BC" deja de mostrarse.
BC_COMMENT_STATES = ("E", "V", "SO")


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "si")


def _can_send_to_bc(data, doc_name):
    """True si el comentario puede marcarse para BC (backend BC + estado)."""
    if get_sync_backend() != "BC":
        return False
    return _doc_state(data, doc_name) in BC_COMMENT_STATES


def _timeline(data):
    """Adaptador de timeline: memoria en simulacion, frappe en real."""
    if data is not None:
        return data.timeline
    return RealTimelineAdapter()


def _read(data, doctype, filters, fields, order_by=None):
    """Lectura get_all del facade (data) o de frappe real."""
    if data is not None:
        return data.get_all(
            doctype, filters=filters, fields=fields, order_by=order_by
        )
    return frappe.get_all(
        doctype, filters=filters, fields=fields, order_by=order_by
    )


def _doc_state(data, doc_name):
    if data is not None:
        return data.get_value(DOCUMENT_DETAIL, doc_name, "nvfac_esta") or ""
    return frappe.db.get_value(DOCUMENT_DETAIL, doc_name, "nvfac_esta") or ""


@frappe.whitelist()
def get_timeline(doc_name):
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return
        data = runtime.resolve().get("data")
        entries = _timeline(data).get(doc_name)
        response(200, data=entries, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener el historial: {}".format(str(error)))


def _clean_attachment(value):
    return str(value or "").strip()


def _parse_doc_names(doc_names):
    """Normaliza el lote de nombres (lista o JSON) sin duplicados."""
    if isinstance(doc_names, (list, tuple)):
        raw_names = list(doc_names)
    else:
        try:
            raw_names = json.loads(doc_names) if doc_names else []
        except (TypeError, ValueError):
            raw_names = []
    if not isinstance(raw_names, list):
        return []
    names = []
    for value in raw_names:
        name = str(value or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _accessible_doc_names(data, doc_names):
    """Facturas del lote que existen y son visibles para el usuario."""
    from qp_supplier_front.services.documenteme_access import (
        get_accessible_sync_line_names,
        get_assigned_sync_line_names,
        get_assigned_sync_lines_filters,
    )

    filters = get_assigned_sync_lines_filters(
        frappe.get_roles(),
        frappe.session.user,
        lambda user: get_accessible_sync_line_names(user, data=data),
        {"name": ["in", doc_names]},
    )
    rows = _read(data, DOCUMENT_DETAIL, filters, ["name"])
    found = set(row.get("name") for row in (rows or []))
    return [name for name in doc_names if name in found]


@frappe.whitelist()
def add_comment(doc_name, comment, send_to_bc=None, attachment_file_id=None,
                attachment_file_url=None, attachment_file_name=None):
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return
        comment = str(comment or "").strip()
        attachment_file_id = _clean_attachment(attachment_file_id)
        attachment_file_url = _clean_attachment(attachment_file_url)
        attachment_file_name = _clean_attachment(attachment_file_name)
        if not comment and not attachment_file_url:
            response(400, "El comentario no puede estar vac\u00edo")
            return
        data = runtime.resolve().get("data")
        adapter = _timeline(data)
        entry = adapter.add_comment(
            doc_name, comment,
            attachment_file_id=attachment_file_id,
            attachment_file_url=attachment_file_url,
            attachment_file_name=attachment_file_name,
        )
        if _as_bool(send_to_bc) and _can_send_to_bc(data, doc_name):
            adapter.set_bc_comment(doc_name, entry.get("name"), True)
        if data is not None:
            data.commit()
        else:
            frappe.db.commit()
        response(
            200,
            "Comentario agregado correctamente",
            data=adapter.get_comments(doc_name),
        )
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al agregar comentario: {}".format(str(error)))


@frappe.whitelist()
def add_batch_comment(doc_names, comment):
    """Agrega la misma observacion a varias facturas en una sola transaccion."""
    try:
        names = _parse_doc_names(doc_names)
        if not names:
            response(400, "Seleccione al menos una factura")
            return
        comment = str(comment or "").strip()
        if not comment:
            response(400, "El comentario no puede estar vac\u00edo")
            return
        data = runtime.resolve().get("data")
        accessible = _accessible_doc_names(data, names)
        if len(accessible) != len(names):
            response(
                403,
                "No tiene acceso a una o m\u00e1s facturas seleccionadas",
            )
            return
        adapter = _timeline(data)
        now = _now_str()
        for name in names:
            adapter.add_comment(name, comment, now=now)
        if data is not None:
            data.commit()
        else:
            frappe.db.commit()
        response(
            200,
            "Observaciones agregadas correctamente",
            data={"updated": names, "count": len(names)},
        )
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al agregar observaciones: {}".format(str(error)))


def on_document_before_save(doc, method):
    """Hook before_save de qp_SP_DocumentDetail (modo real).

    - Documento nuevo: registra la entrada de creacion.
    - Documento existente con cambio de nvfac_esta: registra la entrada de
      cambio de estado. El hook agrega la fila al child timeline; el save en
      curso la persiste (sin re-save, sin recursion).
    """
    if doc is None or getattr(doc, "doctype", None) != DOCUMENT_DETAIL:
        return

    user = _user_name(frappe.session.user)
    now = _now_str()
    previous = doc.get_doc_before_save()

    if previous is None:
        doc.append("timeline", build_creation_entry(doc.get("nvfac_esta"), user, now))
        return

    old_state = previous.get("nvfac_esta")
    new_state = doc.get("nvfac_esta")
    if (old_state or "") != (new_state or ""):
        doc.append(
            "timeline",
            build_state_entry(
                old_state, new_state, user, now,
                origin=current_origin(),
                backend=get_sync_backend(),
            ),
        )


@frappe.whitelist()
def get_conversation(doc_name):
    """Conversacion de una factura: SOLO comentarios + lectura del usuario."""
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return
        data = runtime.resolve().get("data")
        adapter = _timeline(data)
        comments = adapter.get_comments(doc_name)
        unread = adapter.unread_count(doc_name)
        response(200, data={
            "comments": comments,
            "unread_count": unread,
            "has_unread": unread > 0,
            "can_send_to_bc": _can_send_to_bc(data, doc_name),
        }, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener la conversacion: {}".format(str(error)))


@frappe.whitelist()
def set_bc_comment(doc_name, entry_name, flag):
    """Marca/desmarca un comentario para incluirlo en el payload BC.

    Solo aplica con backend BC y mientras la factura no haya sido creada en BC
    (estados E/V/SO). Solo un comentario puede estar marcado a la vez.
    """
    try:
        if not doc_name or not entry_name:
            response(400, "Faltan datos del comentario")
            return
        if get_sync_backend() != "BC":
            response(400, "La funcionalidad solo aplica al backend BC")
            return
        data = runtime.resolve().get("data")
        if not _can_send_to_bc(data, doc_name):
            response(400, "La factura ya no permite marcar comentarios para BC")
            return
        adapter = _timeline(data)
        adapter.set_bc_comment(doc_name, entry_name, _as_bool(flag))
        if data is not None:
            data.commit()
        else:
            frappe.db.commit()
        response(
            200,
            "Comentario actualizado correctamente",
            data={
                "comments": adapter.get_comments(doc_name),
                "can_send_to_bc": True,
            },
        )
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al marcar el comentario: {}".format(str(error)))


@frappe.whitelist()
def set_comment_attachment(doc_name, entry_name, attachment_file_id=None,
                           attachment_file_url=None, attachment_file_name=None):
    """Reemplaza (o quita) el adjunto de un comentario existente.

    Permite adjuntar/cambiar un archivo a un comentario aunque no este marcado
    "Enviar a BC". Solo aplica con backend BC y mientras la factura no haya
    sido creada en BC (estados E/V/SO). Con los tres parametros vacios se quita
    el adjunto.
    """
    try:
        if not doc_name or not entry_name:
            response(400, "Faltan datos del comentario")
            return
        data = runtime.resolve().get("data")
        if not _can_send_to_bc(data, doc_name):
            response(400, "La factura ya no permite adjuntar archivos")
            return
        adapter = _timeline(data)
        adapter.set_comment_attachment(
            doc_name, entry_name,
            file_id=_clean_attachment(attachment_file_id),
            file_url=_clean_attachment(attachment_file_url),
            file_name=_clean_attachment(attachment_file_name),
        )
        if data is not None:
            data.commit()
        else:
            frappe.db.commit()
        response(
            200,
            "Adjunto actualizado correctamente",
            data={
                "comments": adapter.get_comments(doc_name),
                "can_send_to_bc": True,
            },
        )
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al actualizar el adjunto: {}".format(str(error)))


@frappe.whitelist()
def mark_conversation_read(doc_name):
    """Marca la conversacion como leida para el usuario actual."""
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return
        data = runtime.resolve().get("data")
        adapter = _timeline(data)
        adapter.mark_read(doc_name)
        if data is not None:
            data.commit()
        else:
            frappe.db.commit()
        unread = adapter.unread_count(doc_name)
        response(200, data={
            "unread_count": unread,
            "has_unread": unread > 0,
        }, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al marcar como leido: {}".format(str(error)))


@frappe.whitelist()
def get_notifications(doc_name):
    """Timeline de notificaciones de una factura documenteme.

    Retorna el resumen de la notificacion (030/032/033/031), el historial de
    reintentos (event_logs), las entradas de creacion/cambio de estado y las
    alertas abiertas. Es la fuente del modal que abre el icono de alerta.
    """
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return
        data = runtime.resolve().get("data")
        doc_state = _doc_state(data, doc_name)

        events = _read(
            data,
            DOCUMENT_EVENT_LOG,
            filters={"parent": doc_name},
            fields=["event_code", "status", "response", "attempt_date",
                    "first_attempt_date", "attempt_count", "error_message"],
            order_by="attempt_date asc",
        )
        alerts = _read(
            data,
            DOCUMENT_ALERT,
            filters={"parent": doc_name, "status": "Abierta"},
            fields=["alert_date", "alert_message", "alert_type"],
            order_by="alert_date desc",
        )

        sequence = resolve_sequence(doc_state, events)
        summary = notification_summary(events, sequence, doc_state)
        timeline_rows = notification_timeline(events, sequence, doc_state)
        timeline_rows.reverse()

        state_entries = [
            entry for entry in _timeline(data).get(doc_name)
            if entry.get("type") != "comentario"
        ]

        response(200, data={
            "summary": summary,
            "events": timeline_rows,
            "state_entries": state_entries,
            "alerts": alerts,
        }, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener notificaciones: {}".format(str(error)))