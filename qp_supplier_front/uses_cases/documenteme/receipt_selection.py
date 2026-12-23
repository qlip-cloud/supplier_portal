# -*- coding: utf-8 -*-
"""
receipt_selection.py (documenteme)
==================================
Nucleo puro de la SELECCION MANUAL de recepciones del banco (receipt bank)
para una factura documenteme.

Complementa la aprobacion automatica por banco (receipt_bank.py): el usuario
elige explicitamente que recepciones respaldan la factura, las vincula
(Purchase Receipt.qp_invoice = nvfac_nume) con el boton "aplicar" y, si la
seleccion cubre el subtotal (nvfac_stot) de la factura, dispara el proceso de
aprobacion.

Estados de la seleccion (comparados con epsilon):
- "parcial": suma(marcadas) < nvfac_stot. Aplicar RESERVA los recibos para
  la factura sin iniciar aprobacion; la factura queda NO definitiva y se
  puede desmarcar/ajustar despues.
- "completo": |suma - nvfac_stot| <= epsilon. Aplicar vincula los recibos e
  inicia el proceso de aprobacion (la factura pasa a un estado definitivo).
- "excede": suma > nvfac_stot. Bloqueado: no se puede aplicar hasta
  desmarcar (los recibos son indivisibles).

No importa Frappe: entradas/salidas son dicts/listas planas.
"""

from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
    receipt_amount,
)
from qp_supplier_front.uses_cases.documenteme.super_approval import (
    STATE_SUPER_APPROVAL,
)

# Estados en los que la factura ya no permite aplicar/desmarcar recibos.
DEFINITIVE_STATES = ("BCC", "PA", "PR", "A", "R", "FE")


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def classify_selection(invoice_amount, selected_amount, epsilon=DEFAULT_EPSILON,
                       margin_epsilon=None):
    """Clasifica la seleccion respecto al monto de la factura.

    Retorna "parcial", "completo" o "excede". La coincidencia exacta usa
    `epsilon`; si se recibe `margin_epsilon` mayor (margen extendido), la
    clasificacion usa esa tolerancia simetrica para completo/excede.
    """
    invoice_total = _to_float(invoice_amount)
    selected_total = _to_float(selected_amount)
    tolerance = epsilon
    if margin_epsilon is not None and margin_epsilon > tolerance:
        tolerance = margin_epsilon
    if selected_total > invoice_total + tolerance:
        return "excede"
    if abs(selected_total - invoice_total) <= tolerance:
        return "completo"
    return "parcial"


def sum_selected(bank, receipt_names, invoice_total=None):
    """Suma de montos de los recibos del banco cuyos name estan en receipt_names.

    Usa receipt_amount: un recibo de obsequio/descuento (valor unitario en la
    banda de obsequio) aporta 0 cuando la factura es de total 0, no su total
    (que es qty x valor simbolico).
    """
    by_name = {row.get("name"): row for row in (bank or [])}
    return sum(
        receipt_amount(by_name.get(name, {}), invoice_total)
        for name in (receipt_names or [])
        if name in by_name
    )


def select_claim_release(claimed_names, checked_names):
    """Calcula que recibos reclamar y que recibos liberar.

    - claimed_names: recibos ya vinculados a ESTA factura (qp_invoice == nume).
    - checked_names: recibos marcados en la UI (los que deben quedar vinculados).

    Retorna (to_claim, to_release):
    - to_claim: marcados que aun no estan vinculados a la factura.
    - to_release: vinculados a la factura que ya no estan marcados.
    """
    claimed = set(claimed_names or [])
    checked = set(checked_names or [])
    return (
        [name for name in (checked_names or []) if name not in claimed],
        [name for name in (claimed_names or []) if name not in checked],
    )


def is_definitive(status):
    return status in DEFINITIVE_STATES


def is_locked_for_user(status, is_super=False):
    """True si el usuario no puede aplicar ni liberar recibos en el estado.

    Los estados definitivos bloquean a todos. ``PSA`` (Por Autorizacion)
    queda bloqueado para usuarios normales y solo lo puede editar un
    superaprobador configurado.
    """
    if is_definitive(status):
        return True
    if status == STATE_SUPER_APPROVAL:
        return not bool(is_super)
    return False


