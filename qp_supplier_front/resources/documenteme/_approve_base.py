# -*- coding: utf-8 -*-
"""
_approve_base.py (documenteme)
==============================
Cablea el nucleo puro de aprobacion (uses_cases/documenteme/approve) con
implementaciones Frappe. Es el equivalente de _reject_base.py para el
rechazo y sirve a los flujos manual (resources/documenteme/approve.py) y
automatico (resources/documenteme/auto_approve.py).
"""

import frappe
from frappe import parse_json

from qp_supplier_front.constant.endpoint import CREATE_PURCHASE_NC
from qp_supplier_front.infrastructure.adapters.documenteme_http_adapter import (
    get_receipt_bank as _adapter_get_receipt_bank,
    get_receipt_total as _adapter_get_receipt_total,
)
from qp_supplier_front.resources.documenteme._alerts import (
    insert_alert,
    resolve_open_alerts,
)
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.documenteme.auto_reject import (
    get_supplier_rule as _get_supplier_rule,
    resolve_rule as _resolve_rule,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.role_resolver import has_allowed_role
from qp_supplier_front.uses_cases.documenteme.approve import (
    ANALYSIS_STATES,
    GP_TIPO_ENVIO,
    GP_TIPO_NC,
    GP_TIPO_NC_5,
    apply_invoice_unit_prices,
    approve_documents,
    collect_registrable_violations,
    collect_selection_violations,
    invoice_matches_lines,
    make_invoice_builder,
    resolve_endpoint_code,
    resolve_nc_tipo_for_doc,
)
from qp_supplier_front.uses_cases.documenteme.conversion import (
    is_cash_invoice,
    is_credit_note,
)
from qp_supplier_front.uses_cases.documenteme.credit_note_bc import (
    build_receipt_lines,
)
from qp_supplier_front.uses_cases.documenteme.home_delivery import (
    HOME_DELIVERY_COMMENT,
    build_home_delivery_line,
    find_delivery_type,
    get_delivery_comment,
    resolve_delivery,
)
from qp_supplier_front.uses_cases.documenteme.no_purchase_order import (
    STATE_PENDING_PURCHASE_ORDER,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    unconsumed_receipts,
)
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    is_locked_for_user,
)
from qp_supplier_front.uses_cases.documenteme.super_approval import (
    STATE_SUPER_APPROVAL,
    is_super_approver,
    normalize_rows,
)

ALLOWED_ROLES = {"Administrador Documenteme", "Administrador Sede Documenteme"}


def _has_permission(user_roles):
    return has_allowed_role(user_roles, ALLOWED_ROLES)


def _documenteme_margin_resolver(components=None):
    """Resolver del margen configurable (documenteme) para este runtime."""
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )

    comp = components or runtime.resolve()
    return ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME,
        data=comp.get("data"),
        frappe_module=frappe,
    )


def _session_user():
    try:
        return frappe.session.user
    except Exception:
        return None


def _make_now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# =========================================================================
# Callbacks de infraestructura
# =========================================================================
def get_docs(doc_names):
    return frappe.get_all(
        "qp_SP_DocumentDetail",
        filters={"name": ["in", list(doc_names)]},
        fields=[
            "name",
            "nvfac_nume",
            "nvpro_ndoc",
            "nvfac_fech",
            "nvfac_cufe",
            "nvtip_docu",
            "nvfac_fpag",
            "nvfac_orde",
            "nvfac_rece",
            "nvfac_totp",
            "nvfac_esta",
            "nvfac_ueve",
            "nvfac_conv",
            "nvmon_codi",
            "nvfac_stot",
            "nvfac_viva",
            "nvpro_nomb",
            "document_sync_line",
            "qp_ref_invoice",
            "qp_ref_date_start",
            "qp_ref_date_end",
        ],
    )


def get_delivery_type(doc, data=None):
    """Tipo de delivery configurado que coincide con la OC (o None)."""
    from qp_supplier_front.infrastructure.adapters.delivery_source import (
        resolve_delivery_source,
    )

    source = resolve_delivery_source(data=data, frappe_module=frappe)
    return find_delivery_type(
        (doc or {}).get("nvfac_orde"), source.delivery_types()
    )


def get_delivery_context(doc, data=None):
    """Contexto de delivery de la factura (o None si no es delivery).

    Detecta el tipo por los codigos configurados en qp_SP_DeliveryType y
    resuelve el producto con la jerarquia proveedor -> qp_SP_MasterSetup.
    Con data (facade) lee de memoria; sin data, de frappe.
    """
    from qp_supplier_front.infrastructure.adapters.delivery_source import (
        resolve_delivery_source,
    )

    source = resolve_delivery_source(data=data, frappe_module=frappe)
    tax_id = (doc or {}).get("nvpro_ndoc")
    supplier = (
        get_supplier_by_tax_id(tax_id)
        if data is None
        else data.references.supplier_by_tax_id(tax_id)
    )
    return resolve_delivery(
        doc,
        source.delivery_types(),
        source.supplier_items(supplier),
        source.master_items(),
    )


def make_delivery_order_predicate(data=None):
    """Predicado barato: la OC coincide con algun codigo de delivery.

    Carga los tipos UNA vez; se usa en validaciones y auto-rechazo, donde solo
    importa saber si la factura es de delivery (no el producto).
    """
    from qp_supplier_front.infrastructure.adapters.delivery_source import (
        resolve_delivery_source,
    )

    delivery_types = resolve_delivery_source(
        data=data, frappe_module=frappe
    ).delivery_types()

    def is_delivery_order(doc):
        return find_delivery_type(
            (doc or {}).get("nvfac_orde"), delivery_types
        ) is not None

    return is_delivery_order


def get_lines(doc):
    """Resuelve las lineas que alimentan el payload BC para una factura.

    Retorna (lines, error):
    - lines: lista de dicts {item_code, qty, rate, idx, receiving_no, order_no}.
    - error: mensaje si la factura no puede generar lineas (vacio si ok).

    Fuente de lineas (los productos ya NO requieren homologacion en BC):
    - Delivery (`nvfac_orde` contiene el code de un qp_SP_DeliveryType): UNA
      linea con el producto configurado en el proveedor o, en su defecto, en
      qp_SP_MasterSetup; se acumulan cantidad y subtotal de la factura.
    - Si la OC tiene recepciones: se usan los Purchase Receipt Items (codigo
      ya BC).
    - Si no hay recepciones pero hay OC: se usan los Purchase Order Items.
    - Nota Credito (`nvtip_docu == "C"`): los productos salen de las
      recepciones/OC de la factura de compra referenciada (ver
      get_lines_bc_nc); las cantidades/precios salen del detalle de la NC.
    - Sin OC ni recepciones: error (salvo delivery).
    """
    if is_credit_note(doc.get("nvtip_docu")):
        return get_lines_bc_nc(doc)

    delivery = get_delivery_context(doc)
    if delivery is not None:
        return get_delivery_lines(doc, delivery)

    purchase_order = doc.get("nvfac_orde")
    receipt_lines = get_lines_from_receipts(purchase_order)
    if receipt_lines:
        return receipt_lines, ""

    po_lines = get_lines_from_purchase_order(purchase_order)
    if po_lines:
        return po_lines, ""

    return [], (
        "La factura no tiene orden de compra ni recepciones para enviar"
    )


def get_lines_from_receipts(purchase_order, receipt_names=None):
    """Lineas desde los Purchase Receipt Items de una o varias OC.

    `purchase_order` puede traer varias OC separadas por coma. El `order_no`
    de cada linea se deriva del `qp_supplier_oc` del recibo (no del string
    completo), para que cada linea lleve su propia OC al payload.

    Con receipt_names se restringe a SOLO esos recibos (seleccion manual del
    banco); sin el parametro conserva el comportamiento original (todos los
    recibos de las OC).
    """
    purchase_orders = parse_purchase_orders(purchase_order)
    if not purchase_orders:
        return []
    filters = {"qp_supplier_oc": purchase_orders[0]}
    if len(purchase_orders) > 1:
        filters = {"qp_supplier_oc": ["in", purchase_orders]}
    receipts = frappe.get_all(
        "Purchase Receipt",
        filters=filters,
        fields=["name", "qp_supplier_oc"],
    )
    oc_by_receipt = {
        row.get("name"): row.get("qp_supplier_oc") or ""
        for row in receipts
    }
    names = list(oc_by_receipt)
    if receipt_names is not None:
        wanted = set(receipt_names)
        names = [name for name in names if name in wanted]
    if not names:
        return []
    items = frappe.get_all(
        "Purchase Receipt Item",
        filters={"parent": ["in", names], "parenttype": "Purchase Receipt"},
        fields=["parent", "item_code", "qty", "rate", "idx", "uom"],
        order_by="parent, idx",
    )
    return [
        {
            "item_code": item.get("item_code"),
            "qty": item.get("qty"),
            "rate": item.get("rate"),
            "idx": item.get("idx") or 0,
            "uom": item.get("uom") or "",
            "receiving_no": item.get("parent") or "",
            "order_no": oc_by_receipt.get(item.get("parent")) or "",
        }
        for item in items
    ]


def get_lines_from_purchase_order(purchase_order):
    """Lineas desde los Purchase Order Items (codigo ya BC, sin homologar).

    Se usa cuando la factura tiene OC pero aun no tiene recepciones: el
    payload lleva la informacion de la OC (NoPedido) y NoRecepcion vacio.
    Con varias OC cada linea conserva la suya.
    """
    purchase_orders = parse_purchase_orders(purchase_order)
    if not purchase_orders:
        return []
    filters = {
        "parent": purchase_orders[0],
        "parenttype": "Purchase Order",
    }
    if len(purchase_orders) > 1:
        filters = {
            "parent": ["in", purchase_orders],
            "parenttype": "Purchase Order",
        }
    items = frappe.get_all(
        "Purchase Order Item",
        filters=filters,
        fields=["parent", "item_code", "qty", "rate", "idx", "uom"],
        order_by="idx",
    )
    return [
        {
            "item_code": item.get("item_code"),
            "qty": item.get("qty"),
            "rate": item.get("rate"),
            "idx": item.get("idx") or 0,
            "uom": item.get("uom") or "",
            "receiving_no": "",
            "order_no": item.get("parent") or purchase_orders[0],
        }
        for item in items
    ]


def get_nc_detail_lines(document_name):
    """Lineas del detalle de una Nota Credito (normalizadas).

    La NC trae sus propios productos/cantidades/precios; la recepcion u orden
    de cada linea (nvdet_rece/nvdet_orde) se usa para acotar el banco de la
    factura de referencia.
    """
    rows = frappe.get_all(
        "qp_SP_DetailLine",
        filters={
            "parent": document_name,
            "parenttype": "qp_SP_DocumentDetail",
        },
        fields=[
            "nvpro_codi", "nvdet_desc", "nvdet_tcan", "nvdet_valo",
            "nvdet_rece", "nvdet_orde", "idx",
        ],
        order_by="idx asc",
    )
    return [
        {
            "item_code": row.get("nvpro_codi") or "",
            "description": row.get("nvdet_desc") or "",
            "qty": row.get("nvdet_tcan") or 0,
            "rate": row.get("nvdet_valo") or 0,
            "receipt": row.get("nvdet_rece") or "",
            "order": row.get("nvdet_orde") or "",
        }
        for row in (rows or [])
    ]


def get_referenced_pi_bc(reference):
    """qp_SP_PurchaseInvoice de BC referenciada por su confirmation_id.

    Para BC la referencia guardada en qp_ref_invoice es el ``confirmation_id``
    (el numero FC... que BC devuelve al confirmar la factura), no el
    ``invoice_id`` interno (0025...). Se deja un fallback por invoice_id para
    referencias guardadas con el criterio anterior.
    """
    if not reference:
        return None
    fields = [
        "name", "invoice_id", "detail", "nvfac_nume",
        "purchase_order_id", "supplier", "qp_sync_flow",
    ]
    bc_reference = frappe.db.get_value(
        "qp_SP_PurchaseInvoiceBC",
        {"confirmation_id": reference},
        ["purchase_invoice"],
        as_dict=True,
    )
    pi_name = (bc_reference or {}).get("purchase_invoice")
    if pi_name:
        return frappe.db.get_value(
            "qp_SP_PurchaseInvoice", {"name": pi_name}, fields, as_dict=True
        )
    return frappe.db.get_value(
        "qp_SP_PurchaseInvoice", {"invoice_id": reference}, fields, as_dict=True
    )


