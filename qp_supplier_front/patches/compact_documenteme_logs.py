# -*- coding: utf-8 -*-
"""compact_documenteme_logs.py

Limpieza por etapas de logs de documenteme (NO se registra en patches.txt).

`bench migrate` solo sincroniza esquema (columnas nuevas y track_changes=0).
La limpieza de datos existentes se ejecuta despues, por etapas, con:

    bench --site <sitio> execute \
        qp_supplier_front.patches.compact_documenteme_logs.run --args '["all"]'

Etapas (`steps`):
- `logs`: compacta `qp_SP_DocumentSyncLog.response` a un resumen del listado.
- `attempts`: compacta `qp_SP_DetailSyncAttempt.response` (resumen acotado,
  sin archivos/base64) y deduplica intentos repetidos por firma conservando
  contador y fechas. Requiere las columnas nuevas (correr despues de migrate).
- `events`: deduplica filas repetidas de `qp_SP_EventLog` (mismo codigo/
  status/mensaje/respuesta) conservando contador y fechas.
- `versions`: elimina las filas de `tabVersion` de los doctypes de sync/logs
  por PK en tandas chicas con commit (reanudable).

Todas las etapas son idempotentes, trabajan en lotes con commit y toleran
tablas/columnas ausentes. Se pueden combinar, p. ej. `["logs","attempts"]`,
o correr todas con `["all"]`.
"""

import time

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
VERSION_DELETE_BATCH = 1000
VERSION_SLEEP_SECONDS = 0.0
STEPS = ("logs", "attempts", "events", "versions")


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


def _events_ready():
    return (
        frappe.db.table_exists(EVENT_LOG_DOCTYPE)
        and frappe.db.has_column(EVENT_LOG_DOCTYPE, "attempt_count")
        and frappe.db.has_column(EVENT_LOG_DOCTYPE, "first_attempt_date")
    )


def _compact_attempts(parent_batch=None):
    if parent_batch is None:
        parent_batch = PARENT_BATCH
    if not _attempts_ready():
        return {"updated": 0, "deleted": 0, "skipped": "missing columns"}
    updated = 0
    deleted = 0
    parents = _distinct_parents(ATTEMPT_TABLE)
    for parent_chunk in _chunks(parents, parent_batch):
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
                updated += 1
            if deletes:
                frappe.db.sql(
                    "DELETE FROM `tabqp_SP_DetailSyncAttempt` "
                    "WHERE name IN %s",
                    (tuple(deletes),),
                )
                deleted += len(deletes)
        frappe.db.commit()
    return {"updated": updated, "deleted": deleted}


def _compact_sync_logs(sync_log_batch=None):
    if sync_log_batch is None:
        sync_log_batch = SYNC_LOG_BATCH
    if not frappe.db.table_exists(SYNC_LOG_DOCTYPE):
        return 0
    updated = 0
    last_name = ""
    while True:
        rows = frappe.db.sql(
            """
            SELECT name, response FROM `tabqp_SP_DocumentSyncLog`
            WHERE name > %s ORDER BY name ASC LIMIT %s
            """,
            (last_name, sync_log_batch),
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
                updated += 1
        last_name = rows[-1].get("name")
        frappe.db.commit()
    return updated


def _compact_event_logs(parent_batch=None):
    if parent_batch is None:
        parent_batch = PARENT_BATCH
    if not _events_ready():
        return {"updated": 0, "deleted": 0, "skipped": "missing columns"}
    updated = 0
    deleted = 0
    parents = _distinct_parents(EVENT_LOG_TABLE)
    for parent_chunk in _chunks(parents, parent_batch):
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
                updated += 1
            if deletes:
                frappe.db.sql(
                    "DELETE FROM `tabqp_SP_EventLog` WHERE name IN %s",
                    (tuple(deletes),),
                )
                deleted += len(deletes)
        frappe.db.commit()
    return {"updated": updated, "deleted": deleted}


def _purge_version_rows(batch_size=None, sleep_seconds=None):
    """Borra `tabVersion` de los doctypes de sync/logs por PK en tandas.

    Selecciona los `name` a borrar usando el indice de `ref_doctype` y elimina
    por PK con commit por tanda. Reanudable si se interrumpe.
    """
    if batch_size is None:
        batch_size = VERSION_DELETE_BATCH
    if sleep_seconds is None:
        sleep_seconds = VERSION_SLEEP_SECONDS
    batch_size = int(batch_size)
    if batch_size < 1:
        raise ValueError("batch_size debe ser >= 1")
    if not frappe.db.table_exists("Version"):
        return 0
    deleted = 0
    batches = 0
    while True:
        rows = frappe.db.sql(
            "SELECT name FROM `tabVersion` "
            "WHERE ref_doctype IN %s LIMIT %s",
            (VERSION_REF_DOCTYPES, batch_size),
            as_list=True,
        ) or []
        if not rows:
            break
        names = [row[0] for row in rows]
        frappe.db.sql(
            "DELETE FROM `tabVersion` WHERE name IN %s",
            (tuple(names),),
        )
        frappe.db.commit()
        deleted += len(names)
        batches += 1
        if batches % 10 == 0:
            print("versions: deleted {0}".format(deleted), flush=True)
        if sleep_seconds:
            time.sleep(sleep_seconds)
    return deleted


def _normalize_steps(steps):
    if steps is None or steps == "all":
        return list(STEPS)
    if isinstance(steps, str):
        steps = [item.strip() for item in steps.split(",") if item.strip()]
    normalized = []
    for step in steps:
        if step not in STEPS:
            raise ValueError(
                "Etapa desconocida: {0}. Usar: all, {1}".format(
                    step, ", ".join(STEPS)
                )
            )
        if step not in normalized:
            normalized.append(step)
    return normalized


def run(steps="all", parent_batch=None, sync_log_batch=None,
        version_batch_size=None, sleep_seconds=None):
    """Ejecuta la limpieza por etapas y retorna el resumen.

    Uso:
        bench --site <sitio> execute \
            qp_supplier_front.patches.compact_documenteme_logs.run \
            --args '["versions"]'
    """
    results = {}
    for step in _normalize_steps(steps):
        if step == "logs":
            results["logs"] = _compact_sync_logs(sync_log_batch)
        elif step == "attempts":
            results["attempts"] = _compact_attempts(parent_batch)
        elif step == "events":
            results["events"] = _compact_event_logs(parent_batch)
        elif step == "versions":
            results["versions"] = _purge_version_rows(
                version_batch_size, sleep_seconds
            )
        print("{0}: {1}".format(step, results[step]), flush=True)
    return results


def execute():
    """Compatibilidad: corre todas las etapas (ya no es un patch de migrate)."""
    return run("all")
