"""
persist_adapter.py (GP)
========================
Adaptador de persistencia para el flujo GP.
Implementa el contrato definido en domain/ports/persist_orders_port.py.
Utiliza batch insert via raw SQL (misma estrategia que el codigo original).
"""

import frappe

from qp_supplier_front.util.command import create_doc


def update_invoices(invoices_data, id_key, supplier_key, status_fn):
    """Reconcile the source-owned status of invoices already in the DB.

    The insert path only creates missing rows, so a status changed in the
    source (e.g. Abierto -> Historico) never reached the portal. Rows are
    matched by (invoice_id, supplier) and the local `name` is used to update,
    so legacy rows named by a hash are also reconciled.
    """

    if not invoices_data:
        return 0

    source_status = {}

    for invoice in invoices_data:
        invoice_id = invoice.get(id_key)
        supplier = invoice.get(supplier_key)
        status = status_fn(invoice) if status_fn else None

        if invoice_id and supplier and status:
            source_status[(invoice_id, supplier)] = status

    if not source_status:
        return 0

    invoice_ids = set(pair[0] for pair in source_status)

    rows = frappe.get_all(
        "qp_SP_PurchaseInvoice",
        filters={"invoice_id": ["in", list(invoice_ids)]},
        fields=["name", "invoice_id", "supplier", "status"],
    )

    updated = 0

    for row in rows:
        pair = (row.get("invoice_id"), row.get("supplier"))
        status = source_status.get(pair)

        if not status or row.get("status") == status:
            continue

        frappe.db.set_value("qp_SP_PurchaseInvoice", row.get("name"), "status", status)
        updated += 1

    return updated


def insert_invoices(docs, now):
    if not docs:
        return
    table = "`tabqp_SP_PurchaseInvoice`"
    doc_fields = (
        "(name, invoice_id, status, create_date, registration_date, "
        "currency, subtotal, tax, total, supplier, detail, "
        "purchase_order_id, qp_sync_flow, creation, modified, modified_by, owner)"
    )
    create_doc(docs, doc_fields, table)


def insert_errors(errors, now):
    if not errors:
        return
    table = "`tabqp_SP_LineErrorSync`"
    doc_fields = (
        "(name, line, code, error, parent, parentfield, parenttype, "
        "creation, modified, modified_by, owner)"
    )
    create_doc(errors, doc_fields, table)

