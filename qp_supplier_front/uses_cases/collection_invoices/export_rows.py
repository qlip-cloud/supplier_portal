# -*- coding: utf-8 -*-
"""
export_rows.py (uses_cases/collection_invoices)
===============================================
Mapeo puro de facturas de collection (qp_SP_PurchaseInvoice) a las filas del
Excel exportado. Usa los mismos titulos y valores visibles en la tabla de
`www/monitor/collection/`.

Collection no maneja arrived_final/sync lines: no incluye la columna
"Procesada en qlip" ni confirmacion de facturas finales.
"""
from datetime import datetime

HEADERS = [
    "NIT",
    "Proveedor",
    "Tipo Doc.",
    "Factura Proveedor",
    "Factura Interna",
    "Fecha",
    "Orden de compra",
    "Recepción",
    "Subtotal",
    "IVA",
    "Total",
    "Estado",
]

TIPO_DOC_LABELS = {
    "F": "FAC",
    "C": "NC",
    "D": "ND",
}

ESTADO_LABELS = {
    "A": "Aprobado",
    "E": "En Validación",
    "V": "Lista para Registro",
    "R": "Rechazada",
    "BCC": "Creada en BC",
    "PA": "En proceso de aprobación",
    "PR": "En proceso de rechazo",
    "PSA": "Por Autorización",
    "SR": "Sin referencia",
    "SO": "Sin OC",
    "FE": "Cerrada",
    "T": "",
}

MONEY_COLUMNS = (9, 10, 11)


def format_date(value):
    """Formatea fecha/datetime como dd-MM-yyyy (igual que la vista)."""
    if not value:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%d-%m-%Y")
    text = str(value).strip()
    if not text:
        return ""
    date_part = text.split(" ")[0].split("T")[0]
    try:
        return datetime.strptime(date_part, "%Y-%m-%d").strftime("%d-%m-%Y")
    except Exception:
        return text


def _money(value):
    if value is None or value == "":
        return 0
    return value


def _join_list(values):
    if isinstance(values, str):
        return values.strip()
    return ", ".join(
        str(value).strip()
        for value in (values or [])
        if str(value or "").strip()
    )


def estado_label(row, backend="BC"):
    state = row.get("qp_status") or ""
    if state == "BCC":
        return "Creada en GP" if backend == "GP" else "Creada en BC"
    return ESTADO_LABELS.get(state, "")


def _orders(row):
    orders = row.get("ordenes_compra")
    if orders:
        return orders
    purchase_order = row.get("purchase_order_id")
    return [purchase_order] if purchase_order else []


def row_from_invoice(row, backend="BC"):
    """Fila Excel para una factura enriquecida de qp_SP_PurchaseInvoice."""
    row = row or {}
    return [
        row.get("nvpro_ndoc") or "",
        row.get("nvpro_nomb") or row.get("supplier_name") or row.get("supplier") or "",
        TIPO_DOC_LABELS.get("F", "FAC"),
        row.get("nvfac_nume") or row.get("name") or "",
        row.get("invoice_id") or "",
        format_date(row.get("nvfac_fech") or row.get("registration_date")),
        _join_list(_orders(row)),
        _join_list(row.get("recepciones") or []),
        _money(row.get("subtotal")),
        _money(row.get("tax")),
        _money(row.get("total")),
        estado_label(row, backend=backend),
    ]
