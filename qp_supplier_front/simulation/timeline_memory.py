# -*- coding: utf-8 -*-
"""
timeline_memory.py (simulation - timeline data adapter)
========================================================
Adaptador in-memory del timeline de facturas documenteme: lee y persiste las
entradas del historial sobre el MemoryStore de la sesion (qp_SP_TimelineEntry)
y fusiona los event_logs sembrados en memoria (qp_SP_EventLog).

Implementa el contrato de domain/ports/timeline_port.py, espejo de
infrastructure/adapters/timeline_adapter.py (RealTimelineAdapter). Sin base
real: toda escritura queda en la sesion de simulacion.
"""

from qp_supplier_front.uses_cases.documenteme.timeline import (
    ENTRY_COMMENT,
    build_comment_entry,
    build_creation_entry,
    build_documenteme_entry,
    build_state_entry,
    order_desc,
)

DOCUMENT_DETAIL = "qp_SP_DocumentDetail"
TIMELINE_ENTRY = "qp_SP_TimelineEntry"
TIMELINE_READ = "qp_SP_TimelineRead"


def _now_str(now=None):
    if now:
        return now
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class MemoryTimelineAdapter(object):
    """Timeline de qp_SP_DocumentDetail sobre el MemoryStore (modo simulador)."""

    def __init__(self, store):
        self._store = store

    def _backend(self):
        rows = self._store.query("qp_SP_MasterSetup")
        value = (rows[0].get("documenteme_backend") if rows else None) or ""
        return "GP" if str(value).strip().upper() == "GP" else "BC"

    def get(self, doc_name):
        timeline_rows = self._store.query(
            TIMELINE_ENTRY, filters={"parent": doc_name}
        )

        timeline = [
            {
                "type": row.get("entry_type"),
                "message": row.get("message") or "",
                "old_state": row.get("old_state") or None,
                "new_state": row.get("new_state") or None,
                "entry_by": row.get("entry_by") or "",
                "entry_date": row.get("entry_date") or "",
                "origin": row.get("origin") or "",
            }
            for row in timeline_rows
        ]
        return order_desc(timeline)

    def add_comment(self, doc_name, comment, user=None, now=None,
                    attachment_file_id="", attachment_file_url="",
                    attachment_file_name=""):
        entry = build_comment_entry(
            comment, user or "Administrator", _now_str(now),
            attachment_file_id=attachment_file_id,
            attachment_file_url=attachment_file_url,
            attachment_file_name=attachment_file_name,
        )
        entry["name"] = self._insert(doc_name, entry)
        return entry

    def add_documenteme_entry(self, doc_name, code="", previous_state=None,
                              current_state=None, now=None):
        """Espejo de RealTimelineAdapter.add_documenteme_entry."""
        entry = build_documenteme_entry(
            code, previous_state, current_state, "Documenteme", _now_str(now),
            backend=self._backend(),
        )
        entry["name"] = self._insert(doc_name, entry)
        return entry

    def set_state(self, doc_name, new_state, extra_fields=None, user=None, now=None,
                  old_state=None, origin=None):
        if old_state is None:
            old_state = self._store.get_value(
                DOCUMENT_DETAIL, doc_name, "nvfac_esta"
            )
        if (old_state or "") == (new_state or ""):
            return None
        self._store.set_value(DOCUMENT_DETAIL, doc_name, "nvfac_esta", new_state)
        for key, value in (extra_fields or {}).items():
            self._store.set_value(DOCUMENT_DETAIL, doc_name, key, value)
        entry = build_state_entry(
            old_state, new_state, user or "Administrator", _now_str(now),
            origin=origin,
            backend=self._backend(),
        )
        self._insert(doc_name, entry)
        return entry

    def record_creation(self, doc_name, user=None, now=None):
        state = self._store.get_value(
            DOCUMENT_DETAIL, doc_name, "nvfac_esta"
        )
        entry = build_creation_entry(
            state, user or "Administrator", _now_str(now)
        )
        self._insert(doc_name, entry)
        return entry

    # ------------------------------------------------------------------
    # Conversacion y lectura
    # ------------------------------------------------------------------
    def get_comments(self, doc_name):
        rows = self._store.query(
            TIMELINE_ENTRY,
            filters={
                "parent": doc_name,
                "entry_type": ENTRY_COMMENT,
            },
        )
        comments = [
            {
                "name": row.get("name") or "",
                "type": row.get("entry_type"),
                "message": row.get("message") or "",
                "old_state": row.get("old_state") or None,
                "new_state": row.get("new_state") or None,
                "entry_by": row.get("entry_by") or "",
                "entry_date": row.get("entry_date") or "",
                "send_to_bc": bool(row.get("send_to_bc")),
                "attachment_file_id": row.get("attachment_file_id") or "",
                "attachment_file_url": row.get("attachment_file_url") or "",
                "attachment_file_name": row.get("attachment_file_name") or "",
            }
            for row in rows
        ]
        return order_desc(comments)

    def get_bc_comment(self, doc_name):
        """Mensaje del comentario marcado 'Enviar a BC' (vacio si no hay)."""
        return self.get_bc_comment_entry(doc_name).get("message") or ""

    def get_bc_comment_entry(self, doc_name):
        """Comentario marcado 'Enviar a BC': mensaje + URL del adjunto."""
        rows = self._store.query(
            TIMELINE_ENTRY,
            filters={
                "parent": doc_name,
                "entry_type": ENTRY_COMMENT,
                "send_to_bc": 1,
            },
            fields=["message", "attachment_file_url"],
            limit=1,
        )
        if not rows:
            return {"message": "", "attachment_file_url": ""}
        return {
            "message": rows[0].get("message") or "",
            "attachment_file_url": rows[0].get("attachment_file_url") or "",
        }

    def set_comment_attachment(self, doc_name, entry_name, file_id="",
                               file_url="", file_name=""):
        """Reemplaza (o quita) el adjunto de un comentario."""
        for field, value in (
            ("attachment_file_id", file_id or ""),
            ("attachment_file_url", file_url or ""),
            ("attachment_file_name", file_name or ""),
        ):
            self._store.set_value(TIMELINE_ENTRY, entry_name, field, value)
        return self.get_comments(doc_name)

    def set_bc_comment(self, doc_name, entry_name, enabled):
        """Marca/desmarca un comentario como 'Enviar a BC' (uno a la vez)."""
        rows = self._store.query(
            TIMELINE_ENTRY,
            filters={"parent": doc_name, "entry_type": ENTRY_COMMENT},
        )
        for row in rows:
            if row.get("send_to_bc"):
                self._store.set_value(TIMELINE_ENTRY, row["name"],
                                      "send_to_bc", 0)
        if enabled:
            self._store.set_value(TIMELINE_ENTRY, entry_name, "send_to_bc", 1)
        return self.get_bc_comment(doc_name)


    def _session_user(self):
        return "Administrator"

    def _last_read_for(self, doc_name, user):
        rows = self._store.query(
            TIMELINE_READ,
            filters={"parent": doc_name, "user": user},
            limit=1,
        )
        return rows[0].get("last_read") if rows else None

    def mark_read(self, doc_name, user=None, now=None):
        user = user or self._session_user()
        now = _now_str(now)
        rows = self._store.query(
            TIMELINE_READ,
            filters={"parent": doc_name, "user": user},
            limit=1,
        )
        if rows:
            self._store.set_value(
                TIMELINE_READ, rows[0]["name"], "last_read", now
            )
            return
        self._store.insert(TIMELINE_READ, {
            "parent": doc_name,
            "parenttype": DOCUMENT_DETAIL,
            "parentfield": "timeline_read",
            "user": user,
            "last_read": now,
        })

    def unread_count(self, doc_name, user=None):
        user = user or self._session_user()
        last_read = self._last_read_for(doc_name, user)
        comments = self._store.query(
            TIMELINE_ENTRY,
            filters={"parent": doc_name, "entry_type": ENTRY_COMMENT},
        )
        count = 0
        for comment in comments:
            if (comment.get("entry_by") or "") == user:
                continue
            entry_date = str(comment.get("entry_date") or "")
            if last_read and entry_date and entry_date <= str(last_read):
                continue
            count += 1
        return count

    def has_unread(self, doc_name, user=None):
        return self.unread_count(doc_name, user=user) > 0

    def _insert(self, doc_name, entry):
        return self._store.insert(TIMELINE_ENTRY, {
            "parent": doc_name,
            "parenttype": DOCUMENT_DETAIL,
            "parentfield": "timeline",
            "entry_type": entry["type"],
            "message": entry["message"],
            "old_state": entry.get("old_state") or None,
            "new_state": entry.get("new_state") or None,
            "entry_by": entry["entry_by"],
            "entry_date": entry["entry_date"] or _now_str(),
            "origin": entry.get("origin") or "",
            "send_to_bc": 1 if entry.get("send_to_bc") else 0,
            "attachment_file_id": entry.get("attachment_file_id") or "",
            "attachment_file_url": entry.get("attachment_file_url") or "",
            "attachment_file_name": entry.get("attachment_file_name") or "",
        })