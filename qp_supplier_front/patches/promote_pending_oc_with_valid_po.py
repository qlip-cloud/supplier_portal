# -*- coding: utf-8 -*-
"""promote_pending_oc_with_valid_po.py

Backfill: saca de SO ("Sin OC") las facturas cuya OC declarada ya es valida.

Las facturas que quedaron en SO cuando la Purchase Order aun no existia en el
sistema no se reevaluaban cuando la PO se sincronizaba despues. Este patch
aplica una unica vez la misma revalidacion que dispara el job del hook de
creacion de OC:

- SO con OC valida (existe + pertenece al proveedor) -> E,
- reasigna al grupo de la OC, registra el historial automatico,
- ejecuta la asignacion normal y encola la aprobacion automatica si aplica.

Es idempotente: solo actua sobre facturas que siguen en SO y con OC valida;
si no hay ninguna, no hace nada.
"""

import frappe

from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    ORIGIN_AUTOMATIC,
    timeline_origin,
)

REQUIRED_DOCTYPES = ("qp_SP_DocumentDetail", "Purchase Order", "Supplier")


def execute():
    for doctype in REQUIRED_DOCTYPES:
        if not frappe.db.table_exists(doctype):
            return

    from qp_supplier_front.resources.documenteme.so_revalidation import (
        revalidate_pending_oc,
    )

    with timeline_origin(ORIGIN_AUTOMATIC):
        revalidate_pending_oc(limit=None)
    frappe.db.commit()
