# -*- coding: utf-8 -*-
"""
receipt_consumption_adapter.py
==============================
Adaptador de infraestructura del consumo por linea de recepcion
(`qp_SP_ReceiptLineConsumption`) para el banco por producto.

- available_lines: lineas de `Purchase Receipt Item` con su disponibilidad
  (`qty - consumos activos`).
- reserve_lines: reserva atomica (lock + re-chequeo + insert) de una seleccion
  por linea; todo-o-nada.
- consume_lines / release_lines: transiciones de estado de la factura.
- list_for_invoice / consumed_amount: lectura de las reservas y su monto.
- allocation_for_invoice: tramos para el payload y la superaprobacion, con el
  precio efectivo de la factura (no el del recibo reservado).

Lazy imports de frappe (patron frappe_module) para poder importar el modulo sin
Frappe instalado.
"""

from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.receipt_consumption import (
    ACTIVE_STATUSES,
    available_by_item as _available_by_item,
    plan_reservation,
    with_availability,
)

CONSUMPTION_DOCTYPE = "qp_SP_ReceiptLineConsumption"
RECEIPT_ITEM_DOCTYPE = "Purchase Receipt Item"


def _frappe(frappe_module=None):
    if frappe_module is not None:
        return frappe_module
    import frappe
    return frappe


def get_receipt_lines(purchase_order, frappe_module=None):
    """Lineas crudas de las recepciones de las OC (multi-OC soportado)."""
    frappe = _frappe(frappe_module)
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return []

    filters = {"qp_supplier_oc": orders[0]}
    if len(orders) > 1:
        filters = {"qp_supplier_oc": ["in", orders]}
    receipts = frappe.get_all(
        "Purchase Receipt",
        filters=filters,
        fields=["name", "qp_supplier_oc", "posting_date"],
    )
    oc_by_receipt = {
        row.get("name"): row.get("qp_supplier_oc") or ""
        for row in receipts
    }
    date_by_receipt = {
        row.get("name"): row.get("posting_date")
        for row in receipts
    }
    names = list(oc_by_receipt)
    if not names:
        return []

    items = frappe.get_all(
        RECEIPT_ITEM_DOCTYPE,
        filters={"parent": ["in", names], "parenttype": "Purchase Receipt"},
        fields=["name", "parent", "item_code", "qty", "rate", "idx", "uom"],
        order_by="parent, idx",
    )
    return [
        {
            "receipt": item.get("parent") or "",
            "oc": oc_by_receipt.get(item.get("parent")) or "",
            "posting_date": date_by_receipt.get(item.get("parent")),
            "receipt_item": item.get("name") or "",
            "item_code": item.get("item_code") or "",
            "qty": item.get("qty") or 0,
            "rate": item.get("rate") or 0,
            "idx": item.get("idx") or 0,
            "uom": item.get("uom") or "",
        }
        for item in items
    ]


def get_consumptions(receipt_items=None, invoice_doc=None, frappe_module=None):
    """Filas de consumo activas (Reservado/Consumido)."""
    frappe = _frappe(frappe_module)
    filters = {"status": ["in", list(ACTIVE_STATUSES)]}
    if receipt_items is not None:
        if not receipt_items:
            return []
        filters["receipt_item"] = ["in", list(receipt_items)]
    if invoice_doc is not None:
        filters["invoice_doc"] = invoice_doc
    return frappe.get_all(
        CONSUMPTION_DOCTYPE,
        filters=filters,
        fields=[
            "name", "purchase_receipt", "receipt_item", "item_code",
            "qty", "unit_price", "invoice_doc", "invoice_number", "status",
        ],
    )


def available_lines(purchase_order, frappe_module=None):
    """Lineas de recepcion con `consumed_qty` y `available_qty`."""
    lines = get_receipt_lines(purchase_order, frappe_module=frappe_module)
    if not lines:
        return []
    consumptions = get_consumptions(
        receipt_items=[line.get("receipt_item") for line in lines],
        frappe_module=frappe_module,
    )
    return with_availability(lines, consumptions)


