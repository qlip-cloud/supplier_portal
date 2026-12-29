# -*- coding: utf-8 -*-
"""
collection_invoices_memory.py (simulation)
==========================================
Implementacion in-memory del contrato domain/ports/collection_invoices_port.py
sobre simulation/store.MemoryStore. Misma semantica que
resources/collection_accounts/_collection_invoice_base.py pero sin tocar la
base de datos real.

La factura (qp_SP_PurchaseInvoice) se crea en memoria al insertar la cuenta
de cobro (qp_SP_CollectionAccounts) y se evalua a la vez; la aprobacion
actualiza la fila existente (BCC) y marca la cuenta como "Facturado", sin
crear qp_SP_PurchaseInvoiceBC ni eventos.
"""

from qp_supplier_front.simulation.references_memory import (
    memory_get_headquarter,
    memory_get_receipt_bank,
    memory_po_exists,
    memory_release_receipts,
    memory_resolve_rule,
)
from qp_supplier_front.uses_cases.collection_invoices import mapping, naming
from qp_supplier_front.uses_cases.documenteme.auto_assign import (
    auto_assign as auto_assign_core,
    is_inventariable_oc_type,
    resolve_assignee_emails,
)

PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
COLLECTION_ACCOUNT = "qp_SP_CollectionAccounts"
PURCHASE_ORDER = "qp_SP_PurchaseOrder"
PURCHASE_ORDER_ITEM = "qp_SP_PurchaseOrderItem"
NOTIFICATIONS = "qp_SP_PurchaseInvoiceNotification"
ASSIGNED_USERS_CHILD = "qp_SP_PurchaseInvoiceAssignedUser"
PURCHASE_INVOICE_DOC = "qp_SP_PurchaseInvoiceDoc"

GET_DOCS_FIELDS = [
    "name",
    "qp_status",
    "nvfac_fech",
    "nvpro_ndoc",
    "nvfac_nume",
    "nvfac_cufe",
    "nvfac_conv",
    "subtotal",
    "tax",
    "total",
    "currency",
    "purchase_order_id",
    "collection_account",
]


def _now_str():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _now_date():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d")


def _set_fields(store, doctype, name, fields):
    """Aplica varios campos como un solo set_value (dict)."""
    for key, value in (fields or {}).items():
        store.set_value(doctype, name, key, value)


def _insert_invoice_doc(store, pi_name, docs):
    """Registra el archivo adjunto de la cuenta (docs) en el child
    docs_attach de la factura (en memoria). file_id queda vacio (no hay File
    en memoria)."""
    docs = (docs or "").strip()
    if not docs or not pi_name:
        return
    file_name = docs.split("?", 1)[0].rsplit("/", 1)[-1] or "documento"
    store.insert(PURCHASE_INVOICE_DOC, {
        "parent": pi_name,
        "parenttype": PURCHASE_INVOICE,
        "parentfield": "docs_attach",
        "file_name": file_name,
        "file_type": "",
        "file_url": docs,
        "file_id": "",
    })


def memory_insert_notification(store, parent_name, message, now=None,
                               notification_type="Alerta"):
    if not parent_name or not message:
        return None
    store.insert(NOTIFICATIONS, {
        "parent": parent_name,
        "parenttype": PURCHASE_INVOICE,
        "parentfield": "notifications",
        "notification_date": now or _now_str(),
        "notification_type": notification_type,
        "notification_message": message,
        "status": "Abierta",
    })


def memory_resolve_open_notifications(store, parent_name):
    if not parent_name:
        return
    for row in store.query(NOTIFICATIONS, filters={"parent": parent_name}):
        if row.get("status") == "Abierta":
            store.set_value(NOTIFICATIONS, row["name"], "status", "Resuelta")


def memory_po_available(store, purchase_order):
    """Total disponible de una OC en memoria: grand_total menos lo facturado."""
    po = store.get(PURCHASE_ORDER, purchase_order) or {}
    total_due = float(po.get("grand_total") or 0)
    rows = store.query(
        PURCHASE_INVOICE, filters={"purchase_order_id": purchase_order}
    )
    already_invoiced = sum(
        float(row.get("total") or 0) for row in rows
        if row.get("qp_status") != "R"
    )
    return total_due, max(total_due - already_invoiced, 0)


