# -*- coding: utf-8 -*-
"""
assign_memory.py (documenteme simulation)
=========================================
Asignacion automatica en memoria: enlaza el nucleo puro de auto-asignacion
(uses_cases/documenteme/auto_assign.py) al MemoryStore de la sesion, replicando
la infraestructura real (resources/documenteme/auto_assign.py) sin Frappe.

En el modo simulador, run_documenteme_auto_assign (sync_all_whitelist) invoca
este modulo en lugar de la implementacion Frappe cuando el facade de datos es
in-memory, para que las facturas sin combinacion exacta de recepciones queden
asignadas a los usuarios configurados (qp_SP_AssignmentConfig).
"""

from qp_supplier_front.simulation import references_memory
from qp_supplier_front.uses_cases.documenteme.auto_assign import (
    auto_assign as auto_assign_core,
    is_inventariable_oc_type,
    merge_user_preferences,
    resolve_assignee_emails,
    resolve_assignment,
)
from qp_supplier_front.uses_cases.documenteme.notification_state import (
    is_pending_ueve,
)


def _sync_line(store, doc):
    line = doc.get("document_sync_line") or doc.get("nvfac_nume")
    if not line or not store.exists("qp_SP_DocumentSyncLine", line):
        return None
    return line


def _has_assigned_users(store, sync_line):
    return store.count(
        "qp_SP_SyncLineAssignedUser",
        filters={"parent": sync_line},
    ) > 0


def _candidates(store, doc_names=None):
    filters = {
        "nvfac_esta": ["not in", ["PSA", "BCC", "PA", "PR", "A", "R", "SR", "FE"]],
    }
    if doc_names:
        filters["name"] = ["in", list(doc_names)]

    docs = store.query(
        "qp_SP_DocumentDetail",
        filters=filters,
        fields=["name", "nvfac_nume", "nvpro_ndoc", "nvfac_orde", "nvfac_totp",
                "nvfac_stot", "nvfac_esta", "nvfac_ueve", "nvfac_conv",
                "nvtip_docu", "document_sync_line"],
    )

    # Seleccion manual en curso (recibos reclamados): se excluye del flujo
    # automatico (manual excluye auto).
    claimed = references_memory.memory_claimed_invoice_numbers(store)

    candidates = []
    for doc in docs:
        if not is_pending_ueve(doc.get("nvfac_ueve")):
            continue
        if doc.get("nvfac_nume") in claimed:
            continue
        sync_line = _sync_line(store, doc)
        if sync_line is None:
            continue
        assigned_to = store.get_value(
            "qp_SP_DocumentSyncLine", sync_line, "assigned_to")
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
            "has_assigned_users": _has_assigned_users(store, sync_line),
            "in_queue": True,
        })

    return candidates


def _oc_context(store, purchase_order_number):
    if not purchase_order_number:
        return None
    row = store.get("qp_SP_PurchaseOrder", purchase_order_number)
    if not row:
        return None
    if row.get("qp_order_confirmation_no") != purchase_order_number:
        return None
    return {
        "oc_type": row.get("qp_oc_type"),
        "headquarter": row.get("qp_headquarter"),
        "oc_user_id": row.get("qp_user_id"),
        "oc_user_fullname": row.get("qp_user_fullname"),
    }


def _normalize_headquarter(value):
    if not value:
        return ""
    return str(value).split("\n", 1)[0].strip()


def _normalize_oc_type(value, oc_type_rows):
    value = (value or "").strip()
    if not value:
        return ""
    for row in (oc_type_rows or []):
        if value == row.get("name") or value == row.get("oc_type"):
            return row.get("name")
    return value


def _role_users(store, roles):
    emails = []
    for role in (roles or []):
        if not role:
            continue
        parents = store.query(
            "Has Role",
            filters={"role": role, "parenttype": "User"},
            pluck="parent",
        )
        for email in (parents or []):
            if email and email not in emails:
                emails.append(email)
    return emails


