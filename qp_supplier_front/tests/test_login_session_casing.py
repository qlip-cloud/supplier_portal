# -*- coding: utf-8 -*-
"""
test_login_session_casing.py
============================
Pruebas unitarias para la normalizacion del usuario de sesion B2C:

  - redirect.login.canonical_user_name: resuelve el User.name canonico a
    partir del email con casing distinto.
  - redirect.login.normalize_login_user: hook on_login que reemplaza el user
    del login antes de crear la sesion y limpia caches del string mixto.
  - patches.normalize_mixed_case_sessions: helpers del backfill de sesiones.

Ejecutar con: python -m pytest qp_supplier_front/tests/test_login_session_casing.py -v
"""
import ast
import sys
import unittest
from unittest.mock import MagicMock

sys.modules["frappe"] = MagicMock()

from qp_supplier_front.redirect import login as login_module  # noqa: E402
from qp_supplier_front.patches import (  # noqa: E402
    normalize_mixed_case_sessions as patch_module,
)

MIXED = "Henrry.RodriguezRojas@davita.com"
CANONICAL = "henrry.rodriguezrojas@davita.com"


class TestCanonicalUserName(unittest.TestCase):

    def setUp(self):
        self.frappe = login_module.frappe
        self.frappe.reset_mock()
        self.frappe.db.exists.return_value = None
        self.frappe.get_all.return_value = []

    def test_devuelve_name_canonico_si_existe(self):
        self.frappe.db.exists.return_value = CANONICAL
        self.assertEqual(login_module.canonical_user_name(MIXED), CANONICAL)
        self.frappe.db.exists.assert_called_once_with("User", MIXED)

    def test_guest_y_administrator_no_consultan_db(self):
        self.assertEqual(login_module.canonical_user_name("Guest"), "Guest")
        self.assertEqual(
            login_module.canonical_user_name("Administrator"),
            "Administrator",
        )
        self.frappe.db.exists.assert_not_called()

    def test_usuario_inexistente_queda_igual(self):
        self.frappe.db.exists.return_value = None
        self.assertFalse(self.frappe.db.exists.return_value)
        self.assertEqual(login_module.canonical_user_name(MIXED), MIXED)

    def test_soporta_exists_booleano_con_get_all(self):
        self.frappe.db.exists.return_value = True
        self.frappe.get_all.return_value = [{"name": CANONICAL}]
        self.assertEqual(login_module.canonical_user_name(MIXED), CANONICAL)
        self.frappe.get_all.assert_called_once_with(
            "User", filters={"name": MIXED}, fields=["name"], limit=1)


class TestNormalizeLoginUser(unittest.TestCase):

    def setUp(self):
        self.frappe = login_module.frappe
        self.frappe.reset_mock()
        self.frappe.db.exists.return_value = CANONICAL
        self.manager = MagicMock()
        self.manager.user = MIXED

    def test_reemplaza_user_y_limpia_cache_mixta(self):
        login_module.normalize_login_user(login_manager=self.manager)
        self.assertEqual(self.manager.user, CANONICAL)
        self.frappe.clear_cache.assert_called_once_with(user=MIXED)

    def test_no_hace_nada_si_ya_es_canonico(self):
        self.manager.user = CANONICAL
        self.frappe.db.exists.return_value = CANONICAL
        login_module.normalize_login_user(login_manager=self.manager)
        self.assertEqual(self.manager.user, CANONICAL)
        self.frappe.clear_cache.assert_not_called()

    def test_tolera_manager_ausente(self):
        self.assertIsNone(login_module.normalize_login_user(login_manager=None))


class TestSessionPatchHelpers(unittest.TestCase):

    def test_session_data_reemplaza_user(self):
        raw = str({"user": MIXED, "device": "desktop", "session_ip": "1.2.3.4"})
        updated = patch_module._session_data_with_user(raw, CANONICAL)
        self.assertEqual(ast.literal_eval(updated)["user"], CANONICAL)
        self.assertEqual(ast.literal_eval(updated)["device"], "desktop")

    def test_session_data_invalida_se_conserva(self):
        self.assertEqual(
            patch_module._session_data_with_user("no-es-dict", CANONICAL),
            "no-es-dict",
        )

    def test_canonical_name_reutiliza_user_name(self):
        frappe = patch_module.frappe
        frappe.reset_mock()
        frappe.db.exists.return_value = CANONICAL
        self.assertEqual(patch_module._canonical_name(MIXED), CANONICAL)


if __name__ == "__main__":
    unittest.main()
