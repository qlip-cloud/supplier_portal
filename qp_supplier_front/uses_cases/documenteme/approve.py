# -*- coding: utf-8 -*-
"""
approve.py (documenteme)
========================
Nucleo puro de la aprobacion (registro en BC) de facturas documenteme.
No tiene imports a Frappe. Todas las dependencias de infraestructura
(DB, API, persistencia) son inyectadas como callbacks.

Modelo de estados (tabla de estatus actual):
- "E": En Validación.
- "V": Analisis / no definitivo (Nvfac_ueve != 031/033).
- "A": Aprobado (final, tras notificar 033 a documenteme).
- "R": Rechazado (final).
- "BCC": Creada en BC (tras crear la factura en BC, esperando confirmacion).
- "PA": En proceso de Aprobacion en documenteme.
- "PR": En proceso de Rechazo en documenteme.
- "PSA": Por Autorizacion (diferencia factura/recepciones que solo puede
  aprobar un superaprobador configurado).
- Analisis: toda factura no definitiva que cumpla la regla
  factura - orden - recepcion y la suma de montos pasa a estado "V".
- Creacion en BC: las facturas en "V" se envian a BC (en lote, un solo payload
  con array) y pasan a estado "BCC". La aprobacion final ("A") se alcanza
  cuando el servicio de confirmacion guarda el confirmation_id y se notifica
  la secuencia 030 -> 032 -> 033 a documenteme.

Sirve tanto para la aprobacion manual (recurso approve) como para la
automatica (recurso auto_approve), replicando el patron del rechazo.
"""

from qp_supplier_front.constant.endpoint import (
    CREATE_PURCHASE_NORECEIPT,
    CREATE_PURCHASE_ORDER,
)
from qp_supplier_front.uses_cases.documenteme.auto_reject import (
    RULE_NO_ACTION,
    has_po_match,
    has_receipt_match,
    should_auto_reject,
)
from qp_supplier_front.uses_cases.documenteme.conversion import (
    is_cash_invoice,
    is_credit_note,
)
from qp_supplier_front.uses_cases.documenteme.item_codes import (
    normalize_homologation_map,
    normalize_item_code,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    header_purchase_order,
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
    MAX_INVOICES_PER_OC_GROUP,
    MAX_MATCHES_PER_INVOICE,
    pack_oc_group,
    solve_receipt_bank,
    unconsumed_receipts,
)
from qp_supplier_front.uses_cases.documenteme.product_bank import (
    REASON_PRICE_MISMATCH,
    REASON_QTY_SHORTFALL,
    invoice_line_qty_rate,
    pack_invoices as pack_product_invoices,
)
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    classify_selection,
    sum_selected,
    validate_apply,
)
from qp_supplier_front.uses_cases.documenteme.super_approval import (
    STATE_SUPER_APPROVAL,
    classify as classify_super_approval,
    is_super_approver,
    normalize_rows,
)

FINAL_STATES = ("A", "R")

ANALYSIS_STATES = ("E", "V", "T")

# Punto de facturacion BC segun el flujo de origen. Documenteme usa el
# estandar; el flujo de cuentas de cobro (collection) genera "DS SOPORTE".
PUNTO_FACTURACION_BY_ORIGIN = {
    "documenteme": "estandar",
    "collection": "DS SOPORTE",
}

# Marcador que BC devuelve cuando la factura del proveedor ya existe en BC.
# El numero que menciona el mensaje es el NoFacturaProveedor (no el codigo
# BC); al llegar este error el codigo BC no es recuperable y no se debe
# reintentar la creacion.
ALREADY_REGISTERED_MARK = "ya existe la factura"


def _no_order_warning():
    return "La factura no tiene orden de compra"


def _order_not_exists_warning(purchase_order):
    return "La orden de compra {} no existe".format(purchase_order)


def _po_found(doc, po_exists_fn, po_supplier_match_fn=None):
    """True si existe la OC de la factura y es del mismo proveedor.

    po_supplier_match_fn (si viene) ya resuelve la OC por numero + proveedor:
    una OC de otro proveedor no se encuentra (misma ruta que una OC
    inexistente). Sin el callback se conserva la comprobacion por numero.
    """
    purchase_orders = parse_purchase_orders(doc.get("nvfac_orde"))
    if not purchase_orders:
        return False
    if po_supplier_match_fn is not None:
        return any(
            _order_is_valid(doc, order, po_exists_fn, po_supplier_match_fn)
            for order in purchase_orders
        )
    if po_exists_fn is None:
        return True
    return any(po_exists_fn(order) for order in purchase_orders)


def _no_receipts_warning(purchase_order):
    return "No se encontraron recepciones para la orden de compra {}".format(
        purchase_order
    )


def _no_match_warning(invoice_total):
    return (
        "No existe una combinación de recepciones que coincida con el total "
        "de la factura ({})".format(invoice_total)
    )


def _must_select_warning(purchase_order):
    return (
        "La orden de compra {} tiene recepciones; debe seleccionar y aplicar "
        "en la factura las recepciones que la respaldan".format(purchase_order)
    )


def _selection_exceeds_warning(invoice_total, selected_total):
    return (
        "El valor de las recepciones aplicadas ({}) excede el total de la "
        "factura ({}); las recepciones son indivisibles y se aplicarán "
        "completas".format(selected_total, invoice_total)
    )


def _selection_partial_warning(invoice_total, selected_total):
    return (
        "El valor de la factura ({}) excede el valor de las recepciones "
        "aplicadas ({})".format(invoice_total, selected_total)
    )


def _applied_receipts(bank, invoice_number):
    """Recibos del banco reclamados/aplicados a la factura."""
    return [
        receipt for receipt in (bank or [])
        if receipt.get("qp_invoice") == invoice_number
    ]


def _is_relaxed_auto_apply(bank, oc_invoice_count):
    """Caso relajado de auto-aplicación: una sola recepción disponible en la
    OC y la OC asociada a una sola factura activa (sin conflicto con otras
    facturas ni recepciones)."""
    available = unconsumed_receipts(bank)
    return len(available) == 1 and oc_invoice_count == 1


def is_definitive(status):
    return status in FINAL_STATES


def is_invoice_already_registered(error):
    """True si BC responde que la factura ya existe para el proveedor."""
    if not isinstance(error, str):
        return False
    return ALREADY_REGISTERED_MARK in error.lower()


def get_registrable_blockers(doc):
    """Retorna el motivo de bloqueo duro de una factura, o vacio si no aplica.

    Los bloqueos duros (estados definitivos o en proceso) no son anulables
    por el usuario: ni la aprobacion automatica ni la manual forzada pueden
    registrar facturas ya creadas en BC, en proceso o en estado final.
    """
    if is_definitive(doc.get("nvfac_esta")):
        return "La factura está en un estado definitivo"

    if doc.get("nvfac_esta") not in ANALYSIS_STATES:
        return (
            "La factura está en un estado no registrable ({})".format(
                doc.get("nvfac_esta")
            )
        )

    return ""


def _receipt_for_po_from_bank(receipt_bank_fn):
    """Callback escalar (total o None) derivado de un banco de recepciones.

    Permite reutilizar has_receipt_match (que espera un total o None) sobre
    la logica del banco: None cuando no hay recepciones no consumidas.
    """
    if receipt_bank_fn is None:
        return lambda purchase_order: None

    def receipt_for_po(purchase_order):
        banks = [
            receipt_bank_fn(order) or []
            for order in parse_purchase_orders(purchase_order)
        ]
        unconsumed = [
            receipt
            for bank in banks
            for receipt in bank
            if not receipt.get("qp_invoice")
        ]
        if not unconsumed:
            return None
        return sum(float(r.get("amount") or 0) for r in unconsumed)

    return receipt_for_po


def _get_cash_registrable_warnings(doc, po_exists_fn, receipts_total_fn, resolve_rule_fn,
                                   po_supplier_match_fn=None,
                                   cash_without_po_blocks=False):
    """Advertencias de la regla de rechazo aplicadas a una factura de CONTADO.

    Las facturas de contado no se rechazan, pero si la regla activa (proveedor
    o default de MasterSetup) exige OC/recibo y la factura no lo cumple, NO
    se aprueba automaticamente y pasa a asignacion. Con "no_action" o sin
    regla configurada, el contado se aprueba sin validar OC ni recibo.
    """
    po_match = has_po_match(doc, po_exists_fn, po_supplier_match_fn)
    if cash_without_po_blocks and not po_match:
        return [
            "La factura de contado no tiene orden de compra; queda registrada "
            "en espera de que se cargue la OC o la recepcion"
        ]

    if resolve_rule_fn is None:
        return []

    rule = resolve_rule_fn(doc)
    if not rule:
        return []

    rule_code = rule.get("rule_code")
    if not rule_code or rule_code == RULE_NO_ACTION:
        return []

    receipt_match = has_receipt_match(doc, receipts_total_fn)
    if should_auto_reject(po_match, receipt_match, rule_code):
        return [
            "La factura de contado no cumple la regla de rechazo configurada "
            "({}) y debe asignarse".format(rule_code)
        ]

    return []


def _get_service_supplier_registrable_warnings(doc, po_exists_fn, receipts_total_fn, resolve_supplier_rule_fn,
                                               po_supplier_match_fn=None):
    """Advertencias de la regla de auto-rechazo del PROVEEDOR para una
    factura de proveedor de servicio (Supplier.qp_is_service_supplier=1).

    Para los proveedores de servicio NO son obligatorias la orden de compra
    ni las recepciones: la factura puede aprobarse automaticamente sin OC ni
    recibo, sin importar el default de rechazo del MasterSetup. Solo la regla
    de auto-rechazo configurada DIRECTAMENTE en el proveedor puede bloquear
    la aprobacion automatica. Con "no_action" o sin regla en el proveedor se
    aprueba sin validar OC ni recibo.
    """
    if resolve_supplier_rule_fn is None:
        return []

    rule = resolve_supplier_rule_fn(doc)
    if not rule:
        return []

    rule_code = rule.get("rule_code")
    if not rule_code or rule_code == RULE_NO_ACTION:
        return []

    po_match = has_po_match(doc, po_exists_fn, po_supplier_match_fn)
    receipt_match = has_receipt_match(doc, receipts_total_fn)
    if should_auto_reject(po_match, receipt_match, rule_code):
        return [
            "La factura del proveedor de servicio no cumple la regla de "
            "rechazo del proveedor ({})".format(rule_code)
        ]

    return []


def _margin_epsilon(doc, margin_fn):
    """Tolerancia extendida para `doc` (o None si no aplica)."""
    if margin_fn is None:
        return None
    try:
        return margin_fn(doc)
    except Exception:
        return None


