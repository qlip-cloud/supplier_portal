import frappe
import json
from qp_supplier_front.services.pagination import get_paginated, get_paginated_filtered, get_detail
from qp_supplier_front.services.auto_approve_state import is_processing
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.enrich_document_detail import enrich_document_detail
from qp_supplier_front.services.enrich_document_list import (
    enrich_document_list,
    enrich_supplier_registration,
)
from qp_supplier_front.services.user_display import resolve_user_display_name
from qp_supplier_front.services.documenteme_access import (
    get_assigned_sync_lines_filters,
    get_assigned_sync_line_names,
    get_accessible_sync_line_names,
    can_super_approve_current_user,
    can_assign_bc_invoices,
    can_close_external_documenteme,
    can_reassign_documenteme,
    can_see_all_documenteme,
    is_sede_documenteme,
)
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.documenteme.revert_reject import (
    can_revert_rejection,
)
from qp_supplier_front.uses_cases.documenteme.filter_sanitize import (
    normalize_filters,
)
from qp_supplier_front.services.table_sorting import resolve_order_by

@frappe.whitelist()
def render_pagination(page, key, doctype, supplier_id, doctype_detail, order_by, filters = {}, sort_field=None, sort_dir=None):
    try:
        
        msg = "Los datos han sido paginados correctamente"
        
        if doctype == "qp_SP_DocumentDetail":
            parsed_filters = normalize_filters(filters)
        else:
            parsed_filters = json.loads(filters) if filters else {}
        can_super_approve = False
        
        if doctype == "qp_SP_DocumentDetail":
            base_filters = {}
            base_filters.update(parsed_filters)
            base_filters = get_assigned_sync_lines_filters(
                frappe.get_roles(), frappe.session.user,
                get_accessible_sync_line_names, base_filters
            )
            order_clause = resolve_order_by(doctype, sort_field, sort_dir)
            pagination = get_paginated_filtered(
                int(page), doctype, order_by, base_filters,
                order_by_clause=order_clause)
            can_super_approve = can_super_approve_current_user()
            enrich_supplier_registration(pagination)

            for doc in pagination:
                doc["detail_lines"] = frappe.get_all(
                    "qp_SP_DetailLine",
                    filters={"parent": doc.name, "parenttype": doctype},
                    fields=["nvpro_codi", "nvuni_desc", "nvdet_tcan", "nvdet_valo", "nvdet_vdes", "nvdet_stot"]
                )
                allowance_charges = frappe.get_all(
                    "qp_SP_AllowanceCharge",
                    filters={"parent": doc.name, "parenttype": doctype},
                    fields=["reason", "amount", "charge_indicator"]
                )
                doc["allowance_charges"] = []
                base_total = sum(dl["nvdet_stot"] or 0 for dl in doc["detail_lines"])
                running_total = base_total
                for ac in allowance_charges:
                    if not ac.get("amount"):
                        continue
                    signed_amount = ac["amount"] if ac.get("charge_indicator") else -ac["amount"]
                    running_total += signed_amount
                    doc["allowance_charges"].append({
                        "reason": ac.get("reason") or "Descuento/Cargo",
                        "signed_amount": signed_amount,
                        "running_total": running_total
                    })
                doc["attached_files"] = frappe.get_all(
                    "qp_SP_DocumentAttach",
                    filters={"parent": doc.name, "parenttype": doctype},
                    fields=["file_name", "file_type", "file_url", "file_id"]
                )
                doc["non_xml_count"] = len(
                    [f for f in doc["attached_files"] if f.get("file_type", "").upper() != "XML"]
                )
                assignee_id = frappe.db.get_value(
                    "qp_SP_DocumentSyncLine", doc.get("document_sync_line"), "assigned_to"
                )
                assigned_user_ids = [
                    row.get("user")
                    for row in frappe.get_all(
                        "qp_SP_SyncLineAssignedUser",
                        filters={"parent": doc.get("document_sync_line"), "parenttype": "qp_SP_DocumentSyncLine"},
                        fields=["user"]
                    )
                ]
                if not assigned_user_ids and assignee_id:
                    assigned_user_ids = [assignee_id]
                doc["assigned_to_id"] = assignee_id
                doc["assigned_to_ids"] = assigned_user_ids
                if assigned_user_ids:
                    names = []
                    for user_id in assigned_user_ids:
                        names.append(resolve_user_display_name(
                            frappe.db.get_value("User", user_id, "full_name"),
                            user_id,
                        ))
                    doc["assigned_to_name"] = "Asignado a:\n" + "\n".join("- " + name for name in names)
                else:
                    doc["assigned_to_name"] = None
                enrich_document_detail(
                    doc, include_products=None,
                    can_super_approve=can_super_approve)
                doc["auto_approve_processing"] = bool(
                    doc.get("nvfac_esta") == "V"
                    and is_processing(doc.get("name"))
                )
                doc["revertible_rejection"] = can_revert_rejection(
                    doc.get("nvfac_esta"),
                    doc.get("nvfac_ueve"),
                    doc.get("qp_event_sequence"),
                    doc.get("qp_is_event_completed"),
                    False,
                )
        else:
            pagination = get_paginated(int(page), doctype, supplier_id, order_by, parsed_filters)
            frappe.enqueue(f"qp_supplier_front.uses_cases.{key}.sync_by_supplier.handler", supplier_id=supplier_id, queue='long', is_async=True, timeout=14400, job_name=f"send sync {doctype} {supplier_id}")

        template = frappe.render_template(f"qp_supplier_front/templates/list/{key}/list.html", {
                    key: pagination, "doctype_detail":doctype_detail, "key": key, "doctype": doctype,
                    "is_sede_documenteme": is_sede_documenteme(frappe.get_roles()),
                    "can_reassign": can_reassign_documenteme(frappe.get_roles()),
                    "can_assign_bc": can_assign_bc_invoices(frappe.get_roles()),
                    "can_external_close": can_close_external_documenteme(frappe.get_roles()),
                    "can_revert_rejection": can_see_all_documenteme(frappe.get_roles()),
                    "can_revert_creation": can_see_all_documenteme(frappe.get_roles()),
                    "documenteme_backend": get_sync_backend(),
                    "can_super_approve": can_super_approve
                })
        
        response(200,  msg, template)
        
    except ValueError as error:
        response(400, str(error))

    except Exception as error:
        
        msg = f"Error al paginar {doctype} para {supplier_id}: {str(error)}"
        
        response(500,  msg)
        
