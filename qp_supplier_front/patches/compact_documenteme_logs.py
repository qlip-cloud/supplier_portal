# -*- coding: utf-8 -*-
"""compact_documenteme_logs.py

Patch idempotente de limpieza de logs de documenteme.

- Compacta `qp_SP_DetailSyncAttempt.response` (resumen acotado, sin
  archivos/base64) y deduplica intentos repetidos por firma conservando
  contador y fechas.
- Compacta `qp_SP_DocumentSyncLog.response` a un resumen del listado.
- Deduplica filas repetidas de `qp_SP_EventLog` (mismo codigo/status/mensaje/
  respuesta) conservando contador y fechas.
- Elimina en lotes las filas de `tabVersion` de los doctypes de sync/logs.

Trabaja en lotes con commit para no abrir transacciones gigantes. Tolerante a
tablas/columnas ausentes; se puede ejecutar varias veces sin efectos extra.
"""

import frappe

from qp_supplier_front.uses_cases.documents.sync_logs import (
    plan_attempt_compaction,
    plan_event_compaction,
    summarize_documents_response,
)

ATTEMPT_DOCTYPE = "qp_SP_DetailSyncAttempt"
ATTEMPT_TABLE = "tabqp_SP_DetailSyncAttempt"
SYNC_LOG_DOCTYPE = "qp_SP_DocumentSyncLog"
SYNC_LOG_TABLE = "tabqp_SP_DocumentSyncLog"
EVENT_LOG_DOCTYPE = "qp_SP_EventLog"
EVENT_LOG_TABLE = "tabqp_SP_EventLog"
SYNC_LINE_DOCTYPE = "qp_SP_DocumentSyncLine"

VERSION_REF_DOCTYPES = (
    SYNC_LINE_DOCTYPE,
    ATTEMPT_DOCTYPE,
    SYNC_LOG_DOCTYPE,
    EVENT_LOG_DOCTYPE,
)

PARENT_BATCH = 50
SYNC_LOG_BATCH = 100
VERSION_DELETE_BATCH = 20000


def _distinct_parents(table):
    rows = frappe.db.sql(
        "SELECT DISTINCT parent FROM `{0}` "
        "WHERE parent IS NOT NULL AND parent != '' "
        "ORDER BY parent".format(table),
        as_list=True,
    ) or []
    return [row[0] for row in rows]


