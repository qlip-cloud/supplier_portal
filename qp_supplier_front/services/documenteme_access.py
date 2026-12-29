"""
documenteme_access.py
=====================
Control de acceso a las facturas del portal documenteme segun el rol
del usuario autenticado.

Roles que ven TODAS las facturas:
  - Administrator (equivalente a Administrador Documenteme)
  - Administrador Documenteme

Roles restringidos (solo ven las facturas que tienen asignadas):
  - Administrador Compras Documenteme (puede reasignar)
  - Administrador Sede Documenteme (no puede reasignar)

La deteccion del rol se hace por la lista de roles de frappe (frappe.get_roles()).
La asignacion de una factura al usuario se resuelve a partir de
qp_SP_SyncLineAssignedUser (hijo) y del campo assigned_to de
qp_SP_DocumentSyncLine. El filtro resultante se aplica sobre el campo
"document_sync_line" de qp_SP_DocumentDetail (link al name de la sync
line, que coincide con su autoname).

Funciones sin import a Frappe en la firma para facilitar el testeo.
"""

ROLE_ADMIN_DOCUMENTEME = "Administrador Documenteme"
ROLE_COMPRAS_DOCUMENTEME = "Administrador Compras Documenteme"
ROLE_SEDE_DOCUMENTEME = "Administrador Sede Documenteme"
ROLE_CIERRE_DOCUMENTEME = "Cierre Externo Documenteme"

SEE_ALL_ROLES = ("Administrator", ROLE_ADMIN_DOCUMENTEME)

REASSIGN_ROLES = (
    "Administrator",
    ROLE_ADMIN_DOCUMENTEME,
    ROLE_COMPRAS_DOCUMENTEME,
)


def can_see_all_documenteme(user_roles):
    """True si el usuario tiene un rol que ve todas las facturas."""
    return any(role in (user_roles or []) for role in SEE_ALL_ROLES)


def can_reassign_documenteme(user_roles):
    """True si el usuario puede asignar o reasignar facturas manualmente.

    Compras y sede ven solo lo asignado, pero solo Compras (y los admin)
    pueden reasignar.
    """
    return any(role in (user_roles or []) for role in REASSIGN_ROLES)


def can_close_external_documenteme(user_roles):
    """True si el usuario puede cerrar/reabrir facturas externamente.

    Los roles con vision total conservan el permiso historico. El rol de
    cierre es complementario: habilita el permiso por si solo, sin cambiar la
    visibilidad ni los demas permisos que el usuario ya tenga.
    """
    roles = list(user_roles or [])
    return (
        ROLE_CIERRE_DOCUMENTEME in roles
        or can_see_all_documenteme(roles)
    )


def can_access_document_documenteme(
        user_roles, assigned_sync_lines, document_sync_line):
    """True si el usuario puede acceder a una factura puntual.

    Vision total accede siempre; el resto solo si su sync line figura entre
    las asignadas al usuario.
    """
    if can_see_all_documenteme(user_roles):
        return True
    return (
        bool(document_sync_line)
        and document_sync_line in (assigned_sync_lines or [])
    )


def can_assign_bc_invoices(user_roles):
    """True si el usuario puede seleccionar/asignar facturas creadas en BC.

    Solo los roles con vision total (Administrator y Administrador
    Documenteme) pueden marcar una factura en ``BCC`` para asignarla. El resto
    de roles que reasignan (Compras) no la seleccionan por lote.
    """
    roles = list(user_roles or [])
    return (
        can_see_all_documenteme(roles)
        and can_reassign_documenteme(roles)
    )


def is_sede_documenteme(user_roles):
    """True si el usuario es Administrador Sede Documenteme restringido.

    Un usuario con rol sede pero que tambien tiene un rol de vision total
    (admin) ve todas las facturas. Compras ya no otorga vision total.
    """
    roles = list(user_roles or [])
    return ROLE_SEDE_DOCUMENTEME in roles and not can_see_all_documenteme(roles)


def is_configured_super_approver(rows, user):
    """True si el usuario figura en la config de superaprobadores."""
    from qp_supplier_front.uses_cases.documenteme.super_approval import (
        is_super_approver,
        normalize_rows,
    )

    return is_super_approver(normalize_rows(rows), user)


def can_super_approve_current_user():
    """Flag para el template: usuario de sesion vs config real."""
    import frappe

    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        RealMasterSetupSource,
    )

    return is_configured_super_approver(
        RealMasterSetupSource().super_approvers(), frappe.session.user
    )


def can_super_approve_for_bundle(bundle, user=None):
    """Flag de superaprobador usando el bundle de runtime (real o simulado).

    Con ``super_approvers_fn`` lee la config que corresponde al runtime
    (en simulacion, el MasterSetup en memoria). Sin el callback cae al
    lector real para no romper consumidores que no reciben el bundle.
    """
    import frappe

    if user is None:
        user = frappe.session.user
    fn = (bundle or {}).get("super_approvers_fn")
    if fn is None:
        return can_super_approve_current_user()
    try:
        rows = fn() or []
    except Exception:
        return False
    return is_configured_super_approver(rows, user)