def get_reference_bank_bc(pi):
    """Banco de productos de la factura de referencia (BC).

    Prefiere las recepciones aplicadas a la referencia (qp_invoice ==
    nvfac_nume) y, si no hay, las lineas de su orden de compra. Los productos
    ya son codigos BC (sin homologacion).
    """
    reference_number = (pi or {}).get("detail") or (pi or {}).get("nvfac_nume") or ""
    receipts = frappe.get_all(
        "Purchase Receipt",
        filters={"qp_invoice": reference_number},
        fields=["name", "qp_supplier_oc"],
    ) if reference_number else []
    if receipts:
        oc_by_receipt = {
            row.get("name"): row.get("qp_supplier_oc") or ""
            for row in receipts
        }
        items = frappe.get_all(
            "Purchase Receipt Item",
            filters={
                "parent": ["in", list(oc_by_receipt)],
                "parenttype": "Purchase Receipt",
            },
            fields=[
                "parent", "item_code", "item_name", "description", "qty",
                "rate", "idx",
            ],
            order_by="parent, idx",
        )
        return [
            {
                "item_code": item.get("item_code") or "",
                "item_name": item.get("item_name") or "",
                "description": item.get("description") or "",
                "qty": item.get("qty") or 0,
                "rate": item.get("rate") or 0,
                "receiving_no": item.get("parent") or "",
                "order_no": oc_by_receipt.get(item.get("parent")) or "",
            }
            for item in items
        ]

    purchase_order = (pi or {}).get("purchase_order_id") or ""
    if not purchase_order:
        return []
    items = frappe.get_all(
        "Purchase Order Item",
        filters={
            "parent": purchase_order,
            "parenttype": "Purchase Order",
        },
        fields=["item_code", "item_name", "description", "qty", "rate", "idx"],
        order_by="idx",
    )
    return [
        {
            "item_code": item.get("item_code") or "",
            "item_name": item.get("item_name") or "",
            "description": item.get("description") or "",
            "qty": item.get("qty") or 0,
            "rate": item.get("rate") or 0,
            "receiving_no": "",
            "order_no": purchase_order,
        }
        for item in items
    ]


def get_lines_bc_nc(doc):
    """Lineas BC de una Nota Credito (recepciones/OC de la referencia).

    Pedido de negocio: el payload usa las lineas de la recepcion de la factura
    referenciada y, si no tiene recepciones, las de su orden de compra. No se
    homologa ni se consolida por producto. Si se pidiera una linea por
    producto de la NC, usar credit_note_bc.resolve_credit_note_lines.

    Retorna (lines, error). Las notas de proveedor de servicio no usan este
    flujo en BC; sin referencia asignada (o sin referencia BC valida) la NC no
    se envia.
    """
    if is_service_supplier_doc(doc):
        return [], (
            "Las notas credito de proveedor de servicio no se envian por el "
            "flujo de BC"
        )
    reference = doc.get("qp_ref_invoice") or ""
    if not reference:
        return [], (
            "La nota credito no tiene una factura de compra de referencia "
            "asignada"
        )
    pi = get_referenced_pi_bc(reference)
    if not pi:
        return [], (
            "No se encontro la factura de compra referenciada por la nota "
            "credito"
        )
    bank = get_reference_bank_bc(pi)
    # Solicitado por negocio: lineas de la recepcion/OC de la referencia.
    # Alternativa (una linea por producto de la NC):
    #   resolve_credit_note_lines(get_nc_detail_lines(doc.get("name")), bank)
    return build_receipt_lines(bank)


def _delivery_error(delivery):
    delivery_type = (delivery or {}).get("delivery_type") or {}
    return (
        "No hay producto configurado para el tipo de delivery '{}' ({}). "
        "Configure el producto en el proveedor o en "
        "qp_SP_MasterSetup.delivery_items"
    ).format(
        delivery_type.get("title") or delivery_type.get("name") or "",
        delivery_type.get("name") or "",
    )


def get_delivery_lines(doc, delivery):
    """Linea unica de una factura de delivery (producto configurado).

    El producto se resuelve primero en el proveedor y luego en
    qp_SP_MasterSetup. Si no esta configurado o la factura no tiene lineas,
    la factura queda en error (no se envia) para que el usuario complete la
    configuracion.
    """
    from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
        get_invoice_detail_lines,
    )

    item_code = (delivery or {}).get("item_code")
    if not item_code:
        return [], _delivery_error(delivery)

    detail_lines = get_invoice_detail_lines(doc.get("name"))
    line = build_home_delivery_line(detail_lines, item_code)
    if line is None:
        delivery_type = (delivery or {}).get("delivery_type") or {}
        return [], (
            "La factura del tipo de delivery '{}' no tiene lineas de detalle "
            "para enviar"
        ).format(delivery_type.get("title") or delivery_type.get("name") or "")
    return [line], ""


def get_home_delivery_lines(doc):
    """Compatibilidad: lineas de una factura de delivery."""
    return get_delivery_lines(doc, get_delivery_context(doc))


def get_lines_for_receipts(doc, receipt_names):
    """Lineas del payload restringidas a las recepciones asignadas al doc.

    Se usa cuando la aprobacion ya resolvio la seleccion (reparto automatico
    o seleccion manual) para que el payload lleve SOLO esas recepciones y no
    todas las de la OC.
    """
    return get_lines_from_receipts(
        doc.get("nvfac_orde"), receipt_names=receipt_names
    ), ""


def _public_attachment_url(url):
    """URL absoluta y publica del adjunto (BC la consulta sin login).

    El front sube el archivo como File publico (is_private=0); aqui se
    completa el host cuando la url guardada es relativa (/files/...).
    """
    if not url:
        return ""
    if str(url).startswith("http"):
        return url
    try:
        return frappe.utils.get_url(url)
    except Exception:
        return url


def get_bc_comment_entry(doc, data=None):
    """Comentario marcado 'Enviar a BC': mensaje + URL publica del adjunto.

    El comentario se elige en el modal de conversacion (check "Enviar a BC") y
    solo puede haber uno por documento. En simulacion (data con facade) se lee
    del store de memoria via el adaptador de timeline.
    """
    from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
        RealTimelineAdapter,
    )
    adapter = data.timeline if data is not None else RealTimelineAdapter()
    entry = adapter.get_bc_comment_entry(doc.get("name")) or {}
    return {
        "message": entry.get("message") or "",
        "attachment_file_url": _public_attachment_url(
            entry.get("attachment_file_url")
        ),
    }


def get_bc_comment(doc, data=None):
    """Mensaje del comentario marcado 'Enviar a BC' del documento (o "")."""
    return get_bc_comment_entry(doc, data).get("message") or ""


def _with_bc_comment(build_invoice_fn, data=None):
    """Envuelve el builder BC inyectando el comentario marcado en el doc.

    En facturas de delivery SIEMPRE se agrega el comentario configurado en
    qp_SP_DeliveryType.description (ademas del comentario manual marcado, si
    lo hay) y se limpia el campo OC: el code de delivery es un marcador, no
    una orden de compra real.
    """
    def build(doc, lines, headquarter):
        enriched = dict(doc)
        entry = get_bc_comment_entry(doc, data)
        comment = entry.get("message") or ""
        delivery_type = get_delivery_type(doc, data)
        if delivery_type is not None:
            comment = _merge_delivery_comment(
                comment, get_delivery_comment(delivery_type)
            )
            enriched["nvfac_orde"] = ""
        enriched["qp_bc_comment"] = comment
        enriched["qp_bc_comment_url"] = entry.get("attachment_file_url") or ""
        return build_invoice_fn(enriched, lines, headquarter)
    return build


def _merge_delivery_comment(comment, delivery_comment):
    """Combina el comentario del tipo de delivery con el comentario manual."""
    delivery_comment = (delivery_comment or "").strip()
    comment = comment or ""
    if not delivery_comment:
        return comment
    if delivery_comment in comment:
        return comment
    if not comment:
        return delivery_comment
    return "{}. {}".format(delivery_comment, comment)


def _merge_home_delivery_comment(comment):
    """Compatibilidad: comentario legacy de home delivery + comentario manual."""
    return _merge_delivery_comment(comment, HOME_DELIVERY_COMMENT)


def po_exists(purchase_order):
    if not purchase_order:
        return False
    return bool(frappe.db.exists("Purchase Order", purchase_order))


def po_supplier_match(doc):
    """True si la OC de la factura existe y pertenece al mismo proveedor.

    Los Purchase Order se nombran con order_confirmation_no
    (uses_cases/purchase_order/__init__.py:set_name), por lo que el numero de
    orden puede repetirse entre proveedores. Esta validacion impide que una
    factura se apruebe/rechace contra la OC (y sus recepciones) de otro
    proveedor comparando el supplier de la OC con el nvpro_ndoc de la factura.
    """
    purchase_order = (doc or {}).get("nvfac_orde")
    if not purchase_order:
        return False
    supplier = get_supplier_by_tax_id((doc or {}).get("nvpro_ndoc"))
    if not supplier:
        return False
    return bool(frappe.db.exists(
        "Purchase Order",
        {"name": purchase_order, "supplier": supplier},
    ))


def get_headquarter(purchase_order):
    """Sede de las OC. Con varias OC solo se devuelve una sede si coinciden;
    si difieren (o no hay) se devuelve vacio para no forzar una sola sede."""
    headquarters = _dedupe([
        frappe.db.get_value("Purchase Order", order, "qp_headquarter") or ""
        for order in parse_purchase_orders(purchase_order)
    ])
    headquarters = [headquarter for headquarter in headquarters if headquarter]
    return headquarters[0] if len(headquarters) == 1 else ""


def _dedupe(items):
    unique = []
    for item in (items or []):
        if item and item not in unique:
            unique.append(item)
    return unique


def receipts_total(purchase_order):
    """Suma del total de Purchase Receipt por las OC (delega en el adapter)."""
    return _adapter_get_receipt_total(purchase_order, frappe_module=frappe)


def receipt_bank(purchase_order):
    """Banco de recepciones (name, amount, date, qp_invoice) por las OC."""
    return _adapter_get_receipt_bank(purchase_order, frappe_module=frappe)


def consume_receipts(doc, receipt_names):
    """Marca las recepciones asignadas con qp_invoice = nvfac_nume.

    UPDATE guardado para evitar doble consumo bajo concurrencia: solo se
    consumen recepciones cuyo qp_invoice sigue vacio.
    """
    if not receipt_names:
        return
    invoice_number = doc.get("nvfac_nume")
    if not invoice_number:
        return
    placeholders = ", ".join(["%s"] * len(receipt_names))
    frappe.db.sql(
        "UPDATE `tabPurchase Receipt` SET qp_invoice = %s "
        "WHERE name IN ({}) AND (qp_invoice IS NULL OR qp_invoice = '')".format(
            placeholders
        ),
        [invoice_number] + list(receipt_names),
    )


def get_supplier_by_tax_id(tax_id):
    if not tax_id:
        return None
    suppliers = frappe.get_all(
        "Supplier",
        filters={"tax_id": tax_id},
        pluck="name",
        limit=1,
    )
    if not suppliers:
        return None
    name = suppliers[0]
    if not isinstance(name, str) or not name:
        return None
    return name


def is_service_supplier(tax_id):
    """True si el proveedor de la factura tiene qp_is_service_supplier=1.

    El check manda el tipo GP 3 (CxP) con prioridad absoluta.
    """
    supplier = get_supplier_by_tax_id(tax_id)
    if not supplier:
        return False
    return bool(frappe.db.get_value(
        "Supplier", supplier, "qp_is_service_supplier"
    ))


def is_service_supplier_doc(doc):
    """Version del check para el nucleo puro: recibe el documento completo.

    El core de aprobacion (is_service_supplier_fn) recibe el dict de la
    factura, no el NIT.
    """
    return is_service_supplier((doc or {}).get("nvpro_ndoc"))


