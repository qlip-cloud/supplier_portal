from functools import partial

import frappe

from qp_supplier_front.infrastructure.adapters.documenteme_http_adapter import (
    get_receipt_bank as _adapter_get_receipt_bank,
    get_receipt_total as _adapter_get_receipt_total,
)
from qp_supplier_front.resources.documenteme.auto_reject import (
    po_exists as _po_exists,
    resolve_rule as _resolve_rule,
)
from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
    RealTimelineAdapter,
)
from qp_supplier_front.resources.documenteme._approve_base import (
    get_supplier_by_tax_id as _get_supplier_by_tax_id,
    is_service_supplier_doc as _is_service_supplier_doc,
    make_delivery_order_predicate,
    make_product_allocation,
    po_supplier_match,
    resolve_supplier_rule as _resolve_supplier_rule,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.qp_supplier_front.doctype.qp_sp_assignmentconfig.qp_sp_assignmentconfig import (
    _normalize_headquarter,
    _normalize_oc_type,
)
from qp_supplier_front.services.sede_source import sede_exists
from qp_supplier_front.uses_cases.documenteme.auto_assign import (
    auto_assign as auto_assign_core,
    is_inventariable_oc_type,
    merge_user_preferences,
    resolve_assignee_emails,
    resolve_assignment,
    should_promote_pending_oc,
    valid_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.no_purchase_order import (
    INVOICE_TYPE_CREDIT,
    STATE_PENDING_PURCHASE_ORDER,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    ORIGIN_AUTOMATIC,
    automatic_timeline,
    system_job,
)


def _pending_oc_documents(doc_names=None):
    """Facturas en SO con OC declarada (candidatas a revalidacion)."""
    filters = {
        "nvfac_esta": STATE_PENDING_PURCHASE_ORDER,
        "nvfac_orde": ["!=", ""],
    }
    if doc_names is not None:
        names = [name for name in doc_names if name]
        if not names:
            return []
        filters["name"] = ["in", names]
    return frappe.get_all(
        "qp_SP_DocumentDetail",
        filters=filters,
        fields=[
            "name", "nvfac_nume", "nvpro_ndoc", "nvfac_orde",
            "nvfac_esta", "nvfac_conv", "nvtip_docu", "document_sync_line",
        ],
    ) or []


def _purchase_orders_by_name(order_names):
    """Mapa oc -> supplier de las Purchase Order consultadas (1 consulta)."""
    names = [name for name in (order_names or []) if name]
    if not names:
        return {}
    rows = frappe.get_all(
        "Purchase Order",
        filters={"name": ["in", names]},
        fields=["name", "supplier"],
    ) or []
    return {
        row.get("name"): row.get("supplier")
        for row in rows if row.get("name")
    }


def _supplier_by_tax_id_map(tax_ids):
    """Mapa tax_id -> Supplier de un lote de facturas (1 consulta).

    Si un tax_id tiene mas de un Supplier, delega en la resolucion real para
    conservar exactamente el criterio de `po_supplier_match`.
    """
    ids = [tax_id for tax_id in (tax_ids or []) if tax_id]
    if not ids:
        return {}
    rows = frappe.get_all(
        "Supplier",
        filters={"tax_id": ["in", ids]},
        fields=["name", "tax_id"],
    ) or []
    grouped = {}
    for row in rows:
        tax_id = row.get("tax_id")
        supplier = row.get("name")
        if tax_id and supplier:
            grouped.setdefault(tax_id, []).append(supplier)
    mapping = {}
    for tax_id, suppliers in grouped.items():
        if len(suppliers) == 1:
            mapping[tax_id] = suppliers[0]
            continue
        mapping[tax_id] = _get_supplier_by_tax_id(tax_id)
    return mapping


def _validation_callbacks(po_supplier_by_name, supplier_by_tax_id):
    """Callbacks en memoria equivalentes a po_exists/po_supplier_match."""
    def po_exists(order):
        return bool(order) and order in po_supplier_by_name

    def po_supplier_match(probe):
        order = (probe or {}).get("nvfac_orde")
        supplier = supplier_by_tax_id.get((probe or {}).get("nvpro_ndoc"))
        if not order or not supplier:
            return False
        return po_supplier_by_name.get(order) == supplier

    return po_exists, po_supplier_match


def _build_promotion_message(orders, reassign):
    """Mensaje de historial para la promocion automatica SO -> E."""
    message = "OC válida detectada automáticamente: {0}.".format(
        ", ".join(orders or []))
    reassign = reassign or {}
    if reassign.get("reassigned"):
        previous = ", ".join(reassign.get("previous") or []) or "-"
        current = ", ".join(reassign.get("users") or []) or "-"
        return message + " Reasignado de: {0} a: {1}.".format(
            previous, current)
    if reassign.get("reason") == "sin_grupo":
        return message + (
            " No se encontro grupo para la OC; se conservan los asignados "
            "actuales.")
    return message


def promote_pending_oc_with_valid_po(doc_names=None, limit=None):
    """Pasa de SO a E las facturas cuya OC declarada ya es valida.

    Regla: una factura en "Sin OC" con una OC existente y del proveedor no
    puede quedarse en SO. Revalida en lote (sin N+1), registra la transicion
    en el historial automatico y prepara la reasignacion al grupo de la OC.
    Luego `run_auto_assign`/`revalidate_pending_oc` completan el flujo normal.

    Devuelve los nombres de los detalles promovidos.
    """
    docs = _pending_oc_documents(doc_names)
    if not docs:
        return []

    order_names = []
    tax_ids = []
    for doc in docs:
        for order in parse_purchase_orders(doc.get("nvfac_orde")):
            if order not in order_names:
                order_names.append(order)
        tax_id = doc.get("nvpro_ndoc")
        if tax_id and tax_id not in tax_ids:
            tax_ids.append(tax_id)

    po_supplier_by_name = _purchase_orders_by_name(order_names)
    supplier_by_tax_id = _supplier_by_tax_id_map(tax_ids)
    po_exists, po_supplier_match = _validation_callbacks(
        po_supplier_by_name, supplier_by_tax_id)

    promotable = []
    for doc in docs:
        valid_orders = valid_purchase_orders(
            doc, po_exists, po_supplier_match)
        if should_promote_pending_oc(doc, valid_orders):
            promotable.append((doc, valid_orders))

    if limit is not None:
        promotable = promotable[:int(limit)]
    if not promotable:
        return []

    timeline = RealTimelineAdapter(frappe_module=frappe)
    cache = new_assignment_cache()
    promoted = []
    for doc, valid_orders in promotable:
        detail_name = doc.get("name")
        if not detail_name:
            continue
        current_state = frappe.db.get_value(
            "qp_SP_DocumentDetail", detail_name, "nvfac_esta")
        if current_state != STATE_PENDING_PURCHASE_ORDER:
            continue
        timeline.set_state(
            detail_name, "E", old_state=STATE_PENDING_PURCHASE_ORDER,
            origin=ORIGIN_AUTOMATIC)
        reassign = reassign_to_oc_group(detail_name, cache=cache)
        timeline.add_assignment(
            detail_name,
            _build_promotion_message(valid_orders, reassign),
            origin=ORIGIN_AUTOMATIC)
        promoted.append(detail_name)
    return promoted


@system_job
@automatic_timeline
def run_auto_assign(doc_names=None):
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        RealMasterSetupSource,
    )

    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )

    source = RealMasterSetupSource(frappe_module=frappe)
    assign_without_po = source.assign_without_po_enabled()
    backend = _resolve_backend(source)
    margin_resolver = ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME, source=source, frappe_module=frappe
    )
    cache = new_assignment_cache()

    is_service_supplier_fn = (
        _is_service_supplier_doc if backend == "GP" else None)
    resolve_supplier_rule_fn = (
        _resolve_supplier_rule if backend == "GP" else None)
    is_home_delivery_fn = (
        None if backend == "GP" else make_delivery_order_predicate(None))

    allocation_fn = make_product_allocation(
        None,
        backend,
        {"resolve_rule_fn": _resolve_rule},
        is_service_supplier_fn=is_service_supplier_fn,
        resolve_supplier_rule_fn=resolve_supplier_rule_fn,
        is_home_delivery_fn=is_home_delivery_fn,
    )
    coverage_fn = None
    if allocation_fn is not None:
        def coverage_fn(invoice):
            _valid, _errors, allocation = allocation_fn([invoice])
            return bool((allocation or {}).get(invoice.get("name")))

    promote_pending_oc_with_valid_po(doc_names=doc_names)

    return auto_assign_core(
        candidates_fn=get_candidates,
        get_oc_context_fn=get_oc_context,
        get_receipt_bank_fn=get_receipt_bank,
        resolve_emails_fn=partial(get_assignee_emails, cache=cache),
        resolve_assignment_fn=partial(get_assignment_plan, cache=cache),
        resolve_oc_user_fn=resolve_oc_user,
        add_alert_fn=add_assignment_alert,
        resolve_users_fn=resolve_assignee_users,
        add_assignees_fn=add_assignees,
        doc_names=doc_names,
        resolve_rule_fn=_resolve_rule,
        po_exists_fn=_po_exists,
        is_service_supplier_fn=_is_service_supplier_doc,
        po_supplier_match_fn=po_supplier_match,
        assign_without_po=assign_without_po,
        mark_pending_oc_fn=mark_pending_oc,
        cash_always_assign=_cash_always_assign(backend),
        coverage_fn=coverage_fn,
        margin_fn=margin_resolver.epsilon_for,
    )