def _chunks(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _attempts_ready():
    return (
        frappe.db.table_exists(ATTEMPT_DOCTYPE)
        and frappe.db.has_column(ATTEMPT_DOCTYPE, "fingerprint")
        and frappe.db.has_column(ATTEMPT_DOCTYPE, "first_attempt_date")
        and frappe.db.has_column(ATTEMPT_DOCTYPE, "attempt_count")
    )


def _compact_attempts():
    if not _attempts_ready():
        return
    parents = _distinct_parents(ATTEMPT_TABLE)
    for parent_chunk in _chunks(parents, PARENT_BATCH):
        rows = frappe.db.sql(
            """
            SELECT name, parent, idx, status, error_message, response,
                   fingerprint, attempt_date, first_attempt_date,
                   attempt_count, creation
            FROM `tabqp_SP_DetailSyncAttempt`
            WHERE parent IN %s
            ORDER BY parent ASC, idx ASC, creation ASC
            """,
            (tuple(parent_chunk),),
            as_dict=True,
        ) or []
        grouped = {}
        for row in rows:
            grouped.setdefault(row.get("parent"), []).append(row)
        for group in grouped.values():
            updates, deletes = plan_attempt_compaction(group)
            for update in updates:
                if not update.get("changed"):
                    continue
                frappe.db.sql(
                    """
                    UPDATE `tabqp_SP_DetailSyncAttempt`
                    SET response = %s, fingerprint = %s,
                        first_attempt_date = %s, attempt_date = %s,
                        attempt_count = %s
                    WHERE name = %s
                    """,
                    (
                        update.get("response"),
                        update.get("fingerprint"),
                        update.get("first_attempt_date") or None,
                        update.get("attempt_date") or None,
                        update.get("attempt_count"),
                        update.get("name"),
                    ),
                )
            if deletes:
                frappe.db.sql(
                    "DELETE FROM `tabqp_SP_DetailSyncAttempt` "
                    "WHERE name IN %s",
                    (tuple(deletes),),
                )
        frappe.db.commit()


def _compact_sync_logs():
    if not frappe.db.table_exists(SYNC_LOG_DOCTYPE):
        return
    last_name = ""
    while True:
        rows = frappe.db.sql(
            """
            SELECT name, response FROM `tabqp_SP_DocumentSyncLog`
            WHERE name > %s ORDER BY name ASC LIMIT %s
            """,
            (last_name, SYNC_LOG_BATCH),
            as_dict=True,
        ) or []
        if not rows:
            break
        for row in rows:
            summary = summarize_documents_response(row.get("response"))
            if summary != (row.get("response") or ""):
                frappe.db.sql(
                    "UPDATE `tabqp_SP_DocumentSyncLog` SET response = %s "
                    "WHERE name = %s",
                    (summary, row.get("name")),
                )
        last_name = rows[-1].get("name")
        frappe.db.commit()


def _compact_event_logs():
    if not frappe.db.table_exists(EVENT_LOG_DOCTYPE):
        return
    if not (
        frappe.db.has_column(EVENT_LOG_DOCTYPE, "attempt_count")
        and frappe.db.has_column(EVENT_LOG_DOCTYPE, "first_attempt_date")
    ):
        return
    parents = _distinct_parents(EVENT_LOG_TABLE)
    for parent_chunk in _chunks(parents, PARENT_BATCH):
        rows = frappe.db.sql(
            """
            SELECT name, parent, idx, event_code, status, response,
                   error_message, attempt_date, first_attempt_date,
                   attempt_count, creation
            FROM `tabqp_SP_EventLog`
            WHERE parent IN %s
            ORDER BY parent ASC, idx ASC, creation ASC
            """,
            (tuple(parent_chunk),),
            as_dict=True,
        ) or []
        grouped = {}
        for row in rows:
            grouped.setdefault(row.get("parent"), []).append(row)
        for group in grouped.values():
            updates, deletes = plan_event_compaction(group)
            for update in updates:
                if not update.get("changed"):
                    continue
                frappe.db.sql(
                    """
                    UPDATE `tabqp_SP_EventLog`
                    SET attempt_date = %s, first_attempt_date = %s,
                        attempt_count = %s
                    WHERE name = %s
                    """,
                    (
                        update.get("attempt_date") or None,
                        update.get("first_attempt_date") or None,
                        update.get("attempt_count"),
                        update.get("name"),
                    ),
                )
            if deletes:
                frappe.db.sql(
                    "DELETE FROM `tabqp_SP_EventLog` WHERE name IN %s",
                    (tuple(deletes),),
                )
        frappe.db.commit()


def _purge_version_rows():
    if not frappe.db.table_exists("Version"):
        return
    total = frappe.db.sql(
        "SELECT COUNT(*) FROM `tabVersion` WHERE ref_doctype IN %s",
        (VERSION_REF_DOCTYPES,),
        as_list=True,
    )
    remaining = int((total or [[0]])[0][0] or 0)
    while remaining > 0:
        frappe.db.sql(
            """
            DELETE FROM `tabVersion`
            WHERE ref_doctype IN %s
            LIMIT {0}
            """.format(int(VERSION_DELETE_BATCH)),
            (VERSION_REF_DOCTYPES,),
        )
        frappe.db.commit()
        remaining -= VERSION_DELETE_BATCH


def execute():
    _compact_attempts()
    _compact_sync_logs()
    _compact_event_logs()
    _purge_version_rows()