def resolve_supplier_rule(doc):
    """Regla de auto-rechazo SOLO del proveedor (sin fallback al MasterSetup).

    Para los proveedores de servicio (flujo GP) el default global de rechazo
    del MasterSetup NO aplica: solo la regla configurada en el Supplier puede
    bloquear la aprobacion automatica.
    """
    return _get_supplier_rule(doc.get("nvpro_ndoc"))


def has_receipts(purchase_order):
    """True si la OC tiene al menos una recepcion (tipo GP 1)."""
    return bool(receipt_bank(purchase_order))


def get_po_dates(purchase_order):
    """Fechas de cabecera de la OC (transaction_date, schedule_date).

    Alimenta fechaRequerida/fechaPrometida de las lineas GP (todas iguales).
    Retorna (None, None) si la OC no existe o no tiene los campos.
    """
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return None, None
    row = frappe.db.get_value(
        "Purchase Order", orders[0],
        ["transaction_date", "schedule_date"], as_dict=True,
    ) or {}
    return row.get("transaction_date"), row.get("schedule_date")


def get_po_items_for_gp(purchase_order):
    """Items de las OC con idx (noLineaRecepcion) para los productos GP."""
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return []
    filters = {"parent": orders[0], "parenttype": "Purchase Order"}
    if len(orders) > 1:
        filters = {
            "parent": ["in", orders],
            "parenttype": "Purchase Order",
        }
    items = frappe.get_all(
        "Purchase Order Item",
        filters=filters,
        fields=["parent", "item_code", "idx", "uom"],
        order_by="parent, idx",
    )
    position = {order: index for index, order in enumerate(orders)}
    return sorted(
        items,
        key=lambda item: (
            position.get(item.get("parent"), len(position)),
            item.get("idx") or 0,
        ),
    )


def resolve_gp_tipo_for_doc(doc):
    """Tipo GP del documento: 3 servicio, 1 con recepciones, 2 sin ellas."""
    from qp_supplier_front.uses_cases.documenteme.approve import (
        resolve_gp_tipo,
    )

    return resolve_gp_tipo(
        is_service_supplier(doc.get("nvpro_ndoc")),
        has_receipts(doc.get("nvfac_orde")),
    )


def _get_lines_gp_from_invoice(doc):
    """Lineas GP homogenizadas y consolidadas contra la OC (tipo 2).

    Reusa el nucleo puro consolidate_gp_lines: homogeniza nvpro_codi ->
    bc_item_code, filtra los productos que coinciden con la OC (una OC que
    puede estar parcialmente facturada) y consolida por producto (cantidad y
    monto; idx de la OC).

    Si algun producto de la factura no tiene homologacion retorna error: la
    factura NO se envia y se alerta al usuario con los codigos pendientes
    (ver mark_error). Esto aplica tambien al tipo 1, que necesita el precio
    unitario de la factura.
    """
    from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
        get_homologation_map,
        get_invoice_detail_lines,
        resolve_supplier,
    )
    from qp_supplier_front.uses_cases.documenteme.approve import (
        consolidate_gp_lines,
    )

    supplier = resolve_supplier(doc.get("nvpro_ndoc"))
    homologation_map = get_homologation_map(supplier)
    detail_lines = get_invoice_detail_lines(doc.get("name"))
    purchase_order = doc.get("nvfac_orde")
    po_items = get_po_items_for_gp(purchase_order) if purchase_order else None

    lines, missing = consolidate_gp_lines(
        detail_lines,
        homologation_map,
        oc_items=po_items,
        order_no=purchase_order or "",
    )
    if missing:
        return [], (
            "Faltan homologaciones de producto: {}"
        ).format(", ".join(sorted(set(missing))))
    if not lines:
        return [], "La factura no tiene lineas homologadas para enviar"
    return lines, ""


def get_lines_gp(doc, resolve_nc_tipo_fn=None, force=False):
    """Lineas del payload GP segun el tipo de la factura.

    - Nota Credito (nvtip_docu == "C"): el tipo (4 o 5) lo resuelve
      resolve_nc_tipo_fn(doc) -> (4, "") / (5, "") / (None, error). NC tipo 4
      no envia productos (vendorInvoiceLine vacio). NC tipo 5 se carga como el
      tipo 1 con un banco de devoluciones de la factura de referencia: las
      lineas de la NC se asignan a las lineas de recepcion/OC de la referencia
      (order/recibo de esa linea). Si la devolucion excede el banco queda en
      error (no se envia) salvo force=True (aprobacion manual confirmada).
    - Proveedor servicio (tipo 3 CxP): NO se envian productos. La peticion
      va solo con la cabecera (vendorInvoiceLine vacio) y No se valida
      homologacion ni lineas de la factura.
    - Con recepciones (tipo 1): si el total de la factura coincide con el de
      las lineas de recepcion (ver invoice_matches_lines), se envian las
      lineas de recepcion tal cual (precio de la OC/recepcion) SIN exigir
      homologacion. Si no coinciden, se envia el precio unitario de la factura
      (apply_invoice_unit_prices); si algun producto de la factura no esta
      homologado la factura NO se envia y se alerta al usuario (mismos codigos
      pendientes del tipo 2).
    - Sin recepciones (tipo 2): homogenizar y consolidar contra la OC.
    """
    if is_credit_note(doc.get("nvtip_docu")):
        if resolve_nc_tipo_fn is None:
            return [], ""
        nc_tipo, nc_error = resolve_nc_tipo_fn(doc)
        if nc_error:
            return [], nc_error
        if nc_tipo != GP_TIPO_NC_5:
            return [], ""
        return get_nc_devolution_lines(doc, force=force)

    if is_service_supplier(doc.get("nvpro_ndoc")):
        return [], ""

    purchase_order = doc.get("nvfac_orde")
    receipt_lines = get_lines_from_receipts(purchase_order)
    if receipt_lines:
        return _gp_lines_with_invoice_price(doc, receipt_lines)

    return _get_lines_gp_from_invoice(doc)


def _gp_lines_with_invoice_price(doc, receipt_lines):
    """Aplica la regla del precio GP a las lineas de recepcion (tipo 1).

    - Si el total de la factura coincide con el de las lineas de recepcion
      (invoice_matches_lines), se envian las lineas de recepcion tal cual
      (precio de la OC/recepcion) SIN exigir homologacion.
    - Si no coinciden, se envia el precio unitario de la factura; si falta
      alguna homologacion retorna error (la factura no se envia y se alerta).
    """
    if invoice_matches_lines(doc.get("nvfac_stot"), receipt_lines):
        return receipt_lines, ""
    invoice_lines, line_error = _get_lines_gp_from_invoice(doc)
    if line_error:
        return [], line_error
    return apply_invoice_unit_prices(receipt_lines, invoice_lines), ""


def get_lines_gp_for_receipts(doc, receipt_names):
    """Lineas GP restringidas a las recepciones asignadas (tipo 1, credito).

    Es la version GP de get_lines_for_receipts: usa las recepciones asignadas
    a la factura (reparto automatico/seleccion manual) y aplica la regla del
    precio GP (_gp_lines_with_invoice_price).
    """
    receipt_lines = get_lines_from_receipts(
        doc.get("nvfac_orde"), receipt_names=receipt_names
    )
    if not receipt_lines:
        return [], ""
    return _gp_lines_with_invoice_price(doc, receipt_lines)


def get_lines_for_product_allocation(doc, allocation):
    """Lineas del payload desde la asignacion por producto.

    Cada entrada de `allocation` es un tramo de recepcion
    {receipt, oc, receipt_item, item_code, qty, rate, idx, uom}. Se devuelve el
    formato que consume el builder (item_code/qty/rate/idx/receiving_no/
    order_no/uom); si la factura toma de dos recepciones, salen dos lineas con
    su propio `noRecepcion`/`noLineaRecepcion`.
    """
    lines = []
    for row in (allocation or []):
        lines.append({
            "item_code": row.get("item_code") or "",
            "qty": row.get("qty") or 0,
            "rate": row.get("rate") or 0,
            "idx": row.get("idx") or 0,
            "uom": row.get("uom") or "",
            "receiving_no": row.get("receipt") or "",
            "order_no": row.get("oc") or "",
        })
    return lines, ""


def consume_product_allocation(doc, allocation):
    """Consume las lineas asignadas a la factura.

    - Si ya habia reservas (aplicacion manual), se marcan como Consumido.
    - Si no (auto-aprobacion), se reservan y consumen en el momento.

    La reserva re-valida disponibilidad con lock para no consumir dos veces la
    misma linea.
    """
    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )

    existing = receipt_consumption_adapter.list_for_invoice(
        doc.get("name"), frappe_module=frappe)
    if existing:
        receipt_consumption_adapter.consume_lines(doc, frappe_module=frappe)
        return

    selections = [
        {"receipt_item": row.get("receipt_item"), "qty": row.get("qty")}
        for row in (allocation or [])
    ]
    result = receipt_consumption_adapter.reserve_lines(
        doc, selections, frappe_module=frappe)
    if not result.get("ok"):
        raise Exception(result.get("error") or "No se pudo consumir la asignacion")
    receipt_consumption_adapter.consume_lines(doc, frappe_module=frappe)


def get_nc_reference(doc):
    """Factura de compra referenciada por una NC (asignada por el usuario).

    Reemplaza la antigua busqueda de la referencia en el XML
    (cac:InvoiceDocumentReference): el proveedor no incluye la referencia
    cuando la factura referenciada ya fue aceptada, por lo que la NC se asigna
    manualmente en la vista (campo qp_ref_invoice = nvfac_nume de la PI).
    """
    return (doc or {}).get("qp_ref_invoice") or ""


def get_nc_reference_ctx(doc):
    """Contexto de la referencia de una NC tipo 5: (reference, pi_row).

    Retorna (reference, pi) o (None, None) si no se pudo resolver.
    """
    reference = get_nc_reference(doc)
    if not reference:
        return None, None
    pi = get_referenced_pi(reference)
    if not pi:
        return None, None
    return reference, pi


def get_devolution_bank(reference, pi):
    """Banco de lineas de la referencia: recepciones (tipo 1) u OC (tipo 2).

    Retorna (bank_lines, consumed_rows): bank_lines con qty original y
    consumed_rows lo ya devuelto para descontar. bank_lines es la lista de
    {item_code, qty, receiving_no, order_no} por linea de la referencia.
    """
    from qp_supplier_front.uses_cases.documenteme.devolution_bank import (
        build_po_bank,
        build_receipt_bank,
    )

    gp_tipo = int((pi or {}).get("gp_tipo_factura_doc") or 0)
    purchase_order = (pi or {}).get("purchase_order_id") or ""

    if gp_tipo == GP_TIPO_ENVIO:
        receipts = frappe.get_all(
            "Purchase Receipt",
            filters={"qp_invoice": reference},
            fields=["name", "qp_supplier_oc"],
        )
        if not receipts:
            return [], get_consumed_devolutions(reference, pi)
        oc_by_receipt = {
            row.get("name"): row.get("qp_supplier_oc") or ""
            for row in receipts
        }
        items = frappe.get_all(
            "Purchase Receipt Item",
            filters={"parent": ["in", list(oc_by_receipt)],
                     "parenttype": "Purchase Receipt"},
            fields=["parent", "item_code", "qty", "idx", "uom"],
            order_by="parent, idx",
        )
        bank = build_receipt_bank([
            dict(
                item,
                receiving_no=item.get("parent") or "",
                order_no=oc_by_receipt.get(item.get("parent")) or "",
            )
            for item in items
        ])
    else:
        items = frappe.get_all(
            "Purchase Order Item",
            filters={"parent": purchase_order,
                     "parenttype": "Purchase Order"},
            fields=["item_code", "qty", "idx", "uom"],
            order_by="idx",
        )
        bank = build_po_bank(items, order_no=purchase_order)

    consumed = get_consumed_devolutions(reference, pi)
    return bank, consumed


def get_consumed_devolutions(reference, pi):
    """Filas qp_SP_Devolution de la referencia (nombre de la PI)."""
    if not pi:
        return []
    return frappe.get_all(
        "qp_SP_Devolution",
        filters={"reference_invoice": pi.get("name")},
        fields=["item_code", "qty", "receiving_no", "order_no"],
    )


