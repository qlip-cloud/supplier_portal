"""
filter_adapter.py
==================
Adaptador para filtrar registros ya sincronizados en DB.
"""

import frappe
from qp_supplier_front.exception.sync import ExceptionSyncNoNewRecords


def get_last_creation(doctype, supplier_id, order_field):
    latest = frappe.db.get_list(
        doctype,
        filters={"supplier": supplier_id},
        pluck=order_field,
        order_by="{} desc".format(order_field),
        limit=1,
    )
    return latest[0] if latest else None


def get_oldest_open_invoice(doctype, supplier_id, order_field):
    """Oldest locally-open invoice date for a supplier.

    A status change does not move the invoice date, so a window anchored at
    the newest record or the checkpoint would never re-fetch an older open
    invoice. Re-checking from this date keeps the status reconciled.
    """
    oldest = frappe.db.get_list(
        doctype,
        filters={
            "supplier": supplier_id,
            "status": "Abierto",
            order_field: ["is", "set"],
        },
        pluck=order_field,
        order_by="{} asc".format(order_field),
        limit=1,
    )
    return oldest[0] if oldest else None


def get_bc_suppliers():
    return frappe.db.get_list("Supplier", pluck="name")


def get_existing_ids(doctype, id_field, candidate_ids=None, supplier_field=None, supplier_id=None):
    filters = {}

    if candidate_ids:
        filters[id_field] = ["in", list(candidate_ids)]

    if supplier_field and supplier_id:
        filters[supplier_field] = supplier_id

    if filters:
        return set(frappe.get_all(doctype, filters=filters, pluck=id_field))

    return set(frappe.get_all(doctype, pluck=id_field))

