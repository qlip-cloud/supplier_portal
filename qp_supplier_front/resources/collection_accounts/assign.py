# -*- coding: utf-8 -*-
"""
assign.py (resources/collection_accounts)
=========================================
Asignacion manual de facturas de cuentas de cobro (qp_SP_PurchaseInvoice),
espejo de resources/documenteme/assign.py pero sobre el child
`qp_SP_PurchaseInvoiceAssignedUser`.

Endpoints:
  - get_users(): usuarios habilitados para el modal de asignacion.
  - get_document_data(doc_names): filas (factura, OC, recepciones) del modal.
  - assign(doc_names, users=None, user=None): reemplaza los usuarios
    asignados de las facturas seleccionadas.

Permisos: reutiliza los roles de reasignacion de documenteme. Las facturas
`BCC` solo se pueden asignar con vision total (Administrador /
Administrador Documenteme), igual que documenteme.

Doble camino: con runtime.resolve().get("data") opera sobre el facade en
memoria (modo simulacion); sin data usa Frappe.
"""

import frappe
from frappe import parse_json

from qp_supplier_front.resources.collection_accounts import (
    _collection_invoice_base as base,
)
from qp_supplier_front.resources.collection_accounts import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.documenteme_access import (
    can_assign_bc_invoices,
    can_reassign_documenteme,
)
from qp_supplier_front.services.flow_config import get_sync_backend

PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
ASSIGNED_USERS_DOCTYPE = "qp_SP_PurchaseInvoiceAssignedUser"


def _data():
    return runtime.resolve().get("data")


def _has_data(data):
    return data is not None


def _forbidden():
    response(403, "No tiene permisos para reasignar facturas")


def _get_all(doctype, filters=None, fields=None, data=None):
    if _has_data(data):
        return data.get_all(
            doctype, filters=filters, fields=fields
        ) or []
    return frappe.get_all(
        doctype, filters=filters, fields=fields
    ) or []


def _parse_names(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return parse_json(value)


def _user_exists(user, data=None):
    if _has_data(data):
        return bool(data.exists("User", user))
    return bool(frappe.db.exists("User", user))


def _user_enabled(user, data=None):
    if _has_data(data):
        return bool(data.get_value("User", user, "enabled"))
    return bool(frappe.db.get_value("User", user, "enabled"))


@frappe.whitelist()
def get_users():
    try:
        if not can_reassign_documenteme(frappe.get_roles()):
            _forbidden()
            return
        data = _data()
        users = _get_all(
            "User",
            filters={"enabled": 1},
            fields=["name", "first_name", "last_name"],
            data=data,
        )
        response(200, data=users, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener usuarios: {}".format(str(error)))


@frappe.whitelist()
def get_document_data(doc_names):
    try:
        if not can_reassign_documenteme(frappe.get_roles()):
            _forbidden()
            return
        data = _data()
        names = _parse_names(doc_names)
        rows = _get_all(
            PURCHASE_INVOICE,
            filters={"name": ["in", list(names)]},
            fields=[
                "name",
                "nvfac_nume",
                "purchase_order_id",
                "qp_status",
                "subtotal",
                "total",
            ],
            data=data,
        )
        base.attach_reception_info(rows, data=data)
        documents = [
            {
                "name": row.get("name"),
                "nvfac_nume": row.get("nvfac_nume") or row.get("name"),
                "nvfac_orde": row.get("purchase_order_id") or "",
                "nvfac_rece": ", ".join(
                    row.get("recepciones") or []
                ),
            }
            for row in (rows or [])
        ]
        response(200, data=documents, msg="")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al obtener datos de documentos: {}".format(
            str(error)
        ))


def _requested_users(users, user):
    """Normaliza users (JSON/lista) y el parametro legacy user."""
    if not users:
        requested = []
    else:
        try:
            requested = parse_json(users)
        except ValueError:
            requested = users
    if isinstance(requested, str):
        requested = [requested]
    if user:
        requested = list(requested) + [user]
    unique = []
    for value in requested or []:
        if not value or value in unique:
            continue
        unique.append(value)
    return unique


def _invalid_users(users, data=None):
    return [
        value for value in users
        if not _user_exists(value, data) or not _user_enabled(value, data)
    ]


def _replace_assignees(doc_name, users, data=None):
    if _has_data(data):
        existing = data.get_all(
            ASSIGNED_USERS_DOCTYPE,
            filters={
                "parent": doc_name,
                "parenttype": PURCHASE_INVOICE,
            },
            fields=["name"],
        ) or []
        for row in existing:
            if row.get("name"):
                data.delete_doc(ASSIGNED_USERS_DOCTYPE, row.get("name"))
        for user in users:
            data.insert_child(ASSIGNED_USERS_DOCTYPE, doc_name, {
                "parenttype": PURCHASE_INVOICE,
                "parentfield": "assigned_users",
                "user": user,
            })
        return

    doc = frappe.get_doc(PURCHASE_INVOICE, doc_name)
    doc.set("assigned_users", [{"user": user} for user in users])
    doc.save(ignore_permissions=True)


@frappe.whitelist()
def assign(doc_names, users=None, user=None):
    try:
        if not can_reassign_documenteme(frappe.get_roles()):
            _forbidden()
            return

        names = _parse_names(doc_names)
        users_list = _requested_users(users, user)
        if not users_list:
            response(400, "Seleccione al menos un usuario para asignar")
            return

        data = _data()
        invalid = _invalid_users(users_list, data)
        if invalid:
            response(
                400,
                "Usuarios no validos o deshabilitados: {}".format(
                    ", ".join(invalid)
                ),
            )
            return

        rows = _get_all(
            PURCHASE_INVOICE,
            filters={"name": ["in", list(names)]},
            fields=["name", "qp_status"],
            data=data,
        )
        state_by_name = {
            row.get("name"): row.get("qp_status")
            for row in (rows or [])
        }
        missing = [name for name in names if name not in state_by_name]
        if missing:
            response(
                400,
                "No se encontraron facturas: {}".format(", ".join(missing)),
            )
            return

        can_assign_bc = can_assign_bc_invoices(frappe.get_roles())
        bc_forbidden = [
            name for name in names
            if state_by_name.get(name) == "BCC" and not can_assign_bc
        ]
        if bc_forbidden:
            response(
                403,
                "Solo un administrador puede asignar facturas creadas en {}".format(
                    get_sync_backend()
                ),
                {"forbidden": bc_forbidden},
            )
            return

        for name in names:
            _replace_assignees(name, users_list, data=data)

        if _has_data(data):
            data.commit()
        else:
            frappe.db.commit()
        response(200, "Asignacion exitosa")
    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al asignar: {}".format(str(error)))
