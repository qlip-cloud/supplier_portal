# -*- coding: utf-8 -*-
"""
enrich_document_detail.py
=========================
Service para enriquecer el DETALLE de un documento documenteme con alertas,
factura interna (confirmation_id de BC), ordenes de compra y recepciones.

Los datos de referencia (Purchase Order / Purchase Receipt) se leen a traves
de un adaptador inyectable (references): en modo simulador es
MemoryReferenceSource (store en memoria); en modo real, por defecto, se usa
RealReferenceSource (frappe). El facade (data) expone .references, de modo
que la propia vista no cambia: con data presente usa el adaptador de memoria,
sin data usa el real.
"""

from qp_supplier_front.uses_cases.documenteme.item_codes import (
    normalize_homologation_map,
    normalize_item_code,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
)
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    STATE_SUPER_APPROVAL,
    is_locked_for_user,
)
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    automatic_timeline,
)

# Limites de render inline. Por encima de cualquiera de los dos la fila muestra
# un resumen y el detalle completo se abre en un modal (ver row.html).
INLINE_OC_LIMIT = 3
INLINE_RECEIPT_LIMIT = 10


def _num(value):
    """Float tolerante (None, strings, decimal) para montos y cantidades."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _product_bank_enabled(data):
    """True si el MasterSetup configura banco por producto (modo real)."""
    if data is not None:
        return False
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        resolve_master_setup_source,
    )
    from qp_supplier_front.uses_cases.documenteme.bank_mode import (
        is_product_bank,
    )
    try:
        source = resolve_master_setup_source(data=None)
        return is_product_bank(source.bank_mode())
    except Exception:
        return False


def enrich_document_detail(document, data=None, references=None,
                           include_products=None, can_super_approve=None):
    """Enriquece el detalle de un documento con referencias inyectadas.

    - data: facade de datos (None en modo real; en memoria en modo simulador).
    - references: adaptador de referencias de compras (Purchase Order /
      Purchase Receipt). Si es None se resuelve desde data.references o, sin
      data, se usa la implementacion real (frappe).
    - include_products: None decide automaticamente segun los limites inline
      (camino del listado). True fuerza el detalle completo (modal). False
      fuerza solo el resumen.
    - can_super_approve: si el usuario de la peticion es superaprobador
      configurado. En ``PSA`` solo el superaprobador puede editar el banco;
      si se omite y el estado es ``PSA`` se resuelve contra el usuario actual.
    """
    document["factura_interna"] = ""
    purchase_order_number = document.get("nvfac_orde") or ""

    document["ordenes_compra"] = []
    document["ordenes_compra_detalle"] = []
    document["recepciones"] = []
    document["recepciones_por_oc"] = []
    document["productos_orden_compra"] = []
    document["productos_recepcion"] = []
    document["banco_recepciones"] = []
    document["recepciones_detalle"] = []
    document["recepciones_detalle_por_oc"] = []
    document["hide_unselected_recibos"] = False
    document["bank_mode"] = (
        "product" if _product_bank_enabled(data) else "receipt")
    document["approval_tolerance"] = DEFAULT_EPSILON

    _enrich_alerts(document, data)
    _enrich_notification(document, data)
    _enrich_conversation(document, data)
    _enrich_factura_interna(document, data)

    refs = _resolve_references(data, references)
    valid_orders = _valid_orders(refs, document, purchase_order_number)
    limited = _resolve_detail_limited(refs, valid_orders, include_products)
    document["detail_limited"] = limited
    can_super = _resolve_can_super_approve(document, can_super_approve)
    if valid_orders:
        margin_epsilon = _margin_epsilon(document, data)
        if margin_epsilon is not None and margin_epsilon > DEFAULT_EPSILON:
            document["approval_tolerance"] = margin_epsilon
        _enrich_purchase_orders(
            document, purchase_order_number, valid_orders, references, data,
            include_products=not limited)
        _enrich_purchase_receipts(
            document, purchase_order_number, valid_orders, references, data,
            include_products=not limited)
        _enrich_receipt_bank(
            document, purchase_order_number, valid_orders, references, data,
            can_super_approve=can_super)
        _enrich_receipts_detail(
            document, purchase_order_number, valid_orders, references, data,
            include_products=not limited, can_super_approve=can_super)
        if not limited:
            _enrich_price_mismatch(document, references, data)
        _update_status_if_fully_paid(
            document, data, references=references, purchase_orders=valid_orders,
            margin_epsilon=margin_epsilon)
    _enrich_detail_totals(document)


def _margin_epsilon(document, data=None):
    """Tolerancia extendida configurada para la factura (o None)."""
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )
    resolver = ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME, data=data, frappe_module=None
    )
    return resolver.epsilon_for(document)


def _valid_orders(refs, document, purchase_order_number):
    """OC de la factura que existen y pertenecen al proveedor.

    Con muchas OC usa el metodo batch del adaptador (1 consulta) cuando esta
    disponible; si no, cae al chequeo por OC (comportamiento historico).
    """
    orders = parse_purchase_orders(purchase_order_number)
    if not orders:
        return []
    if len(orders) > INLINE_OC_LIMIT:
        many = getattr(refs, "po_belongs_to_supplier_many", None)
        if many is not None:
            valid = set(many(orders, document.get("nvpro_ndoc")) or [])
            return [order for order in orders if order in valid]
    return [
        order for order in orders
        if _po_belongs_to_invoice(refs, document, order)
    ]


def _resolve_detail_limited(refs, orders, include_products):
    """True si la fila debe mostrar resumen en vez del detalle inline."""
    if include_products is True:
        return False
    if include_products is False:
        return True
    if len(orders) > INLINE_OC_LIMIT:
        return True
    return len(_receipts_by_order(refs, orders)) > INLINE_RECEIPT_LIMIT


def _enrich_detail_totals(document):
    """Totales livianos para el resumen de la fila (sin productos).

    "Libres" son los recibos que esta factura puede reclamar (no reclamados
    por nadie); los reclamados por otra factura no suman en ninguno de los dos
    grupos porque no son accionables desde esta factura.
    """
    detail = document.get("recepciones_detalle") or []
    claimed = [row for row in detail if row.get("claimed_by_me")]
    free = [
        row for row in detail
        if not row.get("claimed_by_me") and row.get("selectable")
    ]
    document["orders_total"] = len(document.get("ordenes_compra") or [])
    document["receipts_total"] = len(detail)
    document["receipts_claimed_count"] = len(claimed)
    document["receipts_free_count"] = len(free)
    document["receipts_claimed_total"] = sum(
        float(row.get("monto") or 0) for row in claimed)
    document["receipts_free_total"] = sum(
        float(row.get("monto") or 0) for row in free)


def _resolve_can_super_approve(document, can_super_approve):
    """Flag de superaprobador sin consultar la config si el estado no es PSA."""
    if can_super_approve is not None:
        return bool(can_super_approve)
    if document.get("nvfac_esta") != STATE_SUPER_APPROVAL:
        return False
    try:
        from qp_supplier_front.services.documenteme_access import (
            can_super_approve_current_user,
        )
        return bool(can_super_approve_current_user())
    except Exception:
        return False


def _resolve_references(data, references):
    """Adaptador de referencias: inyectado, o data.references, o real por defecto."""
    if references is not None:
        return references
    if data is not None:
        refs = getattr(data, "references", None)
        if refs is not None:
            return refs
    from qp_supplier_front.infrastructure.adapters.reference_source import (
        RealReferenceSource,
    )
    return RealReferenceSource()


def _api(data, name):
    """Facade (data) o frappe real. Compatible con data.db.set_value/exists."""
    if data is None:
        import frappe
        if name == "exists":
            return frappe.db.exists
        if name == "set_value":
            return frappe.db.set_value
        return frappe.get_all if name == "get_all" else frappe.db.get_value
    if name in ("get_all", "exists"):
        return getattr(data, name)
    if name == "set_value":
        if hasattr(data, "db"):
            return data.db.set_value
        return data.set_value
    return getattr(data, name)


def _enrich_factura_interna(document, data=None):
    confirmation = _api(data, "get_all")(
        "qp_SP_PurchaseInvoiceBC",
        filters={"purchase_invoice": document.get("name")},
        fields=["confirmation_id", "invoice_id"],
    )
    document["factura_interna"] = (
        confirmation[0].get("confirmation_id") or ""
        if confirmation
        else ""
    )
    document["factura_interna_code"] = (
        confirmation[0].get("invoice_id") or ""
        if confirmation
        else ""
    )


def build_alert_tooltip(alerts):
    if not alerts:
        return None
    lines = ["Alertas:"]
    for alert in alerts:
        date = str(alert.get("alert_date") or "")[:16]
        message = alert.get("alert_message") or ""
        lines.append("- [{}] {}".format(date, message))
    return "\n".join(lines)


def _current_user(data):
    """Usuario activo para las marcas de lectura (real: sesion; memoria: Admin)."""
    if data is not None:
        return "Administrator"

    import frappe
    return getattr(frappe.session, "user", "Administrator")


def _enrich_alerts(document, data=None):
    alerts = _api(data, "get_all")(
        "qp_SP_Alert",
        filters={
            "parent": document.get("name"),
            "status": "Abierta",
        },
        fields=["alert_date", "alert_message", "alert_type"],
        order_by="alert_date desc",
    )

    document["alertas"] = alerts
    document["has_alert"] = bool(alerts)
    document["alert_tooltip"] = build_alert_tooltip(alerts)
    document["alert_severity"] = "ninguno"


def _enrich_notification(document, data=None):
    """Resumen de la notificacion documenteme (event_logs) para tooltip y color.

    - notification_summary: una linea por evento de la secuencia (Ok/En proceso).
    - notification_tooltip: texto compacto del tooltip del icono de alerta.
    - in_progress: True si hay algun evento que aun no termina en Ok (se sigue
      reintentando) o hay alertas abiertas.
    """
    from qp_supplier_front.uses_cases.documenteme.event_logs import (
        build_notification_tooltip,
        notification_summary,
        resolve_sequence,
    )

    events = _api(data, "get_all")(
        "qp_SP_EventLog",
        filters={"parent": document.get("name")},
        fields=["event_code", "status", "response", "attempt_date",
                "first_attempt_date", "attempt_count", "error_message"],
    )

    doc_state = document.get("nvfac_esta")
    sequence = resolve_sequence(doc_state, events)
    summary = notification_summary(events, sequence, doc_state)

    document["notification_summary"] = summary
    document["notification_tooltip"] = build_notification_tooltip(summary)
    in_progress = any(
        item.get("status") != "ok" for item in summary
    )

    alerts = document.get("alertas") or []
    urgent = any(
        alert.get("alert_type") == "ErrorUrgente" for alert in alerts
    )

    if urgent:
        document["alert_severity"] = "urgente"
    elif document.get("has_alert") or in_progress:
        document["alert_severity"] = "alerta"
    else:
        document["alert_severity"] = "ninguno"

    tooltip = document.get("notification_tooltip")
    document["alert_tooltip"] = tooltip or build_alert_tooltip(alerts)


def _enrich_conversation(document, data=None):
    """Marca de lectura de la conversacion (comentarios) por usuario actual."""
    user = _current_user(data)
    if data is not None:
        unread = data.timeline.unread_count(document.get("name"), user)
    else:
        from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
            RealTimelineAdapter,
        )
        unread = RealTimelineAdapter().unread_count(document.get("name"), user)
    document["has_unread_conversation"] = unread > 0


def _po_belongs_to_invoice(refs, document, purchase_order_number):
    """True si la OC puede mostrarse para la factura (existe y es del proveedor).

    Los Purchase Order se nombran con order_confirmation_no y el numero puede
    repetirse entre proveedores, por lo que la existencia por numero no basta:
    el front debe aplicar el mismo criterio que la validacion de aprobacion
    (po_supplier_match) y no mostrar la OC de otro proveedor. Los adaptadores
    sin soporte de proveedor caen a la verificacion por existencia.
    """
    belongs = getattr(refs, "po_belongs_to_supplier", None)
    if belongs is None:
        return refs.po_exists(purchase_order_number)
    return bool(belongs(purchase_order_number, document.get("nvpro_ndoc")))


def _enrich_purchase_orders(document, purchase_order_number, valid_orders=None,
                            references=None, data=None, include_products=True):
    """OC validas de la factura (una o varias) y sus productos.

    `ordenes_compra` conserva la lista de numeros; `ordenes_compra_detalle`
    agrupa los productos por OC para la tabla del front. Los productos
    combinados alimentan la comparacion de precios. Con include_products=False
    (modo resumen) no se consultan productos: solo queda el numero de OC.
    """
    refs = _resolve_references(data, references)
    orders = (
        list(valid_orders) if valid_orders is not None
        else parse_purchase_orders(purchase_order_number)
    )

    headquarters = _po_headquarters_by_order(refs, orders)
    titles = _po_headquarter_titles(refs, orders, headquarters)
    detail = []
    combined = []
    if include_products:
        items_by_order = _po_items_by_order(refs, orders)
        for order in orders:
            products = build_po_products(items_by_order.get(order) or [])
            combined += products
            detail.append(
                _oc_detail_entry(order, headquarters, titles, products))
    else:
        detail = [
            _oc_detail_entry(order, headquarters, titles, [])
            for order in orders
        ]

    document["ordenes_compra"] = orders
    document["ordenes_compra_detalle"] = detail
    document["productos_orden_compra"] = combined


def _po_headquarters_by_order(refs, orders):
    fetch = getattr(refs, "po_headquarters", None)
    if fetch is None or not orders:
        return {}
    try:
        return fetch(orders) or {}
    except Exception:
        return {}


def _po_headquarter_titles(refs, orders, headquarters):
    fetch = getattr(refs, "headquarter_titles", None)
    codes = []
    for order in (orders or []):
        code = _sede_for_order(headquarters, order)
        if code and code not in codes:
            codes.append(code)
    if fetch is None or not codes:
        return {}
    try:
        return fetch(codes) or {}
    except Exception:
        return {}


def _sede_for_order(headquarters, order):
    return ((headquarters or {}).get(order) or "").strip()


def _oc_detail_entry(order, headquarters, titles, products):
    sede = _sede_for_order(headquarters, order)
    return {
        "numero": order,
        "sede": sede,
        "sede_nombre": (titles or {}).get(sede, ""),
        "productos": products,
    }


def _po_items_by_order(refs, orders):
    """Items de OC agrupados por orden; usa el batch si hay muchas OC."""
    many = getattr(refs, "po_items_many", None)
    if many is not None and len(orders) > INLINE_OC_LIMIT:
        return many(orders) or {}
    return dict((order, refs.po_items(order)) for order in orders)


def build_po_products(items):
    products = []
    for item in items:
        products.append({
            "codigo": item.get("item_code"),
            "udm": item.get("uom"),
            "cantidad": item.get("qty"),
            "valor_unitario": item.get("qp_unit_cost"),
            "valor_total": item.get("qp_extd_cost"),
        })
    return products


PRICE_EPSILON = 0.01


def mark_price_mismatches(detail_lines, po_products, homologation_map,
                          epsilon=PRICE_EPSILON):
    """Marca las lineas cuyo precio de factura difiere del de la OC.

    Empareja cada linea de factura con su producto homologado (nvpro_codi ->
    bc_item_code -> item_code de la OC) y compara el valor unitario de la
    factura (nvdet_valo) contra qp_unit_cost de la orden. Como la factura o la
    OC pueden repetir el mismo articulo, las ocurrencias de cada codigo se
    emparejan en orden de aparicion; cada par con precio distinto se marca en
    la linea de factura y en el producto de la OC con el mismo numero de grupo
    (precio_grupo), que el front usa para resaltarlos juntos al pasar el
    cursor. Sin homologacion o sin producto en la OC no se compara.

    Funcion pura: opera sobre las listas recibidas y las muta. Retorna el
    conjunto de codigos con al menos un par en discrepancia.
    """
    for line in detail_lines or []:
        line["precio_difiere"] = False
        line["precio_grupo"] = None
    for product in po_products or []:
        product["precio_difiere"] = False
        product["precio_grupo"] = None

    lines_by_code = _group_indexes_by_code(detail_lines, homologation_map)
    products_by_code = _group_indexes_by_code(po_products, None)

    mismatched = set()
    group = 0
    for code, line_indexes in lines_by_code.items():
        product_indexes = products_by_code.get(code) or []
        for position in range(min(len(line_indexes), len(product_indexes))):
            line = detail_lines[line_indexes[position]]
            product = po_products[product_indexes[position]]
            order_price = product.get("valor_unitario")
            invoice_price = line.get("nvdet_valo")
            if order_price is None or invoice_price is None:
                continue
            if abs(float(invoice_price) - float(order_price)) <= epsilon:
                continue
            group += 1
            line["precio_difiere"] = True
            line["precio_grupo"] = group
            product["precio_difiere"] = True
            product["precio_grupo"] = group
            mismatched.add(code)

    return mismatched


def _group_indexes_by_code(items, homologation_map):
    """Agrupa los indices de las ocurrencias por codigo BC (en orden).

    En las lineas de factura el codigo se resuelve via homologacion
    (nvpro_codi -> bc_item_code); en los productos de la OC el codigo ya es el
    item_code. Los items sin codigo resoluble (sin homologacion) se omiten.
    """
    grouped = {}
    lookup = None if homologation_map is None else normalize_homologation_map(
        homologation_map)
    for index, item in enumerate(items or []):
        if lookup is None:
            code = item.get("codigo")
        else:
            code = lookup.get(normalize_item_code(item.get("nvpro_codi")))
        if code:
            grouped.setdefault(normalize_item_code(code), []).append(index)
    return grouped


def _enrich_price_mismatch(document, references=None, data=None):
    """Marca las lineas con precio distinto entre factura y OC.

    Requiere las lineas de la factura (detail_lines) y los productos de la OC
    (productos_orden_compra); si falta alguno no hay comparacion posible. La
    homologacion se resuelve con el adaptador de referencias (real/memoria).
    """
    detail_lines = document.get("detail_lines") or []
    po_products = document.get("productos_orden_compra") or []
    if not detail_lines or not po_products:
        return

    refs = _resolve_references(data, references)
    supplier_by_tax_id = getattr(refs, "supplier_by_tax_id", None)
    homologation_map = getattr(refs, "homologation_map", None)
    if supplier_by_tax_id is None or homologation_map is None:
        return

    supplier = supplier_by_tax_id(document.get("nvpro_ndoc"))
    mark_price_mismatches(
        detail_lines, po_products, homologation_map(supplier)
    )


def _enrich_purchase_receipts(document, purchase_order_number, valid_orders=None,
                              references=None, data=None, include_products=True):
    refs = _resolve_references(data, references)
    orders = (
        list(valid_orders) if valid_orders is not None
        else parse_purchase_orders(purchase_order_number)
    )
    # Solo los recibos asignados/procesados con ESTA factura (qp_invoice ==
    # nvfac_nume); el resto de las OC que no forma parte de la factura no se
    # muestra. Se agregan todas las OC (pool compartido). En banco por producto
    # el vinculo vive en los consumos por linea, no en qp_invoice (por recibo).
    consumptions = _product_consumptions(document, data)
    if consumptions is not None:
        claimed_names = _consumed_receipt_names(consumptions)
        receipts = [
            receipt for receipt in _receipts_by_order(refs, orders)
            if receipt.get("name") in claimed_names
        ]
    else:
        receipts = _receipts_by_order(
            refs, orders, qp_invoice=document.get("nvfac_nume"))

    receipt_names = [
        receipt.get("name")
        for receipt in receipts
    ]

    document["recepciones"] = [
        receipt.get("supplier_delivery_note") or receipt.get("name")
        for receipt in receipts
    ]
    document["recepciones_por_oc"] = [
        {
            "numero": order,
            "recepciones": [
                receipt.get("supplier_delivery_note") or receipt.get("name")
                for receipt in receipts
                if receipt.get("oc") == order
            ],
        }
        for order in orders
    ]

    if include_products:
        items = refs.receipt_items_for(receipt_names)
        document["productos_recepcion"] = build_receipt_products(items)


def _receipts_by_order(refs, orders, qp_invoice=None):
    """Recibos de varias OC, sin duplicar y anotando la OC de cada uno.

    Con muchas OC usa el batch del adaptador (1 consulta) si esta disponible;
    si no, mantiene el recorrido por OC.
    """
    many = getattr(refs, "receipts_for_many", None)
    if many is not None and len(orders or []) > INLINE_OC_LIMIT:
        return many(orders, qp_invoice=qp_invoice) or []
    receipts = []
    seen = set()
    for order in (orders or []):
        for receipt in (refs.receipts_for(order, qp_invoice=qp_invoice) or []):
            name = receipt.get("name")
            if name in seen:
                continue
            seen.add(name)
            row = dict(receipt)
            row["oc"] = order
            receipts.append(row)
    return receipts


def resolve_valid_orders(document, data=None, references=None):
    """OC validas (existen y pertenecen al proveedor) para un documento."""
    refs = _resolve_references(data, references)
    return _valid_orders(
        refs, document, document.get("nvfac_orde") or "")


def resolve_receipt_names(document, orders=None, data=None, references=None):
    """Nombres de recibos asignados a la factura, como los muestra la vista."""
    refs = _resolve_references(data, references)
    if orders is None:
        orders = _valid_orders(
            refs, document, document.get("nvfac_orde") or "")
    receipts = _receipts_by_order(
        refs, orders, qp_invoice=document.get("nvfac_nume"))
    return [
        receipt.get("supplier_delivery_note") or receipt.get("name")
        for receipt in receipts
    ]


def _product_consumptions(document, data):
    """Consumos activos de la factura cuando el banco es por producto.

    En modo producto el vinculo factura->recibo NO vive en
    `Purchase Receipt.qp_invoice` (ese campo es del banco por monto, que
    vincula el recibo completo): vive en
    `qp_SP_ReceiptLineConsumption.invoice_doc`, porque una misma linea de
    recepcion puede repartirse entre varias facturas.

    Retorna None cuando no aplica (modo recepcion o simulacion) para conservar
    el comportamiento historico.
    """
    if data is not None or document.get("bank_mode") != "product":
        return None
    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )
    try:
        return receipt_consumption_adapter.get_consumptions(
            invoice_doc=document.get("name")) or []
    except Exception:
        return None


def _consumed_receipt_names(consumptions):
    """Nombres unicos de recibo reclamados por los consumos dados."""
    names = []
    for row in (consumptions or []):
        name = row.get("purchase_receipt")
        if name and name not in names:
            names.append(name)
    return names


def _consumed_amounts_by_receipt(consumptions):
    """Monto consumido por recibo (cantidad x precio unitario del consumo)."""
    amounts = {}
    for row in (consumptions or []):
        name = row.get("purchase_receipt")
        if not name:
            continue
        amount = _num(row.get("qty")) * _num(row.get("unit_price"))
        amounts[name] = amounts.get(name, 0.0) + amount
    return amounts


def _product_claimed_bank(refs, orders, consumptions):
    """Banco definitivo de una factura en modo producto.

    Cada fila es un recibo que tiene al menos una linea consumida por ESTA
    factura; el monto es lo consumido por la factura en ese recibo (no el total
    del recibo, que puede estar compartido con otras facturas).
    """
    names = _consumed_receipt_names(consumptions)
    amounts = _consumed_amounts_by_receipt(consumptions)
    by_name = {
        row.get("name"): row for row in _receipts_by_order(refs, orders)
    }
    rows = []
    for name in names:
        receipt = by_name.get(name) or {}
        rows.append({
            "name": name,
            "amount": amounts.get(name, 0.0),
            "date": receipt.get("posting_date"),
            "claimed_by_me": True,
            "selectable": False,
            "oc": receipt.get("oc") or "",
        })
    return rows


def build_receipt_products(items, consumptions=None, invoice_number=None):
    """Productos de una recepcion; si hay consumos, agrega disponibilidad.

    `consumptions` son filas de qp_SP_ReceiptLineConsumption. `claimed_qty` es
    lo reclamado por cualquier factura, `claimed_by_me_qty` lo reclamado por
    esta factura (invoice_number) y `claimed_by_me` indica si esta factura
    participa de la linea. `max_qty` = libre + lo mio (para re-seleccionar).
    """
    claimed = {}
    claimed_mine = {}
    for row in (consumptions or []):
        if row.get("status") not in ("Reservado", "Consumido"):
            continue
        key = row.get("receipt_item")
        if not key:
            continue
        qty = _num(row.get("qty"))
        claimed[key] = claimed.get(key, 0.0) + qty
        if invoice_number and row.get("invoice_number") == invoice_number:
            claimed_mine[key] = claimed_mine.get(key, 0.0) + qty

    products = []
    for item in items:
        product = {
            "codigo": item.get("item_code"),
            "udm": item.get("uom"),
            "cantidad": item.get("qty"),
            "valor_unitario": item.get("rate"),
            "valor_total": item.get("amount"),
        }
        if consumptions is not None:
            key = item.get("name")
            used = claimed.get(key, 0.0)
            mine = claimed_mine.get(key, 0.0)
            received = _num(item.get("qty"))
            free = max(0.0, received - used)
            product.update({
                "receipt_item": key,
                "receipt": item.get("parent"),
                "claimed_qty": used,
                "claimed_by_me_qty": mine,
                "claimed_by_me": mine > 0,
                "available_qty": free,
                "max_qty": free + mine,
                "selectable": bool(free > 0 or mine > 0),
            })
        products.append(product)
    return products



def _enrich_receipt_bank(document, purchase_order_number, valid_orders=None,
                         references=None, data=None, can_super_approve=False):
    """Banco de recepciones visible para la seleccion manual de la factura.

    Es un pool compartido entre TODAS las OC de la factura:
    - Estado no definitivo (o PSA visto por un superaprobador): se listan los
      recibos reclamables (no reclamados + los reclamados por esta factura)
      con checkbox.
    - Estado definitivo (o PSA visto por un usuario comun): solo se muestran
      los recibos reclamados por la factura, sin checkbox
      (hide_unselected_recibos = True oculta los no seleccionados).
    Cada fila incluye la OC (`oc`) a la que pertenece el recibo.
    """
    refs = _resolve_references(data, references)
    orders = (
        list(valid_orders) if valid_orders is not None
        else parse_purchase_orders(purchase_order_number)
    )
    invoice_number = document.get("nvfac_nume")
    definitive = is_locked_for_user(
        document.get("nvfac_esta"), is_super=can_super_approve)
    document["hide_unselected_recibos"] = definitive

    if definitive:
        consumptions = _product_consumptions(document, data)
        if consumptions is not None:
            document["banco_recepciones"] = _product_claimed_bank(
                refs, orders, consumptions)
            return
        claimed = _receipts_by_order(refs, orders, qp_invoice=invoice_number)
        document["banco_recepciones"] = [
            {
                "name": receipt.get("name"),
                "amount": receipt.get("total") or 0,
                "date": receipt.get("posting_date"),
                "claimed_by_me": True,
                "selectable": False,
                "oc": receipt.get("oc"),
            }
            for receipt in claimed
        ]
        return

    bank = _bank_for_invoice_rows(refs, orders, invoice_number)
    document["banco_recepciones"] = bank


def _bank_for_invoice_rows(refs, orders, invoice_number):
    """Banco visible de la factura (pool de todas las OC).

    Con muchas OC usa el batch del adaptador (1 consulta) si esta disponible.
    """
    many = getattr(refs, "bank_for_invoice_many", None)
    if many is not None and len(orders or []) > INLINE_OC_LIMIT:
        rows = []
        for receipt in (many(orders, invoice_number) or []):
            row = dict(receipt)
            row["oc"] = row.get("oc") or ""
            rows.append(row)
        return rows
    bank = []
    seen = set()
    for order in orders:
        for receipt in (refs.bank_for_invoice(order, invoice_number) or []):
            name = receipt.get("name")
            if name in seen:
                continue
            seen.add(name)
            row = dict(receipt)
            row["oc"] = order
            bank.append(row)
    return bank


def _enrich_receipts_detail(document, purchase_order_number, valid_orders=None,
                            references=None, data=None, include_products=True,
                            can_super_approve=False):
    """Detalle unificado por recepcion: cabecera + productos agrupados.

    En estados definitivos (o PSA para un usuario comun) se muestran solo los
    recibos reclamados por la factura (igual que el banco). En el resto se
    muestran TODAS las recepciones de las OC validas, marcando si son
    reclamables/estan tomadas por otra factura. Cada recibo lleva su OC (`oc`).
    """
    refs = _resolve_references(data, references)
    orders = (
        list(valid_orders) if valid_orders is not None
        else parse_purchase_orders(purchase_order_number)
    )
    definitive = is_locked_for_user(
        document.get("nvfac_esta"), is_super=can_super_approve)
    bank = document.get("banco_recepciones") or []
    bank_by_name = {row.get("name"): row for row in bank}

    if definitive:
        rows = list(bank)
        labels = {
            receipt.get("name"): receipt
            for receipt in _receipts_by_order(refs, orders)
        }
    else:
        rows = _receipts_by_order(refs, orders)
        labels = {row.get("name"): row for row in rows}

    if not rows:
        document["recepciones_detalle"] = []
        document["recepciones_detalle_por_oc"] = []
        return

    products_by_receipt = {}
    product_mode = document.get("bank_mode") == "product"
    if include_products:
        names = [row.get("name") for row in rows]
        items = refs.receipt_items_for(names)
        consumptions = None
        if product_mode and data is None:
            from qp_supplier_front.infrastructure.adapters import (
                receipt_consumption_adapter,
            )
            consumptions = receipt_consumption_adapter.get_consumptions(
                receipt_items=[item.get("name") for item in items],
            )
        products = build_receipt_products(
            items,
            consumptions=consumptions,
            invoice_number=document.get("nvfac_nume"),
        )
        for item, product in zip(items, products):
            if definitive and product_mode:
                # Vista definitiva: solo lo que esta factura consumio de cada
                # linea y sin controles editables (el recibo puede estar
                # compartido con otras facturas).
                if not product.get("claimed_by_me_qty"):
                    continue
                product["selectable"] = False
                product["max_qty"] = product.get("claimed_by_me_qty") or 0
            products_by_receipt.setdefault(item.get("parent"), []).append(product)

    detail = []
    for row in rows:
        name = row.get("name")
        receipt = labels.get(name) or {}
        bank_row = bank_by_name.get(name) or {}
        detail.append({
            "name": name,
            "etiqueta": receipt.get("supplier_delivery_note") or name,
            "fecha": row.get("date") or receipt.get("posting_date"),
            "monto": (row.get("amount") if row.get("amount") is not None
                      else receipt.get("total")) or 0,
            "claimed_by_me": bank_row.get("claimed_by_me", False),
            "selectable": bank_row.get("selectable", False),
            "oc": row.get("oc") or receipt.get("oc") or "",
            "productos": products_by_receipt.get(name, []),
        })

    document["recepciones_detalle"] = detail
    document["recepciones_detalle_por_oc"] = [
        {
            "numero": order,
            "recibos": [row for row in detail if row.get("oc") == order],
        }
        for order in orders
    ]


@automatic_timeline
def _update_status_if_fully_paid(document, data=None, references=None,
                                 purchase_orders=None, margin_epsilon=None):
    """Marca en "V" una factura cubierta por una combinacion exacta de
    recepciones no consumidas (banco). Lee el banco via el adaptador de
    referencias (in-memory en simulacion, frappe en real) y respeta los
    estados definitivos/en proceso. El banco es un pool de TODAS las OC.

    En banco por producto NO aplica: el vinculo factura->recibo vive en los
    consumos por linea (una linea puede repartirse entre facturas), no en
    `Purchase Receipt.qp_invoice`, asi que el banco por monto veria todos los
    recibos como libres. La promocion a "V" en modo producto la hace
    `promote_eligible_to_v` con la asignacion por producto.
    """
    if document.get("bank_mode") == "product":
        return
    refs = _resolve_references(data, references)

    from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
        DEFAULT_EPSILON,
        solve_receipt_bank,
    )

    document_total = document.get("nvfac_stot") or 0
    orders = (
        list(purchase_orders) if purchase_orders is not None
        else parse_purchase_orders(document.get("nvfac_orde"))
    )

    if document.get("nvfac_esta") in ("A", "R", "V", "PSA", "BCC", "PA", "PR", "FE"):
        return

    if not orders:
        return

    if len(orders) > INLINE_OC_LIMIT:
        # El adaptador resuelve varias OC en una sola consulta cuando recibe
        # el listado completo (real: "oc IN (...)").
        bank = list(refs.receipt_bank_for(", ".join(orders)) or [])
    else:
        bank = []
        seen = set()
        for order in orders:
            for receipt in (refs.receipt_bank_for(order) or []):
                name = receipt.get("name")
                if name in seen:
                    continue
                seen.add(name)
                bank.append(receipt)

    # Seleccion manual en curso: la factura queda a la espera de que el
    # usuario complete y aplique; el flujo automatico no la promueve a "V".
    if any(
        receipt.get("qp_invoice") == document.get("nvfac_nume")
        for receipt in (bank or [])
    ):
        return

    if solve_receipt_bank(
            document_total, bank, DEFAULT_EPSILON,
            fallback_epsilon=margin_epsilon) is None:
        return

    if data is None:
        from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
            RealTimelineAdapter,
        )
        RealTimelineAdapter().set_state(document.get("name"), "V")
        _enqueue_auto_approve(document.get("name"))
    else:
        data.timeline.set_state(document.get("name"), "V")
    document["nvfac_esta"] = "V"


def _enqueue_auto_approve(document_name):
    if not document_name:
        return
    import frappe
    from qp_supplier_front.resources.documenteme.auto_approve import (
        is_auto_approve_enabled,
    )

    try:
        if not is_auto_approve_enabled():
            return
    except Exception:
        return

    key = "documenteme_auto_approve_promoted:{0}".format(document_name)
    try:
        if frappe.cache().get_value(key):
            return
        frappe.cache().set_value(key, 1, expires_in_sec=60)
    except Exception:
        pass

    try:
        frappe.enqueue(
            "qp_supplier_front.resources.documenteme.auto_approve.auto_approve_now",
            queue="long",
            timeout=14400,
            job_name="auto approve promoted invoice",
            enqueue_after_commit=True,
            doc_names=[document_name],
        )
    except Exception:
        frappe.log_error(
            frappe.get_traceback(),
            "documenteme auto approve promoted",
        )