def persist_devolution_consumed(doc, reference, pi, assigned):
    """Registra el consumo del banco por linea (qp_SP_Devolution).

    Un fallo al registrar (p.ej. doctype sin migrar) NO debe tumbar la
    aprobacion de la factura: la creacion en GP/BC ya se persistio. Se
    loguea el error y se continua.
    """
    pi_name = (pi or {}).get("name") if isinstance(pi, dict) else pi
    if not pi_name or not assigned:
        return
    for line in (assigned or []):
        try:
            devolution = frappe.get_doc({
                "doctype": "qp_SP_Devolution",
                "reference_invoice": pi_name,
                "document_detail": doc.get("name"),
                "item_code": line.get("item_code"),
                "qty": line.get("qty") or 0,
                "receiving_no": line.get("receiving_no") or "",
                "order_no": line.get("order_no") or "",
            })
            devolution.insert(ignore_permissions=True)
        except Exception as error:
            frappe.log_error(
                message="{}: {}".format(
                    frappe.get_traceback(), str(error)
                ),
                title="Registrar devolucion qp_SP_Devolution",
            )


def get_reference_confirmation_id(pi):
    """confirmation_id de la qp_SP_PurchaseInvoiceBC de la referencia.

    En el flujo GP al crear la factura de referencia se inserta una
    qp_SP_PurchaseInvoiceBC con purchase_invoice = name de la PI. El proceso
    externo carga su confirmation_id (codigo que se usa como numero de
    recepcion para la NC tipo 5 con referencia tipo 2).
    """
    if not pi:
        return ""
    name = (pi or {}).get("name") if isinstance(pi, dict) else pi
    if not name:
        return ""
    return frappe.db.get_value(
        "qp_SP_PurchaseInvoiceBC",
        {"purchase_invoice": name},
        "confirmation_id",
    ) or ""


def get_nc_devolution_lines(doc, force=False):
    """Lineas del payload GP de una NC tipo 5 con el banco de la referencia.

    - Lineas de la NC: detail_lines homologadas (productos devueltos).
    - Banco: lineas de recepcion (tipo 1) u OC (tipo 2) de la factura de
      compra referenciada, menos lo ya devuelto (qp_SP_Devolution).
    - Asigna cada linea de la NC a una linea del banco y propaga su
      receiving_no/order_no. Si la devolucion excede el banco, la factura
      queda en error (no se envia) salvo force=True (aprobacion manual).
    - Referencia tipo 2: requiere que la factura de compra referenciada este
      confirmada (confirmation_id de su qp_SP_PurchaseInvoiceBC); si no lo
      esta, la NC no se envia (bloquea incluso con force) y muestra la alerta.
    - Anota en doc["_gp_nc_devolution"] = (reference, pi, assigned) para que
      la persistencia registre el consumo.
    """
    from qp_supplier_front.uses_cases.documenteme.devolution_bank import (
        allocate_devolution,
        apply_consumed,
        excess_message,
    )

    reference, pi = get_nc_reference_ctx(doc)
    if not reference or not pi:
        return [], (
            "No se pudo obtener la factura de compra referenciada por la "
            "nota credito"
        )

    ref_is_tipo1 = (
        int((pi or {}).get("gp_tipo_factura_doc") or 0) == GP_TIPO_ENVIO
    )
    ref_confirmation = "" if ref_is_tipo1 else get_reference_confirmation_id(pi)
    if not ref_is_tipo1 and not ref_confirmation:
        return [], (
            "La factura de compra referenciada por la nota credito no ha sido "
            "confirmada"
        )

    product_lines, line_error = _get_lines_gp_from_invoice(doc)
    if line_error:
        return [], line_error

    bank, consumed = get_devolution_bank(reference, pi)
    available = apply_consumed(bank, consumed)
    assigned, excess = allocate_devolution(product_lines, available)

    if excess and not force:
        return [], excess_message(excess)

    by_item = {}
    for line in (product_lines or []):
        by_item.setdefault(line.get("item_code"), line)

    payload_lines = []
    for line in (assigned or []):
        source = by_item.get(line.get("item_code")) or {}
        receiving_no = line.get("receiving_no") or ""
        if not ref_is_tipo1 and not receiving_no and ref_confirmation:
            receiving_no = ref_confirmation
        payload_lines.append({
            "item_code": line.get("item_code"),
            "qty": line.get("qty") or 0,
            "rate": source.get("rate") or 0,
            # noLineaRecepcion: idx de la linea de la OC/recepcion de la
            # referencia asignada (noLineaRecepcion del banco).
            "idx": line.get("idx") or source.get("idx") or 0,
            "uom": source.get("uom") or "UN",
            "receiving_no": receiving_no,
            "order_no": line.get("order_no") or "",
        })

    doc["_gp_nc_devolution"] = (reference, pi, assigned)
    return payload_lines, ""


def get_referenced_pi(reference):
    """qp_SP_PurchaseInvoice referenciada por una NC.

    La referencia asignada por el usuario es el numero de factura del
    proveedor (nvfac_nume), no el name de la PI (que es "nit:nvfac_nume"). Se
    busca por nvfac_nume, detail (donde el flujo documenteme persiste
    nvfac_nume) o name. Retorna el dict {name, purchase_order_id,
    gp_tipo_factura_doc} o None.
    """
    if not reference:
        return None
    for filters in (
        {"name": reference},
        {"nvfac_nume": reference},
        {"detail": reference},
    ):
        row = frappe.db.get_value(
            "qp_SP_PurchaseInvoice",
            filters,
            ["name", "purchase_order_id", "gp_tipo_factura_doc"],
            as_dict=True,
        )
        if row:
            return row
    return None


def get_referenced_pi_gp_tipo(reference):
    """gp_tipo_factura_doc de la qp_SP_PurchaseInvoice referenciada.

    La referencia del XML es el numero de factura del proveedor (nvfac_nume),
    no el name de la PI (que es "nit:nvfac_nume"). Se busca por nvfac_nume,
    detail (donde el flujo documenteme persiste nvfac_nume) o name.
    """
    row = get_referenced_pi(reference)
    return row.get("gp_tipo_factura_doc") if row else None


def resolve_nc_gp_tipo_doc(doc):
    """Resuelve el tipoFacturaDoc (4 o 5) de una NC contra la DB real.

    Retorna (tipo, error). Con el tipo resuelto se decide si la NC se envia
    con tipofacturadoc = 4 (referencia a una CxP tipo 3) o tipofacturadoc = 5
    (referencia a una factura tipo 1/2).

    - Proveedor de servicio: siempre tipo 4, sin necesidad de referencia.
    - NC tipo 5: la referencia es la asignada por el usuario (qp_ref_invoice);
      si no tiene referencia asignada devuelve error (estado SR, no aprobable).
    """
    if is_service_supplier_doc(doc):
        return GP_TIPO_NC, ""
    reference = get_nc_reference(doc)
    if not reference:
        return None, (
            "La nota de credito no tiene una factura de compra de "
            "referencia asignada"
        )
    return resolve_nc_tipo_for_doc(
        doc,
        get_reference_fn=lambda d: get_nc_reference(d),
        get_referenced_tipo_fn=get_referenced_pi_gp_tipo,
    )


def parse_doc_numbers(response):
    """Resultados por factura: lista de {doc_number, error} en el mismo
    orden del payload enviado a BC."""
    if not isinstance(response, dict):
        return []
    return response.get("invoices") or []


def resolve_doc_number_via_odata(doc):
    from qp_supplier_front.infrastructure.adapters.fetch_oauth_adapter import (
        fetch_invoices,
    )

    vendor = doc.get("nvpro_ndoc")
    if not vendor:
        return None
    invoice_date = str(doc.get("nvfac_fech") or "")[:10]
    param = "$filter=Vendor_No eq '{}' and Document_Type eq 'Invoice'".format(vendor)
    if invoice_date:
        param += " and Posting_Date eq {}".format(invoice_date)
    try:
        result = fetch_invoices("list_purchase_invoice", param=param)
    except Exception:
        return None
    values = result.get("value") or []
    if not values:
        return None
    return values[0].get("Document_No")


def _capture_gp_tipo(build_invoice_fn):
    """Envuelve el builder GP para anotar en el doc el tipoFacturaDoc enviado.

    El core de aprobacion pasa el mismo dict `doc` de construccion a
    persistencia: la clave transitoria "_gp_tipo_factura_doc" queda disponible
    para que persist_invoice lo guarde en la factura creada.
    Retorna la funcion build original si no puede anotar el tipo.
    """
    def build(doc, lines, headquarter):
        invoice = build_invoice_fn(doc, lines, headquarter)
        tipo = None
        if isinstance(invoice, dict):
            tipo = invoice.get("tipoFacturaDoc")
        doc["_gp_tipo_factura_doc"] = tipo
        return invoice
    return build


def _persist_gp_tipo(doc):
    """Guarda el tipoFacturaDoc anotado en el doc sobre la factura creada.

    No hace nada si el builder no anoto tipo (flujo BC o tipo no resuelto).
    """
    tipo = (doc or {}).get("_gp_tipo_factura_doc")
    name = (doc or {}).get("name")
    if tipo is None or not name:
        return
    frappe.db.set_value(
        "qp_SP_PurchaseInvoice", name, "gp_tipo_factura_doc", tipo
    )


def _persist_nc_devolution(doc):
    """Registra el consumo del banco de la NC tipo 5 (si fue asignado).

    Lee del doc la clave transitoria "_gp_nc_devolution" = (reference, pi,
    assigned) seteada por get_nc_devolution_lines durante el armado del
    payload y persiste cada linea en qp_SP_Devolution.
    """
    devolution = (doc or {}).get("_gp_nc_devolution")
    if not devolution or not isinstance(devolution, tuple) or len(devolution) != 3:
        return
    reference, pi, assigned = devolution
    persist_devolution_consumed(doc, reference, pi, assigned)


def persist_invoice(doc, doc_number, now, sync_flow="BC"):
    from qp_supplier_front.infrastructure.adapters.filter_adapter import (
        get_existing_ids,
    )
    from qp_supplier_front.infrastructure.strategies.gp.persist_adapter import (
        insert_invoices,
    )

    if not doc_number:
        doc_number = resolve_doc_number_via_odata(doc)
    if not doc_number:
        doc_number = doc.get("nvfac_nume") or doc.get("name")

    existing = get_existing_ids("qp_SP_PurchaseInvoice", "invoice_id", {doc_number})
    if doc_number in existing:
        return doc_number

    # Idempotencia por name: un reintento puede re-aprobar la misma factura
    # (o un intento previo pudo quedar a medias) con un doc_number distinto.
    # El name de la PI es fijo (name del documento); si ya existe, no insertar.
    existing_names = get_existing_ids(
        "qp_SP_PurchaseInvoice", "name", {doc.get("name")}
    )
    if doc.get("name") in existing_names:
        current_number = frappe.db.get_value(
            "qp_SP_PurchaseInvoice", doc.get("name"), "invoice_id"
        )
        if current_number:
            return doc_number
        # PI desvinculada por una reversion (invoice_id vacio): re-bindearla
        # al numero que BC devuelve en este nuevo intento.
        _rebind_reverted_invoice(doc, doc_number, now, sync_flow)
        return doc_number

    supplier = get_supplier_by_tax_id(doc.get("nvpro_ndoc"))
    invoice_date = str(doc.get("nvfac_fech") or "")[:10]

    invoice_tuple = (
        doc.get("name"),
        doc_number,
        "Abierto",
        invoice_date or None,
        now[:10],
        doc.get("nvmon_codi") or "COP",
        doc.get("nvfac_stot") or 0,
        doc.get("nvfac_viva") or 0,
        doc.get("nvfac_totp") or 0,
        supplier,
        doc.get("nvfac_nume") or "",
        doc.get("nvfac_orde") or "",
        sync_flow,
        now,
        now,
        "Administrator",
        "Administrator",
    )
    insert_invoices({doc.get("name"): invoice_tuple}, now)

    _persist_gp_tipo(doc)
    _persist_nc_devolution(doc)
    _create_purchase_invoice_bc(doc_number, doc.get("name"))
    return doc_number


