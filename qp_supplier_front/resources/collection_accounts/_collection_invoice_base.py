# -*- coding: utf-8 -*-
"""
_collection_invoice_base.py (resources/collection_accounts)
===========================================================
Cablea el nucleo puro de facturas de cuentas de cobro con implementaciones
Frappe. Es el equivalente de _approve_base.py para el nuevo flujo y sirve a
los flujos manual (resources/collection_accounts/collection_invoices.py) y
al modo simulador (runtime.py).

Diferencias frente al flujo documenteme:
  - La factura a registrar es un qp_SP_PurchaseInvoice ya existente (creado
    al insertar la cuenta de cobro): persist_invoice hace UPDATE (nunca
    INSERT) y marca la cuenta de cobro como "Facturado".
  - NO se crea qp_SP_PurchaseInvoiceBC ni se encolan eventos a documenteme:
    la aprobacion acaba en "BCC" y el rechazo es sincrono ("R").
  - Una sola linea BC por factura: primer item de la OC por el monto a
    facturar.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.resources.collection_accounts._notifications import (
    insert_notification,
    resolve_open_notifications,
)
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.documenteme_access import (
    can_assign_bc_invoices,
    can_reassign_documenteme,
    can_see_all_documenteme,
)
from qp_supplier_front.services.role_resolver import has_allowed_role
from qp_supplier_front.services.user_display import resolve_user_display_name
from qp_supplier_front.uses_cases.collection_invoices import mapping
from qp_supplier_front.uses_cases.collection_invoices.approve import (
    approve_collection_invoices,
)

ALLOWED_ROLES = {"Administrador Documenteme", "Administrador Sede Documenteme"}

PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
COLLECTION_ACCOUNT = "qp_SP_CollectionAccounts"
NOTIFICATIONS = "qp_SP_PurchaseInvoiceNotification"
ASSIGNED_USERS_DOCTYPE = "qp_SP_PurchaseInvoiceAssignedUser"
PURCHASE_INVOICE_DOC = "qp_SP_PurchaseInvoiceDoc"
COMMENT_DOCTYPE = "qp_SP_PurchaseInvoiceComment"
COMMENT_READ_DOCTYPE = "qp_SP_PurchaseInvoiceCommentRead"

DEFINITIVE_VIEW_STATES = ("BCC", "PA", "PR", "A", "R")


def _has_permission(user_roles):
    return has_allowed_role(user_roles, ALLOWED_ROLES)


def _make_now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# =========================================================================
# Callbacks de infraestructura (reales)
# =========================================================================
def get_docs(doc_names):
    """Lee los qp_SP_PurchaseInvoice y los convierte al dict documenteme."""
    rows = frappe.get_all(
        PURCHASE_INVOICE,
        filters={"name": ["in", list(doc_names)]},
        fields=[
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
        ],
    )
    return [mapping.build_document_dict(row) for row in rows]


def get_first_po_item(purchase_order):
    """Primer item de la orden de compra (codigo BC + uom + idx) o None."""
    if not purchase_order:
        return None
    items = frappe.db.sql(
        "SELECT item_code, uom, idx FROM `tabPurchase Order Item` "
        "WHERE parent = %s ORDER BY idx ASC, name ASC LIMIT 1",
        purchase_order,
    )
    if not items:
        return None
    item_code, uom, idx = items[0]
    return {
        "item_code": item_code,
        "uom": uom,
        "idx": idx,
    }


def get_lines(doc):
    """Linea unica BC: primer item de la OC por el monto a facturar."""
    purchase_order = doc.get("nvfac_orde")
    if not purchase_order:
        return [], "La factura no tiene orden de compra"
    first_item = get_first_po_item(purchase_order)
    if not first_item or not first_item.get("item_code"):
        return [], "La orden de compra no tiene items"
    amount_payable = doc.get("nvfac_totp") or doc.get("nvfac_stot") or 0
    line = mapping.build_single_line(
        first_item,
        amount_payable,
        order_no=purchase_order,
    )
    return [line], ""


def po_exists(purchase_order):
    if not purchase_order:
        return False
    return bool(frappe.db.exists("Purchase Order", purchase_order))


def get_headquarter(purchase_order):
    if not purchase_order:
        return ""
    return frappe.db.get_value(
        "Purchase Order", purchase_order, "qp_headquarter"
    ) or ""


def receipt_bank(purchase_order):
    """Banco de recepciones (name, amount, date, qp_invoice) por OC."""
    from qp_supplier_front.infrastructure.adapters.documenteme_http_adapter import (
        get_receipt_bank as _adapter_get_receipt_bank,
    )
    return _adapter_get_receipt_bank(purchase_order, frappe_module=frappe)


def consume_receipts(doc, receipt_names):
    """Marca las recepciones asignadas con qp_invoice = nvfac_nume."""
    from qp_supplier_front.resources.documenteme._approve_base import (
        consume_receipts as _documenteme_consume_receipts,
    )
    return _documenteme_consume_receipts(doc, receipt_names)


def mark_collection_account_invoiced(doc):
    """Marca la cuenta de cobro origen como 'Facturado'."""
    account_name = doc.get("collection_account")
    if not account_name:
        return
    current = frappe.db.get_value(
        COLLECTION_ACCOUNT, account_name, "status"
    )
    if current != "Facturado":
        frappe.db.set_value(
            COLLECTION_ACCOUNT, account_name, "status", "Facturado"
        )


def _create_purchase_invoice_bc_reference(doc_number, document_detail_name):
    """Inserta la referencia BC/GP -> PurchaseInvoice si no existe.

    Para las facturas creadas en GP se mantiene la misma referencia que en
    documenteme: una fila en qp_SP_PurchaseInvoiceBC con name = codigo que el
    backend devuelve (invoice_id) y que referencia al qp_SP_PurchaseInvoice.
    Asi el PUT estandar de Frappe sobre qp_SP_PurchaseInvoiceBC puede cargar
    el confirmation_id y el flujo de confirmacion BCC -> A funciona igual que
    con BC. El hook on_update solo reacciona si existe el DocumentDetail (no es
    el caso de collection), por lo que no dispara eventos a documenteme.
    """
    if not doc_number or not document_detail_name:
        return
    if frappe.db.exists("qp_SP_PurchaseInvoiceBC", doc_number):
        return
    bc_doc = frappe.get_doc({
        "doctype": "qp_SP_PurchaseInvoiceBC",
        "invoice_id": doc_number,
        "purchase_invoice": document_detail_name,
    })
    bc_doc.insert(ignore_permissions=True)


def persist_invoice(doc, doc_number, now, backend="BC"):
    """Actualiza la fila existente del qp_SP_PurchaseInvoice y la cuenta
    de cobro. Nunca inserta (la factura ya existe desde la cuenta de cobro).

    backend registra el origen de la creacion (BC o GP) en qp_creation_backend.
    Cuando la creacion es en GP se inserta ademas la referencia
    qp_SP_PurchaseInvoiceBC (name = invoice_id) para que la confirmacion
    externa BCC -> A funcione igual que con BC.
    """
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
    frappe.db.set_value(
        PURCHASE_INVOICE,
        doc.get("name"),
        fields,
    )
    resolve_open_notifications(doc.get("name"))
    mark_collection_account_invoiced(doc)
    if backend == "GP":
        _create_purchase_invoice_bc_reference(doc_number, doc.get("name"))
    return doc_number


def _persist_for_backend(backend):
    """Envoltorio de persist_invoice con el backend fijado (BC o GP).
    Mantiene la firma (doc, doc_number, now) del core."""
    def persist(doc, doc_number, now):
        return persist_invoice(doc, doc_number, now, backend=backend)

    return persist


def mark_registered(doc, doc_number):
    frappe.db.set_value(
        PURCHASE_INVOICE, doc.get("name"), "qp_status", "BCC"
    )
    resolve_open_notifications(doc.get("name"))


def mark_error(doc, error):
    frappe.db.set_value(
        PURCHASE_INVOICE,
        doc.get("name"),
        {
            "qp_is_error": 1,
            "qp_error_message": error,
        },
    )
    insert_notification(
        doc.get("name"),
        error,
        notification_type="ErrorUrgente",
    )


def mark_duplicate_registered(doc, error, now, backend="BC"):
    """La factura ya existe en el backend de creacion (BC o GP): el codigo
    no es recuperable. Se marca BCC sin invoice_id y la cuenta de cobro como
    facturada. El mensaje nombra el backend (BC o GP) que reporto el duplicado.
    """
    used_backend = "GP" if backend == "GP" else "BC"
    message = (
        "La factura ya existe en {}; falta el codigo {}. Error: {}"
    ).format(used_backend, used_backend, error)
    frappe.db.set_value(
        PURCHASE_INVOICE,
        doc.get("name"),
        {
            "qp_status": "BCC",
            "qp_creation_backend": used_backend,
            "qp_is_error": 1,
            "qp_error_message": message,
        },
    )
    insert_notification(
        doc.get("name"),
        message,
        now=now,
        notification_type="ErrorUrgente",
    )
    mark_collection_account_invoiced(doc)


def _mark_duplicate_for_backend(backend):
    """Envoltorio de mark_duplicate_registered con el backend fijado (BC o
    GP). Mantiene la firma (doc, error, now) del core."""
    def mark(doc, error, now):
        return mark_duplicate_registered(doc, error, now, backend=backend)

    return mark


def parse_doc_numbers(response):
    if not isinstance(response, dict):
        return []
    return response.get("invoices") or []


def attach_notification_info(rows, data=None):
    """Adjunta a cada fila de qp_SP_PurchaseInvoice la info de notificaciones
    (abiertas y urgentes) para pintar el icono de la columna.

    Con data (facade) lee del store (memoria si simulacion); sin data usa
    frappe (real).
    """
    names = [row.get("name") for row in (rows or []) if row.get("name")]
    if not names:
        return rows

    if data is not None:
        notifications = data.get_all(
            NOTIFICATIONS,
            filters={"parent": ["in", names]},
            fields=["parent", "notification_type", "status"],
        )
    else:
        notifications = frappe.get_all(
            NOTIFICATIONS,
            filters={"parent": ["in", names]},
            fields=["parent", "notification_type", "status"],
        )

    counts = {}
    for item in notifications or []:
        parent = item.get("parent")
        info = counts.setdefault(parent, {"open": 0, "urgent": 0, "count": 0})
        info["count"] += 1
        if item.get("status") == "Abierta":
            info["open"] += 1
            if item.get("notification_type") == "ErrorUrgente":
                info["urgent"] += 1

    for row in (rows or []):
        info = counts.get(row.get("name")) or {}
        row["notification_open"] = info.get("open", 0)
        row["notification_urgent"] = info.get("urgent", 0)
        row["notification_count"] = info.get("count", 0)

    return rows


def _resolve_references(data):
    """Adaptador de referencias de compras (real o memoria segun data)."""
    if data is not None:
        return data.references
    from qp_supplier_front.infrastructure.adapters.reference_source import (
        RealReferenceSource,
    )
    return RealReferenceSource()


def role_context(user_roles, is_administrator=False):
    """Flags de UI alineados con documenteme para botones/acciones."""
    roles = list(user_roles or [])
    return {
        "is_administrator": bool(is_administrator),
        "can_reassign": can_reassign_documenteme(roles),
        "can_assign_bc": can_assign_bc_invoices(roles),
        "can_see_all": can_see_all_documenteme(roles),
    }


def _all_rows(doctype, filters=None, fields=None, data=None):
    try:
        if data is not None:
            return data.get_all(
                doctype, filters=filters, fields=fields
            ) or []
        return frappe.get_all(
            doctype, filters=filters, fields=fields
        ) or []
    except Exception:
        return []


def resolve_supplier_ids_by_name(term, data=None):
    """Ids de proveedor cuyo nombre coincide (contiene) con term.

    Consulta Supplier (nombre comercial), qp_SP_Supplier (tax_id/name) y la
    cuenta de cobro (campo Data supplier con el nombre copiado). Devuelve
    lista ordenada sin duplicados. En memoria trabaja sobre el facade.
    """
    text = str(term or "").strip()
    if not text:
        return []
    pattern = "%{}%".format(text)
    ids = set()

    for row in _all_rows(
        "Supplier",
        filters={"supplier_name": ["like", pattern]},
        fields=["name"],
        data=data,
    ):
        if row.get("name"):
            ids.add(row.get("name"))

    for row in _all_rows(
        "Supplier",
        filters={"name": ["like", pattern]},
        fields=["name"],
        data=data,
    ):
        if row.get("name"):
            ids.add(row.get("name"))

    for row in _all_rows(
        "Supplier",
        filters={"tax_id": ["like", pattern]},
        fields=["name"],
        data=data,
    ):
        if row.get("name"):
            ids.add(row.get("name"))

    for row in _all_rows(
        "qp_SP_Supplier",
        filters={"tax_id": ["like", pattern]},
        fields=["name"],
        data=data,
    ):
        if row.get("name"):
            ids.add(row.get("name"))

    for row in _all_rows(
        "qp_SP_Supplier",
        filters={"name": ["like", pattern]},
        fields=["name"],
        data=data,
    ):
        if row.get("name"):
            ids.add(row.get("name"))

    for row in _all_rows(
        COLLECTION_ACCOUNT,
        filters={"supplier": ["like", pattern]},
        fields=["supplier_id"],
        data=data,
    ):
        if row.get("supplier_id"):
            ids.add(row.get("supplier_id"))

    return sorted(ids)


def attach_supplier_info(rows, data=None):
    """Adjunta el nombre visible del proveedor a cada fila.

    - row["nvpro_nomb"] / row["supplier_name"]: nombre del proveedor.
    Resuelve por Supplier.supplier_name (batch), con fallback a la cuenta de
    cobro (campo Data supplier) y al id del proveedor.
    """
    names = [row.get("name") for row in (rows or []) if row.get("name")]
    if not names:
        return rows

    supplier_ids = sorted({
        row.get("supplier")
        for row in (rows or [])
        if row.get("supplier")
    })
    supplier_names = {}
    if supplier_ids:
        for supplier in _all_rows(
            "Supplier",
            filters={"name": ["in", supplier_ids]},
            fields=["name", "supplier_name"],
            data=data,
        ):
            supplier_name = (
                supplier.get("supplier_name")
                or supplier.get("name")
                or ""
            )
            supplier_names[supplier.get("name")] = supplier_name

    account_names = sorted({
        row.get("collection_account")
        for row in (rows or [])
        if row.get("collection_account")
    })
    account_supplier = {}
    if account_names:
        for account in _all_rows(
            COLLECTION_ACCOUNT,
            filters={"name": ["in", account_names]},
            fields=["name", "supplier"],
            data=data,
        ):
            account_supplier[account.get("name")] = (
                account.get("supplier") or ""
            )

    for row in (rows or []):
        supplier = row.get("supplier") or ""
        display = (
            supplier_names.get(supplier)
            or account_supplier.get(row.get("collection_account"))
            or supplier
            or row.get("nvpro_ndoc")
            or ""
        )
        row["nvpro_nomb"] = display
        row["supplier_name"] = display

    return rows


def attach_reception_info(rows, data=None):
    """Enriquece cada fila de qp_SP_PurchaseInvoice para la lista (formato
    documenteme).

    - row["recepciones"]: recibos visibles de la OC (el banco de la factura)
      para la columna Recepcion.
    - row["productos_orden_compra"]: items de la OC (tabla 2 del detalle).
    - row["ordenes_compra"]: lista de OC de la factura (una en collection).
    - row["ordenes_compra_detalle"]: grupos por OC para el detalle.
    - row["detail_lines"]: linea unica derivada del primer item de la OC y
      el monto de la factura (collection no guarda lineas propias).
    - row["allowance_charges"]: lista vacia (collection no registra cargos).
    - row["recepciones_detalle"]: recibos de la OC agrupados por recibo
      (tabla 3 del detalle), con sus productos. En estados no definitivos se
      listan todos los recibos de la OC marcando claimed/selectable; en
      definitivos solo los reclamados por la factura y sin seleccion.
    - row["recepciones_detalle_por_oc"]: banco agrupado por OC.
    - row["hide_unselected_recibos"]: True en estados definitivos (solo se
      muestran los reclamados por la factura).

    Con data (facade) lee del store (memoria si simulacion); sin data usa
    frappe (real).
    """
    from qp_supplier_front.services.enrich_document_detail import (
        build_po_products,
        build_receipt_products,
    )

    refs = _resolve_references(data)

    for row in (rows or []):
        purchase_order = row.get("purchase_order_id") or ""
        invoice_number = row.get("nvfac_nume") or ""
        definitive = row.get("qp_status") in DEFINITIVE_VIEW_STATES

        row["hide_unselected_recibos"] = definitive
        po_products = (
            build_po_products(refs.po_items(purchase_order))
            if purchase_order
            else []
        )
        row["productos_orden_compra"] = po_products
        row["ordenes_compra"] = (
            [purchase_order] if purchase_order else []
        )
        row["ordenes_compra_detalle"] = (
            [{"numero": purchase_order, "productos": po_products}]
            if purchase_order else []
        )
        amount = float(row.get("subtotal") or row.get("total") or 0)
        first_product = po_products[0] if po_products else {}
        row["detail_lines"] = [{
            "nvpro_codi": first_product.get("codigo") or "",
            "nvuni_desc": first_product.get("udm") or "",
            "nvdet_tcan": 1,
            "nvdet_valo": amount,
            "nvdet_vdes": 0,
            "nvdet_stot": amount,
            "precio_difiere": False,
            "precio_grupo": None,
        }] if first_product else []
        row["allowance_charges"] = []

        bank = []
        all_receipts = []
        if purchase_order:
            all_receipts = refs.receipts_for(purchase_order) or []
            if invoice_number:
                bank = refs.bank_for_invoice(
                    purchase_order, invoice_number
                ) or []
        visible_bank = (
            [item for item in bank if item.get("claimed_by_me")]
            if definitive else bank
        )

        # Etiquetas por recibo (supplier_delivery_note o name) para badges y
        # detalle. Los badges muestran el banco de la OC (igual que el
        # detalle): antes de la aprobacion los recibos no estan reclamados
        # (qp_invoice vacio) y con la regla de "solo asignados" el badge
        # quedaria en blanco, a diferencia de documenteme.
        labels = {
            receipt.get("name"):
                receipt.get("supplier_delivery_note") or receipt.get("name")
            for receipt in all_receipts
        }
        row["recepciones"] = [
            labels.get(item.get("name")) or item.get("name")
            for item in visible_bank
        ]

        if definitive:
            detail_rows = [
                dict(item, selectable=False) for item in visible_bank
            ]
        else:
            bank_by_name = {
                item.get("name"): item for item in bank
            }
            detail_rows = []
            for receipt in all_receipts:
                name = receipt.get("name")
                bank_row = bank_by_name.get(name) or {}
                detail_rows.append({
                    "name": name,
                    "amount": receipt.get("total") or 0,
                    "date": receipt.get("posting_date"),
                    "claimed_by_me": bool(bank_row.get("claimed_by_me")),
                    "selectable": (
                        bool(bank_row.get("selectable"))
                        if bank_row else False
                    ),
                    "qp_invoice": bank_row.get("qp_invoice"),
                })

        names = [item.get("name") for item in detail_rows if item.get("name")]
        items = refs.receipt_items_for(names) if names else []
        products = build_receipt_products(items)

        products_by_receipt = {}
        for item, product in zip(items, products):
            products_by_receipt.setdefault(item.get("parent"), []).append(product)

        row["recepciones_detalle"] = [
            {
                "name": item.get("name"),
                "etiqueta": labels.get(item.get("name")) or item.get("name"),
                "oc": purchase_order,
                "fecha": item.get("date"),
                "monto": item.get("amount") or 0,
                "claimed_by_me": item.get("claimed_by_me"),
                "selectable": item.get("selectable", False),
                "productos": products_by_receipt.get(item.get("name"), []),
            }
            for item in detail_rows
        ]
        row["recepciones_detalle_por_oc"] = (
            [{"numero": purchase_order, "recibos": row["recepciones_detalle"]}]
            if purchase_order and row["recepciones_detalle"] else []
        )

    return rows


def attach_assignment_info(rows, data=None):
    """Adjunta a cada fila de qp_SP_PurchaseInvoice los usuarios asignados
    (child assigned_users) con su nombre completo.

    - row["assigned_to_names"]: lista de nombres de los asignados.
    - row["assigned_to_name"]: texto multilinea "Asignado a:\n- name..." o None.

    Con data (facade) lee del store (memoria si simulacion); sin data usa
    frappe (real).
    """
    names = [row.get("name") for row in (rows or []) if row.get("name")]
    if not names:
        return rows

    if data is not None:
        children = data.get_all(
            ASSIGNED_USERS_DOCTYPE,
            filters={"parent": ["in", names], "parenttype": PURCHASE_INVOICE},
            fields=["parent", "user"],
        )
    else:
        children = frappe.get_all(
            ASSIGNED_USERS_DOCTYPE,
            filters={"parent": ["in", names], "parenttype": PURCHASE_INVOICE},
            fields=["parent", "user"],
        )

    user_ids = sorted({
        item.get("user") for item in children if item.get("user")
    })
    full_names = {}
    if user_ids:
        if data is not None:
            users = data.get_all(
                "User",
                filters={"name": ["in", user_ids]},
                fields=["name", "full_name"],
            )
        else:
            users = frappe.get_all(
                "User",
                filters={"name": ["in", user_ids]},
                fields=["name", "full_name"],
            )
        full_names = {
            user.get("name"): resolve_user_display_name(
                user.get("full_name"), user.get("name"))
            for user in (users or [])
        }

    by_parent = {}
    for item in children or []:
        by_parent.setdefault(item.get("parent"), []).append(item.get("user"))

    for row in (rows or []):
        user_ids_row = by_parent.get(row.get("name")) or []
        names_row = [
            full_names.get(user_id) or user_id
            for user_id in user_ids_row
        ]
        row["assigned_to_names"] = names_row
        row["assigned_to_name"] = (
            "Asignado a:\n" + "\n".join("- " + name for name in names_row)
            if names_row
            else None
        )

    return rows


def _guess_doc_type(file_name):
    """Tipo de archivo derivado de la extension (p. ej. 'pdf' -> 'PDF')."""
    parts = (file_name or "").rsplit(".", 1)
    if len(parts) == 2 and parts[1].strip():
        return parts[1].strip().upper()
    return ""


def _account_docs_by_name(account_names, data=None):
    """Docs (Attach URL) de las cuentas de cobro, agrupados por cuenta."""
    account_names = [
        name for name in (account_names or []) if name
    ]
    if not account_names:
        return {}

    if data is not None:
        accounts = data.get_all(
            COLLECTION_ACCOUNT,
            filters={"name": ["in", account_names]},
            fields=["name", "docs"],
        )
    else:
        accounts = frappe.get_all(
            COLLECTION_ACCOUNT,
            filters={"name": ["in", account_names]},
            fields=["name", "docs"],
        )

    return {
        account.get("name"): (account.get("docs") or "").strip()
        for account in (accounts or [])
        if (account.get("docs") or "").strip()
    }


def attach_document_info(rows, data=None):
    """Adjunta a cada fila de qp_SP_PurchaseInvoice el resumen de sus
    documentos adjuntos (child docs_attach).

    - row["doc_count"]: cantidad de archivos adjuntos de la factura.
    - row["non_xml_count"]: cantidad de archivos no-XML (para el icono de
      descarga).

    Cuando la factura no tiene adjuntos no-XML en el child, se cae al
    documento de la cuenta de cobro (docs de qp_SP_CollectionAccounts), de
    modo que el icono de descarga se pinta aunque el docs_attach no se haya
    propagado (p. ej. facturas creadas antes de ese feature).

    Con data (facade) lee del store (memoria si simulacion); sin data usa
    frappe (real).
    """
    names = [row.get("name") for row in (rows or []) if row.get("name")]
    if not names:
        return rows

    if data is not None:
        docs = data.get_all(
            PURCHASE_INVOICE_DOC,
            filters={
                "parent": ["in", names],
                "parenttype": PURCHASE_INVOICE,
            },
            fields=["parent", "file_type"],
        )
    else:
        docs = frappe.get_all(
            PURCHASE_INVOICE_DOC,
            filters={
                "parent": ["in", names],
                "parenttype": PURCHASE_INVOICE,
            },
            fields=["parent", "file_type"],
        )

    docs_by_parent = {}
    for doc in docs or []:
        docs_by_parent.setdefault(doc.get("parent"), []).append(doc)

    account_docs_by_name = _account_docs_by_name(
        [row.get("collection_account") for row in (rows or [])],
        data=data,
    )

    for row in (rows or []):
        row_docs = docs_by_parent.get(row.get("name")) or []
        has_non_xml = any(
            (doc.get("file_type") or "").upper() != "XML"
            for doc in row_docs
        )

        # Fallback al documento de la cuenta de cobro cuando la factura no
        # tiene adjuntos no-XML (icono de descarga verde/downloadable).
        if not has_non_xml:
            account_docs = account_docs_by_name.get(
                row.get("collection_account")
            )
            if account_docs and _guess_doc_type(account_docs).upper() != "XML":
                row_docs = list(row_docs) + [{
                    "file_url": account_docs,
                    "file_type": _guess_doc_type(account_docs),
                }]
                docs_by_parent[row.get("name")] = row_docs

        row["doc_count"] = len(row_docs)
        row["non_xml_count"] = len([
            doc for doc in row_docs
            if (doc.get("file_type") or "").upper() != "XML"
        ])

    return rows


def _comment_session_user(data):
    """Usuario activo (real: sesion; memoria: Administrator)."""
    if data is not None:
        return "Administrator"
    return getattr(frappe.session, "user", "Administrator")


def _comment_own_name(data, user):
    """Nombre visible del usuario (real: fullname; memoria: Administrator)."""
    if data is not None:
        return "Administrator"
    try:
        return frappe.utils.get_fullname(user) or user
    except Exception:
        return user


def attach_comment_info(rows, data=None):
    """Adjunta a cada fila de qp_SP_PurchaseInvoice el resumen de su
    conversacion (child comments + comment_read).

    - row["comment_count"]: cantidad de comentarios de la factura.
    - row["has_unread_comment"]: True si el usuario actual tiene comentarios
      ajenos posteriores a su ultima lectura.

    Con data (facade) lee del store (memoria si simulacion); sin data usa
    frappe (real).
    """
    names = [row.get("name") for row in (rows or []) if row.get("name")]
    if not names:
        return rows

    user = _comment_session_user(data)
    own = _comment_own_name(data, user)

    if data is not None:
        comments = data.get_all(
            COMMENT_DOCTYPE,
            filters={"parent": ["in", names]},
            fields=["parent", "entry_by", "entry_date"],
        )
        reads = data.get_all(
            COMMENT_READ_DOCTYPE,
            filters={"parent": ["in", names], "user": user},
            fields=["parent", "last_read"],
        )
    else:
        comments = frappe.get_all(
            COMMENT_DOCTYPE,
            filters={"parent": ["in", names]},
            fields=["parent", "entry_by", "entry_date"],
        )
        reads = frappe.get_all(
            COMMENT_READ_DOCTYPE,
            filters={"parent": ["in", names], "user": user},
            fields=["parent", "last_read"],
        )

    comments_by_parent = {}
    for comment in comments or []:
        comments_by_parent.setdefault(comment.get("parent"), []).append(comment)

    last_read_by_parent = {
        read.get("parent"): read.get("last_read")
        for read in reads or []
    }

    for row in (rows or []):
        doc_comments = comments_by_parent.get(row.get("name")) or []
        last_read = last_read_by_parent.get(row.get("name"))
        row["comment_count"] = len(doc_comments)
        row["has_unread_comment"] = any(
            (comment.get("entry_by") or "") != own
            and str(comment.get("entry_date") or "")
            and not (last_read and str(comment.get("entry_date")) <= str(last_read))
            for comment in doc_comments
        )

    return rows


def send_purchase_invoice_request(endpoint_code, payload):
    """Envia el payload a BC (middleware) y registra el request log."""
    from qp_supplier_front.resources.documenteme._approve_base import (
        send_purchase_invoice_request as _documenteme_send,
    )
    return _documenteme_send(endpoint_code, payload)


def send_purchase_invoice_request_gp(endpoint_code, payload):
    """Envia el payload a GP (bearer alpla) y registra el request log.

    Reutiliza el sender GP de documenteme (misma normalizacion al contrato BC).
    """
    from qp_supplier_front.resources.documenteme._approve_base import (
        send_purchase_invoice_request_gp as _documenteme_send_gp,
    )
    return _documenteme_send_gp(endpoint_code, payload)


# =========================================================================
# Orquestacion compartida
# =========================================================================
def _collection_margin_resolver(components=None):
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_COLLECTION,
    )
    from qp_supplier_front.resources.collection_accounts import runtime

    comp = components or runtime.resolve()
    return ApprovalMarginResolver(
        scope=MARGIN_SCOPE_COLLECTION,
        data=comp.get("data"),
        frappe_module=frappe,
    )


COLLECTION_ACTIVE_STATES = ("E", "V", "T")


def _active_invoice_count(purchase_order, data=None):
    """Facturas de collection activas (E/V/T) de la misma OC.

    Se usa para el caso relajado de auto-aplicacion de recepciones: la OC
    debe estar asociada a una sola factura activa.
    """
    if not purchase_order:
        return 0
    filters = {
        "qp_sync_flow": "COLLECTION",
        "purchase_order_id": purchase_order,
        "qp_status": ["in", list(COLLECTION_ACTIVE_STATES)],
    }
    get_all = data.get_all if data is not None else frappe.get_all
    rows = get_all(
        PURCHASE_INVOICE, filters=filters, fields=["name"]
    ) or []
    return len(rows)


def _release_claimed_receipts(doc, components, receipt_bank_fn):
    """Libera los recibos reclamados por ESTA factura (qp_invoice)."""
    purchase_order = doc.get("nvfac_orde")
    invoice_number = doc.get("nvfac_nume")
    if not purchase_order or not invoice_number:
        return
    bank = receipt_bank_fn(purchase_order) or []
    claimed = [
        row.get("name") for row in bank
        if row.get("qp_invoice") == invoice_number
    ]
    if not claimed:
        return
    release_fn = components.get("release_receipts_fn")
    if release_fn is None:
        from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
            release_receipts as release_fn,
        )
    release_fn(doc, claimed)


def _build_manual_receipt_selection(doc_names, components=None):
    """Seleccion de recepciones aplicadas para la aprobacion manual.

    Para cada factura de collection (credito con OC):
    - usa las recepciones ya aplicadas/reclamadas (qp_invoice == nvfac_nume);
    - si no hay aplicadas y la OC esta en el caso relajado (una sola recepcion
      disponible y una sola factura activa), aplica automaticamente esa
      recepcion;
    - en otro caso no agrega seleccion (el core bloquea "debe aplicar").

    Retorna {doc_name: [receipt_names]}.
    """
    from qp_supplier_front.resources.collection_accounts import runtime
    from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
        unconsumed_receipts,
    )
    from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
        is_locked_for_user,
    )

    components = components or runtime.resolve()
    data = components.get("data")
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    claim_fn = components.get("claim_receipts_fn")

    selection = {}
    for doc in get_docs_fn(doc_names):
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
        if is_locked_for_user(doc.get("nvfac_esta"), is_super=False):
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


def collect_document_violations(doc_names):
    """Violaciones de seleccion manual por factura (sin side effects).

    Las facturas de collection son de CREDITO: la aprobacion manual exige
    recibos aplicados cuando la OC tiene recepciones disponibles, salvo el
    caso relajado (una sola recepcion + una sola factura activa). Devuelve
    [{"nvfac_nume", "violations": [...], "blocking": bool}].
    """
    from qp_supplier_front.resources.collection_accounts import runtime
    from qp_supplier_front.uses_cases.documenteme.approve import (
        collect_selection_violations,
    )

    components = runtime.resolve()
    data = components.get("data")
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    po_exists_fn = cb.get("po_exists_fn", po_exists)
    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    docs = get_docs_fn(doc_names)
    return collect_selection_violations(
        docs,
        po_exists_fn,
        receipt_bank_fn,
        lambda purchase_order: _active_invoice_count(purchase_order, data),
        margin_fn=_collection_margin_resolver(components).epsilon_for,
    )


def approve_collection_invoices_core(doc_names, send_request_fn=None,
                                     force=False, backend="BC"):
    from qp_supplier_front.resources.collection_accounts import runtime
    from qp_supplier_front.uses_cases.documenteme.approve import (
        make_invoice_builder,
    )

    components = runtime.resolve()
    margin_resolver = _collection_margin_resolver(components)

    if send_request_fn is None:
        if backend == "GP":
            send_request_fn = components.get("send_request_gp_fn") \
                or send_purchase_invoice_request_gp
        else:
            send_request_fn = components.get("send_request_fn") \
                or send_purchase_invoice_request

    cb = components.get("approve_callbacks") or {}

    used_backend = "GP" if backend == "GP" else "BC"
    persist_invoice_fn = cb.get("persist_invoice_fn")
    if persist_invoice_fn is None:
        persist_invoice_fn = _persist_for_backend(used_backend)
    else:
        _base_persist = persist_invoice_fn

        def _persist_with_backend(doc, doc_number, now):
            return _base_persist(doc, doc_number, now, backend=used_backend)

        persist_invoice_fn = _persist_with_backend

    mark_duplicate_registered_fn = cb.get("mark_duplicate_registered_fn")
    if mark_duplicate_registered_fn is None:
        mark_duplicate_registered_fn = _mark_duplicate_for_backend(used_backend)
    else:
        _base_mark = mark_duplicate_registered_fn

        def _mark_duplicate_with_backend(doc, error, now):
            return _base_mark(doc, error, now, backend=used_backend)

        mark_duplicate_registered_fn = _mark_duplicate_with_backend

    build_invoice_fn = cb.get("build_invoice_fn")
    if build_invoice_fn is None and backend == "GP":
        build_invoice_fn = make_invoice_builder("collection", backend="GP")
    if backend == "GP" and build_invoice_fn is not None:
        from qp_supplier_front.resources.documenteme._approve_base import (
            _capture_gp_tipo,
        )
        build_invoice_fn = _capture_gp_tipo(build_invoice_fn)

    selected_receipts = _build_manual_receipt_selection(doc_names, components)

    result = approve_collection_invoices(
        doc_names,
        get_docs_fn=cb.get("get_docs_fn", get_docs),
        get_lines_fn=cb.get("get_lines_fn", get_lines),
        get_headquarter_fn=cb.get("get_headquarter_fn", get_headquarter),
        po_exists_fn=cb.get("po_exists_fn", po_exists),
        receipt_bank_fn=cb.get("receipt_bank_fn", receipt_bank),
        send_request_fn=send_request_fn,
        parse_doc_numbers_fn=cb.get("parse_doc_numbers_fn", parse_doc_numbers),
        persist_invoice_fn=persist_invoice_fn,
        mark_registered_fn=cb.get("mark_registered_fn", mark_registered),
        mark_error_fn=cb.get("mark_error_fn", mark_error),
        mark_duplicate_registered_fn=mark_duplicate_registered_fn,
        consume_receipts_fn=cb.get("consume_receipts_fn", consume_receipts),
        commit_fn=frappe.db.commit,
        now=_make_now(),
        force=force,
        resolve_rule_fn=cb.get("resolve_rule_fn", resolve_rule),
        build_invoice_fn=build_invoice_fn,
        margin_fn=margin_resolver.epsilon_for,
        selected_receipts=selected_receipts,
    )
    return result


def reject(doc_names, motive, is_invoice_error=False):
    """Rechazo manual SINCRONO: cambia el estado local a 'R' y libera los
    recibos reclamados por la factura."""
    from qp_supplier_front.resources.collection_accounts import runtime

    components = runtime.resolve()
    cb = components.get("approve_callbacks") or {}
    get_docs_fn = cb.get("get_docs_fn", get_docs)
    receipt_bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    docs_by_name = {
        doc.get("name"): doc for doc in (get_docs_fn(doc_names) or [])
    }

    for name in doc_names:
        doc = docs_by_name.get(name)
        if doc is not None:
            _release_claimed_receipts(doc, components, receipt_bank_fn)
        frappe.db.set_value(
            PURCHASE_INVOICE,
            name,
            {
                "qp_status": "R",
                "qp_motive": motive or "",
                "qp_reject_is_invoice_error": 1 if is_invoice_error else 0,
            },
        )
        resolve_open_notifications(name)
        insert_notification(
            name,
            "Factura rechazada: {}".format(motive or "Sin motivo"),
            notification_type="Alerta",
        )
    frappe.db.commit()


def set_confirmation(invoice_id, confirmation_id):
    """Confirma la factura en BC (sin eventos): BCC -> A."""
    if not invoice_id or not confirmation_id:
        return {"ok": False, "error": "invoice_id y confirmation_id son requeridos"}
    rows = frappe.get_all(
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
    frappe.db.set_value(
        PURCHASE_INVOICE,
        rows[0]["name"],
        {
            "confirmation_id": confirmation_id,
            "qp_status": "A",
        },
    )
    resolve_open_notifications(rows[0]["name"])
    frappe.db.commit()
    return {"ok": True}


def parse_json_arg(value):
    if value in (None, ""):
        return None
    return parse_json(value)


def resolve_rule(doc, master_setup=None):
    """Regla de rechazo activa (Supplier.auto_reject con fallback MasterSetup).

    Delega en el adaptador documenteme: las facturas de cuentas de cobro
    (CONTADO) respetan la misma regla que el contado de documenteme.
    """
    from qp_supplier_front.resources.documenteme.auto_reject import (
        resolve_rule as _documenteme_resolve_rule,
    )
    return _documenteme_resolve_rule(doc, master_setup=master_setup)