def memory_get_po(store, purchase_order):
    return store.get(PURCHASE_ORDER, purchase_order)


def memory_get_first_po_item(store, purchase_order):
    if not purchase_order:
        return None
    rows = store.query(
        PURCHASE_ORDER_ITEM,
        filters={"parent": purchase_order},
        fields=["item_code"],
        order_by="idx asc, name asc",
        limit=1,
    )
    if not rows:
        return None
    return rows[0].get("item_code")


def _supplier_nit(store, supplier_id):
    supplier_id = supplier_id or ""
    supplier = store.get("Supplier", supplier_id) or {}
    return (supplier.get("tax_id") or supplier_id).strip()


def memory_create_collection_account(store, purchase_order, amount_to_invoice,
                                     observations=None, docs=None,
                                     nvfac_nume=None):
    """Crea la cuenta de cobro y la factura asociada en memoria.

    El name de la cuenta es la clave unica NIT:numero de factura; el numero
    de factura se guarda en nvfac_nume y lo hereda la factura de compra.
    """
    po = memory_get_po(store, purchase_order)
    if not po:
        return {"error": "La orden de compra no existe."}
    total_due, available_amount = memory_po_available(store, purchase_order)
    amount_to_invoice = float(amount_to_invoice or 0)
    if amount_to_invoice <= 0:
        return {"error": "El monto a facturar debe ser mayor a cero."}
    if amount_to_invoice > available_amount:
        return {"error": "El monto a facturar supera el valor disponible."}

    invoice_number = naming.normalize_invoice_number(nvfac_nume)
    if not invoice_number:
        return {"error": "El número de factura es obligatorio."}

    account_name = naming.build_collection_account_name(
        _supplier_nit(store, po.get("supplier")), invoice_number
    )
    if store.exists(COLLECTION_ACCOUNT, account_name):
        return {
            "error": "Ya existe una cuenta de cobro con ese número de factura para el proveedor."
        }

    creation_date = _now_date()
    ca_row = {
        "name": account_name,
        "supplier_id": po.get("supplier"),
        "supplier": po.get("supplier"),
        "purchase_order": purchase_order,
        "nvfac_nume": invoice_number,
        "total_due": total_due,
        "available_amount": available_amount,
        "amount_payable": amount_to_invoice,
        "observations": observations or "",
        "docs": docs or "",
        "status": "Borrador",
        "creation_date": creation_date,
    }
    ca_name = store.insert(COLLECTION_ACCOUNT, ca_row, name=account_name)

    pi_name = memory_create_purchase_invoice(store, ca_name)
    return {
        "name": ca_name,
        "nvfac_nume": invoice_number,
        "available_amount": available_amount,
        "amount_payable": amount_to_invoice,
        "purchase_invoice": pi_name,
    }


def memory_create_purchase_invoice(store, collection_account_name):
    """Crea el qp_SP_PurchaseInvoice en memoria a partir de la cuenta de
    cobro y lo evalua (V si cumple la regla, E si no)."""
    ca = store.get(COLLECTION_ACCOUNT, collection_account_name) or {}
    po = memory_get_po(store, ca.get("purchase_order")) or {}
    amount_payable = float(ca.get("amount_payable") or 0)
    invoice_number = naming.normalize_invoice_number(ca.get("nvfac_nume"))
    now = _now_str()

    pi_row = {
        "invoice_id": "",
        "status": "Abierto",
        "qp_status": "E",
        "qp_sync_flow": "COLLECTION",
        "supplier": ca.get("supplier_id"),
        "purchase_order_id": ca.get("purchase_order"),
        "nvpro_ndoc": ca.get("supplier_id"),
        "nvfac_fech": ca.get("creation_date"),
        "nvfac_nume": invoice_number,
        "nvfac_cufe": "",
        "nvfac_conv": "2",
        "currency": po.get("currency") or "COP",
        "subtotal": amount_payable,
        "tax": 0,
        "total": amount_payable,
        "collection_account": collection_account_name,
        "registration_date": ca.get("creation_date"),
        "creation": now,
        "modified": now,
    }
    pi_name = store.insert(PURCHASE_INVOICE, pi_row)
    if not invoice_number:
        store.set_value(PURCHASE_INVOICE, pi_name, "nvfac_nume", pi_name)
    store.set_value(
        COLLECTION_ACCOUNT, collection_account_name, "purchase_invoice", pi_name
    )

    _insert_invoice_doc(store, pi_name, ca.get("docs"))

    memory_evaluate_purchase_invoice(store, pi_name)
    return pi_name