def available_by_item(purchase_order, frappe_module=None):
    """Disponibilidad agregada por `item_code` de las OC."""
    return _available_by_item(
        available_lines(purchase_order, frappe_module=frappe_module))


def _lock_receipt_items(receipt_item_names, frappe):
    """Bloquea las filas de `Purchase Receipt Item` hasta el commit.

    Serializa las reservas concurrentes sobre las mismas lineas para que el
    re-chequeo de disponibilidad sea consistente.
    """
    if not receipt_item_names:
        return
    placeholders = ", ".join(["%s"] * len(receipt_item_names))
    frappe.db.sql(
        "SELECT name FROM `tabPurchase Receipt Item` WHERE name IN ({}) "
        "FOR UPDATE".format(placeholders),
        list(receipt_item_names),
    )


def reserve_lines(doc, selections, frappe_module=None):
    """Reserva lineas para una factura (todo-o-nada).

    selections: [{receipt_item, qty}]
    Retorna {"ok": bool, "error": str, "failed": [receipt_item], "reserved": []}.
    No commitea: el llamador decide (la transaccion sigue abierta).
    """
    frappe = _frappe(frappe_module)
    keys = [row.get("receipt_item") for row in (selections or [])
            if row.get("receipt_item")]
    if not keys:
        return {"ok": False, "error": "Seleccione al menos un producto",
                "failed": [], "reserved": []}

    _lock_receipt_items(keys, frappe)

    lines = available_lines(doc.get("nvfac_orde"), frappe_module=frappe)
    lines_by_row = {line.get("receipt_item"): line for line in lines}
    ok, error, failed = plan_reservation(selections, lines_by_row)
    if not ok:
        return {"ok": False, "error": error, "failed": failed, "reserved": []}

    invoice_doc = doc.get("name")
    invoice_number = doc.get("nvfac_nume")
    reserved = []
    for selection in (selections or []):
        key = selection.get("receipt_item")
        line = lines_by_row.get(key) or {}
        frappe.get_doc({
            "doctype": CONSUMPTION_DOCTYPE,
            "purchase_receipt": line.get("receipt") or "",
            "receipt_item": key,
            "item_code": line.get("item_code") or "",
            "qty": selection.get("qty"),
            "unit_price": line.get("rate") or 0,
            "invoice_doc": invoice_doc,
            "invoice_number": invoice_number,
            "status": "Reservado",
        }).insert(ignore_permissions=True)
        reserved.append(key)
    return {"ok": True, "error": "", "failed": [], "reserved": reserved}


def release_lines(doc, frappe_module=None):
    """Libera (cancela) las reservas de la factura."""
    frappe = _frappe(frappe_module)
    invoice_doc = doc.get("name")
    if not invoice_doc:
        return 0
    frappe.db.sql(
        "UPDATE `tabqp_SP_ReceiptLineConsumption` SET status = 'Cancelado' "
        "WHERE invoice_doc = %s AND status = 'Reservado'",
        [invoice_doc],
    )
    return True


def release_invoice_consumptions(doc, frappe_module=None):
    """Libera TODOS los consumos activos de la factura.

    En el banco por producto el vinculo factura->recibo vive en
    `qp_SP_ReceiptLineConsumption` (no en `Purchase Receipt.qp_invoice`). Una
    factura que deja de estar activa (rechazo, reversion de creacion, cierre
    externo) no debe seguir reteniendo lineas de recepcion: se cancelan tanto
    las reservas (`Reservado`) como los consumos ya aplicados (`Consumido`).
    """
    frappe = _frappe(frappe_module)
    invoice_doc = doc.get("name")
    if not invoice_doc:
        return 0
    frappe.db.sql(
        "UPDATE `tabqp_SP_ReceiptLineConsumption` SET status = 'Cancelado' "
        "WHERE invoice_doc = %s AND status IN ('Reservado', 'Consumido')",
        [invoice_doc],
    )
    return True


def consume_lines(doc, frappe_module=None):
    """Marca como consumidas las reservas de la factura (post-aprobacion)."""
    frappe = _frappe(frappe_module)
    invoice_doc = doc.get("name")
    if not invoice_doc:
        return 0
    frappe.db.sql(
        "UPDATE `tabqp_SP_ReceiptLineConsumption` SET status = 'Consumido' "
        "WHERE invoice_doc = %s AND status = 'Reservado'",
        [invoice_doc],
    )
    return True


