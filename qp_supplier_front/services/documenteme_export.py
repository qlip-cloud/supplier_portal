# -*- coding: utf-8 -*-
"""
documenteme_export.py (services)
================================
Recoleccion de datos y generacion del Excel de facturas documenteme.

- `collect_export_rows`: arma las filas respetando permisos, filtros y
  `arrived_final`. Los administradores (vision total) pueden incluir ademas
  las sync lines `arrived_final=1` sin detalle.
- `build_workbook_bytes`: genera el `.xlsx` con openpyxl (import lazy).
"""
from datetime import datetime
from io import BytesIO

from qp_supplier_front.services.auto_approve_state import is_processing
from qp_supplier_front.services.documenteme_access import (
    can_see_all_documenteme,
    get_accessible_sync_line_names,
    get_assigned_sync_line_names,
    get_assigned_sync_lines_filters,
)
from qp_supplier_front.services.enrich_document_detail import (
    resolve_receipt_names,
    resolve_valid_orders,
)
from qp_supplier_front.services.pagination import get_all_filtered
from qp_supplier_front.uses_cases.documenteme.export_rows import (
    HEADERS,
    MONEY_COLUMNS,
    row_from_arrived_final,
    row_from_detail,
)
from qp_supplier_front.uses_cases.documenteme.filter_sanitize import (
    normalize_filters,
)

DOCUMENT_DETAIL = "qp_SP_DocumentDetail"
SYNC_LINE = "qp_SP_DocumentSyncLine"
PURCHASE_INVOICE_BC = "qp_SP_PurchaseInvoiceBC"

DETAIL_FIELDS = [
    "name",
    "document_sync_line",
    "nvpro_ndoc",
    "nvpro_nomb",
    "nvtip_docu",
    "nvfac_nume",
    "nvfac_fech",
    "nvfac_stot",
    "nvfac_viva",
    "nvfac_totp",
    "nvfac_esta",
    "nvfac_orde",
    "nvfac_rece",
]

SYNC_LINE_FIELDS = [
    "name",
    "nvpro_ndoc",
    "nvpro_nomb",
    "nvtip_docu",
    "nvfac_nume",
    "nvfac_fech",
    "nvfac_stot",
    "nvfac_viva",
    "nvfac_totp",
    "nvfac_esta",
    "nvfac_orde",
    "nvfac_rece",
    "arrived_final",
    "creation",
]

FORMULA_PREFIXES = ("=", "+", "-", "@")


def _get_all(data, doctype, filters=None, fields=None, pluck=None,
             order_by=None):
    kwargs = {}
    if pluck is not None:
        kwargs["pluck"] = pluck
    else:
        kwargs["fields"] = fields or ["name"]
    if filters is not None:
        kwargs["filters"] = filters
    if order_by:
        kwargs["order_by"] = order_by
    if data is not None:
        return data.get_all(doctype, **kwargs)
    import frappe
    return frappe.get_all(doctype, **kwargs)


def _assigned_names_fn(data):
    if data is None:
        return get_accessible_sync_line_names
    return lambda user: get_accessible_sync_line_names(user, data=data)


def _arrived_final_map(data, line_names):
    if not line_names:
        return {}
    rows = _get_all(
        data, SYNC_LINE,
        filters={"name": ["in", list(line_names)]},
        fields=["name", "arrived_final"],
    ) or []
    return dict(
        (row.get("name"), row.get("arrived_final")) for row in rows
    )


def _confirmation_map(data, detail_names):
    if not detail_names:
        return {}
    rows = _get_all(
        data, PURCHASE_INVOICE_BC,
        filters={"purchase_invoice": ["in", list(detail_names)]},
        fields=["purchase_invoice", "confirmation_id", "invoice_id"],
    ) or []
    result = {}
    for row in rows:
        key = row.get("purchase_invoice")
        if key and key not in result:
            result[key] = row
    return result


def _arrived_final_lines(data, clean_filters):
    filters = dict(clean_filters or {})
    filters["arrived_final"] = 1
    return _get_all(
        data, SYNC_LINE, filters=filters, fields=SYNC_LINE_FIELDS,
        order_by="creation desc, name desc",
    ) or []


