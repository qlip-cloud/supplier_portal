"""
auto_assign.py (documenteme)
============================
Nucleo puro de asignacion automatica de facturas a usuarios.
No tiene imports a Frappe. Todas las dependencias de infraestructura
(DB, configuracion, persistencia) son inyectadas como callbacks.

La asignacion aplica cuando una factura tiene orden de compra y no
esta cubierta por una combinacion exacta de recepciones no consumidas
(banco de recepciones). `resolve_assignment` resuelve el destinatario con
la jerarquia estricta de documenteme (se corta en el primer nivel con fila,
nunca se suman niveles):
- Especifica: (sede, oc_type).
- General por sede: (sede, sin oc_type).
- General por tipo: (sin sede, oc_type).
- Global: (sin sede, sin oc_type).
Una fila de otro `invoice_type` cuenta como inexistente para esa factura.

`resolve_assignee_emails` conserva la resolucion historica (suma de
especifica + fila del mismo oc_type sin sede) para collection, que de
momento no usa la jerarquia nueva.

El usuario de la OC (`qp_user_id` homologado) se usa cuando el nivel
seleccionado tiene `is_oc_user`. Si no esta homologado se asignan los
configurados y se alerta; si el nivel no tiene configurados no se baja al
siguiente nivel y se alerta de configuracion.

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
    STATE_PENDING_PURCHASE_ORDER,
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


LEVEL_SPECIFIC = "specific"
LEVEL_GENERAL_SEDE = "general_sede"
LEVEL_GENERAL_OC_TYPE = "general_oc_type"
LEVEL_GLOBAL = "global"

LEVELS = (
    LEVEL_SPECIFIC,
    LEVEL_GENERAL_SEDE,
    LEVEL_GENERAL_OC_TYPE,
    LEVEL_GLOBAL,
)


def _is_blank(value):
    """True si el valor de configuracion representa "sin valor"."""
    return not value or value == NO_APLICA


def classify_row(row):
    """Nivel de jerarquia de una fila de qp_SP_AssignmentConfig.

    - specific: sede y oc_type presentes.
    - general_sede: sede presente, oc_type vacio/No aplica.
    - general_oc_type: sede vacia/No aplica, oc_type presente.
    - global: ambos vacios/No aplica.
    """
    sede_blank = _is_blank(row.get("headquarter"))
    type_blank = _is_blank(row.get("oc_type"))
    if not sede_blank and not type_blank:
        return LEVEL_SPECIFIC
    if not sede_blank:
        return LEVEL_GENERAL_SEDE
    if not type_blank:
        return LEVEL_GENERAL_OC_TYPE
    return LEVEL_GLOBAL


def _row_matches_level(row, level, oc_type, headquarter):
    if classify_row(row) != level:
        return False
    if level == LEVEL_SPECIFIC:
        return (row.get("headquarter") == headquarter
                and row.get("oc_type") == oc_type)
    if level == LEVEL_GENERAL_SEDE:
        return row.get("headquarter") == headquarter
    if level == LEVEL_GENERAL_OC_TYPE:
        return row.get("oc_type") == oc_type
    return True


def _display_value(value):
    return value if value and value != NO_APLICA else NO_APLICA


def resolve_assignment(
        oc_type, headquarter, oc_type_rows, assignment_rows,
        roles_to_users_fn=None, has_receipt=None, invoice_type=None):
    """Resuelve el plan de asignacion con la jerarquia estricta.

    Devuelve un dict con:
    - level: specific | general_sede | general_oc_type | global | None
    - is_oc_user: True si alguna fila del nivel seleccionado pide usar el
      usuario de la OC.
    - emails: destinatarios configurados del nivel.
    - sede / oc_type: valores de la primera fila del nivel (para alertas).

    El primer nivel con al menos una fila aplicable al invoice_type gana; no
    se suman filas de niveles distintos.
    """
    rows = assignment_rows or []
    for level in LEVELS:
        matched = [
            row for row in rows
            if _row_matches_level(row, level, oc_type, headquarter)
            and _row_matches_invoice_type(row, invoice_type)
        ]
        if not matched:
            continue
        return {
            "level": level,
            "is_oc_user": any(bool(row.get("is_oc_user")) for row in matched),
            "emails": _emails_for_rows(matched, has_receipt, roles_to_users_fn),
            "has_configured_users": any(
                (row.get("user_emails") or row.get("user_roles"))
                for row in matched
            ),
            "sede": _display_value(matched[0].get("headquarter")),
            "oc_type": _display_value(matched[0].get("oc_type")),
        }
    return {
        "level": None,
        "is_oc_user": False,
        "emails": [],
        "has_configured_users": False,
        "sede": None,
        "oc_type": None,
    }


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


def should_auto_assign(invoice, receipt_bank=None, epsilon=DEFAULT_EPSILON,
                       margin_epsilon=None):
    """True si la factura debe asignarse automaticamente.

    Una factura con orden de compra se asigna cuando no esta cubierta por
    una combinacion de recepciones no consumidas (intento exacto y, si
    corresponde, margen extendido configurado). Si las recepciones
    de su OC ya fueron consumidas por otra factura aprobada, el banco no
    tendra combinacion exacta y la factura quedara para asignacion.
    """
    has_purchase_order = bool(invoice.get("nvfac_orde"))
    not_assigned = not invoice.get("assigned_to") and not invoice.get("has_assigned_users")
    in_queue = invoice.get("in_queue", True)
    if not (in_queue and not_assigned and has_purchase_order):
        return False
    return solve_receipt_bank(
        invoice.get("nvfac_stot") or 0, receipt_bank or [], epsilon,
        fallback_epsilon=margin_epsilon,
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


def valid_purchase_orders(invoice, po_exists_fn, po_supplier_match_fn):
    """OC declaradas en la factura que existen y son del proveedor.

    Unico calculo de "OC valida" compartido por la asignacion, la
    revalidacion de facturas en `SO` y el backfill. Conserva el orden de
    aparicion y no importa Frappe: recibe los callbacks como parametros.
    """
    orders = parse_purchase_orders((invoice or {}).get("nvfac_orde"))
    return [
        order for order in orders
        if _order_is_valid(
            invoice, order, po_exists_fn, po_supplier_match_fn)
    ]


def should_promote_pending_oc(invoice, valid_orders):
    """True si una factura en `SO` ya tiene una OC valida y debe salir de SO.

    `SO` es permitido cuando la OC declarada no es valida (no existe o es de
    otro proveedor); si la OC ya es valida la factura no puede permanecer
    en "Sin OC".
    """
    return (
        (invoice or {}).get("nvfac_esta") == STATE_PENDING_PURCHASE_ORDER
        and bool(valid_orders)
    )


def _plan_for(resolve_assignment_fn, resolve_emails_fn, oc_type, headquarter,
              has_receipt, invoice_type):
    """Plan de asignacion de una OC (o del caso sin OC)."""
    if resolve_assignment_fn is not None:
        return resolve_assignment_fn(
            oc_type, headquarter,
            has_receipt=has_receipt, invoice_type=invoice_type,
        ) or {}
    emails = resolve_emails_fn(
        oc_type, headquarter,
        has_receipt=has_receipt, invoice_type=invoice_type,
    ) or []
    return {
        "level": None,
        "is_oc_user": False,
        "emails": emails,
        "has_configured_users": False,
        "sede": None,
        "oc_type": None,
    }


def _non_homologated_message(user_id, fullname):
    name = (fullname or "").strip()
    if name:
        return "No se asignó al usuario {0} ({1}) porque no está homologado.".format(
            user_id, name)
    return "No se asignó al usuario {0} porque no está homologado.".format(user_id)


def _not_registered_message(email, fullname):
    name = (fullname or "").strip()
    if name:
        return ("No se asignó al usuario {0} ({1}) porque el correo no está "
                "registrado como usuario.").format(name, email)
    return ("No se asignó al correo {0} porque no está registrado como "
            "usuario.").format(email)


def _disabled_message(email, fullname):
    name = (fullname or "").strip()
    if name:
        return ("No se asignó al usuario {0} ({1}) porque el usuario está "
                "deshabilitado.").format(name, email)
    return ("No se asignó al correo {0} porque el usuario está "
            "deshabilitado.").format(email)


def _oc_user_state(result):
    """Normaliza el resultado del callback de usuario de la OC.

    Acepta un email (string) para compatibilidad o un dict con
    homologated/registered/enabled/email.
    """
    if isinstance(result, dict):
        return result
    if result:
        return {
            "email": result,
            "homologated": True,
            "registered": True,
            "enabled": True,
        }
    return {
        "email": None,
        "homologated": False,
        "registered": False,
        "enabled": False,
    }


def _no_users_message(plan):
    return "La configuración {0}/{1} no tiene usuarios configurados.".format(
        plan.get("sede") or NO_APLICA,
        plan.get("oc_type") or NO_APLICA,
    )


def _emails_for_plan(plan, oc_user_id, oc_user_fullname,
                     resolve_oc_user_fn, add_alert_fn, detail_name):
    """Emails de un plan, aplicando el usuario de la OC y las alertas."""
    emails = list(plan.get("emails") or [])
    is_oc_user = bool(plan.get("is_oc_user"))

    if not is_oc_user or not oc_user_id:
        if (not emails and plan.get("level")
                and not plan.get("has_configured_users") and add_alert_fn):
            add_alert_fn(detail_name, _no_users_message(plan), "ErrorUrgente")
        return emails

    state = _oc_user_state(
        resolve_oc_user_fn(oc_user_id) if resolve_oc_user_fn else None)
    email = state.get("email")
    if (state.get("homologated") and email
            and state.get("registered") and state.get("enabled")):
        return [email]

    if add_alert_fn:
        if not state.get("homologated"):
            add_alert_fn(
                detail_name,
                _non_homologated_message(oc_user_id, oc_user_fullname),
                "ErrorUrgente",
            )
        elif email and not state.get("registered"):
            add_alert_fn(
                detail_name,
                _not_registered_message(email, oc_user_fullname),
                "ErrorUrgente",
            )
        elif email and not state.get("enabled"):
            add_alert_fn(
                detail_name,
                _disabled_message(email, oc_user_fullname),
                "ErrorUrgente",
            )
        if not emails and not plan.get("has_configured_users"):
            add_alert_fn(detail_name, _no_users_message(plan), "ErrorUrgente")
    return emails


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
    margin_fn=None,
    assign_without_po=False,
    mark_pending_oc_fn=None,
    assign_when_no_action=None,
    cash_always_assign=False,
    coverage_fn=None,
    resolve_assignment_fn=None,
    resolve_oc_user_fn=None,
    add_alert_fn=None,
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
        valid_orders = valid_purchase_orders(
            invoice, po_exists_fn, po_supplier_match_fn)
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
        elif coverage_fn is not None:
            if coverage_fn(invoice):
                continue
        else:
            margin_epsilon = None
            if margin_fn is not None:
                try:
                    margin_epsilon = margin_fn(invoice)
                except Exception:
                    margin_epsilon = None
            if not should_auto_assign(
                    invoice, bank, epsilon, margin_epsilon=margin_epsilon):
                continue

        detail_name = invoice.get("name")
        if pending_without_po:
            # Credito sin OC: destinatarios de la fila sin OC del tipo
            # "Credito" de qp_SP_AssignmentConfig.
            plan = _plan_for(
                resolve_assignment_fn, resolve_emails_fn,
                None, None, False, invoice_type,
            )
            emails = _emails_for_plan(
                plan, None, None, resolve_oc_user_fn,
                add_alert_fn, detail_name,
            )
        else:
            emails = []
            found_context = False
            for order in valid_orders:
                oc_context = get_oc_context_fn(order)
                if not oc_context:
                    continue
                found_context = True
                plan = _plan_for(
                    resolve_assignment_fn, resolve_emails_fn,
                    oc_context.get("oc_type"),
                    oc_context.get("headquarter"),
                    has_receipt,
                    invoice_type,
                )
                emails += _emails_for_plan(
                    plan,
                    oc_context.get("oc_user_id"),
                    oc_context.get("oc_user_fullname"),
                    resolve_oc_user_fn,
                    add_alert_fn,
                    detail_name,
                )
            # Contado sin OC: destinatarios de la fila catch-all de su tipo.
            if not orders and cash:
                plan = _plan_for(
                    resolve_assignment_fn, resolve_emails_fn,
                    None, None, has_receipt, invoice_type,
                )
                emails = _emails_for_plan(
                    plan, None, None, resolve_oc_user_fn,
                    add_alert_fn, detail_name,
                )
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
