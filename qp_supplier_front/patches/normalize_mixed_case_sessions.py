# -*- coding: utf-8 -*-
"""normalize_mixed_case_sessions.py

Backfill: normaliza sesiones creadas por B2C con el email del claim en un
casing distinto al ``User.name`` (p. ej. ``Henrry.RodriguezRojas@davita.com``
contra ``henrry.rodriguezrojas@davita.com``).

Frappe indexa sus caches por usuario con el string exacto de la sesion
(``roles``, ``bootinfo``, ``has_role:Page``, ``user_perm_can_read``, etc.) y la
invalidacion usa el ``User.name``. Una sesion con casing mixto queda con
entradas de cache viejas (anteriores a sus roles/permisos) o sin la pagina
Documenteme.

El patch:
- reescribe ``tabSessions.user`` y ``sessiondata.user`` al nombre canonico,
- invalida la sesion cacheada para que el siguiente request tome la fila
  normalizada de la base,
- limpia las caches de usuario guardadas bajo el string mixto.

Es idempotente: las sesiones que ya estan en minusculas/canonico se omiten.
"""

import ast

import frappe


SESSION_CACHE = "session"
LAST_UPDATE_CACHE = "last_db_session_update"


def _canonical_name(user):
    if not user or user in ("Guest", "Administrator"):
        return user
    try:
        existing = frappe.db.exists("User", user)
    except Exception:
        return None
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
    return None


def _session_data_with_user(raw, user):
    """Devuelve sessiondata con ``user`` reemplazado (o el original si falla)."""
    if not raw or not user:
        return raw
    try:
        data = ast.literal_eval(raw)
    except Exception:
        return raw
    if not isinstance(data, dict):
        return raw
    data["user"] = user
    return str(data)


def execute():
    if not frappe.db.table_exists("Sessions"):
        return

    rows = frappe.db.sql(
        """
        SELECT sid, `user`, sessiondata
        FROM `tabSessions`
        WHERE BINARY `user` <> BINARY LOWER(`user`)
        """,
        as_dict=True,
    )
    if not rows:
        return

    mixed_users = []
    for row in rows:
        sid = row.get("sid")
        user = row.get("user")
        canonical = _canonical_name(user)
        if not canonical or canonical == user:
            continue
        if user not in mixed_users:
            mixed_users.append(user)

        sessiondata = _session_data_with_user(
            row.get("sessiondata"), canonical)
        frappe.db.sql(
            "UPDATE `tabSessions` SET `user`=%s, sessiondata=%s WHERE sid=%s",
            (canonical, sessiondata, sid),
        )
        try:
            frappe.cache().hdel(SESSION_CACHE, sid)
            frappe.cache().hdel(LAST_UPDATE_CACHE, sid)
        except Exception:
            pass

    for user in mixed_users:
        try:
            frappe.clear_cache(user=user)
        except Exception:
            pass

    frappe.db.commit()