def _resolve_backend(source):
    """Backend documenteme (GP/BC); default BC si no se puede leer."""
    try:
        value = source.documenteme_backend()
    except Exception:
        return "BC"
    if value in ("GP", "BC"):
        return str(value).upper()
    return "BC"


def _cash_always_assign(backend):
    """El contado se asigna siempre en BC (auto-aprobacion deshabilitada)."""
    return backend != "GP"


@frappe.whitelist()
@automatic_timeline
def auto_assign():
    try:
        assigned = run_auto_assign()
        frappe.db.commit()
        response(200, "Asignacion automatica exitosa", {"assigned": assigned})

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error en asignacion automatica: {}".format(str(error)))


def get_candidates(doc_names=None):
    from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
        claimed_invoice_numbers,
    )
    from qp_supplier_front.uses_cases.documenteme.notification_state import (
        is_pending_ueve,
    )

    filters = {
        "nvfac_esta": ["not in", ["PSA", "BCC", "PA", "PR", "A", "R", "SR", "FE"]],
    }
    if doc_names:
        filters["name"] = ["in", list(doc_names)]

    docs = frappe.get_all(
        "qp_SP_DocumentDetail",
        filters=filters,
        fields=["name", "nvfac_nume", "nvpro_ndoc", "nvfac_orde", "nvfac_totp", "nvfac_stot", "nvfac_esta", "nvfac_ueve", "nvfac_conv", "nvtip_docu", "document_sync_line"],
    )

    # Seleccion manual en curso (recibos reclamados): se excluye del flujo
    # automatico (manual excluye auto).
    claimed = claimed_invoice_numbers()

    candidates = []
    for doc in docs:
        if not is_pending_ueve(doc.get("nvfac_ueve")):
            continue
        if doc.get("nvfac_nume") in claimed:
            continue
        sync_line = doc.get("document_sync_line") or doc.get("nvfac_nume")
        if not sync_line or not frappe.db.exists("qp_SP_DocumentSyncLine", sync_line):
            continue

        assigned_to = frappe.db.get_value("qp_SP_DocumentSyncLine", sync_line, "assigned_to")
        has_assigned_users = bool(frappe.db.exists("qp_SP_SyncLineAssignedUser", {
            "parent": sync_line,
            "parenttype": "qp_SP_DocumentSyncLine",
        }))

        candidates.append({
            "name": doc.get("name"),
            "nvfac_nume": sync_line,
            "nvpro_ndoc": doc.get("nvpro_ndoc"),
            "nvfac_orde": doc.get("nvfac_orde"),
            "nvfac_totp": doc.get("nvfac_totp"),
            "nvfac_stot": doc.get("nvfac_stot"),
            "nvfac_conv": doc.get("nvfac_conv"),
            "nvtip_docu": doc.get("nvtip_docu"),
            "assigned_to": assigned_to,
            "has_assigned_users": has_assigned_users,
            "in_queue": True,
        })

    return candidates


