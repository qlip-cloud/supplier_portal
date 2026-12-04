"""
auto_assign.py (documenteme)
============================
Nucleo puro de asignacion automatica de facturas a usuarios.
No tiene imports a Frappe. Todas las dependencias de infraestructura
(DB, configuracion, persistencia) son inyectadas como callbacks.

La asignacion aplica cuando una factura tiene orden de compra y no
esta cubierta por una combinacion exacta de recepciones no consumidas
(banco de recepciones). El destinatario se resuelve segun el tipo de OC:
- Inventariable: el par exacto (oc_type, sede) configurado en
  qp_SP_AssignmentConfig. La orden determina ambas dimensiones.
- No inventariable: la sede exacta de la orden y, ademas, la fila del mismo
  oc_type sin sede (headquarter vacio, si existe). No se cruzan las sedes.
- Fallback "sin OC y sin sede" (fila catch-all / "No aplica"): se usa solo
  cuando no hay match especifico (factura sin OC, OC sin oc_type/sede,
  oc_type desconocido o combinacion no configurada).

Facturas de CONTADO: se asignan (no se aprueban) cuando la regla de rechazo
activa (proveedor o default MasterSetup) exige OC/recibo y la factura no la
cumple. Sin OC se resuelve via una fila catch-all de qp_SP_AssignmentConfig
con oc_type y headquarter vacios. Si la regla no limita (no_action/sin regla)
el contado se aprueba y no se asigna.
"""

from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
    solve_receipt_bank,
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
from qp_supplier_front.uses_cases.documenteme.no_purchase_order import (
    DEFAULT_ASSIGN_WHEN_NO_ACTION,
    INVOICE_TYPE_ALL,
    invoice_type_of,
    is_pending_purchase_order,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)

NO_APLICA = "No aplica"

PREF_BOTH = "Ambos"
PREF_WITH_RECEIPT = "Con Recepcion"
PREF_WITHOUT_RECEIPT = "Sin Recepcion"


def is_inventariable_oc_type(oc_type, oc_type_rows):
    for row in (oc_type_rows or []):
        if row.get("oc_type") == oc_type:
            return bool(row.get("is_inventariable"))
    return None


def _match_inventariable(row, oc_type, headquarter):
    return row.get("oc_type") == oc_type and row.get("headquarter") == headquarter


def _match_no_inventariable(row, oc_type, headquarter):
    if row.get("oc_type") != oc_type:
        return False
    row_headquarter = row.get("headquarter")
    return not row_headquarter or row_headquarter == headquarter


_MATCHERS = {
    True: _match_inventariable,
    False: _match_no_inventariable,
}


def _is_wildcard(row):
    """Fila "No aplica": regla fallback (sin OC / OC sin clasificar)."""
    return row.get("oc_type") == NO_APLICA


def _is_catch_all(row):
    """Fila catch-all: oc_type vacio (o "No aplica") y sin headquarter."""
    return (not row.get("oc_type") or row.get("oc_type") == NO_APLICA) \
        and not row.get("headquarter")


def _is_fallback(row):
    """Fila "sin OC y sin sede": se usa solo si no hay match especifico."""
    return _is_wildcard(row) or _is_catch_all(row)


def _specific_rows(oc_type, headquarter, oc_type_rows, rows):
    """Filas que matchean el (oc_type, headquarter) real de la OC."""
    if oc_type is None:
        return []
    inventariable = is_inventariable_oc_type(oc_type, oc_type_rows)
    if inventariable is None:
        return []
    matcher = _MATCHERS[inventariable]
    return [
        row for row in rows
        if matcher(row, oc_type, headquarter)
    ]


def _emails_for_rows(matching, has_receipt, roles_to_users_fn):
    """Emails y roles de un conjunto de filas ya seleccionado."""
    emails = _user_emails(matching, has_receipt)
    roles = _dedupe([
        role
        for row in matching
        for role in (row.get("user_roles") or [])
    ])
    if roles and roles_to_users_fn is not None:
        emails += (roles_to_users_fn(roles) or [])
    return _dedupe(emails)