def get_registrable_warnings(doc, po_exists_fn, receipt_bank_fn, resolve_rule_fn=None,
                             is_service_supplier_fn=None, resolve_supplier_rule_fn=None,
                             epsilon=DEFAULT_EPSILON, po_supplier_match_fn=None,
                             is_home_delivery_fn=None,
                             cash_without_po_blocks=False, margin_fn=None):
    """Retorna todas las violaciones que impedirian la aprobacion automatica.

    Devuelve una lista de mensajes (una por regla incumplida) para la regla
    factura - orden - recepcion + montos. La validacion de montos se hace
    contra el banco de recepciones no consumidas: la factura solo es
    registrable si existe una combinacion exacta (epsilon) de recepciones.

    Las facturas de CONTADO relajan OC y recibos/montos salvo que la regla de
    rechazo configurada exija OC/recibo: en ese caso la violacion bloquea la
    aprobacion automatica y la factura debe asignarse.

    Las facturas de PROVEEDOR DE SERVICIO (is_service_supplier_fn verdadero,
    flujo GP) relajan OC y recibos de forma absoluta: se aprueban aunque no
    tengan OC ni recibo, sin importar el default del MasterSetup. Solo la
    regla de auto-rechazo del propio proveedor
    (resolve_supplier_rule_fn) puede bloquearlas.

    Las facturas de NOTA CREDITO (nvtip_docu == "C") NO tienen restriccion
    ni validacion: siempre se aprueban (sin OC, recibos ni montos).
    """
    if is_credit_note(doc.get("nvtip_docu")):
        return []

    if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
        return []

    if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
        return _get_service_supplier_registrable_warnings(
            doc,
            po_exists_fn,
            _receipt_for_po_from_bank(receipt_bank_fn),
            resolve_supplier_rule_fn or resolve_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
        )

    if is_cash_invoice(doc.get("nvfac_conv")):
        return _get_cash_registrable_warnings(
            doc,
            po_exists_fn,
            _receipt_for_po_from_bank(receipt_bank_fn),
            resolve_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            cash_without_po_blocks=cash_without_po_blocks,
        )

    purchase_order = doc.get("nvfac_orde")
    if not purchase_order:
        return [_no_order_warning()]

    valid_orders = _valid_purchase_orders(
        doc, po_exists_fn, po_supplier_match_fn)
    if not valid_orders:
        return [_order_not_exists_warning(purchase_order)]

    bank = _pool_receipts(receipt_bank_fn, valid_orders)
    if not unconsumed_receipts(bank):
        return [_no_receipts_warning(purchase_order)]

    invoice_total = doc.get("nvfac_stot") or 0
    if solve_receipt_bank(
            invoice_total, bank, epsilon,
            fallback_epsilon=_margin_epsilon(doc, margin_fn)) is None:
        return [_no_match_warning(invoice_total)]

    return []


def validate_registrable(doc, po_exists_fn, receipt_bank_fn, resolve_rule_fn=None,
                         is_service_supplier_fn=None, resolve_supplier_rule_fn=None,
                         epsilon=DEFAULT_EPSILON, po_supplier_match_fn=None,
                         is_home_delivery_fn=None,
                         cash_without_po_blocks=False, margin_fn=None):
    """Valida la regla factura - orden - recepcion + montos.

    Retorna (ok, error).

    - Estados definitivos o no registrables (BCC/PA/PR) siempre bloquean:
      evita reenviar facturas ya creadas en BC o en proceso.
    - Facturas de CREDITO: se exige orden de compra existente y una
      combinacion exacta de recepciones no consumidas que cubra el total de
      la factura (las facturas a credito se respaldan en recepciones).
    - Facturas de CONTADO: se relaja la validacion de OC y recibos/montos,
      salvo que la regla de rechazo activa (resolve_rule_fn) exija OC/recibo:
      en ese caso la factura debe cumplirla para aprobarse.
    - Facturas de PROVEEDOR DE SERVICIO (flujo GP): no se exigen OC ni
      recepciones sin importar el default del MasterSetup; solo la regla de
      auto-rechazo del proveedor puede bloquear la aprobacion.
    """
    blocker = get_registrable_blockers(doc)
    if blocker:
        return False, blocker

    warnings = get_registrable_warnings(
        doc, po_exists_fn, receipt_bank_fn, resolve_rule_fn=resolve_rule_fn,
        is_service_supplier_fn=is_service_supplier_fn,
        resolve_supplier_rule_fn=resolve_supplier_rule_fn,
        epsilon=epsilon,
        po_supplier_match_fn=po_supplier_match_fn,
        is_home_delivery_fn=is_home_delivery_fn,
        cash_without_po_blocks=cash_without_po_blocks,
        margin_fn=margin_fn,
    )
    first_warning = warnings[0] if warnings else ""
    if first_warning:
        return False, first_warning

    return True, ""


def _is_pure_credit(doc, is_service_supplier_fn=None):
    """True si la factura usa la regla credito (OC + recepcion exacta).

    Excluye notas credito, contado y proveedores de servicio (esas ramas
    tienen su propia logica de validacion).
    """
    if is_credit_note(doc.get("nvtip_docu")):
        return False
    if is_cash_invoice(doc.get("nvfac_conv")):
        return False
    if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
        return False
    return True


def collect_registrable_violations(docs, po_exists_fn, receipt_bank_fn, resolve_rule_fn=None,
                                   is_service_supplier_fn=None, resolve_supplier_rule_fn=None,
                                   epsilon=DEFAULT_EPSILON, skip_credit=False,
                                   po_supplier_match_fn=None,
                                   is_home_delivery_fn=None,
                                   cash_without_po_blocks=False, margin_fn=None):
    """Acumula todas las violaciones de aprobacion automatica por factura.

    Retorna una lista de dicts {"nvfac_nume", "violations": [mensaje, ...]}
    para cada factura con advertencias de la regla OC - recepcion - montos.
    Las facturas con bloqueo duro (estados definitivos/en proceso) no se
    incluyen porque no son anulables por el usuario: se mantienen fuera de
    la decision de aprobacion forzada.

    Con skip_credit=True omite las facturas de credito puras (las cubre
    collect_selection_violations con la logica de seleccion manual).
    """
    violations = []
    for doc in (docs or []):
        blocker = get_registrable_blockers(doc)
        if blocker:
            continue
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            continue
        if skip_credit and _is_pure_credit(doc, is_service_supplier_fn):
            continue
        warnings = get_registrable_warnings(
            doc, po_exists_fn, receipt_bank_fn, resolve_rule_fn=resolve_rule_fn,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            epsilon=epsilon,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=cash_without_po_blocks,
            margin_fn=margin_fn,
        )
        if warnings:
            violations.append({
                "nvfac_nume": doc.get("nvfac_nume"),
                "violations": warnings,
            })
    return violations


def collect_selection_violations(docs, po_exists_fn, receipt_bank_fn,
                                 oc_invoice_count_fn, epsilon=DEFAULT_EPSILON,
                                 is_service_supplier_fn=None,
                                 po_supplier_match_fn=None,
                                 is_home_delivery_fn=None, margin_fn=None):
    """Violaciones de la regla de SELECCION manual para facturas de credito.

    La aprobacion manual de una factura de credito con OC que tiene
    recepciones exige que el usuario haya aplicado (reclamado) las
    recepciones que la respaldan. Regras:

    - Sin recepciones aplicadas y la OC con recepciones disponibles:
      bloqueo duro ("debe seleccionar y aplicar"), salvo el caso relajado
      (una sola recepcion disponible y la OC asociada a una sola factura
      activa), donde el flujo aplica automaticamente al aprobar.
    - Con recepciones aplicadas por debajo del total: advertencia forceable
      (la factura se puede enviar confirmando).
    - Con recepciones aplicadas que exceden el total: bloqueo duro.

    Retorna [{"nvfac_nume", "violations": [...], "blocking": bool}].
    """
    violations = []
    for doc in (docs or []):
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            continue
        if not _is_pure_credit(doc, is_service_supplier_fn):
            continue
        if get_registrable_blockers(doc):
            continue
        purchase_order = doc.get("nvfac_orde")
        if not purchase_order:
            continue
        valid_orders = _valid_purchase_orders(
            doc, po_exists_fn, po_supplier_match_fn)
        if not valid_orders:
            continue
        bank = _pool_receipts(receipt_bank_fn, valid_orders)
        invoice_number = doc.get("nvfac_nume")
        invoice_total = doc.get("nvfac_stot") or 0
        applied = _applied_receipts(bank, invoice_number)
        if applied:
            selected_total = sum_selected(
                bank,
                [receipt.get("name") for receipt in applied],
                invoice_total,
            )
            violation = _selection_floor_violation(
                invoice_number, invoice_total, selected_total, epsilon,
                margin_epsilon=_margin_epsilon(doc, margin_fn),
            )
            if violation:
                violations.append(violation)
            continue
        available = unconsumed_receipts(bank)
        if not available:
            # La OC no tiene recepciones: no hay seleccion posible; advertencia
            # forceable (coincide con el comportamiento previo).
            violations.append({
                "nvfac_nume": invoice_number,
                "violations": [_no_receipts_warning(purchase_order)],
                "blocking": False,
            })
            continue
        count = oc_invoice_count_fn(purchase_order) if oc_invoice_count_fn else 0
        if _is_relaxed_auto_apply(bank, count):
            single_total = sum_selected(
                bank, [available[0].get("name")], invoice_total
            )
            violation = _selection_floor_violation(
                invoice_number, invoice_total, single_total, epsilon,
                margin_epsilon=_margin_epsilon(doc, margin_fn),
            )
            if violation:
                violations.append(violation)
            continue
        violations.append({
            "nvfac_nume": invoice_number,
            "violations": [_must_select_warning(purchase_order)],
            "blocking": True,
        })
    return violations


def _selection_floor_violation(invoice_number, invoice_total, selected_total,
                               epsilon, margin_epsilon=None):
    """Advertencia de la seleccion segun como se compara con el total.

    Tanto la seleccion por debajo (parcial) como la que excede son forceables
    (los recibos son indivisibles; el usuario confirma y se envia completo).
    Exacto -> sin violacion.
    """
    classification = classify_selection(
        invoice_total, selected_total, epsilon, margin_epsilon=margin_epsilon
    )
    if classification == "excede":
        return {
            "nvfac_nume": invoice_number,
            "violations": [
                _selection_exceeds_warning(invoice_total, selected_total)
            ],
            "blocking": False,
        }
    if classification == "parcial":
        return {
            "nvfac_nume": invoice_number,
            "violations": [
                _selection_partial_warning(invoice_total, selected_total)
            ],
            "blocking": False,
        }
    return None


