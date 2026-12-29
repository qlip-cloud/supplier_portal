# -*- coding: utf-8 -*-
"""
receipt_bank.py (documenteme)
=============================
Nucleo puro del "banco de recepciones" (receipt bank) para la aprobacion
de facturas de credito documenteme.

Una factura de credito se respalda en una combinacion exacta de recepciones
de compra (Purchase Receipt) aun NO consumidas por otra factura aprobada.
Este modulo provee las funciones puras para:

- filtrar el pool no consumido (qp_invoice vacio),
- resolver la combinacion exacta para una factura (dos niveles: acumulacion
  cronologica O(n) y subset-sum DFS acotado),
- empaquetar un grupo de facturas de una misma orden de compra maximizando
  la cantidad de facturas completadas (small set-packing con degradacion
  greedy por orden de llegada).

No importa Frappe: todas las entradas/salidas son dicts/listas planas.
"""

DEFAULT_EPSILON = 0.01

# Banda de "obsequio/descuento": el sistema del proveedor no permite crear OC ni
# recibo con valor 0, por lo que los emite con un valor unitario simbolico en
# [GIFT_UNIT_MIN, GIFT_UNIT_MAX]. Un recibo cuya linea cae en esa banda se
# considera de obsequio: aporta monto 0 al banco, de modo que una factura en 0
# (regalo/descuento) se cubre con el y se auto-aprueba.
GIFT_UNIT_MIN = 0.0001

GIFT_UNIT_MAX = 0.9

MAX_INVOICES_PER_OC_GROUP = 4

MAX_MATCHES_PER_INVOICE = 8

NODE_BUDGET = 2000

MATCHES_TO_COLLECT = 8


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def is_gift_receipt(receipt):
    """True si la linea del recibo trae valor unitario de obsequio/descuento.

    La banda [GIFT_UNIT_MIN, GIFT_UNIT_MAX] la usa el proveedor para emitir
    OC/recibos que en realidad valen 0 (su sistema no admite crear en 0).
    """
    if not isinstance(receipt, dict):
        return False
    unit_value = receipt.get("unit_value")
    if unit_value is None:
        return False
    unit_value = _to_float(unit_value)
    return GIFT_UNIT_MIN <= unit_value <= GIFT_UNIT_MAX


def is_zero_invoice(invoice_total):
    """True si el total de la factura es 0 (obsequio/descuento del proveedor)."""
    return abs(_to_float(invoice_total)) <= DEFAULT_EPSILON


def receipt_amount(receipt, invoice_total=None):
    """Monto del recibo para el banco.

    Un recibo de obsequio/descuento aporta 0 SOLO cuando la factura es de total
    0 (regalo/descuento); en cualquier otro caso aporta su monto real.
    """
    if not isinstance(receipt, dict):
        return 0.0
    if is_zero_invoice(invoice_total) and is_gift_receipt(receipt):
        return 0.0
    return _to_float(receipt.get("amount"))


def _amount(receipt, invoice_total=None):
    return receipt_amount(receipt, invoice_total)


def _sort_by_date_name(receipts):
    return sorted(
        receipts,
        key=lambda r: (str(r.get("date") or ""), str(r.get("name") or "")),
    )


def are_close(a, b, epsilon):
    """True si dos montos son iguales dentro de la tolerancia epsilon."""
    return abs(_to_float(a) - _to_float(b)) <= epsilon


def unconsumed_receipts(receipts):
    """Recepciones cuyo qp_invoice esta vacio (aun no consumidas)."""
    return [r for r in (receipts or []) if not r.get("qp_invoice")]


def _chronological_skip(receipts, invoice_total, epsilon):
    """Nivel 1: acumula en orden cronologico saltando lo que exceda el total.

    Retorna el subconjunto acumulado si su suma coincide (epsilon) con el
    total de la factura; None en caso contrario.
    """
    matched = []
    total = 0.0
    for receipt in receipts:
        amount = _amount(receipt, invoice_total)
        if total + amount > invoice_total + epsilon:
            continue
        matched.append(receipt)
        total += amount
    if matched and are_close(total, invoice_total, epsilon):
        return matched
    return None