def list_for_invoice(invoice_doc, frappe_module=None):
    """Consumos activos de una factura (Reservado/Consumido)."""
    return get_consumptions(invoice_doc=invoice_doc, frappe_module=frappe_module)


def _invoice_unit_prices(doc, frappe):
    """Precio unitario efectivo de la factura por item_code homologado.

    El precio autoritativo de la linea de factura es `nvdet_stot / nvdet_tcan`
    (via `invoice_line_qty_rate`), porque es el monto que cuadra con
    `nvfac_stot`. El precio del recibo/OC puede ser distinto y no debe enviarse
    en la aprobacion por producto. Si un mismo producto aparece en la factura
    con precios distintos (ambiguo para el consumo por linea) se omite para no
    inventar un precio; el tramo conserva el precio de la reserva.
    """
    from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (  # noqa: E501
        get_homologation_map,
        get_invoice_detail_lines,
        resolve_supplier,
    )
    from qp_supplier_front.uses_cases.documenteme.product_bank import (
        consolidate_invoice_lines,
        homologate_invoice_lines,
    )

    supplier = resolve_supplier(doc.get("nvpro_ndoc"), frappe_module=frappe)
    homologation = get_homologation_map(supplier, frappe_module=frappe)
    detail = get_invoice_detail_lines(doc.get("name"), frappe_module=frappe)
    lines, _missing = homologate_invoice_lines(detail, homologation)

    prices = {}
    ambiguous = set()
    for line in consolidate_invoice_lines(lines):
        code = line.get("item_code")
        if not code:
            continue
        rate = float(line.get("rate") or 0)
        if code in prices and abs(prices[code] - rate) > 0.01:
            ambiguous.add(code)
            continue
        prices[code] = rate
    for code in ambiguous:
        prices.pop(code, None)
    return prices


def allocation_for_invoice(doc, frappe_module=None):
    """Tramos de asignacion (banco por producto) desde las reservas de la factura.

    Traduce las lineas de consumo activas (`Reservado`/`Consumido`) de la
    factura a la forma que consume el payload (`get_lines_for_product_allocation`)
    y el calculo de superaprobacion (`amount`). Se usa cuando la seleccion fue
    manual: se envia exactamente lo que el usuario aplico, pero con el PRECIO
    EFECTIVO DE LA FACTURA (no el del recibo reservado). Si la factura no tiene
    el producto (o su precio es ambiguo) se conserva el precio de la reserva.
    """
    frappe = _frappe(frappe_module)
    rows = get_consumptions(
        invoice_doc=doc.get("name"), frappe_module=frappe)
    if not rows:
        return []

    prices_by_item = _invoice_unit_prices(doc, frappe)
    lines = get_receipt_lines(doc.get("nvfac_orde"), frappe_module=frappe)
    lines_by_item = {line.get("receipt_item"): line for line in lines}
    allocation = []
    for row in rows:
        line = lines_by_item.get(row.get("receipt_item")) or {}
        item_code = row.get("item_code") or line.get("item_code") or ""
        qty = row.get("qty")
        rate = prices_by_item.get(item_code)
        if rate is None:
            rate = row.get("unit_price") or line.get("rate") or 0
        allocation.append({
            "receipt": line.get("receipt") or row.get("purchase_receipt") or "",
            "oc": line.get("oc") or "",
            "receipt_item": row.get("receipt_item"),
            "item_code": item_code,
            "qty": qty,
            "rate": rate,
            "amount": float(qty or 0) * float(rate or 0),
            "idx": line.get("idx") or 0,
            "uom": line.get("uom") or "",
        })
    return allocation


def consumed_amount(invoice_doc, frappe_module=None):
    """Monto asignado (cantidad x precio) de los consumos activos."""
    total = 0.0
    for row in list_for_invoice(invoice_doc, frappe_module=frappe_module):
        total += float(row.get("qty") or 0) * float(row.get("unit_price") or 0)
    return total