def _rebind_reverted_invoice(doc, doc_number, now, sync_flow):
    """Re-bindea una PI desvinculada por una reversion al nuevo numero BC.

    Solo se usa cuando la PI existe con `invoice_id` vacio (reversion previa):
    conserva la fila (name = documento) y actualiza el numero BC y la
    referencia de confirmacion. Tambien re-liga la PIBC si el numero coincide
    con una fila desvinculada.
    """
    frappe.db.set_value(
        "qp_SP_PurchaseInvoice",
        doc.get("name"),
        {
            "invoice_id": doc_number,
            "confirmation_id": None,
            "qp_sync_flow": sync_flow,
            "registration_date": now[:10],
            "modified": now,
            "modified_by": "Administrator",
        },
    )
    _create_purchase_invoice_bc(doc_number, doc.get("name"))


def _persist_for_backend(sync_flow):
    """Envoltorio de persist_invoice con el flujo de sincronizacion fijado
    (BC o GP). Mantiene la firma (doc, doc_number, now) del core."""
    def persist(doc, doc_number, now):
        return persist_invoice(doc, doc_number, now, sync_flow=sync_flow)

    return persist


def _create_purchase_invoice_bc(doc_number, document_detail_name):
    """Inserta la referencia BC -> PurchaseInvoice para el flujo de confirmacion.

    El nuevo doctype qp_SP_PurchaseInvoiceBC usa como name el codigo que BC
    devuelve (invoice_id) y referencia al qp_SP_PurchaseInvoice. El proceso
    externo completara el confirmation_id mediante el PUT estandar de Frappe.
    """
    if not doc_number or not document_detail_name:
        return
    if frappe.db.exists("qp_SP_PurchaseInvoiceBC", doc_number):
        # Una reversion pudo dejar la fila PIBC sin link (el numero BC se
        # conserva para auditoria). Si BC reutiliza el mismo numero, re-ligar
        # en lugar de saltar la creacion.
        current_link = frappe.db.get_value(
            "qp_SP_PurchaseInvoiceBC", doc_number, "purchase_invoice"
        )
        if not current_link:
            frappe.db.set_value(
                "qp_SP_PurchaseInvoiceBC",
                doc_number,
                "purchase_invoice",
                document_detail_name,
            )
        return
    bc_doc = frappe.get_doc({
        "doctype": "qp_SP_PurchaseInvoiceBC",
        "invoice_id": doc_number,
        "purchase_invoice": document_detail_name,
    })
    bc_doc.insert(ignore_permissions=True)


def clear_document_assignment(doc):
    """Quita la asignacion de la factura aprobada (BCC).

    Al aprobarse, la factura deja de tener usuario asignado para que solo la
    vean los roles con vision total (Administrador Documenteme/Administrator).
    Es tolerante a fallos: la factura ya fue creada, un error al limpiar la
    asignacion no debe marcarla como fallida.
    """
    from qp_supplier_front.uses_cases.documenteme.assign import clear_assignment

    sync_line = doc.get("document_sync_line") or doc.get("nvfac_nume")
    if not sync_line:
        return
    try:
        if not frappe.db.exists("qp_SP_DocumentSyncLine", sync_line):
            return
        clear_assignment(
            [sync_line],
            lambda doctype, name: frappe.get_doc(doctype, name),
            lambda line: line.save(ignore_permissions=True),
        )
    except Exception:
        frappe.log_error(
            message=frappe.get_traceback(),
            title="Limpiar asignacion documenteme al aprobar",
        )


def mark_registered(doc, doc_number):
    from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
        RealTimelineAdapter,
    )
    RealTimelineAdapter(frappe_module=frappe).set_state(
        doc.get("name"), "BCC",
        extra_fields={"qp_reverted_manual_only": 0},
    )
    doc["nvfac_esta"] = "BCC"
    resolve_open_alerts(doc.get("name"))
    clear_document_assignment(doc)


def mark_error(doc, error):
    insert_alert(doc.get("name"), error, _make_now(), alert_type="ErrorUrgente")


def get_super_approvers():
    """Configuracion de superaprobadores del MasterSetup (modo real)."""
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        RealMasterSetupSource,
    )
    return RealMasterSetupSource(frappe_module=frappe).super_approvers()


def get_invoice_regions(doc):
    """Regiones de la factura segun sus OC -> sede -> region (modo real)."""
    from qp_supplier_front.services.invoice_regions import (
        resolve_invoice_regions,
    )
    return resolve_invoice_regions(doc or {})


def _assign_supervisors(doc, supervisors):
    sync_line = doc.get("document_sync_line") or doc.get("nvfac_nume")
    if not sync_line or not supervisors:
        return
    if not frappe.db.exists("qp_SP_DocumentSyncLine", sync_line):
        return
    from qp_supplier_front.resources.documenteme.auto_assign import (
        add_assignees,
    )
    add_assignees(sync_line, supervisors)


def mark_pending_super(doc, classification, requested_by, now):
    """Marca la factura "Por Autorizacion" y la asigna a los superaprobadores.

    Persiste la diferencia detectada y el usuario que intento aprobar, deja
    la transicion en el timeline y agrega a todos los superaprobadores
    elegibles como asignados de la linea de sincronizacion.
    """
    from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
        RealTimelineAdapter,
    )

    fields = {
        "qp_super_difference_amount": classification.get("difference_amount"),
        "qp_super_difference_percentage": classification.get(
            "difference_percentage"
        ),
        "qp_super_requested_by": requested_by,
    }
    name = doc.get("name")
    adapter = RealTimelineAdapter(frappe_module=frappe)
    current = frappe.db.get_value(
        "qp_SP_DocumentDetail", name, "nvfac_esta"
    )
    if current != STATE_SUPER_APPROVAL:
        adapter.set_state(
            name, STATE_SUPER_APPROVAL, extra_fields=fields,
            user=requested_by, now=now,
        )
    else:
        frappe.db.set_value("qp_SP_DocumentDetail", name, fields)

    try:
        _assign_supervisors(doc, classification.get("supervisors"))
    except Exception:
        frappe.log_error(
            message=frappe.get_traceback(),
            title="Asignar superaprobadores documenteme",
        )
    insert_alert(
        name,
        "Requiere autorizacion del super aprobador. Diferencia: monto {0}, "
        "{1}%.".format(
            classification.get("difference_amount"),
            round(classification.get("difference_percentage") or 0, 2),
        ),
        now,
        alert_type="Alerta",
    )

    doc.update(fields)
    doc["nvfac_esta"] = STATE_SUPER_APPROVAL


def mark_duplicate_registered(doc, error, now, backend="BC"):
    """Marca una factura duplicada como creada en el backend y frena el reintento.

    Al recibir "Ya existe la factura de compra..." de BC o GP, el codigo no es
    recuperable: se detiene el reintento de creacion, se fija la factura en
    "BCC" y se inserta una alerta indicando que falta el codigo del backend,
    para gestion manual. No se crea la referencia (qp_SP_PurchaseInvoice /
    qp_SP_PurchaseInvoiceBC) porque un invoice_id falso romperia el enlace de
    la confirmacion externa.
    """
    from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
        RealTimelineAdapter,
    )
    backend_label = "GP" if str(backend or "BC").strip().upper() == "GP" else "BC"
    RealTimelineAdapter(frappe_module=frappe).set_state(
        doc.get("name"), "BCC",
        extra_fields={"qp_reverted_manual_only": 0},
        backend=backend_label,
    )
    doc["nvfac_esta"] = "BCC"
    resolve_open_alerts(doc.get("name"))
    clear_document_assignment(doc)
    insert_alert(
        doc.get("name"),
        (
            "La factura ya existe en {0}; se detuvo el reintento. "
            "No se pudo obtener el codigo {0} para enlazar su confirmacion. "
            "Error: {1}".format(backend_label, error)
        ),
        now,
        alert_type="ErrorUrgente",
    )


def _mark_duplicate_for_backend(backend):
    """Envoltorio con el backend fijado para conservar la firma del core."""
    def mark(doc, error, now):
        return mark_duplicate_registered(
            doc, error, now, backend=backend
        )

    return mark


def send_purchase_invoice_request(endpoint_code, payload):
    target = (
        "qp_middleware.qp_middleware.service.purchase_invoice.credit_note."
        "create_credit_notes"
        if endpoint_code == CREATE_PURCHASE_NC
        else "qp_middleware.qp_middleware.service.purchase_invoice.sync."
        "create_purchase_invoices"
    )
    response = frappe.call(
        target,
        payload=payload,
        endpoint_code=endpoint_code,
    )
    try:
        import html

        from qp_supplier_front.services.utils import add_log

        raw_response = None
        log_response = response
        if isinstance(response, dict) and response.get("raw_response") is not None:
            raw_response = html.unescape(response.get("raw_response") or "")
            log_response = dict(response)
            log_response.pop("raw_response", None)

        add_log(
            title="Aprobacion documenteme -> BC ({})".format(endpoint_code),
            payload=payload,
            response=log_response,
            raw_response=raw_response,
        )
    except Exception:
        pass
    return response, 200


# Llaves donde GP puede devolver el numero de comprobante (se busca en orden).
# voucherNumber es la respuesta estandar del endpoint alpla.
_GP_DOC_NUMBER_KEYS = (
    "voucherNumber",
    "invoiceId",
    "invoiceNumber",
    "Document_No",
    "documentNumber",
    "docNumber",
    "noFacturaProveedor",
    "return_value",
)

# statusCode que GP/alpla devuelve cuando la creacion fue exitosa.
_GP_SUCCESS_STATUS_CODES = ("1",)

# statusCode que GP devuelve cuando el documento de la factura ya existe
# (VNDDOCNM duplicado). Se contiene como "ya registrado" igual que BC con
# "ya existe la factura de compra".
_GP_DUPLICATE_STATUS_CODES = ("996",)

_GP_NO_DOC_NUMBER_MSG = "GP no devolvio documento de la factura"
_GP_INVOICE_REJECTED_MSG = "GP rechazo la creacion de la factura (statusCode {})"


def _extract_gp_doc_number(node):
    """Numero de factura GP desde un nodo (dict o lista) o vacio si no existe."""
    if isinstance(node, dict):
        for key in _GP_DOC_NUMBER_KEYS:
            value = node.get(key)
            if value:
                return str(value).strip()
        for value in node.values():
            found = _extract_gp_doc_number(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, dict) and not item.get("error"):
                found = _extract_gp_doc_number(item)
                if found:
                    return found
            elif isinstance(item, str) and item.strip():
                return item.strip()
    return ""