def validate_registrables(docs, po_exists_fn, receipt_bank_fn, resolve_rule_fn=None,
                          is_service_supplier_fn=None, resolve_supplier_rule_fn=None,
                          epsilon=DEFAULT_EPSILON, po_supplier_match_fn=None,
                          is_home_delivery_fn=None,
                          cash_without_po_blocks=False, margin_fn=None):
    valid = []
    errors = []
    for doc in (docs or []):
        ok, error = validate_registrable(
            doc, po_exists_fn, receipt_bank_fn, resolve_rule_fn=resolve_rule_fn,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            epsilon=epsilon,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=cash_without_po_blocks,
            margin_fn=margin_fn,
        )
        if ok:
            valid.append(doc)
        else:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": error,
            })
    return valid, errors


def _to_date(value):
    if not value:
        return ""
    if isinstance(value, str):
        return value[:10]
    return value.strftime("%Y-%m-%d")


def build_bc_comment(receiving_no, comment="", attachment_url=""):
    """Mensaje de la key Comentarios del payload BC.

    Formato: ``ALERTA:Recepcion xxx:<link del adjunto>:<comentario>``. La
    palabra ALERTA solo viaja si hay comentario o adjunto. Sin ninguno de los
    dos se conserva el comportamiento original (solo ``Recepcion xxx``). Los
    segmentos vacios se mantienen para preservar la posicion del link y del
    comentario.
    """
    receiving_label = (
        "Recepcion {}".format(receiving_no) if receiving_no else ""
    )
    comment = comment or ""
    attachment_url = attachment_url or ""
    if not comment and not attachment_url:
        return receiving_label
    return ":".join(("ALERTA", receiving_label, attachment_url, comment))


def _line_recepcion_number(line, position):
    """Numero de linea de BC normalizado (nunca vacio).

    - Con recepcion: el idx del Purchase Receipt Item (numeracion BC
      10000/20000/...); puede repetirse entre recepciones distintas porque
      cada recibo numera sus propias lineas.
    - Sin recepcion (delivery, OC sin recibo, cuenta de cobro): se asigna
      (posicion + 1) * 10000, la numeracion de lineas de BC. El idx del
      documento de origen no aplica cuando no hay recepcion.
    """
    has_receipt = bool((line.get("receiving_no") or "").strip())
    if has_receipt and line.get("idx"):
        return line.get("idx")
    return (position + 1) * 10000


def _build_vendor_invoice_line(line, idx=None, comment="", attachment_url=""):
    line_number = idx if idx is not None else (line.get("idx") or "")
    return {
        "NoProducto": line.get("item_code") or "",
        "cantidad": line.get("qty") or 0,
        "Precio": line.get("rate") or 0,
        "NoLineaRecepcion": str(line_number),
        "NoRecepcion": line.get("receiving_no") or "",
        "NoPedido": line.get("order_no") or "",
        "Comentarios": build_bc_comment(
            line.get("receiving_no"), comment, attachment_url
        ),
    }


# Formato de fecha del JSON GP: fecha del documento con horas fijas en cero
# (igual al ejemplo provisto del endpoint: 2026-09-03T00:00:00).
GP_INVOICE_DATE_FORMAT = "%Y-%m-%dT00:00:00"


def _gp_datetime(value):
    """Fecha para el JSON GP en formato YYYY-MM-DDT00:00:00 (hora 0)."""
    date = _to_date(value)
    if not date:
        return ""
    return "{}T00:00:00".format(date)


# tipos del endpoint GP documenteme: 1 Envio, 2 Envio Factura, 3 CxP, 4 NC.
GP_TIPO_ENVIO = 1
GP_TIPO_ENVIO_FACTURA = 2
GP_TIPO_CXP = 3
GP_TIPO_NC = 4
GP_TIPO_NC_5 = 5


def resolve_gp_tipo(is_service_supplier, has_receipts):
    """Tipo de factura GP segun el proveedor y las recepciones.

    Prioridad definida con el negocio:
    - Proveedor de servicio (check Supplier.qp_is_service_supplier) -> 3 (CxP)
      con prioridad absoluta.
    - Con recepciones -> 1 (Envio).
    - Sin recepciones -> 2 (Envio Factura).
    Sin OC ni recepciones y proveedor no servicio cae en 2 (Envio Factura):
    las reglas de rechazo automatico deciden si la factura llega a aprobarse.
    """
    if is_service_supplier:
        return GP_TIPO_CXP
    if has_receipts:
        return GP_TIPO_ENVIO
    return GP_TIPO_ENVIO_FACTURA


# Descripcion legible del tipoFacturaDoc para el aviso previo a la aprobacion
# manual (el usuario ve la descripcion, no el codigo numerico).
GP_TIPO_LABELS = {
    GP_TIPO_ENVIO: "Envío (con recepciones)",
    GP_TIPO_ENVIO_FACTURA: "Envío Factura (sin recepciones)",
    GP_TIPO_CXP: "CxP (proveedor de servicio)",
    GP_TIPO_NC: "Nota Crédito (referencia a CxP)",
    GP_TIPO_NC_5: "Nota Crédito tipo 5 (referencia a factura 1/2)",
}


def gp_tipo_label(tipo):
    """Descripcion del tipoFacturaDoc GP ("" si no es un tipo conocido).

    Se usa en la pre-validacion para avisar que tipo de factura se enviara
    antes de la aprobacion manual.
    """
    try:
        return GP_TIPO_LABELS.get(int(tipo), "")
    except (TypeError, ValueError):
        return ""


def map_nc_gp_tipo(referenced_gp_tipo):
    """TipoFacturaDoc de una nota de credito segun el tipo de la factura de
    compra que referencia (gp_tipo_factura_doc de qp_SP_PurchaseInvoice).

    - Tipo 3 (CxP) -> 4 (NC).
    - Tipo 1/2 (Envio / Envio Factura) -> 5 (NC tipo 5).
    - Cualquier otro -> None (no mapeable).
    """
    try:
        referenced = int(referenced_gp_tipo)
    except (TypeError, ValueError):
        return None
    if referenced == GP_TIPO_CXP:
        return GP_TIPO_NC
    if referenced in (GP_TIPO_ENVIO, GP_TIPO_ENVIO_FACTURA):
        return GP_TIPO_NC_5
    return None


def resolve_nc_tipo_for_doc(doc, get_reference_fn=None, get_referenced_tipo_fn=None):
    """Resuelve el tipoFacturaDoc (4 o 5) de una nota de credito.

    La NC (`nvtip_docu == "C"`) identifica al documento que ajusta a traves
    de la referencia `<cac:InvoiceDocumentReference><cbc:ID>` de su XML. Con
    esa referencia se ubica la qp_SP_PurchaseInvoice y se lee su campo
    gp_tipo_factura_doc, que decide el tipo de la NC.

    Retorna (tipo, error):
    - tipo: 4 o 5; None si no se pudo resolver.
    - error: mensaje descriptivo cuando falta la referencia, no existe la
      factura de compra, o su tipo no es mapeable.
    """
    reference = get_reference_fn(doc) if get_reference_fn else None
    if not reference:
        return None, (
            "No se pudo obtener la referencia de factura de la nota credito"
        )
    referenced_tipo = (
        get_referenced_tipo_fn(reference) if get_referenced_tipo_fn else None
    )
    if referenced_tipo is None:
        return None, (
            "No se encontro la factura de compra {} referenciada por la "
            "nota credito".format(reference)
        )
    tipo = map_nc_gp_tipo(referenced_tipo)
    if tipo is None:
        return None, (
            "El tipo de factura de compra {} no es mapeable a una nota "
            "credito".format(referenced_tipo)
        )
    return tipo, ""


def _consolidate_gp_buckets(agg, order_no):
    """Tuplas de linea GP desde un agregado {bc_item_code: {qty, amount}}.

    Retorna lines (item_code, qty, rate=monto/cantidad, idx, uom,
    receiving_no="", order_no=order_no). El idx lo asigna el caller (match
    con la OC) via _assign_oc_idx.
    """
    lines = []
    for code, bucket in agg.items():
        qty = bucket.get("qty") or 0
        rate = (bucket.get("amount") or 0) / qty if qty else 0
        lines.append({
            "item_code": code,
            "qty": qty,
            "rate": rate,
            "idx": 0,
            "uom": "",
            "receiving_no": "",
            "order_no": order_no,
        })
    return lines


def consolidate_gp_lines(detail_lines, homologation_map, oc_items=None,
                         order_no=""):
    """Lineas GP habilitadas para envio: homogenizadas y consolidadas.

    Para el tipo 2 (Envio Factura) las lineas salen de la factura del
    proveedor (qp_SP_DetailLine) homogenizadas (nvpro_codi -> bc_item_code) y
    SOLO los productos que coinciden con la OC; la factura puede traer
    parciales (no todos los articulos ni todas las cantidades). Se consolidan
    por producto (suma de cantidad y monto; precio = monto/cantidad) y cada
    linea conserva el idx de la OC (noLineaRecepcion).

    Con oc_items=None (proveedor servicio sin OC) no se filtra por OC y las
    lineas quedan con idx 0.

    Retorna (lines, missing_codes): lines con item_code/qty/rate/idx/uom/
    receiving_no/order_no; missing_codes lista de codigos de proveedor sin
    homologacion.
    """
    oc_by_code = {}
    for item in (oc_items or []):
        code = item.get("item_code")
        if code:
            oc_by_code[code] = item

    agg = {}
    missing = []
    lookup = normalize_homologation_map(homologation_map)
    for line in (detail_lines or []):
        supplier_code = line.get("nvpro_codi")
        if not supplier_code:
            continue
        bc_code = lookup.get(normalize_item_code(supplier_code))
        if not bc_code:
            if supplier_code not in missing:
                missing.append(supplier_code)
            continue
        if oc_items is not None and bc_code not in oc_by_code:
            continue
        qty, rate = invoice_line_qty_rate(line)
        bucket = agg.setdefault(
            bc_code, {"qty": 0.0, "amount": 0.0}
        )
        bucket["qty"] += qty
        bucket["amount"] += qty * rate

    lines = _consolidate_gp_buckets(agg, order_no)
    for line in lines:
        oc_item = oc_by_code.get(line["item_code"])
        if oc_item:
            line["idx"] = int(oc_item.get("idx") or 0)
            line["uom"] = oc_item.get("uom") or ""
            line["order_no"] = oc_item.get("parent") or line.get("order_no") or ""
    return lines, missing