def _margin_resolver(store):
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.data_facade import (
        DataFacade,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_COLLECTION,
    )

    return ApprovalMarginResolver(
        scope=MARGIN_SCOPE_COLLECTION,
        data=DataFacade(store=store),
    )


def memory_evaluate_purchase_invoice(store, pi_name):
    """Valida la factura (regla de CREDITO: banco de recepciones) y fija V,
    o la deja en E y la asigna automaticamente (sin ErrorUrgente)."""
    row = store.get(PURCHASE_INVOICE, pi_name) or {}
    if not row:
        return {"ok": False, "warnings": []}
    doc = mapping.build_document_dict(row)
    margin_resolver = _margin_resolver(store)
    warnings = mapping.collect_validation_violations(
        [doc],
        lambda po: memory_po_exists(store, po),
        lambda po: memory_get_receipt_bank(store, po),
        resolve_rule_fn=lambda d: memory_resolve_rule(store, d),
        margin_fn=margin_resolver.epsilon_for,
    )
    if warnings:
        first = (warnings[0].get("violations") or [""])[0]
        store.set_value(PURCHASE_INVOICE, pi_name, "qp_status", "E")
        store.set_value(PURCHASE_INVOICE, pi_name, "qp_error_message", first)

        # No cubre el banco de recepciones: asignacion automatica.
        memory_run_collection_auto_assign(store, doc_names=[pi_name])
        return {"ok": False, "warnings": warnings}
    store.set_value(PURCHASE_INVOICE, pi_name, "qp_status", "V")
    store.set_value(PURCHASE_INVOICE, pi_name, "qp_error_message", "")
    memory_resolve_open_notifications(store, pi_name)
    return {"ok": True, "warnings": []}


# =========================================================================
# Asignacion automatica en memoria (credito) sobre qp_SP_PurchaseInvoice
# =========================================================================
def _pi_has_assigned_users(store, pi_name):
    return store.count(
        ASSIGNED_USERS_CHILD,
        filters={"parent": pi_name, "parenttype": PURCHASE_INVOICE},
    ) > 0


def _pi_candidates(store, doc_names=None):
    filters = {"qp_sync_flow": "COLLECTION", "qp_status": ["in", ["E"]]}
    if doc_names:
        filters["name"] = ["in", list(doc_names)]
    rows = store.query(
        PURCHASE_INVOICE,
        filters=filters,
        fields=[
            "name",
            "nvfac_nume",
            "purchase_order_id",
            "subtotal",
            "total",
            "collection_account",
        ],
    )
    candidates = []
    for row in (rows or []):
        if _pi_has_assigned_users(store, row.get("name")):
            continue
        candidates.append({
            "name": row.get("name"),
            # El core compartido usa "nvfac_nume" como identidad de la factura;
            # en collection debe seguir siendo el name de la PI (el numero de
            # factura del proveedor puede repetirse entre proveedores).
            "nvfac_nume": row.get("name"),
            "nvfac_orde": row.get("purchase_order_id"),
            "nvfac_totp": row.get("total") or 0,
            "nvfac_stot": row.get("subtotal") or 0,
            "nvfac_conv": "2",
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        })
    return candidates


def _pi_oc_context(store, purchase_order_number):
    if not purchase_order_number:
        return None
    row = store.get(PURCHASE_ORDER, purchase_order_number)
    if not row:
        return None
    if row.get("qp_order_confirmation_no") != purchase_order_number:
        return None
    return {
        "oc_type": row.get("qp_oc_type"),
        "headquarter": row.get("qp_headquarter"),
    }


def _pi_normalize_headquarter(value):
    if not value:
        return ""
    return str(value).split("\n", 1)[0].strip()


def _pi_normalize_oc_type(value, oc_type_rows):
    value = (value or "").strip()
    if not value:
        return ""
    for row in (oc_type_rows or []):
        if value == row.get("name") or value == row.get("oc_type"):
            return row.get("name")
    return value


