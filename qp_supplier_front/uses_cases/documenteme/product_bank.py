# -*- coding: utf-8 -*-
"""
product_bank.py (documenteme)
=============================
Nucleo puro del banco por producto: homologacion de lineas de factura,
asignacion por producto/cantidad/precio y empaquetado entre facturas.

Reglas (spec S3):
- Cada linea de factura necesita cantidad disponible del mismo producto y
  mismo precio unitario (epsilon) en las recepciones.
- Se puede sumar entre recepciones distintas.
- Asignacion TODO-O-NADA por factura: si una linea no se cubre, no se asigna
  nada de esa factura y el disponible no se toca.
- El sobrante de una recepcion queda disponible para otra factura.

No importa Frappe: todas las entradas/salidas son dicts/listas planas.

Forma de las lineas de recepcion (available_lines):
    {receipt, oc, receipt_item, item_code, qty, rate, idx, uom, available_qty}
Forma de las lineas de factura homologadas:
    {item_code, qty, rate, source_code}
"""

DEFAULT_EPSILON = 0.01

REASON_NOT_RECEIVED = "not_received"
REASON_PRICE_MISMATCH = "price_mismatch"
REASON_QTY_SHORTFALL = "qty_shortfall"


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _rate_key(rate):
    return round(_to_float(rate), 2)


def invoice_line_qty_rate(row, epsilon=DEFAULT_EPSILON):
    """Cantidad y precio unitario efectivo de una linea de factura.

    El monto autoritativo de la linea es `nvdet_stot` (subtotal que reporta el
    proveedor y que cuadra con `nvfac_stot`). Cuando `nvdet_stot` difiere de
    `cantidad * nvdet_valo` (lineas con valor adicional/ajustes), el precio
    efectivo es `nvdet_stot / cantidad` para que el monto de la linea y la
    cabecera de la factura cuadren.
    """
    qty = _to_float((row or {}).get("nvdet_tcan"))
    value = _to_float((row or {}).get("nvdet_valo"))
    subtotal = (row or {}).get("nvdet_stot")
    if subtotal is None or qty <= 0:
        return qty, value
    subtotal = _to_float(subtotal)
    if abs(subtotal - qty * value) <= epsilon:
        return qty, value
    return qty, (subtotal / qty)


def homologate_invoice_lines(detail_lines, homologation_map):
    """Traduce codigo proveedor -> codigo de sistema usando la homologacion.

    Retorna (lines, missing_codes). Una linea sin homologacion no se puede
    asignar y su codigo se reporta en missing_codes. La cantidad y el precio
    salen de `invoice_line_qty_rate` (monto autoritativo `nvdet_stot`).
    """
    lines = []
    missing = []
    for row in (detail_lines or []):
        source = str(row.get("nvpro_codi") or "").strip()
        if not source:
            if "-" not in missing:
                missing.append("-")
            continue
        mapped = (homologation_map or {}).get(source)
        if not mapped:
            if source not in missing:
                missing.append(source)
            continue
        qty, rate = invoice_line_qty_rate(row)
        lines.append({
            "item_code": mapped,
            "qty": qty,
            "rate": rate,
            "source_code": source,
        })
    return lines, missing


def consolidate_invoice_lines(lines):
    """Consolida por (producto, precio) sumando cantidades y montos.

    Dos lineas del mismo producto con el mismo precio se suman; con precios
    distintos quedan separadas para no ocultar un desajuste de precio.
    """
    buckets = {}
    order = []
    for line in (lines or []):
        code = line.get("item_code")
        qty = _to_float(line.get("qty"))
        rate = _to_float(line.get("rate"))
        if not code or qty <= 0:
            continue
        key = (code, _rate_key(rate))
        if key not in buckets:
            buckets[key] = {"item_code": code, "qty": 0.0, "amount": 0.0}
            order.append(key)
        buckets[key]["qty"] += qty
        buckets[key]["amount"] += qty * rate

    consolidated = []
    for key in order:
        bucket = buckets[key]
        qty = bucket["qty"]
        consolidated.append({
            "item_code": bucket["item_code"],
            "qty": qty,
            "rate": (bucket["amount"] / qty) if qty else 0.0,
            "amount": bucket["amount"],
        })
    return consolidated


def _segments_for(item_code, available_lines):
    return [
        line for line in (available_lines or [])
        if line.get("item_code") == item_code
    ]