def _row_matches_invoice_type(row, invoice_type):
    """True si la fila aplica al tipo de factura solicitado.

    Sin filtro (invoice_type None), o con `Todos`/vacio en la fila, aplica a
    cualquier factura (compatibilidad con configuraciones previas).
    """
    if not invoice_type:
        return True
    row_type = (row.get("invoice_type") or "").strip()
    return (
        not row_type
        or row_type == INVOICE_TYPE_ALL
        or row_type == invoice_type
    )


def resolve_assignee_emails(
        oc_type, headquarter, oc_type_rows, assignment_rows,
        roles_to_users_fn=None, has_receipt=None, invoice_type=None):
    """Resuelve los emails destino para una factura.

    Primero busca el match especifico de la OC:
    - Inventariable: el par exacto (oc_type, sede).
    - No inventariable: el oc_type, admitiendo ademas la fila del mismo
      oc_type sin sede ("cualquier sede").

    Si hay match especifico se usan SOLO esas filas. La fila "sin OC y sin
    sede" (catch-all o "No aplica") es un FALLBACK: se usa unicamente cuando
    no hay match especifico (factura sin OC, OC sin oc_type/sede, oc_type
    desconocido o combinacion no configurada). Nunca se suma a un match
    especifico.

    roles_to_users_fn: callback opcional que recibe la lista de roles de las
    filas que hicieron match y devuelve los emails de los usuarios con esos
    roles (complemento de user_emails; _dedupe evita duplicados).

    has_receipt: indica si el documento tiene recepcion (banco de recepciones
    de su OC no vacio). Cuando es distinto de None se filtra el renglon de
    USUARIOS por su preferencia (row["user_preferences"]): "Ambos" siempre
    pasa, "Con Recepcion" solo si has_receipt, "Sin Recepcion" solo si no lo
    tiene. Un email presente en varias filas pasa si alguna lo permite. Los
    emails resueltos por roles no se filtran (los roles no tienen preferencia).
    Con has_receipt=None no se filtra (comportamiento historico).

    invoice_type: "Credito"/"Contado" filtra las filas por
    row["invoice_type"]; "Todos"/vacio en la fila aplica a cualquier factura.
    None desactiva el filtro (comportamiento historico).
    """
    rows = assignment_rows or []

    specific = [
        row for row in _specific_rows(oc_type, headquarter, oc_type_rows, rows)
        if _row_matches_invoice_type(row, invoice_type)
    ]
    if specific:
        return _emails_for_rows(specific, has_receipt, roles_to_users_fn)

    fallback = [
        row for row in rows
        if _is_fallback(row) and _row_matches_invoice_type(row, invoice_type)
    ]
    if fallback:
        return _emails_for_rows(fallback, has_receipt, roles_to_users_fn)

    if (oc_type is not None
            and is_inventariable_oc_type(oc_type, oc_type_rows) is None):
        return None
    return []


def _user_emails(rows, has_receipt):
    """Emails del renglon de usuarios de las filas match, filtrados por la
    preferencia de recepcion cuando has_receipt no es None.

    Un mismo email puede aparecer en varias filas con preferencias distintas:
    se considera elegible si al menos una fila lo permite (union).
    """
    if has_receipt is None:
        return [
            email
            for row in rows
            for email in (row.get("user_emails") or [])
        ]

    eligible = set()
    for row in rows:
        preferences = row.get("user_preferences") or {}
        for email in (row.get("user_emails") or []):
            if not email:
                continue
            if _preference_allows(preferences.get(email), has_receipt):
                eligible.add(email)

    return [
        email
        for row in rows
        for email in (row.get("user_emails") or [])
        if email in eligible
    ]


def _preference_allows(preference, has_receipt):
    """True si la preferencia del usuario acepta un documento con/sin recibo.

    Ausente, vacia o "Ambos" acepta cualquier documento. Un valor no
    reconocido se trata como "Ambos" (fail-open, no pierde asignaciones).
    """
    if has_receipt is None:
        return True

    value = (preference or "").strip() or PREF_BOTH
    if value == PREF_WITH_RECEIPT:
        return bool(has_receipt)
    if value == PREF_WITHOUT_RECEIPT:
        return not has_receipt
    return True