def _exact_subset(receipts, invoice_total, epsilon, max_matches, node_budget):
    """Nivel 2: subset-sum DFS acotado que busca una combinacion exacta.

    Retorna la lista de receipts que suman invoice_total (epsilon) o None.
    """
    budget = {"left": node_budget}
    found = [None]

    def search(start, remaining, chosen):
        if budget["left"] <= 0 or found[0] is not None:
            return
        budget["left"] -= 1
        if chosen and are_close(remaining, 0.0, epsilon):
            found[0] = list(chosen)
            return
        if remaining < -epsilon or start >= len(receipts):
            return
        if len(chosen) >= max_matches:
            return
        for index in range(start, len(receipts)):
            amount = _amount(receipts[index], invoice_total)
            if amount > remaining + epsilon:
                continue
            chosen.append(receipts[index])
            search(index + 1, remaining - amount, chosen)
            chosen.pop()
            if found[0] is not None:
                return

    search(0, invoice_total, [])
    return found[0]


def _solve_with_epsilon(invoice_total, receipts, epsilon):
    """Busca una combinacion de recepciones con una tolerancia dada."""
    bank = unconsumed_receipts(receipts)
    if not bank:
        return None
    ordered = _sort_by_date_name(bank)
    level1 = _chronological_skip(ordered, _to_float(invoice_total), epsilon)
    if level1:
        return level1
    exact = _exact_subset(
        ordered,
        _to_float(invoice_total),
        epsilon,
        MAX_MATCHES_PER_INVOICE,
        NODE_BUDGET,
    )
    return exact if exact else None


def solve_receipt_bank(invoice_total, receipts, epsilon, fallback_epsilon=None):
    """Resuelve la combinacion de recepciones para una factura.

    Ignora las recepciones ya consumidas y busca primero con la acumulacion
    cronologica O(n) y, si no hay coincidencia, con un subset-sum DFS acotado.
    Siempre intenta primero la tolerancia exacta (`epsilon`); solo si no hay
    coincidencia y `fallback_epsilon` es mayor, reintenta con el margen
    extendido (simetrico +/-).

    Retorna la lista de receipts que suman invoice_total o None.
    """
    matched = _solve_with_epsilon(invoice_total, receipts, epsilon)
    if matched is not None:
        return matched
    if fallback_epsilon is not None and fallback_epsilon > epsilon:
        return _solve_with_epsilon(invoice_total, receipts, fallback_epsilon)
    return None


def _collect_matches(invoice_total, receipts, epsilon, max_matches, budget):
    """Enumera (acotado) subconjuntos que suman invoice_total con epsilon."""
    matches = []

    def search(start, remaining, chosen):
        if budget["left"] <= 0 or len(matches) >= MATCHES_TO_COLLECT:
            return
        budget["left"] -= 1
        if len(chosen) > max_matches:
            return
        if chosen and are_close(remaining, 0.0, epsilon):
            matches.append(list(chosen))
            return
        if remaining < -epsilon or start >= len(receipts):
            return
        for index in range(start, len(receipts)):
            amount = _amount(receipts[index], invoice_total)
            if amount > remaining + epsilon:
                continue
            chosen.append(receipts[index])
            search(index + 1, remaining - amount, chosen)
            chosen.pop()
            if len(matches) >= MATCHES_TO_COLLECT:
                return

    search(0, _to_float(invoice_total), [])
    return matches


def _without(receipts, matched):
    used = {r.get("name") for r in matched}
    return [r for r in receipts if r.get("name") not in used]


def _greedy_by_arrival(invoices, receipts, epsilon, max_matches_per_invoice,
                       epsilon_fn=None):
    """Degradacion: asigna por orden de llegada con la tolerancia de cada factura."""
    allocation = {}
    remaining = list(receipts)
    for invoice in invoices:
        eps = epsilon_fn(invoice) if epsilon_fn is not None else epsilon
        if eps is None:
            continue
        total = _to_float(invoice.get("nvfac_stot"))
        matched = _solve_with_epsilon(total, remaining, eps)
        if matched is None:
            continue
        allocation[invoice.get("nvfac_nume")] = matched
        remaining = _without(remaining, matched)
    return allocation