def _extract_gp_error(node):
    """Mensaje de error legible desde la respuesta GP (o vacio si no hay).

    GP/alpla describe los errores en "description" (lowerCamelCase) ademas de
    las variantes ya soportadas (Description/Message/error...).
    """
    if isinstance(node, dict):
        if node.get("error"):
            return str(node.get("error"))
        for key in ("Description", "Message", "message", "description",
                    "errorInterno", "errorMessage", "error_message"):
            if node.get(key):
                return str(node.get(key))
        for value in node.values():
            found = _extract_gp_error(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _extract_gp_error(item)
            if found:
                return found
    return ""


def _extract_gp_status_code(node):
    """statusCode de la respuesta GP (string) o None si no es informativo.

    GP/alpla devuelve "1" en exito y codigos de error (996, 2005, 2061...)
    cuando la peticion falla, con HTTP 200 o 400 segun el caso. Los valores
    vacios o "0" se ignoran (no aportan clasificacion).
    """
    if not isinstance(node, dict):
        return None
    for key in ("statusCode", "StatusCode"):
        code = node.get(key)
        if code in (None, "", 0, "0"):
            continue
        return str(code)
    return None


def _gp_duplicate_message(node):
    """Mensaje de contencion cuando el documento ya existe en GP (VNDDOCNM).

    Contiene el marcador que el core reconoce como "ya registrado"
    (is_invoice_already_registered) para detener los reintentos y marcar la
    factura BCC sin numero de comprobante recuperable.
    """
    message = (
        "Ya existe la factura de compra en GP; el numero de documento del "
        "proveedor (VNDDOCNM) debe ser unico y ya fue usado. GP no devolvio "
        "el numero de comprobante."
    )
    detail = _extract_gp_error(node)
    if detail:
        message += " Error: {}".format(detail)
    return message


def _gp_invoices(doc_number, num_invoices, error=""):
    """Contrato BC con un resultado replicado a num_invoices (orden del payload)."""
    return {
        "Result": 0,
        "invoices": [
            {"doc_number": doc_number, "error": error}
            for _ in range(max(num_invoices, 1))
        ],
    }


def _gp_global_error(response, fallback):
    """Error global GP con mensaje legible (description si existe)."""
    message = _extract_gp_error(response)
    return {
        "Result": 1,
        "Description": message or fallback,
        "invoices": [],
    }


def _normalize_gp_node(node):
    """Un resultado GP individual -> {"doc_number", "error"} del contrato BC.

    - statusCode "1" (exito) con voucherNumber: doc_number con error vacio.
    - statusCode 996 (duplicado): doc_number vacio con error contencion.
    - cualquier otro statusCode: error global con la descripcion legible.
    - sin statusCode (shape legacy): se intenta extraer el numero de documento.
    """
    if not isinstance(node, dict):
        return {"doc_number": "", "error": "Resultado GP invalido"}
    status_code = _extract_gp_status_code(node)
    if status_code in _GP_DUPLICATE_STATUS_CODES:
        return {"doc_number": "", "error": _gp_duplicate_message(node)}
    if status_code in _GP_SUCCESS_STATUS_CODES:
        doc_number = _extract_gp_doc_number(node)
        if not doc_number:
            return {"doc_number": "", "error": _GP_NO_DOC_NUMBER_MSG}
        return {"doc_number": doc_number, "error": ""}
    if status_code is not None:
        return {
            "doc_number": "",
            "error": _extract_gp_error(node)
            or _GP_INVOICE_REJECTED_MSG.format(status_code),
        }
    doc_number = _extract_gp_doc_number(node)
    if not doc_number:
        return {
            "doc_number": "",
            "error": _extract_gp_error(node) or _GP_NO_DOC_NUMBER_MSG,
        }
    return {"doc_number": doc_number, "error": _extract_gp_error(node)}


def normalize_gp_response(response, status, num_invoices=1):
    """Convierte la respuesta GP al contrato BC para no tocar el core.

    Retorna {"Result": 0, "invoices": [{doc_number, error}, ...]} con un
    resultado por factura (en el mismo orden del payload) o
    {"Result": 1, "Description": ..., "invoices": []} para errores globales.

    La respuesta alpla puede tener varias formas:
    - Contrato BC (Result/invoices): se reutiliza tal cual.
    - Resultado individual (statusCode/description/voucherNumber): statusCode
      "1" con voucherNumber es exito; "996" es un documento ya existente (se
      contiene como duplicado igual que BC); cualquier otro statusCode es
      error con la descripcion legible.
    - Lista de resultados individuales (uno por factura del payload): cada
      elemento se mapea a su factura.
    [A DEFINIR] Ajustar en cuanto se tenga la spec exacta del endpoint.
    """
    if isinstance(response, dict) and response.get("Result") is not None \
            and "invoices" in response:
        return response
    if isinstance(response, dict) and response.get("Result") == 1:
        return response

    if isinstance(response, list):
        return _normalize_gp_results(response, num_invoices)

    status_code = _extract_gp_status_code(response)
    if status_code is not None:
        if status_code in _GP_SUCCESS_STATUS_CODES:
            doc_number = _extract_gp_doc_number(response)
            if not doc_number:
                return {
                    "Result": 1,
                    "Description": _GP_NO_DOC_NUMBER_MSG,
                    "invoices": [],
                }
            return _gp_invoices(doc_number, num_invoices)
        if status_code in _GP_DUPLICATE_STATUS_CODES:
            return _gp_invoices(
                "", num_invoices, error=_gp_duplicate_message(response)
            )
        return _gp_global_error(
            response, _GP_INVOICE_REJECTED_MSG.format(status_code)
        )

    if status not in (200, 201):
        return _gp_global_error(response, response or "Error en la peticion a GP")
    if not isinstance(response, dict):
        return _gp_global_error(response, response or "Respuesta invalida de GP")

    doc_number = _extract_gp_doc_number(response)
    if not doc_number:
        return _gp_global_error(response, _GP_NO_DOC_NUMBER_MSG)
    return _gp_invoices(doc_number, num_invoices, error=_extract_gp_error(response))


def _normalize_gp_results(results, num_invoices):
    """Mapea una lista de resultados GP a las facturas del payload (por indice).

    Tolerancia de longitud: si GP devuelve mas elementos que facturas se
    ignoran los sobrantes; si devuelve menos, las facturas sin resultado
    quedan con error.
    """
    results = list(results or [])
    if not results:
        return _gp_global_error(
            results, "GP devolvio una lista vacia de resultados"
        )
    invoices = []
    for idx in range(max(num_invoices, 1)):
        node = results[idx] if idx < len(results) else None
        if node is None:
            invoices.append({
                "doc_number": "",
                "error": "GP no devolvio resultado para la factura",
            })
            continue
        invoices.append(_normalize_gp_node(node))
    return {"Result": 0, "invoices": invoices}


def send_purchase_invoice_request_gp(endpoint_code, payload):
    """Envio de creacion de facturas a GP (bearer alpla).

    A diferencia de BC (que recibe el arreglo completo en el middleware), el
    endpoint GP espera UN objeto por peticion (DtoPurchasePOPM). Por eso el
    payload (lista de facturas) se envia factura a factura y cada respuesta
    se normaliza al contrato BC. El retorno combina los resultados en
    {"Result": 0, "invoices": [un resultado por factura, mismo orden]}.

    El HTTP status del retorno es 200 porque el core procesa cada resultado
    individual (aprobacion, duplicado o error) sin abortar el lote por el
    status de una peticion puntual.
    """
    from qp_authorization.use_case.bearer.authorize import send_request_status

    invoices = payload if isinstance(payload, list) else [payload or {}]
    combined = []
    for invoice in invoices:
        response, status = send_request_status(
            endpoint_code, payload=invoice
        )
        try:
            from qp_supplier_front.services.utils import add_log

            add_log(
                title="Aprobacion documenteme -> GP ({})".format(endpoint_code),
                payload=invoice,
                response=response,
            )
        except Exception:
            pass
        normalized = normalize_gp_response(
            response, status, num_invoices=1
        )
        slot = (normalized.get("invoices") or [{}])[0]
        if not slot:
            slot = {
                "doc_number": "",
                "error": normalized.get("Description")
                or "GP rechazo la factura",
            }
        combined.append(slot)
    return {"Result": 0, "invoices": combined}, 200


# =========================================================================
# Orquestacion compartida
# =========================================================================
def make_product_allocation(data, backend, cb=None,
                            is_service_supplier_fn=None,
                            resolve_supplier_rule_fn=None,
                            is_home_delivery_fn=None):
    """Devuelve la funcion de asignacion por producto, o None si no aplica.

    Aplica solo en modo real (data is None) cuando el MasterSetup configura
    `Por Producto`. La falta de homologacion la bloquea `_allocate_products`
    por factura (bloqueo + alerta).
    """
    if not _product_bank_selected(data):
        return None
    cb = cb or {}

    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )
    from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
        get_homologation_map,
        get_invoice_detail_lines,
        resolve_supplier,
    )
    from qp_supplier_front.uses_cases.documenteme.approve import (
        _allocate_products,
    )
    from qp_supplier_front.uses_cases.documenteme.product_bank import (
        homologate_invoice_lines,
    )
    from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
        DEFAULT_EPSILON,
    )

    def _invoice_lines(doc):
        supplier = resolve_supplier(doc.get("nvpro_ndoc"))
        homologation = get_homologation_map(supplier)
        detail = get_invoice_detail_lines(doc.get("name"))
        return homologate_invoice_lines(detail, homologation)

    def _available_lines(orders):
        return receipt_consumption_adapter.available_lines(", ".join(orders))

    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)

    def allocation_fn(docs):
        return _allocate_products(
            docs,
            cb.get("po_exists_fn", po_exists),
            receipt_bank_fn,
            DEFAULT_EPSILON,
            _invoice_lines,
            _available_lines,
            resolve_rule_fn=cb.get("resolve_rule_fn", _resolve_rule),
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            po_supplier_match_fn=cb.get(
                "po_supplier_match_fn", po_supplier_match),
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=(backend != "GP"),
        )

    return allocation_fn


def _product_bank_selected(data):
    """True si el MasterSetup pide banco por producto y estamos en modo real.

    En simulacion se mantiene el banco por recepcion hasta su adaptacion
    (T10). Cualquier error de lectura cae al modo por recepcion (fail-safe).
    """
    if data is not None:
        return False
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        resolve_master_setup_source,
    )
    from qp_supplier_front.uses_cases.documenteme.bank_mode import (
        is_product_bank,
    )
    try:
        source = resolve_master_setup_source(data=None, frappe_module=frappe)
        return is_product_bank(source.bank_mode())
    except Exception:
        return False


def _has_available_receipt_lines(doc):
    """True si la OC de la factura tiene lineas de recepcion aplicables.

    El banco por producto solo puede exigir "aplicar productos" cuando la OC
    tiene productos de recepcion con disponibilidad. Sin recepciones (o con
    todo el cupo consumido) no hay nada que aplicar: se degrada al aviso no
    bloqueante, igual que el banco por monto (`_no_receipts_warning`).
    """
    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )
    lines = receipt_consumption_adapter.available_lines(
        (doc or {}).get("nvfac_orde"), frappe_module=frappe)
    return any(float(line.get("available_qty") or 0) > 0 for line in lines)


MUST_APPLY_PRODUCTS_WARNING = (
    "La orden de compra {} tiene recepciones; debe aplicar en la factura los "
    "productos que la respaldan"
)


def make_manual_product_allocation(backend="BC", is_service_supplier_fn=None,
                                   is_home_delivery_fn=None):
    """Asignacion fija desde las reservas manuales por producto.

    En modo `Por Producto` la seleccion manual reserva lineas de recepcion
    (`qp_SP_ReceiptLineConsumption`); la aprobacion envia exactamente esas
    lineas, sin re-asignar. Las facturas de credito con recepciones aplicables
    y sin reservas se bloquean ("debe aplicar productos"); sin recepciones
    aplicables pasan con sus lineas normales (GP tipo 2 / BC contra la OC), y
    el resto (contado/NC/servicio/delivery) tambien pasa.
    """
    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )
    from qp_supplier_front.uses_cases.documenteme.approve import (
        _is_pure_credit,
        get_registrable_blockers,
    )

    def allocation_fn(docs):
        valid = []
        errors = []
        allocation = {}
        for doc in (docs or []):
            blocker = get_registrable_blockers(doc)
            if blocker:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": blocker,
                })
                continue
            if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
                valid.append(doc)
                continue
            segments = receipt_consumption_adapter.allocation_for_invoice(
                doc, frappe_module=frappe)
            if segments:
                allocation[doc.get("name")] = segments
                valid.append(doc)
                continue
            if _is_pure_credit(doc, is_service_supplier_fn) and (
                    not doc.get("nvfac_orde")
                    or _has_available_receipt_lines(doc)):
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": MUST_APPLY_PRODUCTS_WARNING.format(
                        _first_purchase_order(doc)),
                })
                continue
            valid.append(doc)
        return valid, errors, allocation

    return allocation_fn


def _first_purchase_order(doc):
    orders = parse_purchase_orders((doc or {}).get("nvfac_orde"))
    return orders[0] if orders else ((doc or {}).get("nvfac_orde") or "")


