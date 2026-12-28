import frappe

from qp_supplier_front.services.documenteme_access import (
    ROLE_CIERRE_DOCUMENTEME,
)


def execute():
    """Crea el rol complementario de cierre externo y su lectura de Page.

    El rol no otorga visibilidad ni aprobacion: solo habilita cerrar/reabrir
    facturas (FE) a usuarios que ya tienen su propio rol de documenteme. Se le
    da lectura de Page para que puedan configurar el acceso directo al
    monitor, igual que el resto de roles de documenteme.
    """
    if not frappe.db.exists("Role", ROLE_CIERRE_DOCUMENTEME):
        role = frappe.get_doc({
            "doctype": "Role",
            "role_name": ROLE_CIERRE_DOCUMENTEME,
        })
        role.insert()

    if not frappe.db.exists("Custom DocPerm", {
        "parent": "Page",
        "role": ROLE_CIERRE_DOCUMENTEME,
        "permlevel": 0,
    }):
        from frappe.permissions import add_permission
        add_permission("Page", ROLE_CIERRE_DOCUMENTEME, ptype="read")

    frappe.db.commit()