def _load_assignment_rows(store, oc_type_records=None):
    if oc_type_records is None:
        oc_type_records = store.query(
            "qp_SP_OCType", fields=["name", "oc_type"])
    configs = store.query(
        "qp_SP_AssignmentConfig",
        fields=["name", "headquarter", "oc_type", "invoice_type", "is_oc_user"],
    )
    rows = []
    for config in (configs or []):
        child_rows = store.query(
            "qp_SP_AssignmentConfigUser",
            filters={"parent": config["name"],
                     "parenttype": "qp_SP_AssignmentConfig"},
            fields=["user_email", "receipt_preference"],
        )
        role_rows = store.query(
            "qp_SP_AssignmentConfigRole",
            filters={"parent": config["name"],
                     "parenttype": "qp_SP_AssignmentConfig"},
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


def _assignee_emails(store, oc_type, headquarter, has_receipt=None,
                     invoice_type=None):
    oc_type_records = store.query(
        "qp_SP_OCType", fields=["name", "oc_type", "is_inventariable"])
    oc_type_rows = [
        {"oc_type": row.get("name"),
         "is_inventariable": row.get("is_inventariable")}
        for row in (oc_type_records or [])
        if row.get("name")
    ]

    if (is_inventariable_oc_type(oc_type, oc_type_rows)
            and headquarter
            and not store.exists("qp_md_headquarter", headquarter)):
        return None

    assignment_rows = _load_assignment_rows(store, oc_type_records)
    return resolve_assignee_emails(
        oc_type, headquarter, oc_type_rows, assignment_rows,
        roles_to_users_fn=lambda roles: _role_users(store, roles),
        has_receipt=has_receipt,
        invoice_type=invoice_type)


def _assignment_plan(store, oc_type, headquarter, has_receipt=None,
                     invoice_type=None):
    oc_type_records = store.query(
        "qp_SP_OCType", fields=["name", "oc_type", "is_inventariable"])
    oc_type_rows = [
        {"oc_type": row.get("name"),
         "is_inventariable": row.get("is_inventariable")}
        for row in (oc_type_records or [])
        if row.get("name")
    ]

    if (is_inventariable_oc_type(oc_type, oc_type_rows)
            and headquarter
            and not store.exists("qp_md_headquarter", headquarter)):
        return {
            "level": None, "is_oc_user": False, "emails": [],
            "has_configured_users": False, "sede": None, "oc_type": None,
        }

    assignment_rows = _load_assignment_rows(store, oc_type_records)
    return resolve_assignment(
        oc_type, headquarter, oc_type_rows, assignment_rows,
        roles_to_users_fn=lambda roles: _role_users(store, roles),
        has_receipt=has_receipt,
        invoice_type=invoice_type)


def _oc_user_state(store, oc_user_id):
    user_id = (oc_user_id or "").strip()
    if not user_id:
        return {
            "user_id": "", "email": None, "homologated": False,
            "registered": False, "enabled": False,
        }
    rows = store.query(
        "qp_SP_OCUserHomologation",
        filters={"user_id": user_id},
        fields=["user"],
        limit=1,
    )
    if not rows:
        return {
            "user_id": user_id, "email": None, "homologated": False,
            "registered": False, "enabled": False,
        }
    email = rows[0].get("user")
    if not email:
        return {
            "user_id": user_id, "email": None, "homologated": False,
            "registered": False, "enabled": False,
        }
    registered = bool(store.exists("User", email))
    enabled = bool(
        registered and store.get_value("User", email, "enabled"))
    return {
        "user_id": user_id, "email": email, "homologated": True,
        "registered": registered, "enabled": enabled,
    }


def _assignment_alert(store, detail_name, message, alert_type="ErrorUrgente"):
    if not detail_name:
        return
    existing = store.query(
        "qp_SP_Alert",
        filters={
            "parent": detail_name,
            "status": "Abierta",
            "alert_message": message,
        },
        limit=1,
    )
    if existing:
        return
    from datetime import datetime
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    store.insert("qp_SP_Alert", {
        "parent": detail_name,
        "alert_message": message,
        "alert_type": alert_type,
        "status": "Abierta",
        "alert_date": now,
        "creation": now,
    })


def _assignee_users(store, emails):
    users = []
    for email in (emails or []):
        if not email:
            continue
        if store.exists("User", email) and store.get_value(
                "User", email, "enabled"):
            if email not in users:
                users.append(email)
    return users


def _add_assignees(store, sync_line_name, users):
    existing = set(store.query(
        "qp_SP_SyncLineAssignedUser",
        filters={"parent": sync_line_name},
        pluck="user",
    ))
    for user in (users or []):
        if user in existing:
            continue
        store.insert("qp_SP_SyncLineAssignedUser", {
            "parent": sync_line_name,
            "parenttype": "qp_SP_DocumentSyncLine",
            "user": user,
        })


def run_auto_assign(store, doc_names=None):
    """Asignacion automatica del escenario sobre el store de la sesion.

    En backend BC el contado se asigna SIEMPRE (su aprobacion automatica esta
    deshabilitada temporalmente): con OC usa el grupo de la OC, sin OC usa la
    fila catch-all de tipo Contado. En GP se mantiene la regla de rechazo.
    El flag `assign_invoices_without_po` habilita la cola de credito sin OC.
    """
    from qp_supplier_front.simulation.master_setup_source import (
        MemoryMasterSetupSource,
    )

    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.data_facade import (
        DataFacade,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )

    source = MemoryMasterSetupSource(store)
    assign_without_po = source.assign_without_po_enabled()
    backend = source.documenteme_backend() or "BC"
    margin_resolver = ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME, data=DataFacade(store=store)
    )

    return auto_assign_core(
        candidates_fn=lambda names=None: _candidates(store, names),
        get_oc_context_fn=lambda po: _oc_context(store, po),
        get_receipt_bank_fn=lambda po: _receipt_bank(store, po),
        resolve_emails_fn=lambda oc_type, hq, has_receipt=None, invoice_type=None: _assignee_emails(
            store, oc_type, hq, has_receipt=has_receipt,
            invoice_type=invoice_type),
        resolve_assignment_fn=lambda oc_type, hq, has_receipt=None, invoice_type=None: _assignment_plan(
            store, oc_type, hq, has_receipt=has_receipt,
            invoice_type=invoice_type),
        resolve_oc_user_fn=lambda user_id: _oc_user_state(store, user_id),
        add_alert_fn=lambda detail, message, alert_type: _assignment_alert(
            store, detail, message, alert_type),
        resolve_users_fn=lambda emails: _assignee_users(store, emails),
        add_assignees_fn=lambda line, users: _add_assignees(
            store, line, users),
        doc_names=doc_names,
        resolve_rule_fn=lambda doc: references_memory.memory_resolve_rule(
            store, doc),
        po_exists_fn=lambda po: _po_exists(store, po),
        po_supplier_match_fn=lambda doc: (
            references_memory.memory_po_supplier_match(store, doc)
        ),
        is_service_supplier_fn=lambda doc: (
            references_memory.memory_is_service_supplier(
                store, doc.get("nvpro_ndoc"))
        ),
        assign_without_po=assign_without_po,
        mark_pending_oc_fn=lambda name: memory_mark_pending_oc(store, name),
        cash_always_assign=(backend != "GP"),
        margin_fn=margin_resolver.epsilon_for,
    )


def memory_mark_pending_oc(store, detail_name):
    """Marca la factura simulada en "SO" (Sin OC), sin entrada de timeline.

    Llegar sin OC desde el origen no es una transicion: solo se registra
    cuando el usuario quita una OC existente (assign_purchase_order).
    """
    if not detail_name:
        return
    if not store.exists("qp_SP_DocumentDetail", detail_name):
        return
    old_state = store.get_value(
        "qp_SP_DocumentDetail", detail_name, "nvfac_esta")
    if old_state in ("SO", "SR", "PSA", "BCC", "PA", "PR", "A", "R", "FE"):
        return
    store.set_value("qp_SP_DocumentDetail", detail_name, "nvfac_esta", "SO")


def _po_exists(store, purchase_order):
    if not purchase_order:
        return False
    return store.exists("qp_SP_PurchaseOrder", purchase_order)


def _receipt_bank(store, purchase_order):
    from qp_supplier_front.simulation import references_memory
    return references_memory.memory_get_receipt_bank(store, purchase_order)