def _existing_detail_references(data, lines):
    line_names = [
        line.get("name") for line in lines if line.get("name")
    ]
    detail_names = [
        "{}:{}".format(
            line.get("nvpro_ndoc") or "", line.get("nvfac_nume") or "")
        for line in lines
        if line.get("nvpro_ndoc") or line.get("nvfac_nume")
    ]
    existing_lines = set()
    if line_names:
        existing_lines = set(
            _get_all(
                data, DOCUMENT_DETAIL,
                filters={"document_sync_line": ["in", line_names]},
                pluck="document_sync_line",
            ) or []
        )
    existing_names = set()
    if detail_names:
        existing_names = set(
            _get_all(
                data, DOCUMENT_DETAIL,
                filters={"name": ["in", detail_names]},
                pluck="name",
            ) or []
        )
    return existing_lines, existing_names


def collect_export_rows(filters=None, user_roles=None, user=None,
                        include_arrived_final=False, data=None, backend="BC",
                        references=None):
    """Filas (listas de valores) del Excel para el usuario y filtros dados."""
    clean_filters = normalize_filters(filters)
    user_roles = user_roles or []
    assigned_fn = _assigned_names_fn(data)
    base_filters = get_assigned_sync_lines_filters(
        user_roles, user, assigned_fn, clean_filters
    )

    details = get_all_filtered(
        DOCUMENT_DETAIL, "creation", base_filters, data=data,
        fields=DETAIL_FIELDS,
    )

    detail_names = [
        doc.get("name") for doc in details if doc.get("name")
    ]
    line_names = sorted(set(
        doc.get("document_sync_line") for doc in details
        if doc.get("document_sync_line")
    ))
    arrived_map = _arrived_final_map(data, line_names)
    confirmation_map = _confirmation_map(data, detail_names)

    rows = []
    for doc in details:
        orders = resolve_valid_orders(
            doc, data=data, references=references)
        receipts = resolve_receipt_names(
            doc, orders=orders, data=data, references=references)
        confirmation = confirmation_map.get(doc.get("name")) or {}
        processing = bool(
            doc.get("nvfac_esta") == "V" and is_processing(doc.get("name")))
        rows.append(row_from_detail(
            doc,
            arrived_final=bool(
                arrived_map.get(doc.get("document_sync_line"))),
            backend=backend,
            orders=orders,
            receipts=receipts,
            factura_interna=confirmation.get("confirmation_id") or "",
            factura_interna_code=confirmation.get("invoice_id") or "",
            processing=processing,
        ))

    can_include = (
        include_arrived_final and can_see_all_documenteme(user_roles)
    )
    if not can_include:
        return rows

    lines = _arrived_final_lines(data, clean_filters)
    if not lines:
        return rows

    existing_lines, existing_names = _existing_detail_references(data, lines)
    for line in lines:
        detail_key = "{}:{}".format(
            line.get("nvpro_ndoc") or "", line.get("nvfac_nume") or "")
        if line.get("name") in existing_lines:
            continue
        if detail_key in existing_names:
            continue
        rows.append(row_from_arrived_final(line, backend=backend))
    return rows


def build_filename(now=None):
    now = now or datetime.now()
    return "facturas_documenteme_{}.xlsx".format(
        now.strftime("%Y%m%d_%H%M%S"))


def _safe_cell(value):
    if isinstance(value, str) and value[:1] in FORMULA_PREFIXES:
        return "'" + value
    return value


def build_workbook_bytes(rows, headers=None):
    """Genera el contenido `.xlsx` en memoria."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Facturas"
    header_row = list(headers or HEADERS)
    sheet.append(header_row)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"

    for row in rows or []:
        sheet.append([_safe_cell(value) for value in row])

    for row_index in range(2, sheet.max_row + 1):
        for column in MONEY_COLUMNS:
            sheet.cell(row=row_index, column=column).number_format = (
                "#,##0.00")

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