def get_oc_context(purchase_order_number):
    if not purchase_order_number:
        return None

    if not frappe.db.exists("Purchase Order", purchase_order_number):
        return None

    values = frappe.db.get_value(
        "Purchase Order",
        purchase_order_number,
        [
            "qp_oc_type",
            "qp_headquarter",
            "qp_order_confirmation_no",
            "qp_user_id",
            "qp_user_fullname",
        ],
    )
    if values is None:
        return None

    if values[2] != purchase_order_number:
        return None

    return {
        "oc_type": values[0],
        "headquarter": values[1],
        "oc_user_id": values[3],
        "oc_user_fullname": values[4],
    }


def get_receipt_bank(purchase_order_number):
    """Banco de recepciones (name, amount, date, qp_invoice) por OC."""
    return _adapter_get_receipt_bank(
        purchase_order_number, frappe_module=frappe
    )


def get_receipt_total(purchase_order_number):
    """Suma del total de Purchase Receipt por OC (delega en el adapter)."""
    return _adapter_get_receipt_total(
        purchase_order_number, frappe_module=frappe
    )


def new_assignment_cache():
    """Cache de UNA corrida de auto-asignacion (lectura, sin estado global).

    La configuracion de asignacion (qp_SP_OCType, qp_SP_AssignmentConfig y sus
    renglones hijos) se lee del arbol completo y se reutiliza para todas las
    facturas. Antes se recargaba por cada factura (619 configs -> ~1.240
    consultas por factura), lo que convertia el refresco en un N+1 de cientos
    de miles de consultas.

    Se crea nueva en cada corrida: nunca se comparte entre requests ni entre
    documenteme y collection.
    """
    return {"oc_types": None, "assignment_rows": None, "roles": {}}