def validate_apply(doc, selected_names, bank, epsilon=DEFAULT_EPSILON,
                   margin_epsilon=None, is_super=False):
    """Valida que la seleccion manual pueda aplicarse.

    Retorna (ok, error, classification):
    - ok: False si la factura esta en estado definitivo o en ``PSA`` sin ser
      superaprobador, no hay recibos seleccionados, o algun recibo
      seleccionado ya no esta disponible (reclamado por otra factura).
    - classification: "parcial"/"completo"/"excede" cuando la validacion se
      puede calcular; None si ok es False por otro motivo.

    La seleccion que excede el total NO se bloquea: los recibos son
    indivisibles, por lo que un recibo puede ser mayor que la factura. La
    advertencia se muestra al usuario al aprobar (es forceable).
    """
    status = doc.get("nvfac_esta")
    if is_definitive(status):
        return False, (
            "La factura está en un estado definitivo ({}); no se puede "
            "aplicar ni desmarcar recibos".format(status or "")
        ), None
    if is_locked_for_user(status, is_super=is_super):
        return False, (
            "La factura está pendiente de autorización; solo un "
            "superaprobador puede aplicar o desmarcar recibos"
        ), None

    invoice_number = doc.get("nvfac_nume")
    by_name = {row.get("name"): row for row in (bank or [])}

    unavailable = []
    for name in (selected_names or []):
        row = by_name.get(name)
        owner = (row or {}).get("qp_invoice")
        if not row or (owner and owner != invoice_number):
            unavailable.append(name)
    if unavailable:
        return False, (
            "Uno o más recibos seleccionados ya no están disponibles "
            "para esta factura: {}".format(", ".join(unavailable))
        ), None

    if not selected_names:
        return False, "Seleccione al menos un recibo para aplicar", None

    classification = classify_selection(
        doc.get("nvfac_stot"),
        sum_selected(bank, selected_names, doc.get("nvfac_stot")),
        epsilon,
        margin_epsilon=margin_epsilon,
    )
    return True, "", classification


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def product_selection_amount(selections, lines_by_row):
    """Monto de una seleccion por linea (cantidad x precio de la linea)."""
    total = 0.0
    for selection in (selections or []):
        line = (lines_by_row or {}).get(selection.get("receipt_item")) or {}
        total += _to_float(selection.get("qty")) * _to_float(line.get("rate"))
    return total


def classify_product_selection(invoice_lines, selections, lines_by_row,
                               epsilon=DEFAULT_EPSILON):
    """Clasifica una seleccion por producto contra las lineas de la factura.

    invoice_lines: lineas homologadas {item_code, qty, rate}.
    selections: [{receipt_item, qty}].
    lines_by_row: {receipt_item: {item_code, rate, available_qty}}.

    Una linea de factura esta cubierta si la suma de las selecciones del mismo
    producto Y mismo precio (epsilon) alcanza su cantidad. Retorna
    {covered, classification, missing, selected_amount, invoice_amount}.
    """
    selected = []
    for selection in (selections or []):
        line = (lines_by_row or {}).get(selection.get("receipt_item"))
        if not line:
            continue
        selected.append({
            "item_code": line.get("item_code"),
            "rate": _to_float(line.get("rate")),
            "qty": _to_float(selection.get("qty")),
        })

    missing = []
    for invoice_line in (invoice_lines or []):
        code = invoice_line.get("item_code")
        rate = _to_float(invoice_line.get("rate"))
        covered_qty = sum(
            row["qty"] for row in selected
            if row["item_code"] == code
            and abs(row["rate"] - rate) <= epsilon
        )
        if covered_qty + epsilon < _to_float(invoice_line.get("qty")):
            if code not in missing:
                missing.append(code)

    selected_amount = sum(
        row["qty"] * row["rate"] for row in selected
    )
    invoice_amount = sum(
        _to_float(line.get("qty")) * _to_float(line.get("rate"))
        for line in (invoice_lines or [])
    )
    if selected_amount > invoice_amount + epsilon:
        classification = "excede"
    elif not missing and invoice_lines:
        classification = "completo"
    else:
        classification = "parcial"
    return {
        "covered": not missing,
        "classification": classification,
        "missing": missing,
        "selected_amount": selected_amount,
        "invoice_amount": invoice_amount,
    }


def validate_product_apply(doc, selections, lines_by_row, invoice_lines,
                           epsilon=DEFAULT_EPSILON, is_super=False):
    """Valida la seleccion manual por producto antes de reservar.

    Retorna (ok, error, info) donde info es el resultado de
    `classify_product_selection` cuando se puede calcular.
    """
    status = doc.get("nvfac_esta")
    if is_definitive(status):
        return False, (
            "La factura está en un estado definitivo ({}); no se puede "
            "aplicar ni desmarcar productos".format(status or "")
        ), None
    if is_locked_for_user(status, is_super=is_super):
        return False, (
            "La factura está pendiente de autorización; solo un "
            "superaprobador puede aplicar o desmarcar productos"
        ), None

    if not selections:
        return False, "Seleccione al menos un producto para aplicar", None

    wanted = {}
    for selection in (selections or []):
        key = selection.get("receipt_item")
        line = (lines_by_row or {}).get(key)
        if line is None:
            return False, (
                "Producto no disponible para esta factura: {}".format(key)
            ), None
        qty = _to_float(selection.get("qty"))
        if qty <= 0:
            return False, "La cantidad debe ser mayor que cero", None
        wanted[key] = wanted.get(key, 0.0) + qty

    for key, qty in wanted.items():
        line = (lines_by_row or {}).get(key) or {}
        if qty > _to_float(line.get("available_qty")) + epsilon:
            return False, (
                "Cantidad insuficiente para el producto: {}"
            ).format(key), None

    return True, "", classify_product_selection(
        invoice_lines, selections, lines_by_row, epsilon)