def merge_user_preferences(child_rows):
    """Une por email las preferencias de recepcion de una fila de config.

    Si un mismo email se repite con preferencias distintas dentro de la misma
    fila (p. ej. "Sin Recepcion" y "Con Recepcion"), el usuario acepta ambos
    tipos de documento y queda "Ambos". La misma preferencia repetida se
    conserva.
    """
    preferences = {}
    for row in (child_rows or []):
        email = row.get("user_email")
        if not email:
            continue
        preference = row.get("receipt_preference")
        if email in preferences and preferences[email] != preference:
            preferences[email] = PREF_BOTH
        else:
            preferences[email] = preference
    return preferences


def _dedupe(items):
    unique = []
    for item in (items or []):
        if item and item not in unique:
            unique.append(item)
    return unique


def should_auto_assign(invoice, receipt_bank=None, epsilon=DEFAULT_EPSILON):
    """True si la factura debe asignarse automaticamente.

    Una factura con orden de compra se asigna cuando no esta cubierta por
    una combinacion exacta de recepciones no consumidas. Si las recepciones
    de su OC ya fueron consumidas por otra factura aprobada, el banco no
    tendra combinacion exacta y la factura quedara para asignacion.
    """
    has_purchase_order = bool(invoice.get("nvfac_orde"))
    not_assigned = not invoice.get("assigned_to") and not invoice.get("has_assigned_users")
    in_queue = invoice.get("in_queue", True)
    if not (in_queue and not_assigned and has_purchase_order):
        return False
    return solve_receipt_bank(
        invoice.get("nvfac_stot") or 0, receipt_bank or [], epsilon
    ) is None


def should_assign_contado(invoice, resolve_rule_fn, po_exists_fn, receipt_for_po_fn,
                          po_supplier_match_fn=None):
    """Una factura de CONTADO se asigna (no se aprueba) si la regla de
    rechazo activa la vulnera (exige OC/recibo y la factura no lo cumplen).

    Con "no_action" o sin regla configurada, el contado se aprueba
    automaticamente y no se asigna.

    En backend BC este gate ya no decide: el contado se asigna SIEMPRE
    (`cash_always_assign=True`) porque su aprobacion automatica esta
    deshabilitada temporalmente. Se conserva para el flujo GP.
    """
    if resolve_rule_fn is None:
        return False

    rule = resolve_rule_fn(invoice)
    if not rule:
        return False

    rule_code = rule.get("rule_code")
    if not rule_code or rule_code == RULE_NO_ACTION:
        return False

    po_match = has_po_match(invoice, po_exists_fn, po_supplier_match_fn)
    receipt_match = has_receipt_match(invoice, receipt_for_po_fn)
    return should_auto_reject(po_match, receipt_match, rule_code)


def _service_supplier(invoice, is_service_supplier_fn):
    return (
        is_service_supplier_fn is not None
        and bool(is_service_supplier_fn(invoice))
    )


def _pool_receipt_bank(get_receipt_bank_fn, orders):
    """Recepciones de todas las OC de la factura, sin duplicar por nombre."""
    pooled = []
    seen = set()
    for order in (orders or []):
        for receipt in (get_receipt_bank_fn(order) or []):
            name = receipt.get("name")
            if name in seen:
                continue
            seen.add(name)
            pooled.append(receipt)
    return pooled


def _order_is_valid(invoice, order, po_exists_fn, po_supplier_match_fn):
    """True si la OC existe y pertenece al proveedor de la factura."""
    if po_exists_fn is not None and not po_exists_fn(order):
        return False
    if po_supplier_match_fn is not None:
        probe = dict(invoice)
        probe["nvfac_orde"] = order
        return bool(po_supplier_match_fn(probe))
    return True


