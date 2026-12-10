import frappe
from datetime import datetime
from qp_supplier_front.util.command import create_doc
from qp_supplier_front.services.sync_doc import setup_doc, get_last_creation, get_result
from qp_supplier_front.constant.endpoint import INVOICE_SUPPLIER_ID, INVOICE_SUPPLIER_DATE_RANGE, INVOICE_ALL
from qp_authorization.use_case.bearer.authorize import send_request


CURRENCY_FORMAT ={
    "DOLARES": "USD",
    "COP": "COP",
    "EUROS": "EUR"
}
NOW = str(datetime.now())
request_key = "invoices"
request_key_id = "invoiceId"
doctype = "qp_SP_PurchaseInvoice"
doctype_key = "invoice_id"
request_list_key = None
request_list_key_id = None
doctype_list_key = None
doctype_list = None
doctype_list_key_id = None
is_validate_items = False
order_by = "create_date"

endpoint = {
    "all": INVOICE_SUPPLIER_ID,
    "range": INVOICE_SUPPLIER_DATE_RANGE
}
@frappe.whitelist() 
def handler(supplier_id):
    
    latest_record = get_sync_start(supplier_id)
    
    result = get_result(endpoint, supplier_id, latest_record)

    update_status(result)

    frappe.db.commit()

    setup_doc(result, request_key, request_key_id, request_list_key, request_list_key_id ,doctype, doctype_key, doctype_list_key, doctype_list,doctype_list_key_id, is_validate_items, get_doc_base, insert_doc)

@frappe.whitelist() 
def handler_all():
    
    result = send_request(INVOICE_ALL)

    update_status(result)

    frappe.db.commit()

    setup_doc(result, request_key, request_key_id, request_list_key, request_list_key_id ,doctype, doctype_key, doctype_list_key, doctype_list,doctype_list_key_id, is_validate_items, get_doc_base, insert_doc)


def get_sync_start(supplier_id):
    """Start the on-demand window at the oldest locally-open invoice.

    A status change (Abierto -> Historico) does not move the invoice's
    create_date, so a window anchored at the newest local invoice would never
    re-fetch older open invoices. Re-checking from the oldest open invoice
    keeps the status reconciled and shrinks naturally once they are closed.
    """

    open_dates = frappe.db.get_list(
        doctype,
        filters = {
            "supplier": supplier_id,
            "status": "Abierto",
            order_by: ["is", "set"],
        },
        pluck = order_by,
        order_by = f"{order_by} asc",
        limit = 1,
    )

    if open_dates and open_dates[0]:

        return open_dates[0]

    return get_last_creation(doctype, supplier_id, order_by)


def update_status(result):
    """Refresh the source-owned `status` of already synced invoices.

    The insert path only creates missing rows, so a status changed in the
    source never reached the portal. Compare by (invoice_id, supplier) and
    update only the rows whose status actually changed.
    """

    invoices = (result or {}).get(request_key) or []

    source_status = _source_status_by_pair(invoices)

    if not source_status:

        return 0

    local_rows = _existing_invoice_rows(set(pair[0] for pair in source_status))

    updated = 0

    for pair, status in source_status.items():

        local_row = local_rows.get(pair)

        if not local_row or local_row.get("status") == status:

            continue

        frappe.db.set_value(doctype, local_row.get("name"), "status", status)

        updated += 1

    return updated


def _source_status_by_pair(invoices):

    source_status = {}

    for invoice in invoices:

        invoice_id = invoice.get(request_key_id)

        vendor = invoice.get("vendor")

        status = invoice.get("status")

        if invoice_id and vendor and status:

            source_status[(invoice_id, vendor)] = status

    return source_status


def _existing_invoice_rows(invoice_ids):

    rows = frappe.get_all(
        doctype,
        filters = {doctype_key: ["in", list(invoice_ids)]},
        fields = ["name", doctype_key, "supplier", "status"],
    )

    return {(row.get(doctype_key), row.get("supplier")): row for row in rows}


def get_doc_base(doc_new, request_key_id, docs, doc_id):
        
    docs.update({doc_id:(
            doc_id,
            doc_new.get(request_key_id),
            doc_new.get("status"),
            doc_new.get("createdate"),
            doc_new.get("registrationDate"),
            doc_new.get("currency"),
            doc_new.get("subTotal"),
            doc_new.get("tax"),
            doc_new.get("total"),
            doc_new.get("vendor"),
            doc_new.get("detail"),
            NOW,
            NOW,
            "Administrator",
            "Administrator"
        )})
    
def insert_doc(docs, items = None):
    
    table = "`tabqp_SP_PurchaseInvoice`"
    
    doc_fiels = "(name, invoice_id, status, create_date, registration_date, currency, subtotal, tax, total, supplier, detail, creation, modified, modified_by, owner)"
    
    create_doc(docs, doc_fiels, table)