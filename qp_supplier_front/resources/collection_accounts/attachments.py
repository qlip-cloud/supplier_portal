# -*- coding: utf-8 -*-
"""
attachments.py (collection_accounts) - infraestructura
======================================================
Adjuntos de facturas de collection (qp_SP_PurchaseInvoice) desde el front:

  - get_attachments(doc_name): lista los adjuntos (child docs_attach) y si hay
    al menos uno descargable. Incluye el fallback al documento de la cuenta de
    cobro (docs) cuando la factura aun no tiene adjuntos no-XML en el child.
  - add_attachment(doc_name, file_id, file_url, file_name): registra en
    docs_attach un File ya subido por el front (/api/method/upload_file).
    Idempotente por file_id/file_url.

Doble camino: con runtime.resolve().get("data") usa el facade en memoria; sin
data usa Frappe (insert child directo por SQL, sin re-save del padre).
"""
from posixpath import basename

import frappe

from qp_supplier_front.resources.collection_accounts import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.uses_cases.documenteme.attachments import (
    build_attachment_row,
    count_non_xml,
    has_downloadable,
    plan_attachment,
)

PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
COLLECTION_ACCOUNT = "qp_SP_CollectionAccounts"
ATTACH_DOCTYPE = "qp_SP_PurchaseInvoiceDoc"
ATTACH_PARENTFIELD = "docs_attach"
ATTACH_FIELDS = ["file_name", "file_type", "file_url", "file_id"]


def _clean(value):
    return str(value or "").strip()


def _get_all(doctype, filters, fields, data=None):
    if data is not None:
        return data.get_all(
            doctype, filters=filters, fields=fields
        ) or []
    return frappe.get_all(
        doctype, filters=filters, fields=fields
    ) or []


def _invoice_row(doc_name, data=None):
    rows = _get_all(
        PURCHASE_INVOICE,
        filters={"name": doc_name},
        fields=["name", "collection_account"],
        data=data,
    )
    return rows[0] if rows else None


def _get_rows(doc_name, data=None):
    return _get_all(
        ATTACH_DOCTYPE,
        filters={"parent": doc_name, "parenttype": PURCHASE_INVOICE},
        fields=ATTACH_FIELDS,
        data=data,
    )


def _fallback_attachment(invoice, data=None):
    account_name = (invoice or {}).get("collection_account")
    if not account_name:
        return None
    accounts = _get_all(
        COLLECTION_ACCOUNT,
        filters={"name": account_name},
        fields=["docs"],
        data=data,
    )
    docs = _clean((accounts[0] if accounts else {}).get("docs"))
    if not docs:
        return None
    file_name = basename(docs.split("?", 1)[0]) or "documento"
    file_id = ""
    if data is None:
        file_id = frappe.db.get_value(
            "File", {"file_url": docs}, "name"
        ) or ""
    row = build_attachment_row(file_name, docs, file_id)
    if (row.get("file_type") or "").upper() == "XML":
        return None
    return row


def _with_fallback(rows, invoice, data=None):
    result = list(rows or [])
    has_non_xml = any(
        (row.get("file_type") or "").upper() != "XML"
        for row in result
    )
    if not has_non_xml:
        fallback = _fallback_attachment(invoice, data=data)
        if fallback:
            result.append(fallback)
    return result


def _exists_on_disk(row):
    file_id = _clean(row.get("file_id"))
    if not file_id:
        return False
    try:
        return bool(frappe.get_doc("File", file_id).exists_on_disk())
    except Exception:
        return False


def _response_data(rows, data=None):
    exists_fn = None if data is not None else _exists_on_disk
    return {
        "attachments": rows,
        "count": len(rows or []),
        "non_xml_count": count_non_xml(rows),
        "has_downloadable": has_downloadable(rows, exists_fn=exists_fn),
    }


def _resolve_file(file_id=None, file_url=None, file_name=None):
    file_id = _clean(file_id)
    file_url = _clean(file_url)
    if file_id:
        try:
            return frappe.get_doc("File", file_id)
        except Exception:
            return None
    if file_url:
        found = frappe.db.get_value("File", {"file_url": file_url}, "name")
        if found:
            try:
                return frappe.get_doc("File", found)
            except Exception:
                return None
    return None