def _cached_oc_type_records(cache):
    if cache is None:
        return frappe.get_all(
            "qp_SP_OCType", fields=["name", "oc_type", "is_inventariable"]
        )
    if cache.get("oc_types") is None:
        cache["oc_types"] = frappe.get_all(
            "qp_SP_OCType", fields=["name", "oc_type", "is_inventariable"]
        )
    return cache["oc_types"]


def _cached_assignment_rows(cache, oc_type_records):
    if cache is None:
        return _load_assignment_rows(oc_type_records)
    if cache.get("assignment_rows") is None:
        cache["assignment_rows"] = _load_assignment_rows(oc_type_records)
    return cache["assignment_rows"]


def _cached_role_resolver(cache):
    """resolve_role_users memoizado por conjunto de roles (solo con cache)."""
    if cache is None:
        return resolve_role_users
    role_cache = cache["roles"]

    def _resolve(roles):
        key = tuple(sorted(role for role in (roles or []) if role))
        if key not in role_cache:
            role_cache[key] = resolve_role_users(list(key))
        return list(role_cache[key])

    return _resolve


def get_assignee_emails(oc_type, headquarter, has_receipt=None,
                        invoice_type=None, cache=None):
    """Resuelve los emails destino de una factura.

    `cache` es opcional y de alcance por corrida: cuando se pasa, la
    configuracion de asignacion y los roles se leen una sola vez y se
    reutilizan. Sin `cache` se conserva el comportamiento anterior (recarga en
    cada llamada), para no romper llamadores aislados.
    """
    oc_type_records = _cached_oc_type_records(cache)
    oc_type_rows = [
        {"oc_type": row.get("name"), "is_inventariable": row.get("is_inventariable")}
        for row in (oc_type_records or [])
        if row.get("name")
    ]

    if is_inventariable_oc_type(oc_type, oc_type_rows) and headquarter and not sede_exists(headquarter):
        return None

    assignment_rows = _cached_assignment_rows(cache, oc_type_records)
    return resolve_assignee_emails(
        oc_type,
        headquarter,
        oc_type_rows,
        assignment_rows,
        roles_to_users_fn=_cached_role_resolver(cache),
        has_receipt=has_receipt,
        invoice_type=invoice_type,
    )


def get_assignment_plan(oc_type, headquarter, has_receipt=None,
                        invoice_type=None, cache=None):
    """Plan de asignacion con la jerarquia estricta de documenteme."""
    oc_type_records = _cached_oc_type_records(cache)
    oc_type_rows = [
        {"oc_type": row.get("name"), "is_inventariable": row.get("is_inventariable")}
        for row in (oc_type_records or [])
        if row.get("name")
    ]

    if (is_inventariable_oc_type(oc_type, oc_type_rows)
            and headquarter and not sede_exists(headquarter)):
        return {
            "level": None,
            "is_oc_user": False,
            "emails": [],
            "has_configured_users": False,
            "sede": None,
            "oc_type": None,
        }

    assignment_rows = _cached_assignment_rows(cache, oc_type_records)
    return resolve_assignment(
        oc_type,
        headquarter,
        oc_type_rows,
        assignment_rows,
        roles_to_users_fn=_cached_role_resolver(cache),
        has_receipt=has_receipt,
        invoice_type=invoice_type,
    )


HOMOLOGATION_DOCTYPE = "qp_SP_OCUserHomologation"