RECEIPT_MATCH_EPSILON = 0.01


def _as_float(value):
    """Convierte a float de forma tolerante (None/''/no numerico -> 0.0)."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def invoice_matches_lines(invoice_total, lines, epsilon=RECEIPT_MATCH_EPSILON):
    """True si el total de la factura coincide con el de las lineas de la
    OC/recepcion (dentro de epsilon).

    El total de las lineas es la suma de cantidad * precio unitario
    (qty * rate). Se usa para decidir si se puede enviar el precio de la
    OC/recepcion tal cual (factura y recepcion/OC coinciden) o si hay que usar
    el precio unitario de la factura.
    """
    line_total = sum(
        _as_float(line.get("qty")) * _as_float(line.get("rate"))
        for line in (lines or [])
    )
    return abs(_as_float(invoice_total) - line_total) <= epsilon


def apply_invoice_unit_prices(lines, invoice_lines):
    """Fija el precio unitario (rate) de las lineas GP al de la factura.

    `lines` son las lineas base (p.ej. de recepcion) y `invoice_lines` las
    lineas de la factura homologadas/consolidadas por producto
    (item_code -> rate). Se conserva cantidad, recepcion y orden de la linea
    base; las lineas cuyo producto no aparezca en la factura conservan su rate
    original.
    """
    price_by_item = {}
    for invoice_line in (invoice_lines or []):
        code = invoice_line.get("item_code")
        if code and code not in price_by_item:
            price_by_item[code] = invoice_line.get("rate")
    if not price_by_item:
        return lines
    return [
        dict(line, rate=price_by_item[line.get("item_code")])
        if line.get("item_code") in price_by_item
        else line
        for line in (lines or [])
    ]


def build_gp_vendor_invoice_line(line, date_value, fecha_requerida="",
                                 fecha_prometida="",
                                 tipo_factura_doc=GP_TIPO_ENVIO_FACTURA):
    """Linea del payload GP (noProducto, cantidad, precio, fechas, uom...).

    - noLineaRecepcion es el idx de la linea que trae la linea (de la OC
      para tipo 2; de la ola de recepcion para tipo 1).
    - Tipo 1 (Envio, con recepciones):
      noRecepcion = numero de la recepcion (receiving_no);
      noPedido = numero de orden de compra (order_no).
    - Tipo 2/3 (Envio Factura / CxP, sin recepciones):
      noRecepcion = numero de orden de compra (numeroPord) de la linea;
      noPedido se envia vacio.
    - fechaRequerida/fechaPrometida salen de la cabecera de la OC
      (transaction_date / schedule_date); si no vienen se usa la fecha del
      documento.
    - unidadMedida del uom de la linea, default "UN".
    - NC tipo 5 (tipo_factura_doc == GP_TIPO_NC_5): hereda el flujo de la
      factura de referencia. Si la linea trae receiving_no (referencia tipo
      1) envia la orden en noPedido y el recibo en noRecepcion; si no trae
      recibo (referencia tipo 2) envia la orden en noRecepcion y noPedido
      vacio (igual que el tipo 2).
    """
    no_recepcion = line.get("order_no") or ""
    no_pedido = ""
    if tipo_factura_doc == GP_TIPO_ENVIO:
        no_recepcion = line.get("receiving_no") or ""
        no_pedido = line.get("order_no") or ""
    elif tipo_factura_doc == GP_TIPO_NC_5 and line.get("receiving_no"):
        no_recepcion = line.get("receiving_no") or ""
        no_pedido = line.get("order_no") or ""
    return {
        "noProducto": line.get("item_code") or "",
        "cantidad": line.get("qty") or 0,
        "precio": line.get("rate") or 0,
        "fechaRequerida": fecha_requerida or date_value,
        "fechaPrometida": fecha_prometida or date_value,
        "unidadMedida": line.get("uom") or "UN",
        "noLineaRecepcion": int(line.get("idx") or 0),
        "noRecepcion": no_recepcion,
        "noPedido": no_pedido,
    }


def build_gp_invoice(doc, lines, headquarter, tipo_factura_doc=GP_TIPO_ENVIO_FACTURA,
                     fecha_requerida="", fecha_prometida=""):
    """Factura del payload GP con la forma del endpoint alpla.

    Hidratacion desde el documento documenteme:
    - invoiceDate/postingDate: nvfac_fech -> YYYY-MM-DDT00:00:00
    - vendorNumber: nvpro_ndoc (el vendorId GP coincide hoy con el nit).
    - noFacturaProveedor: nvfac_nume; cufe siempre vacio (spec GP).
    - descripcion: nvfac_nume.
    - subtotal: nvfac_stot; moneda: nvmon_codi (padron default COP).
    - numeroPord: nvfac_orde (numero de orden de compra CxP).
    - dimensionSetLines vacio (a diferencia de BC).
    - lineas: mismas lineas normalizadas que BC (item_code/qty/rate) con los
      campos GP; unidadMedida del uom de la linea (default "UN").
    - fechaRequerida/prometida de la cabecera de la OC (transaction_date /
      schedule_date), iguales en todas las lineas (default fecha documento).
    - Las lineas del tipo 1 (Envio) llevan noRecepcion = numero de la
      recepcion y noPedido = numero de la OC; el resto lleva noRecepcion =
      numeroPord y noPedido vacio (ver build_gp_vendor_invoice_line).
    """
    invoice_date = _gp_datetime(doc.get("nvfac_fech"))
    return {
        "invoiceDate": invoice_date,
        "postingDate": invoice_date,
        "vendorNumber": doc.get("nvpro_ndoc") or "",
        "puntofacturacion": "",
        "noFacturaProveedor": doc.get("nvfac_nume") or "",
        "cufe": "",
        "tipoFacturaDoc": tipo_factura_doc,
        "formaPago": "",
        "descripcion": doc.get("nvfac_nume") or "",
        "valorDescuento": 0,
        "valorFlete": 0,
        "valorMiscelaneo": 0,
        "subtotal": doc.get("nvfac_stot") or 0,
        "comentario": "",
        "moneda": doc.get("nvmon_codi") or "COP",
        "numeroPord": header_purchase_order(doc.get("nvfac_orde")),
        "dimensionSetLines": [],
        "vendorInvoiceLine": [
            build_gp_vendor_invoice_line(
                line, invoice_date,
                fecha_requerida=fecha_requerida,
                fecha_prometida=fecha_prometida,
                tipo_factura_doc=tipo_factura_doc,
            )
            for line in (lines or [])
        ],
    }


def homologate_lines(detail_lines, homologation_map, order_no="", receiving_no=""):
    """Mapea lineas de la factura del proveedor a lineas BC homologadas.

    Para cada linea de detalle usa nvpro_codi (codigo del proveedor) y lo
    traduce al codigo BC (bc_item_code) usando el mapa de homologacion.

    Retorna (lines, missing_codes):
    - lines: listas normalizadas (item_code, qty, rate, idx) listas para el
      payload. Las lineas sin nvpro_codi o sin homologacion se omiten.
    - missing_codes: lista de codigos de proveedor sin homologacion.

    El JSON a BC lleva la informacion que la factura realmente tiene: si el
    contado no tiene OC/recibo van vacios (BC decide); si solo tiene OC se
    incluye NoPedido (order_no) con NoRecepcion vacio.
    """
    lines = []
    missing_codes = []
    lookup = normalize_homologation_map(homologation_map)
    for i, line in enumerate(detail_lines or []):
        supplier_code = line.get("nvpro_codi")
        if not supplier_code:
            continue
        bc_item_code = lookup.get(normalize_item_code(supplier_code))
        if not bc_item_code:
            missing_codes.append(supplier_code)
            continue
        qty, rate = invoice_line_qty_rate(line)
        lines.append({
            "item_code": bc_item_code,
            "qty": qty,
            "rate": rate,
            "idx": i,
            "uom": "",
            "receiving_no": receiving_no,
            "order_no": order_no,
        })
    return lines, missing_codes


def _build_no_receipt_line(line, comment="", attachment_url=""):
    """Linea del endpoint create_purchase_noreceipt (sin pedido ni recibo)."""
    return {
        "NoProducto": line.get("item_code") or "",
        "cantidad": line.get("qty") or 0,
        "Precio": line.get("rate") or 0,
        "Type": line.get("type") or "Item",
        "Comentarios": build_bc_comment(
            line.get("receiving_no"), comment, attachment_url
        ),
    }


def _build_no_receipt_invoice(doc, lines, headquarter=None,
                              puntofacturacion="estandar"):
    """Payload BC del endpoint create_purchase_noreceipt.

    Se usa en facturas sin OC ni recepcion (home delivery y facturas sin
    orden). El endpoint tiene un contrato estricto: NO admite
    ``NoPedidoProveedor`` en la cabecera ni ``NoRecepcion``/
    ``NoLineaRecepcion``/``NoPedido`` en las lineas. ``DocumentType``
    distingue la factura ("Invoice") de la nota credito ("Credit Memo"); en
    la nota credito el punto de facturacion y el tipo van vacios y la factura
    afectada viaja en ``NoFacturaAfectada``.
    """
    invoice_date = _to_date(doc.get("nvfac_fech"))
    is_nc = is_credit_note(doc.get("nvtip_docu"))
    bc_comment = doc.get("qp_bc_comment") or ""
    bc_comment_url = doc.get("qp_bc_comment_url") or ""
    return {
        "DocumentType": "Credit Memo" if is_nc else "Invoice",
        "invoiceDate": invoice_date,
        "postingDate": invoice_date,
        "vendorNumber": doc.get("nvpro_ndoc"),
        "puntofacturacion": "" if is_nc else puntofacturacion,
        "NoFacturaProveedor": doc.get("nvfac_nume"),
        "Categoria": "",
        "SubCategoria": "",
        "Cufe": doc.get("nvfac_cufe") or "",
        "Almacen": "",
        "tipoFacturaDoc": "" if is_nc else "Estándar",
        "formaPago": "",
        "NoFacturaAfectada": (
            (doc.get("qp_ref_invoice") or "") if is_nc else ""
        ),
        "dimensionSetLines": [
            {"code": "TERCERO", "valueCode": doc.get("nvpro_ndoc")}
        ],
        "vendorInvoiceLine": [
            _build_no_receipt_line(
                line, comment=bc_comment, attachment_url=bc_comment_url
            )
            for line in (lines or [])
        ],
    }


def resolve_endpoint_code(doc, is_delivery_fn=None):
    """Endpoint BC de una factura del lote.

    - Nota credito y facturas sin OC ni recepcion (delivery o factura sin
      orden) -> ``create_purchase_noreceipt`` (mismo servicio y JSON).
    - Con OC -> ``create_purchase_order`` (flujo historico).

    ``is_delivery_fn`` identifica el delivery, cuyo ``nvfac_orde`` es un
    marcador y no una orden de compra real.
    """
    doc = doc or {}
    if is_credit_note(doc.get("nvtip_docu")):
        return CREATE_PURCHASE_NORECEIPT
    if callable(is_delivery_fn) and is_delivery_fn(doc):
        return CREATE_PURCHASE_NORECEIPT
    if not parse_purchase_orders(doc.get("nvfac_orde") or ""):
        return CREATE_PURCHASE_NORECEIPT
    return CREATE_PURCHASE_ORDER


def _build_invoice(doc, lines, headquarter, puntofacturacion="estandar",
                   no_receipt=False):
    if is_credit_note(doc.get("nvtip_docu")):
        return _build_no_receipt_invoice(
            doc, lines, headquarter, puntofacturacion=puntofacturacion
        )
    if no_receipt and not parse_purchase_orders(doc.get("nvfac_orde") or ""):
        return _build_no_receipt_invoice(
            doc, lines, headquarter, puntofacturacion=puntofacturacion
        )
    invoice_date = _to_date(doc.get("nvfac_fech"))
    bc_comment = doc.get("qp_bc_comment") or ""
    bc_comment_url = doc.get("qp_bc_comment_url") or ""
    return {
        "invoiceDate": invoice_date,
        "postingDate": invoice_date,
        "vendorNumber": doc.get("nvpro_ndoc"),
        "puntofacturacion": puntofacturacion,
        "NoFacturaProveedor": doc.get("nvfac_nume"),
        "NoPedidoProveedor": header_purchase_order(doc.get("nvfac_orde")),
        "Categoria": "",
        "SubCategoria": "",
        "Cufe": doc.get("nvfac_cufe") or "",
        "Almacen": headquarter or "",
        "tipoFacturaDoc": "Estándar",
        "formaPago": "",
        "dimensionSetLines": [
            {"code": "TERCERO", "valueCode": doc.get("nvpro_ndoc")}
        ],
        "vendorInvoiceLine": [
            _build_vendor_invoice_line(
                line,
                idx=_line_recepcion_number(line, i),
                comment=bc_comment,
                attachment_url=bc_comment_url,
            )
            for i, line in enumerate(lines or [])
        ],
    }


def make_gp_invoice_builder(resolve_tipo_fn=None, get_oc_dates_fn=None,
                            has_receipts_fn=None,
                            is_service_supplier_fn=None,
                            resolve_nc_tipo_fn=None):
    """Builder GP con resolucion de tipo y fechas de la OC por documento.

    El builder recibe la misma firma (doc, lines, headquarter) que el core de
    aprobacion. Resuelve por documento (via callbacks inyectados):
    - Nota Credito (nvtip_docu == "C"): el tipo lo resuelve
      resolve_nc_tipo_fn(doc) -> (4, "") / (5, "") / (None, error). Si no hay
      callback o falla la resolucion se mantiene el tipo actual (4) SIN
      productos (vendorInvoiceLine vacio). Con tipo 5 el payload se carga
      igual que el tipo 1 (con las lineas resueltas).
    - tipoFacturaDoc: resolve_tipo_fn(doc) -> 1/2/3 (default: derivado de
      is_service_supplier_fn y has_receipts_fn, o tipo 2). Al paso del backend
      solo se conoce el tipo si el callback lo resuelve; el default cubre la
      ausencia de callbacks (tests) con la regla pura.
    - fechaRequerida/fechaPrometida: get_oc_dates_fn(nvfac_orde) -> tuple
      (transaction_date, schedule_date) o (None, None).
    """
    def build(doc, lines, headquarter):
        fecha_requerida = ""
        fecha_prometida = ""
        if get_oc_dates_fn is not None:
            requerida, prometida = get_oc_dates_fn(doc.get("nvfac_orde"))
            fecha_requerida = _gp_datetime(requerida)
            fecha_prometida = _gp_datetime(prometida)

        if is_credit_note(doc.get("nvtip_docu")):
            nc_tipo = GP_TIPO_NC
            if resolve_nc_tipo_fn is not None:
                resolved, nc_error = resolve_nc_tipo_fn(doc)
                if resolved is not None and not nc_error:
                    nc_tipo = resolved
            if nc_tipo == GP_TIPO_NC_5:
                # NC tipo 5: el payload se carga igual que el tipo 1, con
                # las lineas resueltas (productos de las recepciones/OC).
                return build_gp_invoice(
                    doc, lines, headquarter, tipo_factura_doc=GP_TIPO_NC_5,
                    fecha_requerida=fecha_requerida,
                    fecha_prometida=fecha_prometida,
                )
            # Nota Credito tipo 4: SIEMPRE sin productos (vendorInvoiceLine
            # vacio), sin importar las lineas resueltas.
            return build_gp_invoice(
                doc, [], headquarter, tipo_factura_doc=GP_TIPO_NC
            )
        tipo = GP_TIPO_ENVIO_FACTURA
        if resolve_tipo_fn is not None:
            resolved = resolve_tipo_fn(doc)
            if resolved:
                tipo = resolved
        elif isinstance(is_service_supplier_fn, bool) or callable(
                is_service_supplier_fn) or has_receipts_fn is not None:
            service = False
            receipts = False
            if callable(is_service_supplier_fn):
                service = bool(is_service_supplier_fn(doc))
            else:
                service = bool(is_service_supplier_fn)
            if has_receipts_fn is not None:
                receipts = bool(has_receipts_fn(doc.get("nvfac_orde")))
            tipo = resolve_gp_tipo(service, receipts)

        return build_gp_invoice(
            doc, lines, headquarter,
            tipo_factura_doc=tipo,
            fecha_requerida=fecha_requerida,
            fecha_prometida=fecha_prometida,
        )

    return build


def make_invoice_builder(origin, backend="BC", no_receipt=False, **kwargs):
    """Adaptador del builder de facturas segun el flujo de origen y backend.

    - Documenteme y el flujo de cuentas de cobro (collection) comparten el core
      de aprobacion pero envian un punto de facturacion BC distinto: "estandar"
      contra "DS SOPORTE".
    - no_receipt=True habilita el payload del endpoint
      create_purchase_noreceipt para las facturas sin OC (home delivery). Solo
      documenteme lo activa: collection siempre tiene OC y usa el endpoint
      historico.
    - backend="GP" devuelve el builder GP (build_gp_invoice): misma firma
      (doc, lines, headquarter) con la forma del endpoint alpla. El origin no
      aplica al GP (puntofacturacion vacio).
    - kwargs para el builder GP: resolve_tipo_fn, get_oc_dates_fn,
      has_receipts_fn, is_service_supplier_fn (ver make_gp_invoice_builder).
    """
    if backend == "GP":
        if any(kwargs.get(key) is not None for key in (
                "resolve_tipo_fn", "get_oc_dates_fn", "has_receipts_fn",
                "is_service_supplier_fn", "resolve_nc_tipo_fn")):
            return make_gp_invoice_builder(**kwargs)
        return build_gp_invoice

    puntofacturacion = PUNTO_FACTURACION_BY_ORIGIN.get(origin, "estandar")

    def build(doc, lines, headquarter):
        return _build_invoice(
            doc, lines, headquarter, puntofacturacion=puntofacturacion,
            no_receipt=no_receipt,
        )

    return build


def build_payload(docs, get_lines_fn, get_headquarter_fn, build_invoice_fn=None):
    """Construye el payload de BC como array de facturas (una por doc).

    Cada linea se origina de las recepciones (Purchase Receipt / Item) o de
    las lineas de la factura del proveedor homologadas (contado sin recibo).
    NoLineaRecepcion se normaliza: con recepcion es el idx del item (se repite
    sin problema entre recepciones distintas); sin recepcion se asigna
    10000/20000/... por posicion para que BC nunca reciba el campo vacio. El
    headquarter (sede/almacen) se resuelve por OC via el callback inyectado.

    get_lines_fn recibe el doc y retorna (lines, error); si error no es vacio
    la factura se omite del payload. build_invoice_fn permite adaptar el punto
    de facturacion BC segun el flujo de origen (default "_build_invoice").
    """
    if build_invoice_fn is None:
        build_invoice_fn = _build_invoice
    payload = []
    for doc in (docs or []):
        lines, line_error = get_lines_fn(doc)
        if line_error:
            continue
        headquarter = get_headquarter_fn(doc.get("nvfac_orde"))
        payload.append(build_invoice_fn(doc, lines, headquarter))
    return payload


def _sanitize_error_text(message):
    """Compacta un mensaje de error para que sea persistible y legible.

    Quita saltos de linea/tabulaciones (que rompen logs y SQL) y acota la
    longitud para no volcar respuestas JSON completas en las alertas.
    """
    return " ".join(str(message or "").replace("\x00", "").split())[:2000]


def get_error_message(response):
    """Mensaje legible desde una respuesta de error (o un fallback corto).

    Soporta el shape estandar BC (Description/Message/error) y los errores de
    validacion ASP.NET/RFC7807 que alpla devuelve con "title" + "errors".
    Nunca vuelca el dict completo como cadena, para que el mensaje no rompa
    el INSERT de la alerta (SQL 1064) ni los logs.
    """
    if not isinstance(response, dict):
        return _sanitize_error_text(response)

    for key in ("Description", "Message", "message", "error", "Error"):
        value = response.get(key)
        if value:
            return _sanitize_error_text(value)

    errors = response.get("errors")
    if isinstance(errors, dict):
        for field, entries in errors.items():
            if isinstance(entries, list):
                first = next((e for e in entries if e), None)
                if first:
                    return _sanitize_error_text(first)
        flat = " ".join(str(v) for v in errors.values())
        if flat:
            return _sanitize_error_text(flat)

    for key in ("title", "Title"):
        value = response.get(key)
        if value:
            return _sanitize_error_text(value)

    if "#text" in response:
        return get_error_message(response.get("#text"))

    return _sanitize_error_text(response)


def is_error_response(response, status):
    if status not in (200, 201):
        return True
    if isinstance(response, dict) and response.get("Result") == 1:
        return True
    return False


def _invoice_result_at(invoice_results, idx):
    if not invoice_results or idx >= len(invoice_results):
        return {"doc_number": None, "error": "BC no devolvió resultado para la factura"}
    result = invoice_results[idx]
    if not isinstance(result, dict):
        return {"doc_number": None, "error": "Resultado de BC inválido"}
    return result


def _record_error(errors, mark_error_fn, doc, error):
    """Acumula el error y persiste la alerta en la factura."""
    errors.append({
        "nvfac_nume": doc.get("nvfac_nume"),
        "error": error,
    })
    if mark_error_fn is not None:
        mark_error_fn(doc, error)


def _split_by_blockers(docs):
    """Separa facturas por bloqueo duro (estados definitivos/en proceso).

    En modo forzado las advertencias de OC - recepcion - montos se ignoran,
    pero los bloqueos duros siguen impidiendo la aprobacion. Retorna
    (valid, errors) con la misma forma de validate_registrables.
    """
    valid = []
    errors = []
    for doc in (docs or []):
        blocker = get_registrable_blockers(doc)
        if blocker:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": blocker,
            })
        else:
            valid.append(doc)
    return valid, errors


def plan_unregistrable(docs, errors, force=False):
    """Plan de degradacion V -> E para facturas que ya no completan recibos.

    Devuelve la lista de docs que estaban en estado "V" (Lista para Registro)
    y fallaron la regla OC - recepcion - montos en la validacion/asignacion,
    para que el flujo automatico las devuelva a "E" (En Validación) y queden
    disponibles para asignacion. En modo forzado (force) no se degrada nada:
    el usuario confirmo explicitamente omitir esas advertencias.
    """
    if force:
        return []
    by_name = {doc.get("name"): doc for doc in (docs or [])}
    unregistrable = []
    for error in (errors or []):
        doc = by_name.get(error.get("name"))
        if doc and doc.get("nvfac_esta") == "V":
            unregistrable.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": error.get("error"),
            })
    return unregistrable


def _scalar_bank_fn(receipts_total_fn):
    """Convierte el callback escalar (legacy) en un banco de una sola recepcion.

    Mantiene compatibilidad con los consumidores que inyectan
    receipts_total_fn: un total se representa como una unica recepcion
    sintetica de ese monto, y None como banco vacio.
    """
    if receipts_total_fn is None:
        return lambda purchase_order: []

    def bank_fn(purchase_order):
        total = receipts_total_fn(purchase_order)
        if total is None:
            return []
        return [{
            "name": "scalar:{}".format(purchase_order),
            "amount": total,
            "date": "",
            "qp_invoice": None,
        }]

    return bank_fn


def _order_is_valid(doc, order, po_exists_fn, po_supplier_match_fn):
    """True si una OC concreta existe y pertenece al proveedor de la factura."""
    if po_exists_fn is not None and not po_exists_fn(order):
        return False
    if po_supplier_match_fn is not None:
        probe = dict(doc)
        probe["nvfac_orde"] = order
        return bool(po_supplier_match_fn(probe))
    return True


def _valid_purchase_orders(doc, po_exists_fn, po_supplier_match_fn):
    """OC del documento que existen y pertenecen al proveedor."""
    return [
        order for order in parse_purchase_orders((doc or {}).get("nvfac_orde"))
        if _order_is_valid(doc, order, po_exists_fn, po_supplier_match_fn)
    ]


def _credit_components(credit_docs):
    """Agrupa facturas de credito que comparten al menos una OC.

    Las OC de una misma factura pueden ser varias; para que dos facturas que
    comparten una OC no consuman el mismo recibo por separado, se agrupan en
    componentes conexas y se empaqueta el banco una sola vez por componente.

    credit_docs: [(doc, [oc, ...])]. Retorna [{"orders": [...], "docs": [...]}]
    en el orden de primera aparicion.
    """
    parent = {}

    def find(value):
        root = value
        while parent[root] != root:
            root = parent[root]
        while parent[value] != root:
            parent[value], value = root, parent[value]
        return root

    def union(left, right):
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for _doc, orders in credit_docs:
        for order in orders:
            parent.setdefault(order, order)
        for order in orders[1:]:
            union(orders[0], order)

    components = {}
    component_order = []
    for doc, orders in credit_docs:
        root = find(orders[0])
        if root not in components:
            components[root] = {"orders": [], "docs": []}
            component_order.append(root)
        component = components[root]
        for order in orders:
            if order not in component["orders"]:
                component["orders"].append(order)
        component["docs"].append(doc)
    return [components[root] for root in component_order]


def _pool_receipts(receipt_bank_fn, orders):
    """Un banco con las recepciones de varias OC, sin duplicar por nombre."""
    if receipt_bank_fn is None:
        return []
    pooled = []
    seen = set()
    for order in (orders or []):
        for receipt in (receipt_bank_fn(order) or []):
            name = receipt.get("name")
            if name in seen:
                continue
            seen.add(name)
            pooled.append(receipt)
    return pooled


def _allocate_registrables(docs, po_exists_fn, receipt_bank_fn, epsilon, resolve_rule_fn=None,
                           is_service_supplier_fn=None, resolve_supplier_rule_fn=None,
                           po_supplier_match_fn=None, is_home_delivery_fn=None,
                           cash_without_po_blocks=False, margin_fn=None):
    """Valida y asigna el banco de recepciones por orden de compra.

    Separa las facturas de CONTADO (sin banco) y agrupa las de credito por
    orden de compra; para cada grupo asigna combinaciones exactas de
    recepciones no consumidas maximizando facturas completadas (pack_oc_group).

    Las facturas de CONTADO se admiten salvo que la regla de rechazo activa
    (resolve_rule_fn) exija OC/recibo y la factura no lo cumpla: en ese caso
    caen a error para pasar a asignacion.

    Las facturas de PROVEEDOR DE SERVICIO (flujo GP) NO exigen OC ni
    recepciones: se admiten salvo que la regla de auto-rechazo del proveedor
    (resolve_supplier_rule_fn) indique lo contrario.

    Retorna (valid, errors, allocation) donde allocation mapea doc name ->
    lista de recepciones asignadas. Una factura sin combinacion exacta no
    consume nada y cae a error (variacion 3: advertencia -> asignacion).

    Las facturas de NOTA CREDITO (nvtip_docu == "C") NO tienen restriccion
    ni validacion: siempre se aprueban (sin OC, recibos ni montos) y no
    consumen recepciones.
    """
    valid = []
    errors = []
    allocation = {}
    credit_docs = []

    for doc in (docs or []):
        blocker = get_registrable_blockers(doc)
        if blocker:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": blocker,
            })
            continue
        if is_credit_note(doc.get("nvtip_docu")):
            valid.append(doc)
            continue
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            valid.append(doc)
            continue
        if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
            warnings = _get_service_supplier_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_supplier_rule_fn or resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue
        if is_cash_invoice(doc.get("nvfac_conv")):
            warnings = _get_cash_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
                cash_without_po_blocks=cash_without_po_blocks,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue
        purchase_orders = parse_purchase_orders(doc.get("nvfac_orde"))
        if not purchase_orders:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _no_order_warning(),
            })
            continue
        valid_orders = [
            order for order in purchase_orders
            if _order_is_valid(doc, order, po_exists_fn, po_supplier_match_fn)
        ]
        if not valid_orders:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _order_not_exists_warning(doc.get("nvfac_orde")),
            })
            continue
        credit_docs.append((doc, valid_orders))

    for component in _credit_components(credit_docs):
        group = component["docs"]
        orders = component["orders"]
        bank = _pool_receipts(receipt_bank_fn, orders)
        if not unconsumed_receipts(bank):
            for doc in group:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": _no_receipts_warning(", ".join(orders)),
                })
            continue
        fallback_epsilon_fn = (
            (lambda invoice: _margin_epsilon(invoice, margin_fn))
            if margin_fn is not None else None
        )
        packed = pack_oc_group(
            group,
            bank,
            epsilon,
            MAX_INVOICES_PER_OC_GROUP,
            MAX_MATCHES_PER_INVOICE,
            fallback_epsilon_fn=fallback_epsilon_fn,
        )
        for doc in group:
            matched = packed.get(doc.get("nvfac_nume"))
            if matched is None:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": _no_match_warning(doc.get("nvfac_stot") or 0),
                })
            else:
                allocation[doc.get("name")] = matched
                valid.append(doc)

    return valid, errors, allocation


def _product_failure_message(failure):
    """Mensaje de negocio para una factura que no cubre el banco por producto."""
    failure = failure or {}
    reason = failure.get("reason")
    code = failure.get("item_code") or "-"
    if reason == REASON_PRICE_MISMATCH:
        return (
            "El precio del producto {} no coincide con la recepcion"
        ).format(code)
    if reason == REASON_QTY_SHORTFALL:
        return (
            "La cantidad recibida del producto {} no cubre la factura"
        ).format(code)
    return (
        "No hay recepciones disponibles para el producto {} de la factura"
    ).format(code)


def _allocate_products(docs, po_exists_fn, receipt_bank_fn, epsilon,
                       get_invoice_lines_fn, get_available_lines_fn,
                       resolve_rule_fn=None, is_service_supplier_fn=None,
                       resolve_supplier_rule_fn=None, po_supplier_match_fn=None,
                       is_home_delivery_fn=None, cash_without_po_blocks=False):
    """Asigna el banco por producto (variante del modo `Por Producto`).

    Igual que `_allocate_registrables` para notas credito, delivery, proveedor
    de servicio y contado, pero para las facturas de credito con OC usa el
    banco por producto: cada linea necesita cantidad y precio disponibles
    (todo-o-nada por factura).

    `get_invoice_lines_fn(doc)` retorna (lineas_homologadas, faltantes).
    `get_available_lines_fn(orders)` retorna las lineas de recepcion con
    disponibilidad. Retorna (valid, errors, allocation) donde cada valor de
    allocation es una lista de lineas asignadas.
    """
    valid = []
    errors = []
    allocation = {}
    product_docs = []
    lines_by_doc = {}

    for doc in (docs or []):
        blocker = get_registrable_blockers(doc)
        if blocker:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": blocker,
            })
            continue
        if is_credit_note(doc.get("nvtip_docu")):
            valid.append(doc)
            continue
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            valid.append(doc)
            continue
        if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
            warnings = _get_service_supplier_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_supplier_rule_fn or resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue
        if is_cash_invoice(doc.get("nvfac_conv")):
            warnings = _get_cash_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
                cash_without_po_blocks=cash_without_po_blocks,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue

        purchase_orders = parse_purchase_orders(doc.get("nvfac_orde"))
        if not purchase_orders:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _no_order_warning(),
            })
            continue
        valid_orders = [
            order for order in purchase_orders
            if _order_is_valid(doc, order, po_exists_fn, po_supplier_match_fn)
        ]
        if not valid_orders:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _order_not_exists_warning(doc.get("nvfac_orde")),
            })
            continue

        lines, missing = get_invoice_lines_fn(doc)
        if missing:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": (
                    "Faltan homologaciones de producto: {}"
                ).format(", ".join(sorted(set(missing)))),
            })
            continue
        if not lines:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": "La factura no tiene lineas homologadas para enviar",
            })
            continue

        lines_by_doc[doc.get("name")] = lines
        product_docs.append((doc, valid_orders))

    for component in _credit_components(product_docs):
        group = component["docs"]
        orders = component["orders"]
        available = get_available_lines_fn(orders)
        invoices = [
            {"name": doc.get("name"), "lines": lines_by_doc.get(doc.get("name"))}
            for doc in group
        ]
        allocations, failures = pack_product_invoices(
            invoices, available, epsilon)

        for doc in group:
            name = doc.get("name")
            if name in allocations:
                allocation[name] = allocations[name]
                valid.append(doc)
                continue
            errors.append({
                "name": name,
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _product_failure_message(failures.get(name)),
            })

    return valid, errors, allocation


def _bank_available_for_invoice(bank, invoice_number):
    """Banco disponible para UNA factura: no reclamados + reclamados por ella.

    Los recibos reclamados por otras facturas se excluyen (la seleccion manual
    los hace invisibles/no seleccionables fuera de la factura a la que
    pertenecen).
    """
    return [
        receipt for receipt in (bank or [])
        if not receipt.get("qp_invoice")
        or receipt.get("qp_invoice") == invoice_number
    ]


def _allocate_selected(docs, selected_receipts, receipt_bank_fn, epsilon,
                       force=False, po_exists_fn=None, resolve_rule_fn=None,
                       is_service_supplier_fn=None,
                       resolve_supplier_rule_fn=None,
                       po_supplier_match_fn=None,
                       is_home_delivery_fn=None,
                       cash_without_po_blocks=False, margin_fn=None):
    """Valida la seleccion manual de recepciones por factura.

    A diferencia de _allocate_registrables, NO re-runnea pack_oc_group: la
    combinacion la eligio el usuario (recepciones aplicadas/reclamadas) y aqui
    se re-valida que el set este disponible y no exceda el total de la factura.

    Reglas por tipo:
    - Nota credito: siempre valida (sin restriccion ni seleccion).
    - Contado / proveedor de servicio: seleccion no obligatoria; con force=True
      se omiten las advertencias de su regla (aprobacion manual forzada).
    - Credito: si la OC tiene recepciones, exige que la factura tenga
      recepciones aplicadas (bloqueo duro si no); la seleccion puede quedar por
      debajo del total (parcial) y la factura se aprueba igual, pero no puede
      exceder el total.

    Retorna (valid, errors, allocation) como la variante automatica.
    """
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
        if is_credit_note(doc.get("nvtip_docu")):
            valid.append(doc)
            continue
        if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
            valid.append(doc)
            continue
        if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
            if force:
                valid.append(doc)
                continue
            warnings = _get_service_supplier_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_supplier_rule_fn or resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue
        if is_cash_invoice(doc.get("nvfac_conv")):
            if force:
                valid.append(doc)
                continue
            warnings = _get_cash_registrable_warnings(
                doc,
                po_exists_fn,
                _receipt_for_po_from_bank(receipt_bank_fn),
                resolve_rule_fn,
                po_supplier_match_fn=po_supplier_match_fn,
            )
            if warnings:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": warnings[0],
                })
            else:
                valid.append(doc)
            continue
        purchase_order = doc.get("nvfac_orde")
        if not purchase_order:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _no_order_warning(),
            })
            continue
        valid_orders = _valid_purchase_orders(
            doc, po_exists_fn, po_supplier_match_fn)
        if not valid_orders:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": _order_not_exists_warning(purchase_order),
            })
            continue
        bank = _pool_receipts(receipt_bank_fn, valid_orders)
        receipt_names = ((selected_receipts or {}).get(doc.get("name")) or [])
        if not receipt_names:
            if unconsumed_receipts(bank):
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": _must_select_warning(purchase_order),
                })
            elif force:
                # La OC no tiene recepciones: no hay nada que seleccionar; el
                # modo forzado (usuario confirmo) aprueba con las lineas de la
                # factura homologadas.
                valid.append(doc)
            else:
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": _no_receipts_warning(purchase_order),
                })
            continue
        bank = _bank_available_for_invoice(
            bank, doc.get("nvfac_nume")
        )
        ok, error, classification = validate_apply(
            doc, receipt_names, bank, epsilon,
            margin_epsilon=_margin_epsilon(doc, margin_fn),
        )
        if not ok:
            errors.append({
                "name": doc.get("name"),
                "nvfac_nume": doc.get("nvfac_nume"),
                "error": error,
            })
            continue
        # La seleccion parcial (por debajo del total) se aprueba: el usuario
        # ya confirmo la advertencia ("el valor de la factura excede el de las
        # recepciones aplicadas"). La seleccion que excede se bloqueo arriba.
        valid.append(doc)
        names = set(receipt_names)
        allocation[doc.get("name")] = [
            receipt for receipt in bank if receipt.get("name") in names
        ]
    return valid, errors, allocation


def _super_applies(doc, is_service_supplier_fn=None, is_home_delivery_fn=None):
    """True si la factura entra en el gate de superaprobacion.

    Solo facturas de credito con orden de compra: se excluyen notas credito,
    contado, proveedores de servicio y home delivery.
    """
    if is_credit_note(doc.get("nvtip_docu")):
        return False
    if is_cash_invoice(doc.get("nvfac_conv")):
        return False
    if is_service_supplier_fn is not None and is_service_supplier_fn(doc):
        return False
    if is_home_delivery_fn is not None and is_home_delivery_fn(doc):
        return False
    return bool(doc.get("nvfac_orde"))


def _super_receipts(doc, allocation, receipt_bank_fn, po_exists_fn=None,
                    po_supplier_match_fn=None):
    """Recepciones con las que se calcula la diferencia de la factura.

    Con asignacion (automatica o seleccion manual) se usan las recepciones
    asignadas; si no, el banco de la orden de compra.
    """
    matched = (allocation or {}).get(doc.get("name"))
    if matched is not None:
        return matched
    if receipt_bank_fn is None:
        return []
    invoice_number = doc.get("nvfac_nume")
    valid_orders = _valid_purchase_orders(
        doc, po_exists_fn, po_supplier_match_fn)
    bank = _pool_receipts(receipt_bank_fn, valid_orders)
    return [
        receipt for receipt in bank
        if not receipt.get("qp_invoice")
        or receipt.get("qp_invoice") == invoice_number
    ]


def _relax_super_state(docs, configured_super):
    """Deja pasar la validacion una factura PSA cuando el usuario es super.

    Los estados no registrables bloquean la aprobacion. Un superaprobador
    configurado debe poder re-aprobar una factura "Por Autorizacion", asi que
    se valida como si estuviera lista ("V"); la elegibilidad por umbrales se
    comprueba despues con la diferencia real.
    """
    if not configured_super:
        return docs
    relaxed = []
    for doc in docs:
        if doc.get("nvfac_esta") == STATE_SUPER_APPROVAL:
            copy = dict(doc)
            copy["nvfac_esta"] = "V"
            relaxed.append(copy)
            continue
        relaxed.append(doc)
    return relaxed


def _super_difference_message(info):
    return "monto {0}, porcentaje {1}%".format(
        info.get("difference_amount"),
        round(info.get("difference_percentage") or 0, 2),
    )


def _split_pending_super(valid, allocation, receipt_bank_fn, rows, current_user,
                         configured_super, errors, mark_error_fn,
                         mark_pending_super_fn, now,
                         is_service_supplier_fn=None,
                         is_home_delivery_fn=None,
                         po_exists_fn=None,
                         po_supplier_match_fn=None,
                         get_invoice_regions_fn=None):
    """Separa las facturas que requieren autorizacion de un superaprobador.

    - Si la diferencia no alcanza el primer umbral, la factura sigue normal.
    - Si el usuario actual es un superaprobador elegible, se aprueba.
    - Si ningun superaprobador cubre la diferencia, bloqueo duro.
    - Si el usuario es un superaprobador configurado pero la diferencia
      excede su limite, error (no puede autorizarla).
    - Si es un usuario normal, la factura pasa a "Por Autorizacion" (PSA) y
      se asigna a todos los superaprobadores elegibles.
    """
    if not rows:
        return valid, []

    remaining = []
    pending = []
    for doc in valid:
        if not _super_applies(
            doc, is_service_supplier_fn, is_home_delivery_fn
        ):
            remaining.append(doc)
            continue

        receipts = _super_receipts(
            doc, allocation, receipt_bank_fn,
            po_exists_fn=po_exists_fn,
            po_supplier_match_fn=po_supplier_match_fn,
        )
        if not receipts:
            remaining.append(doc)
            continue

        invoice_regions = []
        if get_invoice_regions_fn is not None:
            try:
                invoice_regions = get_invoice_regions_fn(doc) or []
            except Exception:
                invoice_regions = []
        info = classify_super_approval(
            rows, doc.get("nvfac_stot"), receipts, user=current_user,
            invoice_regions=invoice_regions,
        )
        if not info.get("requires_super_approval") or info.get("authorized"):
            remaining.append(doc)
            continue

        if configured_super:
            _record_error(
                errors, mark_error_fn, doc,
                "La diferencia ({0}) excede el limite del superaprobador."
                .format(_super_difference_message(info)),
            )
            continue

        if info.get("blocked"):
            _record_error(
                errors, mark_error_fn, doc,
                "Ningun superaprobador cubre la diferencia ({0}).".format(
                    _super_difference_message(info)
                ),
            )
            continue

        if mark_pending_super_fn is not None:
            try:
                mark_pending_super_fn(doc, info, current_user, now)
            except Exception as error:
                _record_error(errors, mark_error_fn, doc, str(error))
                continue

        pending.append({
            "name": doc.get("name"),
            "nvfac_nume": doc.get("nvfac_nume"),
            "difference_amount": info.get("difference_amount"),
            "difference_percentage": info.get("difference_percentage"),
            "supervisors": info.get("supervisors") or [],
        })

    return remaining, pending


def _group_payload(payload_docs, payload, endpoint_for_doc_fn):
    """Agrupa el payload por endpoint_code conservando el orden original.

    Sin endpoint_for_doc_fn devuelve un solo grupo con el endpoint historico
    (create_purchase_order), de modo que el camino de facturas no cambia.
    """
    if endpoint_for_doc_fn is None:
        return [{
            "endpoint": CREATE_PURCHASE_ORDER,
            "indexes": list(range(len(payload_docs))),
            "payload": list(payload),
        }]
    groups_by_endpoint = {}
    for index, doc in enumerate(payload_docs):
        endpoint = endpoint_for_doc_fn(doc)
        group = groups_by_endpoint.get(endpoint)
        if group is None:
            group = {"endpoint": endpoint, "indexes": [], "payload": []}
            groups_by_endpoint[endpoint] = group
        group["indexes"].append(index)
        group["payload"].append(payload[index])
    return list(groups_by_endpoint.values())


def _send_grouped_payloads(groups, send_request_fn, parse_doc_numbers_fn):
    """Envia cada grupo a su endpoint y alinea los resultados al lote original.

    Un fallo de un grupo no cancela los demas: sus facturas quedan con error
    y las del resto siguen su curso. El llamador procesa los resultados con la
    misma logica que un lote de un solo endpoint.
    """
    total = sum(len(group["indexes"]) for group in groups)
    results = [None] * total
    for group in groups:
        try:
            response, status = send_request_fn(
                endpoint_code=group["endpoint"],
                payload=group["payload"],
            )
        except Exception as error:
            for index in group["indexes"]:
                results[index] = {"doc_number": None, "error": str(error)}
            continue
        if is_error_response(response, status):
            message = get_error_message(response)
            for index in group["indexes"]:
                results[index] = {"doc_number": None, "error": message}
            continue
        parsed = parse_doc_numbers_fn(response)
        for position, index in enumerate(group["indexes"]):
            results[index] = _invoice_result_at(parsed, position)
    return results


def approve_documents(
    doc_names,
    get_docs_fn,
    get_lines_fn,
    get_headquarter_fn,
    po_exists_fn,
    receipts_total_fn=None,
    send_request_fn=None,
    parse_doc_numbers_fn=None,
    persist_invoice_fn=None,
    mark_registered_fn=None,
    mark_error_fn=None,
    commit_fn=None,
    now=None,
    mark_duplicate_registered_fn=None,
    force=False,
    resolve_rule_fn=None,
    receipt_bank_fn=None,
    consume_receipts_fn=None,
    epsilon=DEFAULT_EPSILON,
    selected_receipts=None,
    build_invoice_fn=None,
    endpoint_for_doc_fn=None,
    is_service_supplier_fn=None,
    resolve_supplier_rule_fn=None,
    get_lines_for_receipts_fn=None,
    allocation_fn=None,
    allocation_by_lines=False,
    get_lines_for_allocation_fn=None,
    consume_allocation_fn=None,
    po_supplier_match_fn=None,
    is_home_delivery_fn=None,
    cash_without_po_blocks=False,
    super_approvers_fn=None,
    mark_pending_super_fn=None,
    current_user=None,
    margin_fn=None,
    get_invoice_regions_fn=None,
):
    """Aprueba en lote las facturas: un solo envio a BC con array.

    Flujo:
    1. Valida cada factura (regla factura - OC - recepcion, relajada para
       contado y para proveedores de servicio de GP). Con receipt_bank_fn
       inyectado la validacion es batch-aware por orden de compra y usa el
       banco de recepciones no consumidas (pack_oc_group); las facturas sin
       combinacion exacta caen a error.
       Con selected_receipts (seleccion manual del banco) se usa
       _allocate_selected: re-valida el set elegido por el usuario sin
       re-runnear pack_oc_group. En credito la factura debe tener recepciones
       aplicadas cuando la OC tiene recepciones (si no, bloqueo duro); la
       seleccion por debajo del total (parcial) se aprueba con la advertencia
       ya confirmada, y la que excede se bloquea.
       Con force=True (aprobacion manual con confirmacion del usuario) sin
       selected_receipts se ignoran las advertencias de OC - recepcion -
       montos, pero los bloqueos duros siguen impidiendo la aprobacion.
    2. Resuelve las lineas de cada factura via get_lines_fn(doc), o via
       get_lines_for_receipts_fn(doc, receipt_names) cuando hay recepciones
       asignadas (reparto automatico o seleccion manual), de modo que el
       payload lleve SOLO las recepciones asignadas a la factura.
    3. Construye un solo payload (array) y lo envia a BC.
    4. Las facturas con doc_number se persisten y marcan "BCC"; sus
       recepciones asignadas se consumen via consume_receipts_fn (solo las
       facturas realmente persistidas). Las que fallan (o duplicadas) no
       consumen y se registran via mark_error_fn / mark_duplicate_registered_fn.

    Retorna {"approved": [...], "errors": [...], "unregistrable": [...],
    "pending_super": [...]}. "unregistrable" lista docs que estaban en "V" y
    fallaron la regla OC - recepcion - montos (para que el flujo automatico
    los devuelva a "E"). "pending_super" lista las facturas que quedaron en
    "PSA" (Por Autorizacion) esperando a un superaprobador: no se envian a BC
    ni se consumen sus recepciones.
    """
    docs = get_docs_fn(doc_names)

    super_rows = normalize_rows(
        super_approvers_fn() if super_approvers_fn is not None else []
    )
    configured_super = is_super_approver(super_rows, current_user)
    docs = _relax_super_state(docs, configured_super)

    if allocation_fn is not None:
        valid, errors, allocation = allocation_fn(docs)
    elif selected_receipts is not None:
        valid, errors, allocation = _allocate_selected(
            docs, selected_receipts, receipt_bank_fn, epsilon,
            force=force,
            po_exists_fn=po_exists_fn,
            resolve_rule_fn=resolve_rule_fn,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=cash_without_po_blocks,
            margin_fn=margin_fn,
        )
    elif force:
        valid, errors = _split_by_blockers(docs)
        allocation = {}
    elif receipt_bank_fn is not None:
        valid, errors, allocation = _allocate_registrables(
            docs, po_exists_fn, receipt_bank_fn, epsilon,
            resolve_rule_fn=resolve_rule_fn,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=cash_without_po_blocks,
            margin_fn=margin_fn,
        )
    else:
        valid, errors = validate_registrables(
            docs, po_exists_fn, _scalar_bank_fn(receipts_total_fn),
            resolve_rule_fn=resolve_rule_fn, epsilon=epsilon,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=cash_without_po_blocks,
            margin_fn=margin_fn,
        )
        allocation = {}

    valid, pending_super = _split_pending_super(
        valid, allocation, receipt_bank_fn, super_rows, current_user,
        configured_super, errors, mark_error_fn, mark_pending_super_fn, now,
        is_service_supplier_fn=is_service_supplier_fn,
        is_home_delivery_fn=is_home_delivery_fn,
        po_exists_fn=po_exists_fn,
        po_supplier_match_fn=po_supplier_match_fn,
        get_invoice_regions_fn=get_invoice_regions_fn,
    )

    unregistrable = plan_unregistrable(docs, errors, force=force)

    if not valid:
        return {
            "approved": [],
            "errors": errors,
            "unregistrable": unregistrable,
            "pending_super": pending_super,
        }

    if build_invoice_fn is None:
        build_invoice_fn = _build_invoice

    payload_docs = []
    payload = []
    for doc in valid:
        matched = allocation.get(doc.get("name"))
        receipt_names = (
            [receipt.get("name") for receipt in matched] if matched else None
        )
        if allocation_by_lines and matched and get_lines_for_allocation_fn is not None:
            lines, line_error = get_lines_for_allocation_fn(doc, matched)
        elif get_lines_for_receipts_fn is not None and receipt_names:
            lines, line_error = get_lines_for_receipts_fn(doc, receipt_names)
        else:
            lines, line_error = get_lines_fn(doc)
        if line_error:
            _record_error(errors, mark_error_fn, doc, line_error)
            continue
        headquarter = get_headquarter_fn(doc.get("nvfac_orde"))
        payload_docs.append(doc)
        payload.append(build_invoice_fn(doc, lines, headquarter))

    if not payload:
        return {
            "approved": [],
            "errors": errors,
            "unregistrable": unregistrable,
            "pending_super": pending_super,
        }

    groups = _group_payload(payload_docs, payload, endpoint_for_doc_fn)
    if len(groups) <= 1:
        endpoint_code = (
            groups[0]["endpoint"] if groups else CREATE_PURCHASE_ORDER
        )
        try:
            response, status = send_request_fn(
                endpoint_code=endpoint_code,
                payload=payload,
            )
        except Exception as e:
            for doc in payload_docs:
                _record_error(errors, mark_error_fn, doc, str(e))
            return {
                "approved": [],
                "errors": errors,
                "unregistrable": unregistrable,
                "pending_super": pending_super,
            }

        if is_error_response(response, status):
            message = get_error_message(response)
            for doc in payload_docs:
                _record_error(errors, mark_error_fn, doc, message)
            return {
                "approved": [],
                "errors": errors,
                "unregistrable": unregistrable,
                "pending_super": pending_super,
            }

        invoice_results = parse_doc_numbers_fn(response)
    else:
        invoice_results = _send_grouped_payloads(
            groups, send_request_fn, parse_doc_numbers_fn
        )

    approved = []
    for idx, doc in enumerate(payload_docs):
        result = _invoice_result_at(invoice_results, idx)
        if result.get("error"):
            error = result.get("error")
            if (mark_duplicate_registered_fn is not None
                    and is_invoice_already_registered(error)):
                try:
                    mark_duplicate_registered_fn(doc, error, now)
                except Exception:
                    _record_error(errors, mark_error_fn, doc, error)
                    continue
                errors.append({
                    "name": doc.get("name"),
                    "nvfac_nume": doc.get("nvfac_nume"),
                    "error": error,
                    "duplicate": True,
                })
                continue
            _record_error(errors, mark_error_fn, doc, error)
            continue
        doc_number = result.get("doc_number")
        try:
            persist_invoice_fn(doc, doc_number, now)
            mark_registered_fn(doc, doc_number)
            matched = allocation.get(doc.get("name"))
            if allocation_by_lines and matched and consume_allocation_fn is not None:
                consume_allocation_fn(doc, matched)
            elif consume_receipts_fn is not None and matched:
                consume_receipts_fn(
                    doc, [receipt.get("name") for receipt in matched]
                )
        except Exception as e:
            _record_error(errors, mark_error_fn, doc, str(e))
            continue
        approved.append({
            "name": doc.get("name"),
            "nvfac_nume": doc.get("nvfac_nume"),
            "doc_number": doc_number or "",
        })

    commit_fn()

    return {
        "approved": approved,
        "errors": errors,
        "unregistrable": unregistrable,
        "pending_super": pending_super,
    }