def _product_selection_violations(docs, is_service_supplier_fn=None,
                                  is_home_delivery_fn=None):
    """Pre-validacion en modo producto: la factura de credito debe tener
    reservas manuales (productos aplicados). Contado/NC/servicio/delivery no
    requieren seleccion."""
    from qp_supplier_front.infrastructure.adapters import (
        receipt_consumption_adapter,
    )
    from qp_supplier_front.uses_cases.documenteme.approve import (
        _is_pure_credit,
        _no_receipts_warning,
        _selection_floor_violation,
        get_registrable_blockers,
    )
    from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
        DEFAULT_EPSILON,
    )

    violations = []
    for doc in (docs or []):
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            continue
        if not _is_pure_credit(doc, is_service_supplier_fn):
            continue
        if get_registrable_blockers(doc):
            continue
        if not doc.get("nvfac_orde"):
            continue
        reserved = receipt_consumption_adapter.list_for_invoice(
            doc.get("name"), frappe_module=frappe)
        if not reserved:
            if not _has_available_receipt_lines(doc):
                # La OC no tiene recepciones aplicables (no existen o estan
                # consumidas): no hay nada que aplicar. Aviso forceable, igual
                # que el banco por monto.
                violations.append({
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "violations": [
                        _no_receipts_warning(_first_purchase_order(doc))
                    ],
                    "blocking": False,
                })
                continue
            violations.append({
                "nvfac_nume": doc.get("nvfac_nume"),
                "violations": [
                    MUST_APPLY_PRODUCTS_WARNING.format(
                        _first_purchase_order(doc))
                ],
                "blocking": True,
            })
            continue
        # Diferencia de montos: lo aplicado (cantidad x precio efectivo de la
        # factura) contra el subtotal de la factura (advertencia forceable,
        # igual que el banco por monto). El precio autoritativo es el de la
        # factura, no el del recibo reservado.
        segments = receipt_consumption_adapter.allocation_for_invoice(
            doc, frappe_module=frappe)
        selected_total = sum(
            float(row.get("qty") or 0) * float(row.get("rate") or 0)
            for row in segments)
        violation = _selection_floor_violation(
            doc.get("nvfac_nume"),
            doc.get("nvfac_stot") or 0,
            selected_total,
            DEFAULT_EPSILON,
        )
        if violation:
            violations.append(violation)
    return violations


def approve_documents_core(doc_names, send_request_fn=None, force=False,
                           selected_receipts=None, backend="BC"):
    components = runtime.resolve()
    margin_resolver = _documenteme_margin_resolver(components)
    if send_request_fn is None:
        if backend == "GP":
            send_request_fn = components.get("approve_send_gp_fn") \
                or send_purchase_invoice_request_gp
        else:
            send_request_fn = components.get("approve_send_fn") \
                or send_purchase_invoice_request
    cb = components.get("approve_callbacks") or {}
    data = components.get("data")
    super_approvers_fn = (
        components.get("super_approvers_fn")
        or cb.get("super_approvers_fn")
    )
    mark_pending_super_fn = (
        components.get("mark_pending_super_fn")
        or cb.get("mark_pending_super_fn")
    )
    get_invoice_regions_fn = (
        components.get("get_invoice_regions_fn")
        or cb.get("get_invoice_regions_fn")
    )
    if get_invoice_regions_fn is None and data is None:
        get_invoice_regions_fn = get_invoice_regions
    current_user = cb.get("current_user_fn", _session_user)()
    is_service_supplier_fn = None
    resolve_supplier_rule_fn = None
    endpoint_for_doc_fn = None
    if backend == "GP":
        # Con recepciones asignadas (tipo 1 en credito) la ruta GP tambien debe
        # aplicar la regla del precio (coincide con la OC/recepcion -> precio de
        # estas; si no, precio de la factura).
        get_lines_for_receipts_fn = (
            None if data is not None else get_lines_gp_for_receipts
        )
        get_lines_fn = cb.get("get_lines_gp_fn")
        if get_lines_fn is None:
            resolve_nc_tipo_fn = cb.get(
                "resolve_nc_tipo_fn", resolve_nc_gp_tipo_doc)
            get_lines_fn = lambda doc: get_lines_gp(
                doc, resolve_nc_tipo_fn=resolve_nc_tipo_fn, force=force)
        elif force:
            base_get_lines_fn = get_lines_fn
            get_lines_fn = lambda doc: base_get_lines_fn(doc, force=force)
        build_invoice_fn = cb.get("build_invoice_fn")
        if build_invoice_fn is None:
            build_invoice_fn = make_invoice_builder(
                "documenteme",
                backend="GP",
                resolve_tipo_fn=cb.get(
                    "resolve_gp_tipo_fn", resolve_gp_tipo_for_doc
                ),
                get_oc_dates_fn=cb.get("get_po_dates_fn", get_po_dates),
                resolve_nc_tipo_fn=cb.get(
                    "resolve_nc_tipo_fn", resolve_nc_gp_tipo_doc
                ),
            )
        build_invoice_fn = _capture_gp_tipo(build_invoice_fn)
        is_service_supplier_fn = cb.get("is_service_supplier_fn", is_service_supplier_doc)
        resolve_supplier_rule_fn = cb.get(
            "resolve_supplier_rule_fn", resolve_supplier_rule)
    else:
        get_lines_for_receipts_fn = (
            None if data is not None else get_lines_for_receipts
        )
        get_lines_fn = cb.get("get_lines_fn", get_lines)
        build_invoice_fn = cb.get("build_invoice_fn")
        if build_invoice_fn is None:
            build_invoice_fn = make_invoice_builder(
                "documenteme", no_receipt=True
            )
        build_invoice_fn = _with_bc_comment(build_invoice_fn, data)
        is_delivery_order = make_delivery_order_predicate(data)
        endpoint_for_doc_fn = lambda doc: resolve_endpoint_code(
            doc, is_delivery_order
        )
    sync_flow = "GP" if backend == "GP" else "BC"
    mark_duplicate_fn = cb.get("mark_duplicate_registered_fn")
    if mark_duplicate_fn is None:
        mark_duplicate_fn = _mark_duplicate_for_backend(sync_flow)
    persist_invoice_fn = cb.get("persist_invoice_fn")
    if persist_invoice_fn is None:
        persist_invoice_fn = _persist_for_backend(sync_flow)
    else:
        _base_persist = persist_invoice_fn

        def _persist_with_sync_flow(doc, doc_number, now):
            return _base_persist(doc, doc_number, now, sync_flow=sync_flow)

        persist_invoice_fn = _persist_with_sync_flow

    allocation_fn = None
    allocation_by_lines = False
    get_lines_for_allocation_fn = None
    consume_allocation_fn = None
    if selected_receipts is None:
        allocation_fn = make_product_allocation(
            data,
            backend,
            cb,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            is_home_delivery_fn=(
                None if backend == "GP" else is_delivery_order
            ),
        )
    elif _product_bank_selected(data):
        # Modo Por Producto: la aprobacion manual envia las reservas aplicadas
        # por el usuario (no re-asigna como el banco por monto).
        allocation_fn = make_manual_product_allocation(
            backend,
            is_service_supplier_fn=is_service_supplier_fn,
            is_home_delivery_fn=(
                None if backend == "GP"
                else make_delivery_order_predicate(data)
            ),
        )
    if allocation_fn is not None:
        allocation_by_lines = True
        get_lines_for_allocation_fn = get_lines_for_product_allocation
        consume_allocation_fn = consume_product_allocation

    result = approve_documents(
        doc_names,
        get_docs_fn=cb.get("get_docs_fn", get_docs),
        get_lines_fn=get_lines_fn,
        get_headquarter_fn=cb.get("get_headquarter_fn", get_headquarter),
        po_exists_fn=cb.get("po_exists_fn", po_exists),
        receipts_total_fn=cb.get("receipts_total_fn", receipts_total),
        receipt_bank_fn=cb.get("receipt_bank_fn", receipt_bank),
        consume_receipts_fn=cb.get("consume_receipts_fn", consume_receipts),
        send_request_fn=send_request_fn or send_purchase_invoice_request,
        parse_doc_numbers_fn=parse_doc_numbers,
        persist_invoice_fn=persist_invoice_fn,
        mark_registered_fn=cb.get("mark_registered_fn", mark_registered),
        mark_error_fn=cb.get("mark_error_fn", mark_error),
        mark_duplicate_registered_fn=mark_duplicate_fn,
        commit_fn=frappe.db.commit,
        now=_make_now(),
        force=force,
        resolve_rule_fn=cb.get("resolve_rule_fn", _resolve_rule),
        selected_receipts=selected_receipts,
        build_invoice_fn=build_invoice_fn,
        endpoint_for_doc_fn=endpoint_for_doc_fn,
        is_service_supplier_fn=is_service_supplier_fn,
        resolve_supplier_rule_fn=resolve_supplier_rule_fn,
        get_lines_for_receipts_fn=get_lines_for_receipts_fn,
        allocation_fn=allocation_fn,
        allocation_by_lines=allocation_by_lines,
        get_lines_for_allocation_fn=get_lines_for_allocation_fn,
        consume_allocation_fn=consume_allocation_fn,
        po_supplier_match_fn=cb.get("po_supplier_match_fn", po_supplier_match),
        is_home_delivery_fn=(
            None if backend == "GP" else is_delivery_order
        ),
        cash_without_po_blocks=(backend != "GP"),
        super_approvers_fn=super_approvers_fn,
        mark_pending_super_fn=mark_pending_super_fn,
        current_user=current_user,
        margin_fn=margin_resolver.epsilon_for,
        get_invoice_regions_fn=get_invoice_regions_fn,
    )

    on_batch_approved = components["on_batch_approved_fn"]
    if on_batch_approved is not None:
        on_batch_approved(result)

    return result


def run_approve_with_receipts(doc_names, selected_receipts,
                              send_request_fn=None, backend="BC"):
    """Aprueba facturas cuya seleccion manual de recibos ya fue aplicada.

    Los recibos ya estan vinculados (qp_invoice = nvfac_nume); esta funcion
    reutiliza el pipeline de aprobacion (crear en BC -> BCC) pero con el set
    explicito del usuario, sin re-runnear pack_oc_group.
    """
    result = approve_documents_core(
        doc_names,
        send_request_fn=send_request_fn,
        force=False,
        selected_receipts=selected_receipts,
        backend=backend,
    )
    frappe.db.commit()
    return result


def get_nc_devolution_excess(doc, data=None):
    """Pre-validacion del banco de una NC tipo 5 (mensaje) sin efectos.

    Calcula si la devolucion excede el banco de la factura de referencia (sin
    persistir ni anotar el doc). Usado por la pre-validacion del front, que
    SÍ puede confirmarse manualmente (force=True): el exceso es una advertencia.

    La falta de confirmation_id en la referencia NO se reporta aqui: es un
    bloqueo duro (no forceable), solo se valida al aprobar en
    get_nc_devolution_lines y deja alerta en la factura.

    Con data (facade en simulacion) delega en el espejo de memoria.
    """
    if data is not None and hasattr(data, "devolution_excess"):
        return data.devolution_excess(doc)
    from qp_supplier_front.uses_cases.documenteme.devolution_bank import (
        allocate_devolution,
        apply_consumed,
        excess_message,
    )

    reference, pi = get_nc_reference_ctx(doc)
    if not reference or not pi:
        return ""
    product_lines, line_error = _get_lines_gp_from_invoice(doc)
    if line_error:
        return ""
    bank, consumed = get_devolution_bank(reference, pi)
    available = apply_consumed(bank, consumed)
    _, excess = allocate_devolution(product_lines, available)
    return excess_message(excess)


def split_approvable(doc_names):
    """Separa la seleccion en facturas aprobables y rechazadas (a revertir).

    Una factura en estado "R" no se puede aprobar: el flujo por lote la omite
    y el front informa que primero debe revertirse. Las demas se dejan pasar
    al core para que aplique sus bloqueos habituales (BCC/PA/PR/A/FE).

    Retorna (approvable_docs, skipped): approvable_docs trae name/nvfac_nume/
    nvfac_esta para que el front pueda informar cuales se aprobaran; skipped
    incluye name/nvfac_nume/state/reason de las rechazadas.
    """
    components = runtime.resolve()
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    docs = get_docs_fn(doc_names)
    approvable = []
    skipped = []
    for doc in (docs or []):
        state = doc.get("nvfac_esta")
        if state == "R":
            skipped.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "state": state,
                "reason": "La factura esta rechazada; primero debe revertirse",
            })
            continue
        approvable.append({
            "name": doc.get("name"),
            "nvfac_nume": doc.get("nvfac_nume"),
            "nvfac_esta": state,
        })
    return approvable, skipped


