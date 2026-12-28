from qp_supplier_front.services.documenteme_access import (
    ROLE_CIERRE_DOCUMENTEME,
)

ROLE_PRIORITY = [
    ROLE_CIERRE_DOCUMENTEME,
    "Administrador Sede Documenteme",
    "Administrador Compras Documenteme",
    "Administrador Documenteme",
]

ADMIN_EQUIVALENT = "Administrador Documenteme"


def get_active_role(user_roles):
    active = None
    for role in ROLE_PRIORITY:
        if role in user_roles:
            active = role
    if active is None and "Administrator" in user_roles:
        active = ADMIN_EQUIVALENT
    return active


def has_allowed_role(user_roles, allowed_roles):
    """True si el usuario tiene al menos uno de los roles permitidos.

    A diferencia de get_active_role (que devuelve un solo rol y puede quedarse
    con uno no permitido cuando el usuario tiene varios), aqui basta con que
    uno de los roles del usuario este en allowed_roles. Administrator equivale
    a Administrador Documenteme.
    """
    roles = list(user_roles or [])
    if "Administrator" in roles:
        roles.append(ADMIN_EQUIVALENT)
    return any(role in roles for role in (allowed_roles or ()))


def has_any_documenteme_role(user_roles):
    return get_active_role(user_roles) is not None


def update_website_context(context):
    import frappe

    user_roles = frappe.get_roles()
    context["is_documenteme_admin"] = has_any_documenteme_role(user_roles)
