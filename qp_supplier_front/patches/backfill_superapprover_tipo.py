# -*- coding: utf-8 -*-
"""backfill_superapprover_tipo.py

Backfill: las filas existentes de `qp_SP_SuperApprover` pasan a tipo
`Administrador` (antes solo existia el usuario). Las filas nuevas usan el
campo `tipo` con default `Administrador` o `Region` (con `region`).
"""

import frappe


DOCTYPE = "qp_SP_SuperApprover"

BACKFILL = """
UPDATE `tabqp_SP_SuperApprover`
SET tipo = 'Administrador'
WHERE tipo IS NULL OR tipo = ''
"""


def execute():
    if not frappe.db.table_exists(DOCTYPE):
        return
    frappe.reload_doc("qp_supplier_front", "doctype", DOCTYPE, force=True)
    frappe.db.sql(BACKFILL)
    frappe.db.commit()
