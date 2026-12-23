import frappe
from qp_supplier_front.www.information.index import get_is_alpla_admin
from qp_supplier_front.services.role_resolver import has_any_documenteme_role


def is_desk_user(user_roles):
    """True si el usuario debe aterrizar en el escritorio (/app).

    Aplica a los administradores Alpla y a cualquier rol de documenteme
    (su rol tiene desk_access, por lo que Frappe los crea como System User).
    """
    return get_is_alpla_admin(user_roles) or has_any_documenteme_role(user_roles)


def get_home_page(user):
    
    if user == "Guest":
        return "/login"
    
    user_roles = frappe.get_roles(user)
    
    if is_desk_user(user_roles):
        return "/app"
    
    config = frappe.get_single("qp_SP_MasterSetup")
    return "/welcome" if config.redirect_to_welcome else "/information"

def on_session_creation_redirect():
    
    user = frappe.session.user
    
    if user == "Guest":
        return

    user_roles = frappe.get_roles(user)

    if is_desk_user(user_roles):
        return

    config = frappe.get_single("qp_SP_MasterSetup")
    frappe.local.response["home_page"] = "/welcome" if config.redirect_to_welcome else "/information"


def canonical_user_name(user):
    """Nombre canonico (User.name) para un login.

    El claim de B2C puede venir con otro casing
    (p. ej. Henrry.RodriguezRojas@davita.com) mientras el User local esta en
    minusculas. Frappe indexa sus caches por el string exacto de la sesion
    (roles, bootinfo, has_role:Page, user_perm_can_read, etc.) y la
    invalidacion usa el User.name, por lo que la sesion debe usar el nombre
    canonico del User.
    """
    if not user or user in ("Guest", "Administrator"):
        return user

    try:
        existing = frappe.db.exists("User", user)
    except Exception:
        return user

    if isinstance(existing, str) and existing:
        return existing

    if existing:
        try:
            rows = frappe.get_all(
                "User", filters={"name": user}, fields=["name"], limit=1)
        except Exception:
            rows = []
        name = rows[0].get("name") if rows else None
        if name:
            return name

    return user


def normalize_login_user(login_manager=None):
    """Hook ``on_login``: normaliza el user antes de crear la sesion.

    Cubre el login B2C (``login_manager.post_login`` dispara ``on_login``
    antes de ``make_session``) y el login por formulario. Si el usuario viene
    con casing distinto al User.name, limpia las caches viejas indexadas bajo
    ese string y reemplaza el user del login por el canonico.
    """
    manager = login_manager or getattr(frappe.local, "login_manager", None)
    if manager is None:
        return

    user = getattr(manager, "user", None)
    canonical = canonical_user_name(user)
    if not canonical or canonical == user:
        return

    try:
        frappe.clear_cache(user=user)
    except Exception:
        pass

    manager.user = canonical
