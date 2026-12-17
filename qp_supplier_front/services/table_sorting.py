# -*- coding: utf-8 -*-
"""Ordenamiento segun allowlist para las tablas de monitor.

Nucleo puro (sin Frappe). Traduce el campo/direccion elegidos en el front a
la clausula ``order_by`` que consumen los endpoints de paginacion.
"""

DEFAULT_ORDER_BY = {
    "qp_SP_DocumentDetail": "creation",
    "qp_SP_PurchaseInvoice": "registration_date",
}

# Fase 1: solo columnas con campo directo en el doctype principal.
SORTABLE_FIELDS = {
    "qp_SP_DocumentDetail": (
        "nvpro_ndoc",
        "nvpro_nomb",
        "nvtip_docu",
        "nvfac_nume",
        "nvfac_fech",
        "nvfac_stot",
        "nvfac_viva",
        "nvfac_totp",
        "nvfac_esta",
    ),
    "qp_SP_PurchaseInvoice": (
        "nvpro_ndoc",
        "supplier",
        "nvfac_nume",
        "invoice_id",
        "nvfac_fech",
        "purchase_order_id",
        "subtotal",
        "tax",
        "total",
        "qp_status",
    ),
}

ALLOWED_DIRECTIONS = ("asc", "desc")


def resolve_order_by(doctype, sort_field=None, sort_dir=None):
    """Devuelve una clausula order_by segura y deterministica.

    Si el campo o la direccion no estan permitidos (o faltan), vuelve al
    orden descendente por defecto del doctype con desempate por name.
    """
    default_field = DEFAULT_ORDER_BY.get(doctype, "creation")
    allowed = SORTABLE_FIELDS.get(doctype) or ()
    field = str(sort_field or "").strip()
    direction = str(sort_dir or "").strip().lower()

    if field not in allowed or direction not in ALLOWED_DIRECTIONS:
        return "{} desc, name desc".format(default_field)

    return "{} {}, name {}".format(field, direction, direction)