def resolve_oc_user(oc_user_id):
    """Estado del usuario de la OC: homologacion y registro en User."""
    user_id = (oc_user_id or "").strip()
    if not user_id:
        return {
            "user_id": "",
            "email": None,
            "homologated": False,
            "registered": False,
            "enabled": False,
        }
    email = frappe.db.get_value(
        HOMOLOGATION_DOCTYPE, {"user_id": user_id}, "user")
    if not email:
        return {
            "user_id": user_id,
            "email": None,
            "homologated": False,
            "registered": False,
            "enabled": False,
        }
    registered = bool(frappe.db.exists("User", email))
    enabled = bool(
        registered and frappe.db.get_value("User", email, "enabled"))
    return {
        "user_id": user_id,
        "email": email,
        "homologated": True,
        "registered": registered,
        "enabled": enabled,
    }


def resolve_oc_user_email(oc_user_id):
    """Correo homologado y asignable del usuario de la OC (o None)."""
    state = resolve_oc_user(oc_user_id)
    if state.get("homologated") and state.get("registered") and state.get("enabled"):
        return state.get("email")
    return None


def add_assignment_alert(detail_name, message, alert_type="ErrorUrgente"):
    """Inserta (una sola vez) una alerta de asignacion en la factura."""
    if not detail_name:
        return
    from qp_supplier_front.resources.documenteme._alerts import insert_alert_once
    insert_alert_once(
        detail_name, message, frappe.utils.now(), alert_type=alert_type)


def resolve_role_users(roles):
    """Emails de usuarios habilitados que tengan alguno de los roles."""
    emails = []
    for role in (roles or []):
        if not role:
            continue
        parents = frappe.get_all(
            "Has Role",
            filters={"role": role, "parenttype": "User"},
            pluck="parent",
        )
        if not parents:
            continue
        enabled = frappe.get_all(
            "User",
            filters={"name": ["in", list(parents)], "enabled": 1},
            pluck="name",
        )
        for email in (enabled or []):
            if email and email not in emails:
                emails.append(email)
    return emails


def _load_assignment_rows(oc_type_records=None):
    if oc_type_records is None:
        oc_type_records = frappe.get_all(
            "qp_SP_OCType", fields=["name", "oc_type"]
        )

    configs = frappe.get_all(
        "qp_SP_AssignmentConfig",
        fields=["name", "headquarter", "oc_type", "invoice_type", "is_oc_user"],
    )

    rows = []
    for config in configs:
        child_rows = frappe.get_all(
            "qp_SP_AssignmentConfigUser",
            filters={"parent": config["name"], "parenttype": "qp_SP_AssignmentConfig"},
            fields=["user_email", "receipt_preference"],
        )
        role_rows = frappe.get_all(
            "qp_SP_AssignmentConfigRole",
            filters={"parent": config["name"], "parenttype": "qp_SP_AssignmentConfig"},
            fields=["role"],
        )
        rows.append({
            "headquarter": _normalize_headquarter(config.get("headquarter")),
            "oc_type": _normalize_oc_type(config.get("oc_type"), oc_type_records),
            "invoice_type": config.get("invoice_type"),
            "is_oc_user": config.get("is_oc_user"),
            "user_emails": [row.get("user_email") for row in child_rows],
            "user_preferences": merge_user_preferences(child_rows),
            "user_roles": [row.get("role") for row in role_rows],
        })

    return rows


def resolve_assignee_users(emails):
    users = []
    for email in (emails or []):
        if not email:
            continue
        if frappe.db.exists("User", email) and frappe.db.get_value("User", email, "enabled"):
            if email not in users:
                users.append(email)
    return users


def add_assignees(sync_line_name, users):
    """Agrega usuarios asignados al sync line (idempotente).

    No guarda si no hay usuarios nuevos: evita reescribir la linea por cada
    factura ya asignada en cada refresco.
    """
    line = frappe.get_doc("qp_SP_DocumentSyncLine", sync_line_name)
    existing = {row.user for row in line.assigned_users}

    changed = False
    for user in (users or []):
        if not user or user in existing:
            continue
        line.append("assigned_users", {"user": user})
        existing.add(user)
        changed = True

    if not changed:
        return

    line.save(ignore_permissions=True)
    _record_automatic_assignment(sync_line_name, users)