def _unique_names(values):
    result = []
    for value in (values or []):
        name = str(value or "").strip()
        if name and name not in result:
            result.append(name)
    return result


def _super_approver_rows(data=None):
    """Filas de superaprobadores (expandidas) segun el modo real/memoria."""
    if data is not None:
        source = getattr(data, "master_setup", None)
        if source is not None:
            return source.super_approvers()
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        RealMasterSetupSource,
    )
    return RealMasterSetupSource().super_approvers()


def _psa_detail_rows(data=None):
    """Facturas en estado PSA (Por Autorizacion)."""
    fields = ["name", "document_sync_line", "nvfac_orde"]
    filters = {"nvfac_esta": "PSA"}
    if data is not None:
        return data.get_all(
            "qp_SP_DocumentDetail", filters=filters, fields=fields
        ) or []
    import frappe
    return frappe.get_all(
        "qp_SP_DocumentDetail", filters=filters, fields=fields
    ) or []


def get_super_approval_sync_line_names(user, data=None):
    """Sync lines PSA visibles para un superaprobador por tipo/region.

    - Administrador: todas las facturas en "Por Autorizacion" (PSA).
    - Region: solo las PSA cuya OC pertenece a una sede de su region (con
      multi-OC, basta que alguna OC sea de la region).
    - Usuario no configurado: ninguna.
    """
    if not user:
        return []
    from qp_supplier_front.uses_cases.documenteme.super_approval import (
        is_admin_supervisor,
        normalize_rows,
        supervisor_regions,
    )
    rows = normalize_rows(_super_approver_rows(data))
    is_admin = is_admin_supervisor(rows, user)
    regions = [] if is_admin else supervisor_regions(rows, user)
    if not is_admin and not regions:
        return []

    docs = _psa_detail_rows(data)
    if not docs:
        return []
    if is_admin:
        return _unique_names(
            doc.get("document_sync_line") for doc in docs
        )

    from qp_supplier_front.services.invoice_regions import (
        region_source_for,
        resolve_many_invoice_regions,
    )
    source = region_source_for(data)
    regions_by_doc = resolve_many_invoice_regions(docs, source)
    allowed = set(regions)
    names = []
    for doc, doc_regions in zip(docs, regions_by_doc):
        if not allowed.intersection(doc_regions or []):
            continue
        names.append(doc.get("document_sync_line"))
    return _unique_names(names)


def get_accessible_sync_line_names(user, data=None):
    """Sync lines asignadas al usuario mas las PSA que puede superaprobar."""
    names = list(get_assigned_sync_line_names(user, data=data) or [])
    names.extend(get_super_approval_sync_line_names(user, data=data) or [])
    return _unique_names(names)


def get_assigned_sync_lines_filters(
    user_roles, user, assigned_line_names_fn, filters=None
):
    """Devuelve los filters con la restriccion por asignacion.

    - Si el usuario ve todas las facturas, devuelve filters sin cambios.
    - Si no, agrega un filtro "document_sync_line" in sobre las sync lines
      que tiene asignadas el usuario (via child rows o assigned_to).
    """
    result = dict(filters or {})

    if can_see_all_documenteme(user_roles):
        return result

    assigned = assigned_line_names_fn(user)
    if assigned:
        result["document_sync_line"] = ["in", assigned]
    else:
        result["document_sync_line"] = ["in", []]

    return result


def get_assigned_sync_line_names(user, data=None):
    """Retorna los nombres de qp_SP_DocumentSyncLine asignados al usuario.

    Incluye las sync lines donde el usuario aparece en el child table
    qp_SP_SyncLineAssignedUser y las donde es assigned_to directo.
    Con data (facade) lee de ahi (memoria si simulacion); sin data usa frappe.
    """
    if data is not None:
        return _assigned_from_facade(data, user)

    import frappe

    names = set()

    child_rows = frappe.get_all(
        "qp_SP_SyncLineAssignedUser",
        filters={"user": user, "parenttype": "qp_SP_DocumentSyncLine"},
        fields=["parent"],
    )
    for row in child_rows:
        names.add(row.get("parent"))

    direct_rows = frappe.get_all(
        "qp_SP_DocumentSyncLine",
        filters={"assigned_to": user},
        fields=["name"],
    )
    for row in direct_rows:
        names.add(row.get("name"))

    return list(names)


def _assigned_from_facade(data, user):
    names = set()
    for row in data.get_all(
            "qp_SP_SyncLineAssignedUser",
            filters={"user": user, "parenttype": "qp_SP_DocumentSyncLine"},
            fields=["parent"]):
        if row.get("parent"):
            names.add(row.get("parent"))
    for row in data.get_all(
            "qp_SP_DocumentSyncLine",
            filters={"assigned_to": user},
            fields=["name"]):
        names.add(row.get("name"))
    return list(names)