def collect_document_violations(doc_names, backend="BC"):
    """Advertencias de aprobacion automatica por factura (pre-validacion).

    Sin efectos secundarios: solo lee los documentos y retorna
    [{"nvfac_nume", "violations": [...]}] para las facturas que no cumplen
    la regla OC - recepcion - montos pero aun pueden aprobarse de forma
    forzada por el usuario. Con backend GP los proveedores de servicio
    relajan OC/recepciones (solo su propia regla de rechazo aplica).

    Con backend GP ademas se reporta el exceso del banco de devoluciones de
    las NC tipo 5 (Nvtip_docu == "C" que referencia facturas tipo 1/2) para
    que el front muestre la confirmacion antes de aprobar manualmente.
    En simulacion usa el bundle de memoria (get_docs/exceso).
    """
    components = runtime.resolve()
    margin_resolver = _documenteme_margin_resolver(components)
    cb = components.get("approve_callbacks") or {}
    data = components.get("data")
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    po_exists_fn = cb.get("po_exists_fn", po_exists)
    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    is_service_supplier_fn = (
        cb.get("is_service_supplier_fn", is_service_supplier_doc)
        if backend == "GP" else None
    )
    resolve_supplier_rule_fn = (
        cb.get("resolve_supplier_rule_fn", resolve_supplier_rule)
        if backend == "GP" else None
    )
    po_supplier_match_fn = cb.get("po_supplier_match_fn", po_supplier_match)
    is_home_delivery_fn = (
        None if backend == "GP" else make_delivery_order_predicate(data)
    )
    docs = get_docs_fn(doc_names)
    violations = collect_registrable_violations(
        docs,
        po_exists_fn,
        receipt_bank_fn,
        resolve_rule_fn=_resolve_rule,
        is_service_supplier_fn=is_service_supplier_fn,
        resolve_supplier_rule_fn=resolve_supplier_rule_fn,
        skip_credit=True,
        po_supplier_match_fn=po_supplier_match_fn,
        is_home_delivery_fn=is_home_delivery_fn,
        cash_without_po_blocks=(backend != "GP"),
        margin_fn=margin_resolver.epsilon_for,
    )
    by_nume = {v.get("nvfac_nume"): v for v in violations}

    def _merge(entry):
        existing = by_nume.get(entry.get("nvfac_nume"))
        if existing is None:
            by_nume[entry.get("nvfac_nume")] = entry
            return
        for message in entry.get("violations") or []:
            if message not in existing["violations"]:
                existing["violations"].append(message)
        if entry.get("blocking"):
            existing["blocking"] = True

    if _product_bank_selected(data):
        # Banco por producto: la seleccion manual son las reservas por linea,
        # no las recepciones completas (banco por monto).
        for entry in _product_selection_violations(
            docs,
            is_service_supplier_fn=is_service_supplier_fn,
            is_home_delivery_fn=is_home_delivery_fn,
        ):
            _merge(entry)
    else:
        selection_violations = collect_selection_violations(
            docs,
            po_exists_fn,
            receipt_bank_fn,
            lambda purchase_order: _active_invoice_count(purchase_order, data),
            is_service_supplier_fn=is_service_supplier_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            margin_fn=margin_resolver.epsilon_for,
        )
        for entry in selection_violations:
            _merge(entry)

    # Una factura "Sin OC" (SO) puede rechazarse pero nunca aprobarse sin OC:
    # se reporta como bloqueo duro para que el front no intente la aprobacion
    # (el nucleo tambien la bloquea por estado no registrable).
    for doc in (docs or []):
        if doc.get("nvfac_esta") != STATE_PENDING_PURCHASE_ORDER:
            continue
        _merge({
            "nvfac_nume": doc.get("nvfac_nume"),
            "violations": [
                "La factura no tiene orden de compra y no se puede aprobar"
            ],
            "blocking": True,
        })

    if backend != "GP":
        return list(by_nume.values())

    for doc in (docs or []):
        if not is_credit_note(doc.get("nvtip_docu")):
            continue
        excess = get_nc_devolution_excess(doc, data=data)
        if not excess:
            continue
        entry = by_nume.setdefault(
            doc.get("nvfac_nume"),
            {"nvfac_nume": doc.get("nvfac_nume"), "violations": []},
        )
        if excess not in entry["violations"]:
            entry["violations"].append(excess)
    return list(by_nume.values())


def collect_invoice_types(doc_names, backend="BC"):
    """TipoFacturaDoc que se enviara por factura (aviso pre-aprobacion, GP).

    Sin efectos secundarios. Reutiliza las mismas funciones que el envio real
    (builder GP) para que la vista previa no derive del tipo efectivo:

    - Nota Credito: resolve_nc_tipo_fn(doc) -> (4|5, "") o (None, error).
    - Resto: resolve_gp_tipo_fn(doc) -> 1 (recepciones) / 2 (sin) / 3 (CxP).

    El tipo 1/2/3 no depende de la seleccion de recepciones (el banco incluye
    los recibos ya consumidos), por lo que aplicar/liberar recibos no cambia
    la descripcion mostrada.

    Solo reporta con backend GP: BC envia siempre tipoFacturaDoc "Estándar".
    Retorna [{"name", "nvfac_nume", "tipo", "label", "error"}].
    """
    if backend != "GP":
        return []

    from qp_supplier_front.uses_cases.documenteme.approve import gp_tipo_label

    components = runtime.resolve()
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    resolve_gp_tipo_fn = cb.get("resolve_gp_tipo_fn", resolve_gp_tipo_for_doc)
    resolve_nc_tipo_fn = cb.get("resolve_nc_tipo_fn", resolve_nc_gp_tipo_doc)

    entries = []
    for doc in get_docs_fn(doc_names) or []:
        tipo = None
        error = ""
        if is_credit_note(doc.get("nvtip_docu")):
            tipo, error = resolve_nc_tipo_fn(doc)
        else:
            tipo = resolve_gp_tipo_fn(doc)
        entries.append({
            "name": doc.get("name"),
            "nvfac_nume": doc.get("nvfac_nume"),
            "tipo": tipo,
            "label": gp_tipo_label(tipo),
            "error": error or "",
        })
    return entries


def _active_invoice_count(purchase_order, data=None):
    """Numero de facturas documenteme activas (E/V/T) que comparten alguna OC.

    Se usa para el caso relajado de auto-aplicacion de recepciones: las OC de
    la factura deben estar asociadas a una sola factura activa. Como una
    factura puede traer varias OC, se comparan los conjuntos de OC en Python.
    """
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return 0
    get_all = data.get_all if data is not None else frappe.get_all
    candidates = {}
    for order in orders:
        filters = {
            "nvfac_esta": ["in", list(ANALYSIS_STATES)],
            "nvfac_orde": ["like", "%{0}%".format(order)],
        }
        rows = get_all(
            "qp_SP_DocumentDetail", filters=filters,
            fields=["name", "nvfac_orde"],
        )
        for row in (rows or []):
            candidates[row.get("name")] = row
    wanted = set(orders)
    return len([
        row for row in candidates.values()
        if wanted.intersection(parse_purchase_orders(row.get("nvfac_orde")))
    ])


def _build_manual_receipt_selection(doc_names, backend="BC"):
    """Seleccion de recepciones para la aprobacion manual.

    Para cada factura de credito con OC:
    - usa las recepciones ya aplicadas/reclamadas (qp_invoice == nvfac_nume);
    - si no hay aplicadas y la OC esta en el caso relajado (una sola recepcion
      disponible y una sola factura activa), aplica automaticamente esa
      recepcion;
    - en otro caso no agrega seleccion (el core bloquea "debe aplicar").

    Los proveedores de servicio solo se omiten con backend GP (en BC se tratan
    como credito y si requieren seleccion). El contado y las notas credito
    nunca requieren seleccion.

    Retorna {doc_name: [receipt_names]}.
    """
    components = runtime.resolve()
    data = components.get("data")
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    is_service_supplier_fn = cb.get("is_service_supplier_fn", is_service_supplier_doc)
    claim_fn = components.get("claim_receipts_fn")
    is_delivery_order = make_delivery_order_predicate(data)
    current_user = (cb.get("current_user_fn") or _session_user)()
    super_approvers_fn = components.get("super_approvers_fn")
    is_super = False
    if super_approvers_fn is not None:
        try:
            is_super = is_super_approver(
                normalize_rows(super_approvers_fn() or []), current_user)
        except Exception:
            is_super = False

    selection = {}
    for doc in get_docs_fn(doc_names):
        if is_delivery_order(doc):
            continue
        if is_credit_note(doc.get("nvtip_docu")):
            continue
        if is_cash_invoice(doc.get("nvfac_conv")):
            continue
        if backend == "GP" and is_service_supplier_fn(doc):
            continue
        purchase_order = doc.get("nvfac_orde")
        if not purchase_order:
            continue
        bank = receipt_bank_fn(purchase_order) or []
        applied = [
            receipt.get("name") for receipt in bank
            if receipt.get("qp_invoice") == doc.get("nvfac_nume")
        ]
        if applied:
            selection[doc.get("name")] = applied
            continue
        # En PSA el usuario comun no puede editar recibos; solo el
        # superaprobador conserva la auto-aplicacion relajada.
        if is_locked_for_user(doc.get("nvfac_esta"), is_super=is_super):
            continue
        available = unconsumed_receipts(bank)
        if len(available) != 1:
            continue
        if _active_invoice_count(purchase_order, data) != 1:
            continue
        receipt_name = available[0].get("name")
        if claim_fn is not None:
            claim_fn(doc, [receipt_name])
        selection[doc.get("name")] = [receipt_name]
    return selection


def run_approve(doc_names_raw, send_request_fn=None, force=False, backend="BC"):
    """Flujo manual: valida permisos y aprueba el lote seleccionado.

    La aprobacion manual de facturas de credito con OC que tiene recepciones
    exige que el usuario haya aplicado las recepciones que respaldan la
    factura (o que aplique el caso relajado una sola recepcion / una sola
    factura activa, que se aplica automaticamente). Con force=True (el usuario
    confirmo las violaciones en el front) se omiten las advertencias de
    OC - recepcion - montos (incluida la seleccion parcial por debajo del
    total); los bloqueos duros (estados definitivos/en proceso, no aplicar
    recepciones, seleccion que excede) siguen bloqueando.

    backend ("BC" o "GP") selecciona el origen de la creacion de factura
    (builder, envio y persistencia).
    """
    doc_names = parse_json(doc_names_raw)

    if not _has_permission(frappe.get_roles()):
        response(403, "No tiene permisos para aprobar facturas")
        return

    approvable_docs, skipped = split_approvable(doc_names)
    approvable = [doc.get("name") for doc in approvable_docs]
    if not approvable:
        response(
            400,
            "Ninguna de las facturas seleccionadas se puede aprobar; las "
            "rechazadas deben revertirse primero",
            {"skipped": skipped},
        )
        return

    if _product_bank_selected(None):
        # En modo Por Producto la seleccion ya esta en las reservas por linea;
        # no se reclaman recepciones completas (banco por monto).
        selected_receipts = {}
    else:
        selected_receipts = _build_manual_receipt_selection(
            approvable, backend=backend)

    result = approve_documents_core(
        approvable,
        send_request_fn=send_request_fn,
        force=force,
        selected_receipts=selected_receipts,
        backend=backend,
    )
    result["skipped"] = skipped
    frappe.db.commit()

    errors = result.get("errors") or []

    for err in errors:
        frappe.log_error(
            message="Factura {}: {}".format(
                err.get("nvfac_nume"), err.get("error")
            ),
            title="Aprobar documenteme - error",
        )

    result["backend"] = backend

    if errors:
        detail = ", ".join(
            "{}: {}".format(err.get("nvfac_nume"), err.get("error"))
            for err in errors
        )
        response(500, "Error al aprobar: {}".format(detail), result)
        return

    pending_super = result.get("pending_super") or []
    if pending_super:
        approved = result.get("approved") or []
        if approved:
            message = (
                "Factura(s) aprobada(s). {} pendiente(s) de autorización del "
                "super aprobador.".format(len(pending_super))
            )
        else:
            difference = pending_super[0].get("difference_amount") or 0
            message = (
                "Documento está preparado. Pero requiere aprobación del "
                "administrador debido a una diferencia de {}.".format(
                    frappe.utils.fmt_money(difference)
                )
            )
        response(200, message, result)
        return

    response(200, "Factura(s) aprobada(s) correctamente", result)
