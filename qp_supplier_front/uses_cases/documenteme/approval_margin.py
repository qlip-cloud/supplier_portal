# -*- coding: utf-8 -*-
"""
approval_margin.py (documenteme)
================================
Nucleo puro del margen de error de aprobacion configurable.

Reglas:
- La base de comparacion es el subtotal de la factura (`nvfac_stot`).
- Solo aplica si TODAS las OC de la factura son no inventariables; si alguna
  es inventariable, no existe, o su `oc_type` es desconocido, el margen se
  bloquea (fail-closed) y se conserva el flujo exacto actual.
- El margen configurado es un porcentaje simetrico (+/-) que se intenta
  despues de la coincidencia exacta (ver receipt_bank.solve_receipt_bank).
- La tolerancia extendida nunca baja del piso absoluto DEFAULT_EPSILON.

No importa Frappe.
"""

from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
)


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def margin_tolerance(invoice_total, percent):
    """Tolerancia extendida absoluta para una factura, o None si no aplica.

    Retorna None si el porcentaje es <= 0 o si la tolerancia porcentual no
    supera el piso absoluto DEFAULT_EPSILON (no habria margen adicional).
    """
    pct = _to_float(percent)
    if pct <= 0:
        return None
    total = abs(_to_float(invoice_total))
    tolerance = total * pct / 100.0
    if tolerance <= DEFAULT_EPSILON:
        return None
    return tolerance


def orders_allow_margin(orders, order_inventariable):
    """True si todas las OC existen, estan clasificadas y son no inventariables.

    `order_inventariable`: dict {order_name: True/False/None}. None o ausente
    bloquea el margen. Una lista vacia tambien bloquea.
    """
    orders = list(orders or [])
    if not orders:
        return False
    if not isinstance(order_inventariable, dict):
        return False
    for order in orders:
        if order not in order_inventariable:
            return False
        flag = order_inventariable.get(order)
        if flag is None:
            return False
        if flag:
            return False
    return True


def margin_epsilon_for_invoice(invoice, percent, order_inventariable):
    """Tolerancia extendida para `invoice` segun config y tipos de OC.

    `invoice` es un dict con `nvfac_orde` y `nvfac_stot` (formato documenteme
    o collection). Retorna un float o None si el margen no aplica.
    """
    pct = _to_float(percent)
    if pct <= 0:
        return None
    invoice = invoice or {}
    orders = parse_purchase_orders(invoice.get("nvfac_orde"))
    if not orders_allow_margin(orders, order_inventariable):
        return None
    return margin_tolerance(invoice.get("nvfac_stot"), pct)
