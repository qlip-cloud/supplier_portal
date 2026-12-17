# -*- coding: utf-8 -*-
"""
export.py (documenteme) - infraestructura
=========================================
Descarga en Excel de las facturas visibles en la vista documenteme.

- Aplica permisos y filtros en servidor (nunca confia en una lista de docs).
- Incluye la columna "Procesada en qlip" (arrived_final de la sync line).
- Solo Administrator / Administrador Documenteme pueden pedir incluir las
  lineas arrived_final sin detalle; para el resto se fuerza False.
- No acepta contexto de proveedor (`supplier_id`).
"""
import frappe

from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.documenteme_access import (
    can_see_all_documenteme,
)
from qp_supplier_front.services.documenteme_export import (
    build_filename,
    build_workbook_bytes,
    collect_export_rows,
)
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.documenteme.filter_sanitize import (
    normalize_filters,
)

TRUE_VALUES = ("1", "true", "yes", "si", "sí")


def _truthy(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in TRUE_VALUES
    return False


@frappe.whitelist()
def export_excel(filters="{}", include_arrived_final=0):
    try:
        data = runtime.resolve().get("data")
        user_roles = frappe.get_roles()
        clean_filters = normalize_filters(filters)
        include_final = (
            _truthy(include_arrived_final)
            and can_see_all_documenteme(user_roles)
        )
        rows = collect_export_rows(
            clean_filters,
            user_roles,
            frappe.session.user,
            include_arrived_final=include_final,
            data=data,
            backend=get_sync_backend(),
        )
        content = build_workbook_bytes(rows)
        frappe.local.response.filename = build_filename()
        frappe.local.response.filecontent = content
        frappe.local.response.type = "download"
    except ValueError as error:
        response(400, str(error))
    except Exception as error:
        response(500, "Error al exportar las facturas: {}".format(str(error)))