def _pack_exact(invoices, receipts, epsilon, max_matches_per_invoice, node_budget,
                epsilon_fn=None):
    """Small set-packing: maximiza facturas completadas con busqueda acotada."""
    budget = {"left": node_budget}
    best = {"allocation": {}, "count": -1}

    def search(index, remaining, allocation):
        if budget["left"] <= 0:
            return
        budget["left"] -= 1

        completed = len(allocation)
        if completed > best["count"]:
            best["count"] = completed
            best["allocation"] = dict(allocation)

        if index >= len(invoices) or best["count"] == len(invoices):
            return

        search(index + 1, remaining, allocation)

        invoice = invoices[index]
        eps = epsilon_fn(invoice) if epsilon_fn is not None else epsilon
        if eps is None:
            return
        total = _to_float(invoice.get("nvfac_stot"))
        matches = _collect_matches(
            total, remaining, eps, max_matches_per_invoice, budget
        )
        for matched in matches:
            if budget["left"] <= 0:
                return
            new_allocation = dict(allocation)
            new_allocation[invoice.get("nvfac_nume")] = matched
            search(index + 1, _without(remaining, matched), new_allocation)

    search(0, receipts, {})
    return best["allocation"]


def _pack_phase(invoices, ordered, epsilon, max_invoices,
                max_matches_per_invoice, epsilon_fn=None):
    if len(invoices) > max_invoices:
        return _greedy_by_arrival(
            invoices, ordered, epsilon, max_matches_per_invoice,
            epsilon_fn=epsilon_fn,
        )
    packed = _pack_exact(
        invoices, ordered, epsilon, max_matches_per_invoice, NODE_BUDGET,
        epsilon_fn=epsilon_fn,
    )
    if packed:
        return packed
    return _greedy_by_arrival(
        invoices, ordered, epsilon, max_matches_per_invoice,
        epsilon_fn=epsilon_fn,
    )


def pack_oc_group(invoices, receipts, epsilon, max_invoices, max_matches_per_invoice,
                  fallback_epsilon_fn=None):
    """Asigna recepciones a las facturas de una orden de compra.

    Primero intenta todos los matches exactos posibles (tolerancia `epsilon`).
    Si se recibe `fallback_epsilon_fn` (callable factura -> tolerancia
    extendida o None), las facturas que quedaron sin match exacto y los
    recibos sobrantes se intentan con el margen extendido por factura.

    Retorna un dict {nvfac_nume: [receipts]} que maximiza la cantidad de
    facturas completadas. Degrada a greedy por orden de llegada cuando el
    grupo excede max_invoices o el presupuesto de busqueda.
    """
    bank = unconsumed_receipts(receipts)
    ordered = _sort_by_date_name(bank)
    if not invoices or not ordered:
        return {}
    exact = _pack_phase(
        invoices, ordered, epsilon, max_invoices, max_matches_per_invoice
    )
    if fallback_epsilon_fn is None:
        return exact

    used_names = set()
    for matched in exact.values():
        for receipt in (matched or []):
            used_names.add(receipt.get("name"))
    remaining_receipts = [
        receipt for receipt in ordered if receipt.get("name") not in used_names
    ]
    remaining_invoices = [
        invoice for invoice in invoices
        if invoice.get("nvfac_nume") not in exact
    ]
    if not remaining_receipts or not remaining_invoices:
        return exact

    eps_by_name = {}
    for invoice in remaining_invoices:
        name = invoice.get("nvfac_nume")
        try:
            eps = fallback_epsilon_fn(invoice)
        except Exception:
            eps = None
        if eps is not None and eps > epsilon:
            eps_by_name[name] = eps
    target_invoices = [
        invoice for invoice in remaining_invoices
        if invoice.get("nvfac_nume") in eps_by_name
    ]
    if not target_invoices:
        return exact

    fallback = _pack_phase(
        target_invoices,
        remaining_receipts,
        epsilon,
        max_invoices,
        max_matches_per_invoice,
        epsilon_fn=lambda invoice: eps_by_name.get(invoice.get("nvfac_nume")),
    )
    if not fallback:
        return exact
    merged = dict(exact)
    merged.update(fallback)
    return merged