def _can_use_file(file_doc):
    if file_doc.get("is_folder"):
        return False
    if file_doc.get("is_private") and file_doc.get("owner") != frappe.session.user:
        return False
    return True


def _insert_attach_row(doc_name, row):
    """Child insert directo: no re-guarda ni revalida el padre."""
    try:
        last = frappe.db.sql(
            """
            SELECT COALESCE(MAX(idx), 0)
            FROM `tabqp_SP_PurchaseInvoiceDoc`
            WHERE parent = %s AND parenttype = %s
            """,
            (doc_name, PURCHASE_INVOICE),
        ) or [[0]]
        idx = int(last[0][0] or 0) + 1
    except (TypeError, ValueError, IndexError):
        idx = 1
    row_name = frappe.generate_hash(length=10)
    user = getattr(
        getattr(frappe, "session", None), "user", "Administrator"
    ) or "Administrator"
    frappe.db.sql(
        """
        INSERT INTO `tabqp_SP_PurchaseInvoiceDoc`
        (name, parent, parentfield, parenttype, idx, file_name, file_type,
         file_url, file_id, creation, modified, modified_by, owner)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW(), %s, %s)
        """,
        (
            row_name, doc_name, ATTACH_PARENTFIELD, PURCHASE_INVOICE, idx,
            row.get("file_name"), row.get("file_type"), row.get("file_url"),
            row.get("file_id"), user, user,
        ),
    )
    return dict(row, name=row_name, idx=idx)


@frappe.whitelist()
def get_attachments(doc_name):
    try:
        doc_name = _clean(doc_name)
        if not doc_name:
            response(400, "Falta el documento")
            return None
        data = runtime.resolve().get("data")
        invoice = _invoice_row(doc_name, data=data)
        if not invoice:
            response(404, "La factura no existe")
            return None
        rows = _with_fallback(_get_rows(doc_name, data=data), invoice, data=data)
        response(200, "", data=_response_data(rows, data=data))
        return None
    except Exception as error:
        response(500, "Error al obtener los adjuntos: {}".format(str(error)))
        return None


@frappe.whitelist()
def add_attachment(doc_name, file_id=None, file_url=None, file_name=None):
    try:
        doc_name = _clean(doc_name)
        if not doc_name:
            response(400, "Falta el documento")
            return None
        data = runtime.resolve().get("data")
        invoice = _invoice_row(doc_name, data=data)
        if not invoice:
            response(404, "La factura no existe")
            return None

        file_doc = _resolve_file(file_id, file_url, file_name)
        if file_doc is None:
            response(400, "No se encontro el archivo cargado")
            return None
        if not _can_use_file(file_doc):
            response(403, "No tiene permiso sobre el archivo")
            return None

        row = build_attachment_row(
            file_doc.get("file_name") or file_name,
            file_doc.get("file_url") or file_url,
            file_doc.get("name") or file_id,
        )
        if not row.get("file_url"):
            response(400, "El archivo no tiene URL")
            return None

        current = _get_rows(doc_name, data=data)
        to_add, existing = plan_attachment(current, row)
        if existing is not None:
            rows = _with_fallback(current, invoice, data=data)
            response(200, "", data=_response_data(rows, data=data))
            return None

        if data is not None:
            data.insert_child(ATTACH_DOCTYPE, doc_name, dict(
                to_add,
                parentfield=ATTACH_PARENTFIELD,
                parenttype=PURCHASE_INVOICE,
            ))
            data.commit()
        else:
            _insert_attach_row(doc_name, to_add)
            frappe.db.commit()

        rows = _with_fallback(_get_rows(doc_name, data=data), invoice, data=data)
        response(200, "", data=_response_data(rows, data=data))
        return None
    except Exception as error:
        response(500, "Error al guardar el adjunto: {}".format(str(error)))
        return None