def auto_assign(
    candidates_fn,
    get_oc_context_fn,
    get_receipt_bank_fn,
    resolve_emails_fn,
    resolve_users_fn,
    add_assignees_fn,
    doc_names=None,
    resolve_rule_fn=None,
    po_exists_fn=None,
    is_service_supplier_fn=None,
    epsilon=DEFAULT_EPSILON,
    po_supplier_match_fn=None,
    assign_without_po=False,
    mark_pending_oc_fn=None,
    assign_when_no_action=None,
    cash_always_assign=False,
    coverage_fn=None,
):
    assigned = []
    candidates = candidates_fn() if doc_names is None else candidates_fn(doc_names)
    for invoice in candidates:
        # Nota Credito (nvtip_docu == "C"): NO tiene restriccion ni
        # validacion, siempre se aprueba. Nunca se asigna.
        if is_credit_note(invoice.get("nvtip_docu")):
            continue

        # Proveedor de servicio (flujo GP): la OC y las recepciones NO son
        # obligatorias. La factura se auto-aprueba (si su regla de rechazo lo
        # permite) o se auto-rechaza; nunca se asigna por falta de recibos.
        if _service_supplier(invoice, is_service_supplier_fn):
            continue

        orders = parse_purchase_orders(invoice.get("nvfac_orde"))
        valid_orders = [
            order for order in orders
            if _order_is_valid(
                invoice, order, po_exists_fn, po_supplier_match_fn)
        ]
        bank = _pool_receipt_bank(get_receipt_bank_fn, valid_orders)
        has_receipt = bool(bank)
        cash = is_cash_invoice(invoice.get("nvfac_conv"))
        invoice_type = invoice_type_of(invoice)

        supplier_rule = None
        effective_knob = (
            DEFAULT_ASSIGN_WHEN_NO_ACTION
            if assign_when_no_action is None
            else bool(assign_when_no_action)
        )
        if (not cash and not effective_knob
                and resolve_rule_fn is not None):
            supplier_rule = resolve_rule_fn(invoice)

        already_assigned = (
            bool(invoice.get("assigned_to"))
            or bool(invoice.get("has_assigned_users"))
        )
        pending_without_po = (
            not cash
            and is_pending_purchase_order(
                invoice,
                assign_without_po,
                assign_when_no_action=assign_when_no_action,
                supplier_rule=supplier_rule,
                has_valid_po=bool(valid_orders),
            )
        )
        should_assign_no_po = (
            pending_without_po
            and invoice.get("in_queue", True)
            and not already_assigned
        )

        # "Sin OC" es un estado de la factura, no un efecto de la asignacion:
        # se marca antes y aunque no haya destinatarios resueltos.
        if pending_without_po and mark_pending_oc_fn is not None:
            mark_pending_oc_fn(invoice.get("name") or invoice.get("nvfac_nume"))

        if cash:
            # Contado: en BC se asigna SIEMPRE porque su aprobacion automatica
            # esta deshabilitada temporalmente (ver
            # resources/documenteme/auto_approve.py). En GP se mantiene la
            # regla de rechazo: solo se asigna si la vulnera.
            if not cash_always_assign and not should_assign_contado(
                invoice,
                resolve_rule_fn,
                po_exists_fn,
                lambda po: _pool_receipt_bank(
                    get_receipt_bank_fn, parse_purchase_orders(po)
                ) or None,
                po_supplier_match_fn=po_supplier_match_fn,
            ):
                continue
        elif pending_without_po:
            if not should_assign_no_po:
                continue
        elif (
            coverage_fn(invoice) if coverage_fn is not None
            else not should_auto_assign(invoice, bank, epsilon)
        ):
            continue

        if pending_without_po:
            # Credito sin OC: destinatarios de la fila sin OC del tipo
            # "Credito" de qp_SP_AssignmentConfig.
            emails = resolve_emails_fn(
                None, None, has_receipt=False,
                invoice_type=invoice_type,
            ) or []
        else:
            emails = []
            found_context = False
            for order in valid_orders:
                oc_context = get_oc_context_fn(order)
                if not oc_context:
                    continue
                found_context = True
                emails += resolve_emails_fn(
                    oc_context.get("oc_type"),
                    oc_context.get("headquarter"),
                    has_receipt=has_receipt,
                    invoice_type=invoice_type,
                ) or []
            # Contado sin OC: destinatarios de la fila catch-all de su tipo.
            if not orders and cash:
                emails = resolve_emails_fn(
                    None, None, has_receipt=has_receipt,
                    invoice_type=invoice_type,
                ) or []
            elif not found_context:
                continue

        emails = _dedupe(emails)
        if not emails:
            continue

        users = resolve_users_fn(emails)
        if not users:
            continue

        add_assignees_fn(invoice.get("nvfac_nume"), users)
        assigned.append(invoice.get("nvfac_nume"))

    return assigned
