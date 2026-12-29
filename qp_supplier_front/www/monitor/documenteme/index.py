import frappe

# La pagina inyecta index.js en el HTML (colocated js). En sitios con
# developer_mode=0 Frappe cachea el page_context en Redis, incluido ese JS, y
# los cambios no llegan hasta un clear-cache. no_cache evita esa cache.
no_cache = 1

from qp_supplier_front.services.pagination import get_paginated_filtered
from qp_supplier_front.services.get_data import has_recent_news
from qp_supplier_front.services.role_resolver import get_active_role
from qp_supplier_front.services.enrich_document_list import enrich_document_list
from qp_supplier_front.services.auto_approve_state import is_processing
from qp_supplier_front.services.documenteme_access import (
    can_assign_bc_invoices,
    can_close_external_documenteme,
    can_reassign_documenteme,
    can_see_all_documenteme,
    get_assigned_sync_lines_filters,
    get_accessible_sync_line_names,
    is_configured_super_approver,
    is_sede_documenteme,
)
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.documenteme.revert_creation import (
    can_force_revert,
)


def _super_config_rows(bundle):
    if bundle.get("data") is not None:
        from qp_supplier_front.simulation.master_setup_source import (
            MemoryMasterSetupSource,
        )
        return MemoryMasterSetupSource(
            bundle.get("_simulation_store")
        ).super_approvers()
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        RealMasterSetupSource,
    )
    return RealMasterSetupSource().super_approvers()


def get_context(context):
    context.no_cache = True

    context.simulation_mode = runtime.is_simulation_enabled()
    # Documenteme no tiene contexto de proveedor (`?supplier=`): el filtro es
    # el campo NIT de la barra de filtros.
    context.supplier_id = None
    context.has_dispatch_permission = False
    context.has_recent_news = has_recent_news()
    context.show_result = True
    context.is_monitor_view = True

    user_roles = frappe.get_roles()
    context.active_role = get_active_role(user_roles)
    context.is_documenteme_admin = context.active_role is not None
    context.is_administrator = frappe.session.user == "Administrator"
    context.is_sede_documenteme = is_sede_documenteme(user_roles)
    context.can_reassign = can_reassign_documenteme(user_roles)
    # Las facturas creadas en BC (BCC) solo las puede marcar para asignar un
    # rol con vision total (Administrator / Administrador Documenteme).
    context.can_assign_bc = can_assign_bc_invoices(user_roles)
    # Vision total: Administrador Documenteme y Administrator. Tras aprobar,
    # la factura queda sin asignacion y deja de verse para los roles
    # restringidos (Sede/Compras).
    context.can_see_all = can_see_all_documenteme(user_roles)
    # Cerrar/reabrir externamente: vision total o el rol complementario
    # Cierre Externo Documenteme (no cambia la visibilidad).
    context.can_external_close = can_close_external_documenteme(user_roles)
    # Revertir un rechazo que no viajo a documenteme: misma vision total que
    # el cierre externo (Administrador Documenteme / Administrator).
    context.can_revert_rejection = context.can_see_all
    # Revertir una creacion en BC (BCC -> E): misma vision total que el cierre
    # externo (Administrador Documenteme / Administrator).
    context.can_revert_creation = context.can_see_all
    # Forzar la reversion aunque BC no confirme: solo rol Administrator.
    context.can_force_revert_creation = can_force_revert(user_roles)
    context.documenteme_backend = get_sync_backend()

    bundle = runtime.resolve()
    data = bundle.get("data")
    context.can_super_approve = is_configured_super_approver(
        _super_config_rows(bundle),
        frappe.session.user,
    )

    key = "documenteme_sales_invoices"
    doctype = "qp_SP_DocumentDetail"
    order_by = "creation"
    date_key = "nvfac_fech"

    filters = {}
    filters = get_assigned_sync_lines_filters(
        user_roles, frappe.session.user,
        lambda user: get_accessible_sync_line_names(user, data=data),
        filters,
    )

    documents = get_paginated_filtered(0, doctype, order_by, filters, data=data)

    enrich_document_list(
        documents, doctype, data=data,
        can_super_approve=context.can_super_approve)
    for document in documents:
        document["auto_approve_processing"] = bool(
            document.get("nvfac_esta") == "V"
            and is_processing(document.get("name"))
        )

    context.documenteme_sales_invoices = documents
    context.key = key
    context.doctype = doctype
    context.order_by = order_by
    context.date_key = date_key
