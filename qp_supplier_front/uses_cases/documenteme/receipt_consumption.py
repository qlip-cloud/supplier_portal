# -*- coding: utf-8 -*-
"""
receipt_consumption.py (documenteme)
====================================
Nucleo puro del consumo por linea de recepcion para el banco por producto.

Una linea de `Purchase Receipt Item` puede consumirse parcialmente y por varias
facturas: la disponibilidad es `qty - suma(consumos activos)`. Este modulo no
importa Frappe; recibe listas de dicts planas.

Estados activos: `Reservado` (aplicado, aun no aprobado) y `Consumido`
(aprobado). `Cancelado` no cuenta.
"""

DEFAULT_EPSILON = 0.01

ACTIVE_STATUSES = ("Reservado", "Consumido")


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def is_active(status):
    """True si el consumo cuenta para la disponibilidad."""
    return (status or "") in ACTIVE_STATUSES


def consumed_by_line(consumptions):
    """Suma de cantidad consumida (activa) por `receipt_item`."""
    totals = {}
    for row in (consumptions or []):
        if not is_active(row.get("status")):
            continue
        key = row.get("receipt_item")
        if not key:
            continue
        totals[key] = totals.get(key, 0.0) + _to_float(row.get("qty"))
    return totals


def with_availability(receipt_lines, consumptions):
    """Agrega `consumed_qty` y `available_qty` a cada linea de recepcion.

    Devuelve una lista nueva (no muta las entradas). `available_qty` nunca es
    negativo.
    """
    consumed = consumed_by_line(consumptions)
    result = []
    for line in (receipt_lines or []):
        row = dict(line)
        received = _to_float(line.get("qty"))
        used = _to_float(consumed.get(line.get("receipt_item")))
        row["consumed_qty"] = used
        row["available_qty"] = max(0.0, received - used)
        result.append(row)
    return result


def available_by_item(receipt_lines):
    """Disponibilidad agregada por `item_code` sobre lineas ya calculadas."""
    totals = {}
    for line in (receipt_lines or []):
        code = line.get("item_code")
        if not code:
            continue
        totals[code] = totals.get(code, 0.0) + _to_float(
            line.get("available_qty"))
    return totals


def line_amount(line):
    """Monto de una linea de consumo (cantidad x precio unitario)."""
    return _to_float(line.get("qty")) * _to_float(line.get("unit_price"))


def plan_reservation(selections, lines_by_row, epsilon=DEFAULT_EPSILON):
    """Valida una seleccion de lineas antes de reservar.

    selections: [{receipt_item, qty}]
    lines_by_row: {receipt_item: linea con available_qty}

    Reglas: la linea existe, la cantidad es > 0 y no excede lo disponible. Si
    hay varias selecciones de la misma linea, se suman.

    Retorna (ok, error, failed): failed es la lista de receipt_item invalidos.
    """
    wanted = {}
    failed = []
    for selection in (selections or []):
        key = selection.get("receipt_item")
        qty = _to_float(selection.get("qty"))
        line = (lines_by_row or {}).get(key)
        if line is None:
            if key not in failed:
                failed.append(key)
            continue
        if qty <= 0:
            if key not in failed:
                failed.append(key)
            continue
        wanted[key] = wanted.get(key, 0.0) + qty

    for key, qty in wanted.items():
        line = (lines_by_row or {}).get(key) or {}
        if qty > _to_float(line.get("available_qty")) + epsilon:
            if key not in failed:
                failed.append(key)

    if failed:
        return False, (
            "Cantidad insuficiente o linea no disponible: {}".format(
                ", ".join(str(item) for item in failed))
        ), failed
    if not wanted:
        return False, "Seleccione al menos un producto para aplicar", []
    return True, "", []
