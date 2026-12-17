# -*- coding: utf-8 -*-
"""
collection_export.py (services)
===============================
Recoleccion de datos y generacion del Excel de facturas de collection.

- `collect_export_rows`: arma las filas de TODAS las facturas que cumplen los
  filtros (no solo la pagina visible), con nombre de proveedor, OC y
  recepciones resueltos.
- `build_workbook_bytes`: genera el .xlsx reutilizando el builder seguro de
  documenteme (mismos indices monetarios: Subtotal/IVA/Total en columnas
  9/10/11 y proteccion contra formulas).
"""
from datetime import datetime

from qp_supplier_front.services.pagination import get_all_filtered
from qp_supplier_front.uses_cases.collection_invoices.export_rows import (
    HEADERS,
    row_from_invoice,
)

PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"


def collect_export_rows(filters=None, data=None, backend="BC"):
    """Filas (listas de valores) del Excel para los filtros ya normalizados."""
    from qp_supplier_front.resources.collection_accounts import (
        _collection_invoice_base as base,
    )

    rows = get_all_filtered(
        PURCHASE_INVOICE, "registration_date", filters or {}, data=data,
    )
    base.attach_supplier_info(rows, data=data)
    base.attach_reception_info(rows, data=data)
    return [
        row_from_invoice(row, backend=backend)
        for row in (rows or [])
    ]


def build_filename(now=None):
    now = now or datetime.now()
    return "facturas_collection_{}.xlsx".format(
        now.strftime("%Y%m%d_%H%M%S"))


def build_workbook_bytes(rows):
    from qp_supplier_front.services.documenteme_export import (
        build_workbook_bytes as _build_workbook_bytes,
    )
    return _build_workbook_bytes(rows, headers=HEADERS)