def _pi_role_users(store, roles):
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


def _pi_load_assignment_rows(store, oc_type_records=None):
    if oc_type_records is None:
        oc_type_records = store.query(
            "qp_SP_OCType", fields=["name", "oc_type"])
    configs = store.query(
        "qp_SP_AssignmentConfig",
        fields=["name", "headquarter", "oc_type", "invoice_type"],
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
            "headquarter": _pi_normalize_headquarter(config.get("headquarter")),
            "oc_type": _pi_normalize_oc_type(config.get("oc_type"), oc_type_records),
            "invoice_type": config.get("invoice_type"),
            "user_emails": [row.get("user_email") for row in child_rows],
            "user_preferences": {
                row.get("user_email"): row.get("receipt_preference")
                for row in child_rows
            },
            "user_roles": [row.get("role") for row in role_rows],
        })
    return rows


def _pi_assignee_emails(store, oc_type, headquarter, has_receipt=None,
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

    assignment_rows = _pi_load_assignment_rows(store, oc_type_records)
    return resolve_assignee_emails(
        oc_type, headquarter, oc_type_rows, assignment_rows,
        roles_to_users_fn=lambda roles: _pi_role_users(store, roles),
        has_receipt=has_receipt,
        invoice_type=invoice_type)


def _pi_assignee_users(store, emails):
    users = []
    for email in (emails or []):
        if not email:
            continue
        if store.exists("User", email) and store.get_value(
                "User", email, "enabled"):
            if email not in users:
                users.append(email)
    return users


def _pi_add_assignees(store, pi_name, users):
    existing = set(store.query(
        ASSIGNED_USERS_CHILD,
        filters={"parent": pi_name, "parenttype": PURCHASE_INVOICE},
        pluck="user",
    ))
    for user in (users or []):
        if not user or user in existing:
            continue
        store.insert(ASSIGNED_USERS_CHILD, {
            "parent": pi_name,
            "parenttype": PURCHASE_INVOICE,
            "user": user,
        })


def memory_run_collection_auto_assign(store, doc_names=None):
    """Asignacion automatica del escenario sobre el store de la sesion.

    Las facturas de collection son de CREDITO: se asignan cuando su OC no esta
    cubierta por una combinacion exacta de recepciones no consumidas.
    """
    margin_resolver = _margin_resolver(store)
    return auto_assign_core(
        candidates_fn=lambda names=None: _pi_candidates(store, names),
        get_oc_context_fn=lambda po: _pi_oc_context(store, po),
        get_receipt_bank_fn=lambda po: memory_get_receipt_bank(store, po),
        resolve_emails_fn=lambda oc_type, hq, has_receipt=None, invoice_type=None: _pi_assignee_emails(
            store, oc_type, hq, has_receipt=has_receipt,
            invoice_type=invoice_type),
        resolve_users_fn=lambda emails: _pi_assignee_users(store, emails),
        add_assignees_fn=lambda pi, users: _pi_add_assignees(
            store, pi, users),
        doc_names=doc_names,
        margin_fn=margin_resolver.epsilon_for,
    )


def memory_get_docs(store, doc_names):
    rows = store.query(
        PURCHASE_INVOICE,
        filters={"name": ["in", list(doc_names or [])]},
        fields=GET_DOCS_FIELDS,
    )
    return [mapping.build_document_dict(row) for row in rows]


def memory_get_lines(store, doc):
    purchase_order = doc.get("nvfac_orde")
    if not purchase_order:
        return [], "La factura no tiene orden de compra"
    item_code = memory_get_first_po_item(store, purchase_order)
    if not item_code:
        return [], "La orden de compra no tiene items"
    amount_payable = doc.get("nvfac_totp") or doc.get("nvfac_stot") or 0
    line = mapping.build_single_line(
        {"item_code": item_code},
        amount_payable,
        order_no=purchase_order,
    )
    return [line], ""


def memory_mark_collection_account_invoiced(store, doc):
    account_name = doc.get("collection_account")
    if not account_name:
        return
    current = store.get_value(COLLECTION_ACCOUNT, account_name, "status")
    if current != "Facturado":
        store.set_value(COLLECTION_ACCOUNT, account_name, "status", "Facturado")


def memory_persist_invoice(store, doc, doc_number, now, backend="BC"):
    if not doc_number:
        doc_number = doc.get("nvfac_nume") or doc.get("name")
    fields = {
        "invoice_id": doc_number,
        "qp_status": "BCC",
        "qp_creation_backend": backend,
        "qp_is_error": 0,
        "qp_error_message": "",
    }
    tipo = (doc or {}).get("_gp_tipo_factura_doc")
    if tipo is not None:
        fields["gp_tipo_factura_doc"] = tipo
    _set_fields(store, PURCHASE_INVOICE, doc.get("name"), fields)
    memory_resolve_open_notifications(store, doc.get("name"))
    memory_mark_collection_account_invoiced(store, doc)
    if backend == "GP" and not store.exists("qp_SP_PurchaseInvoiceBC", doc_number):
        store.insert("qp_SP_PurchaseInvoiceBC", {
            "invoice_id": doc_number,
            "purchase_invoice": doc.get("name"),
        }, name=doc_number)
    return doc_number


def memory_mark_registered(store, doc, doc_number=None):
    store.set_value(PURCHASE_INVOICE, doc.get("name"), "qp_status", "BCC")
    memory_resolve_open_notifications(store, doc.get("name"))


def memory_mark_error(store, doc, error):
    _set_fields(store, PURCHASE_INVOICE, doc.get("name"), {
        "qp_is_error": 1,
        "qp_error_message": error,
    })
    memory_insert_notification(store, doc.get("name"), error,
                               notification_type="ErrorUrgente")


def memory_mark_duplicate_registered(store, doc, error, now, backend="BC"):
    used_backend = "GP" if backend == "GP" else "BC"
    message = (
        "La factura ya existe en {}; falta el codigo {}. Error: {}"
    ).format(used_backend, used_backend, error)
    _set_fields(store, PURCHASE_INVOICE, doc.get("name"), {
        "qp_status": "BCC",
        "qp_creation_backend": used_backend,
        "qp_is_error": 1,
        "qp_error_message": message,
    })
    memory_insert_notification(
        store, doc.get("name"),
        message,
        now=now,
        notification_type="ErrorUrgente",
    )
    memory_mark_collection_account_invoiced(store, doc)


def memory_reject(store, doc_names, motive, is_invoice_error=False):
    for name in (doc_names or []):
        row = store.get(PURCHASE_INVOICE, name) or {}
        purchase_order = row.get("purchase_order_id")
        invoice_number = row.get("nvfac_nume") or name
        if purchase_order and invoice_number:
            bank = memory_get_receipt_bank(store, purchase_order) or []
            claimed = [
                receipt.get("name") for receipt in bank
                if receipt.get("qp_invoice") == invoice_number
            ]
            if claimed:
                memory_release_receipts(
                    store, {"nvfac_nume": invoice_number}, claimed
                )
        _set_fields(store, PURCHASE_INVOICE, name, {
            "qp_status": "R",
            "qp_motive": motive or "",
            "qp_reject_is_invoice_error": 1 if is_invoice_error else 0,
        })
        memory_resolve_open_notifications(store, name)
        memory_insert_notification(
            store, name,
            "Factura rechazada: {}".format(motive or "Sin motivo"),
            notification_type="Alerta",
        )


def memory_set_confirmation(store, invoice_id, confirmation_id):
    if not invoice_id or not confirmation_id:
        return {"ok": False, "error": "invoice_id y confirmation_id son requeridos"}
    rows = store.query(
        PURCHASE_INVOICE,
        filters={"invoice_id": invoice_id},
        fields=["name"],
        limit=1,
    )
    if not rows:
        return {
            "ok": False,
            "error": "No se encontro una factura con invoice_id {}".format(
                invoice_id
            ),
        }
    _set_fields(store, PURCHASE_INVOICE, rows[0]["name"], {
        "confirmation_id": confirmation_id,
        "qp_status": "A",
    })
    memory_resolve_open_notifications(store, rows[0]["name"])
    return {"ok": True}


def memory_query_purchase_invoices(store, filters=None, fields=None,
                                   order_by=None, start=0, page_length=None):
    return store.query(
        PURCHASE_INVOICE,
        filters=filters or {},
        fields=fields or ["*"],
        order_by=order_by,
        start=start,
        page_length=page_length,
    )