@frappe.whitelist()
def render_row(doc_name):
    """Renderiza la fila (cabecera + detalle) de una sola factura.

    Permite actualizar en el DOM solo la factura afectada (por ejemplo tras
    asignar una OC) sin recargar toda la lista. Aplica el mismo filtro de
    acceso que la paginacion.
    """
    try:
        if not doc_name:
            response(400, "Falta el documento")
            return

        filters = get_assigned_sync_lines_filters(
            frappe.get_roles(), frappe.session.user,
            get_accessible_sync_line_names, {"name": doc_name})
        docs = get_paginated_filtered(
            0, "qp_SP_DocumentDetail", "creation", filters)
        doc = next(
            (row for row in docs if row.get("name") == doc_name), None)
        if not doc:
            response(403, "No tiene acceso a la factura")
            return

        can_super_approve = can_super_approve_current_user()
        enrich_document_list(
            [doc], "qp_SP_DocumentDetail",
            can_super_approve=can_super_approve)
        doc["auto_approve_processing"] = bool(
            doc.get("nvfac_esta") == "V" and is_processing(doc.get("name")))

        html = frappe.render_template(
            "qp_supplier_front/templates/list/documenteme_sales_invoices/row.html",
            {
                "row": doc,
                "can_super_approve": can_super_approve,
                "documenteme_backend": get_sync_backend(),
                "is_sede_documenteme": is_sede_documenteme(frappe.get_roles()),
                "can_reassign": can_reassign_documenteme(frappe.get_roles()),
                "can_assign_bc": can_assign_bc_invoices(frappe.get_roles()),
                "can_external_close": can_close_external_documenteme(frappe.get_roles()),
                "can_revert_rejection": can_see_all_documenteme(frappe.get_roles()),
                "can_revert_creation": can_see_all_documenteme(frappe.get_roles()),
            },
        )
        response(200, "", html)

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al actualizar la factura: {}".format(str(error)))


@frappe.whitelist()
def render_detail(key, parent_doctype, doctype, name, page = 0):
    
    try:
        
        msg = "Los datos han sido creados correctamente"
        
        detail = get_detail(parent_doctype, doctype, name, int(page))
        
        template = frappe.render_template(f"qp_supplier_front/templates/list/{key}/list_detail.html", detail)
            
        response(200,  msg, template)
        
    except Exception as error:
        
        msg = f"Error al buscar {doctype} para {name}: {str(error)}"
        
        response(500,  msg)