def _failure(reason, item_code):
    return {
        "ok": False,
        "allocation": [],
        "deltas": {},
        "reason": reason,
        "item_code": item_code,
    }


def _allocate(consolidated, available_lines, availability, epsilon):
    """Intenta asignar una factura sobre una copia de la disponibilidad.

    No muta `availability`: devuelve los `deltas` a aplicar si todo se cubre.
    """
    trial = {key: _to_float(value) for key, value in (availability or {}).items()}
    allocation = []

    for line in consolidated:
        code = line.get("item_code")
        segments = _segments_for(code, available_lines)
        if not segments:
            return _failure(REASON_NOT_RECEIVED, code)

        priced = [
            segment for segment in segments
            if abs(_to_float(segment.get("rate")) - line["rate"]) <= epsilon
        ]
        if not priced:
            return _failure(REASON_PRICE_MISMATCH, code)

        priced.sort(key=lambda segment: (
            str(segment.get("receipt") or ""),
            int(segment.get("idx") or 0),
        ))
        total = sum(_to_float(trial.get(segment.get("receipt_item"))) for segment in priced)
        if total + epsilon < line["qty"]:
            return _failure(REASON_QTY_SHORTFALL, code)

        remaining = line["qty"]
        for segment in priced:
            if remaining <= epsilon:
                break
            row_key = segment.get("receipt_item")
            take = min(_to_float(trial.get(row_key)), remaining)
            if take <= 0:
                continue
            trial[row_key] = _to_float(trial.get(row_key)) - take
            allocation.append({
                "receipt": segment.get("receipt") or "",
                "oc": segment.get("oc") or "",
                "receipt_item": row_key,
                "item_code": code,
                "qty": take,
                "rate": line["rate"],
                "amount": take * line["rate"],
                "idx": segment.get("idx") or 0,
                "uom": segment.get("uom") or "",
            })
            remaining -= take

        if remaining > epsilon:
            return _failure(REASON_QTY_SHORTFALL, code)

    deltas = {}
    for key, value in trial.items():
        delta = _to_float((availability or {}).get(key)) - value
        if delta > 0:
            deltas[key] = delta
    return {
        "ok": True,
        "allocation": allocation,
        "deltas": deltas,
        "reason": "",
        "item_code": "",
    }


def allocate_invoice(invoice_lines, available_lines, epsilon=DEFAULT_EPSILON):
    """Asigna una factura (todo-o-nada) contra la disponibilidad dada.

    Retorna {ok, allocation, reason, item_code, deltas}. Si no cubre, no toca
    la disponibilidad (deltas vacios).
    """
    consolidated = consolidate_invoice_lines(invoice_lines)
    if not consolidated:
        return _failure(REASON_NOT_RECEIVED, "")
    availability = {
        line.get("receipt_item"): _to_float(line.get("available_qty"))
        for line in (available_lines or [])
    }
    return _allocate(consolidated, available_lines, availability, epsilon)


def pack_invoices(invoices, available_lines, epsilon=DEFAULT_EPSILON):
    """Asigna varias facturas en el orden dado, sin reutilizar lineas.

    invoices: [{name, lines}] (lines homologadas)
    Retorna (allocations, failures):
      allocations: {name: [allocation entries]}
      failures: {name: {reason, item_code}}
    Una factura que no se cubre no consume nada; el sobrante queda para las
    siguientes.
    """
    availability = {
        line.get("receipt_item"): _to_float(line.get("available_qty"))
        for line in (available_lines or [])
    }
    allocations = {}
    failures = {}
    for invoice in (invoices or []):
        name = invoice.get("name")
        consolidated = consolidate_invoice_lines(invoice.get("lines"))
        if not consolidated:
            failures[name] = {"reason": REASON_NOT_RECEIVED, "item_code": ""}
            continue
        result = _allocate(consolidated, available_lines, availability, epsilon)
        if not result["ok"]:
            failures[name] = {
                "reason": result["reason"],
                "item_code": result["item_code"],
            }
            continue
        allocations[name] = result["allocation"]
        for key, delta in result["deltas"].items():
            availability[key] = _to_float(availability.get(key)) - delta
    return allocations, failures


def allocation_amount(allocation):
    """Monto total (cantidad x precio) de una asignacion."""
    return sum(
        _to_float(line.get("qty")) * _to_float(line.get("rate"))
        for line in (allocation or [])
    )