def _record_automatic_assignment(sync_line_name, users):
    """Deja constancia en el historial de una asignacion automatica.

    El historial registra el evento como automatico (autor "Sistema"), nunca
    como el usuario que disparo el refresco. Solo se escribe cuando
    `add_assignees` agrego usuarios nuevos (idempotente en cada refresco).
    """
    try:
        from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
            RealTimelineAdapter,
        )
        from qp_supplier_front.resources.documenteme.assign import _display_names
        from qp_supplier_front.uses_cases.documenteme.timeline import (
            user_assignment_message,
        )

        message = user_assignment_message(_display_names(users), [])
        timeline = RealTimelineAdapter(frappe_module=frappe)
        doc_names = frappe.get_all(
            "qp_SP_DocumentDetail",
            filters={"document_sync_line": sync_line_name},
            pluck="name",
        )
        for doc_name in (doc_names or []):
            timeline.add_user_assignment(
                doc_name, message, origin=ORIGIN_AUTOMATIC)
    except Exception:
        frappe.log_error(
            frappe.get_traceback(),
            "documenteme auto assign historial",
        )


def mark_pending_oc(detail_name):
    """Marca la factura en "SO" (Sin OC) y lo registra en el timeline."""
    if not detail_name:
        return
    if not frappe.db.exists("qp_SP_DocumentDetail", detail_name):
        return
    current = frappe.db.get_value(
        "qp_SP_DocumentDetail", detail_name, "nvfac_esta")
    if current in ("SO", "SR", "PSA", "BCC", "PA", "PR", "A", "R", "FE"):
        return

    # Llegar sin OC desde el origen no es una transicion: la factura se marca
    # SO sin agregar "En Validación -> Sin OC" al timeline. El cambio si se
    # registra cuando el usuario quita una OC existente (ver
    # purchase_order_reference.assign_purchase_order).
    frappe.db.set_value(
        "qp_SP_DocumentDetail", detail_name, "nvfac_esta", "SO")


def _unique(items):
    unique = []
    for item in (items or []):
        if item and item not in unique:
            unique.append(item)
    return unique


def reassign_to_oc_group(detail_name, cache=None):
    """Prepara la reasignacion de la factura al grupo de su OC.

    Resuelve el grupo `(oc_type, headquarter)` de las OC de la factura. Si no
    resuelve destinatarios, conserva la asignacion actual (nunca deja la
    factura huerfana). Si resuelve, limpia `assigned_to` y `assigned_users`
    del sync line para que el pipeline normal decida: si el banco cubre el
    total no queda asignada (pasa a V) y si no, se asigna al grupo de la OC.

    Retorna un dict con `reassigned`, `previous`, `users`, `emails` y `reason`.
    """
    if not detail_name:
        return {"reassigned": False, "reason": "sin_documento"}

    doc = frappe.get_doc("qp_SP_DocumentDetail", detail_name)
    sync_line = doc.get("document_sync_line")
    if not sync_line:
        return {"reassigned": False, "reason": "sin_sync_line"}

    orders = parse_purchase_orders(doc.get("nvfac_orde"))
    emails = []
    valid_context = False
    if cache is None:
        cache = new_assignment_cache()
    for order in orders:
        oc_context = get_oc_context(order)
        if not oc_context:
            continue
        valid_context = True
        bank = get_receipt_bank(order)
        plan = get_assignment_plan(
            oc_context.get("oc_type"),
            oc_context.get("headquarter"),
            has_receipt=bool(bank),
            invoice_type=INVOICE_TYPE_CREDIT,
            cache=cache,
        )
        homologated = None
        if plan.get("is_oc_user") and oc_context.get("oc_user_id"):
            homologated = resolve_oc_user_email(oc_context.get("oc_user_id"))
        if homologated:
            emails.append(homologated)
            continue
        emails += plan.get("emails") or []

    if not valid_context:
        return {"reassigned": False, "reason": "sin_oc_valida"}

    users = resolve_assignee_users(_unique(emails))
    if not users:
        return {
            "reassigned": False,
            "reason": "sin_grupo",
            "emails": _unique(emails),
        }

    line = frappe.get_doc("qp_SP_DocumentSyncLine", sync_line)
    previous = [row.user for row in line.assigned_users]
    if line.assigned_to:
        previous.append(line.assigned_to)

    line.assigned_to = None
    line.set("assigned_users", [])
    line.save(ignore_permissions=True)

    return {
        "reassigned": True,
        "previous": _unique(previous),
        "users": users,
        "emails": _unique(emails),
    }
