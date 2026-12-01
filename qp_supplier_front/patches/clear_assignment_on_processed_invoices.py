# -*- coding: utf-8 -*-
"""clear_assignment_on_processed_invoices.py

Backfill: limpia la asignacion de las facturas documenteme ya procesadas.

A partir de este cambio, aprobar (BCC) o rechazar (PR/R) limpia la asignacion
del `qp_SP_DocumentSyncLine` para que la factura deje de estar asignada y solo
la vean los roles con vision total. Las facturas que ya estaban en esos
estados conservan la asignacion; este patch las limpia una sola vez.

Es idempotente: solo borra filas/valores de los sync lines referenciados por
detalles en los estados procesados.
"""

import frappe

SYNC_LINE = "qp_SP_DocumentSyncLine"
DETAIL = "qp_SP_DocumentDetail"
ASSIGNED_USER = "qp_SP_SyncLineAssignedUser"

# Estados en los que la factura ya fue aprobada/rechazada. PA (confirmacion
# en curso) se excluye a proposito: el backfill no debe limpiar facturas que
# aun estan en un estado transitorio.
PROCESSED_STATES = ("BCC", "A", "PR", "R")

_DETAIL_SYNC_LINES = (
    "SELECT COALESCE(NULLIF(document_sync_line, ''), name) "
    "FROM `tabqp_SP_DocumentDetail` "
    "WHERE nvfac_esta IN %s"
)

CLEAR_FIELD = (
    "UPDATE `tabqp_SP_DocumentSyncLine` SET assigned_to = NULL "
    "WHERE assigned_to IS NOT NULL AND name IN (" + _DETAIL_SYNC_LINES + ")"
)

CLEAR_CHILD = (
    "DELETE FROM `tabqp_SP_SyncLineAssignedUser` WHERE parent IN ("
    + _DETAIL_SYNC_LINES + ")"
)


def execute():
    if not frappe.db.table_exists(SYNC_LINE):
        return
    if not frappe.db.table_exists(DETAIL):
        return
    if not frappe.db.table_exists(ASSIGNED_USER):
        return
    frappe.db.sql(CLEAR_FIELD, (PROCESSED_STATES,))
    frappe.db.sql(CLEAR_CHILD, (PROCESSED_STATES,))
    frappe.db.commit()
