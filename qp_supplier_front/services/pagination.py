import frappe
import json
PAGE_LENGTH = 15

def get_detail(parent_doctype, doctype, name, page = 0):
    
    page_length = 10
    
    start = page * page_length
    
    doc = frappe.get_doc(parent_doctype, name)
    
    count = frappe.db.count(doctype, {"parent": name})
    
    total_pages = (count + page_length - 1) // page_length   

    list_detail = frappe.get_list(doctype, filters = {"parent": name}, fields = ["*"], start=start,
    page_length=page_length)
    
         
    return {
        "list_detail": list_detail,
        "parent": doc,
        "total_items": count,
        "total_items_sync": count,
        "total_pages": total_pages,
        "page": page
    }
    

def get_paginated(page, doctype, supplier_id, order_by, filters = {}):
    
    filters.update({"supplier": supplier_id})
    
    start = page * PAGE_LENGTH
    
    return frappe.get_list(doctype, filters = filters, fields = ["*"], start=start, page_length=PAGE_LENGTH, order_by = "{} desc".format(order_by))

def get_paginated_filtered(page, doctype, order_by, filters=None, data=None,
                           order_by_clause=None):
    """Lista paginada de documentos. Con data (facade) lee de ahi (en memoria si
    simulacion), sin data usa frappe (real).

    order_by_clause permite pasar una clausula order_by ya validada (por
    ejemplo la de services.table_sorting.resolve_order_by). Sin ella se
    conserva el comportamiento historico: ``<order_by> desc, name desc``.
    """
    filters = filters or {}

    start = page * PAGE_LENGTH
    clause = order_by_clause
    if clause is None:
        clause = "{} desc, name desc".format(order_by)

    if data is not None:
        return data.get_list(
            doctype,
            filters=filters,
            fields=["*"],
            start=start,
            page_length=PAGE_LENGTH,
            order_by=clause,
        )
    return frappe.get_list(doctype, filters=filters, fields=["*"], start=start, page_length=PAGE_LENGTH, order_by=clause)


def get_all_filtered(doctype, order_by, filters=None, data=None, fields=None,
                     batch_size=500):
    """Todas las filas que cumplen los filtros (sin pagina), en lotes.

    Mismo contrato que get_paginated_filtered: con data (facade) lee de ahi
    (memoria si simulacion); sin data usa frappe.
    """
    filters = filters or {}
    fields = fields or ["*"]
    order = "{} desc, name desc".format(order_by)
    rows = []
    start = 0
    while True:
        if data is not None:
            batch = data.get_list(
                doctype, filters=filters, fields=fields, start=start,
                page_length=batch_size, order_by=order,
            )
        else:
            batch = frappe.get_list(
                doctype, filters=filters, fields=fields, start=start,
                page_length=batch_size, order_by=order,
            )
        batch = batch or []
        rows.extend(batch)
        if len(batch) < batch_size:
            break
        start += batch_size
    return rows
