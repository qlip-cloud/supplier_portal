# -*- coding: utf-8 -*-
"""
export_rows.py (documenteme)
============================
Mapeo puro de facturas documenteme a las filas del Excel exportado.

Usa los mismos titulos y valores visibles en la vista
(`templates/list/documenteme_sales_invoices/row.html`), mas la columna
"Procesada en qlip": `arrived_final=1` significa que la factura llego final
desde documenteme (procesada externamente) => "No"; `arrived_final=0` o vacio
significa procesada en qlip => "Sí".
"""
from datetime import datetime

from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)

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
    "Procesada en qlip",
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
    return ", ".join(
        str(value).strip() for value in (values or []) if str(value or "").strip()
    )


def _join_receipts(value):
    if not value:
        return ""
    if isinstance(value, (list, tuple, set)):
        tokens = list(value)
    else:
        tokens = str(value).split(",")
    return ", ".join(
        str(token).strip() for token in tokens if str(token or "").strip()
    )


def estado_label(document, backend="BC", processing=False):
    state = document.get("nvfac_esta") or ""
    if processing and state == "V":
        return "Procesando"
    if state == "BCC":
        return "Creada en GP" if backend == "GP" else "Creada en BC"
    return ESTADO_LABELS.get(state, "")


def _factura_interna(document, backend, factura_interna, factura_interna_code):
    if backend == "GP":
        return factura_interna_code or factura_interna or ""
    return factura_interna or ""


def _row(document, factura_interna, orders_text, receipts_text, backend,
         processing, arrived_final):
    return [
        document.get("nvpro_ndoc") or "",
        document.get("nvpro_nomb") or "",
        TIPO_DOC_LABELS.get(document.get("nvtip_docu") or "", ""),
        document.get("nvfac_nume") or "",
        factura_interna,
        format_date(document.get("nvfac_fech")),
        orders_text,
        receipts_text,
        _money(document.get("nvfac_stot")),
        _money(document.get("nvfac_viva")),
        _money(document.get("nvfac_totp")),
        estado_label(document, backend=backend, processing=processing),
        "No" if arrived_final else "Sí",
    ]


def row_from_detail(document, arrived_final=False, backend="BC", orders=None,
                    receipts=None, factura_interna="",
                    factura_interna_code="", processing=False):
    """Fila Excel para un qp_SP_DocumentDetail enriquecido."""
    return _row(
        document,
        _factura_interna(
            document, backend, factura_interna, factura_interna_code),
        _join_list(orders),
        _join_list(receipts),
        backend,
        processing,
        arrived_final,
    )


def row_from_arrived_final(line, backend="BC"):
    """Fila Excel para una sync line arrived_final sin detalle."""
    orders = parse_purchase_orders(line.get("nvfac_orde"))
    return _row(
        line,
        "",
        _join_list(orders),
        _join_receipts(line.get("nvfac_rece")),
        backend,
        False,
        True,
    )
