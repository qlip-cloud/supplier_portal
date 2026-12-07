# -*- coding: utf-8 -*-
"""
test_auto_assign_order_user.py
==============================
Cobertura de la infraestructura del usuario de la OC:
- get_assignment_plan (jerarquia estricta + is_oc_user)
- resolve_oc_user_email (homologacion 1:1)
- add_assignment_alert / insert_alert_once (dedupe)

Ejecutar con: python -m unittest qp_supplier_front.tests.test_auto_assign_order_user -v
"""
import sys
import unittest
from unittest.mock import MagicMock, patch

if "frappe" not in sys.modules:
    sys.modules["frappe"] = MagicMock()
    sys.modules["frappe.model"] = MagicMock()
    sys.modules["frappe.model.document"] = MagicMock()

from qp_supplier_front.resources.documenteme import _alerts  # noqa: E402
from qp_supplier_front.resources.documenteme import auto_assign as infra  # noqa: E402


class TestGetAssignmentPlan(unittest.TestCase):

    OC_TYPES = [
        {"name": "01", "is_inventariable": 1},
        {"name": "03", "is_inventariable": 0},
    ]

    def _run(self, rows, oc_type="01", headquarter="BOG", sede_ok=True,
             invoice_type=None):
        frappe_mock = MagicMock()
        frappe_mock.get_all.return_value = self.OC_TYPES
        with patch.object(infra, "frappe", frappe_mock), \
             patch.object(infra, "_load_assignment_rows", return_value=rows), \
             patch.object(infra, "sede_exists", return_value=sede_ok):
            return infra.get_assignment_plan(
                oc_type, headquarter, invoice_type=invoice_type)

    def test_general_sede_con_is_oc_user(self):
        rows = [{
            "headquarter": "BOG", "oc_type": "", "invoice_type": None,
            "is_oc_user": 1, "user_emails": ["s@x.com"],
            "user_preferences": {}, "user_roles": [],
        }]
        plan = self._run(rows)
        self.assertEqual(plan["level"], "general_sede")
        self.assertTrue(plan["is_oc_user"])
        self.assertEqual(plan["emails"], ["s@x.com"])
        self.assertEqual(plan["sede"], "BOG")
        self.assertEqual(plan["oc_type"], "No aplica")

    def test_inventariable_sede_inexistente_no_plan(self):
        plan = self._run([], sede_ok=False)
        self.assertIsNone(plan["level"])
        self.assertEqual(plan["emails"], [])

    def test_invoice_type_filtra(self):
        rows = [{
            "headquarter": "BOG", "oc_type": "01", "invoice_type": "Contado",
            "is_oc_user": 0, "user_emails": ["cash@x.com"],
            "user_preferences": {}, "user_roles": [],
        }]
        plan = self._run(rows, invoice_type="Credito")
        self.assertIsNone(plan["level"])
        self.assertEqual(plan["emails"], [])


class TestResolveOcUserEmail(unittest.TestCase):

    def _run(self, mapping, exists=True, enabled=True):
        frappe_mock = MagicMock()

        def _get_value(doctype, *args, **kwargs):
            if doctype == infra.HOMOLOGATION_DOCTYPE:
                return mapping
            if doctype == "User":
                return enabled
            return None

        frappe_mock.db.get_value.side_effect = _get_value
        frappe_mock.db.exists.return_value = exists
        with patch.object(infra, "frappe", frappe_mock):
            return infra.resolve_oc_user_email("U1")

    def test_homologado(self):
        self.assertEqual(
            self._run("ana@x.com"), "ana@x.com")

    def test_sin_mapeo(self):
        self.assertIsNone(self._run(None))

    def test_usuario_inexistente(self):
        self.assertIsNone(self._run("ana@x.com", exists=False))

    def test_usuario_deshabilitado(self):
        self.assertIsNone(self._run("ana@x.com", enabled=0))

    def test_id_vacio(self):
        frappe_mock = MagicMock()
        with patch.object(infra, "frappe", frappe_mock):
            self.assertIsNone(infra.resolve_oc_user_email(""))
        frappe_mock.db.get_value.assert_not_called()


class TestResolveOcUserState(unittest.TestCase):

    def _run(self, mapping, exists=True, enabled=True):
        frappe_mock = MagicMock()

        def _get_value(doctype, *args, **kwargs):
            if doctype == infra.HOMOLOGATION_DOCTYPE:
                return mapping
            if doctype == "User":
                return enabled
            return None

        frappe_mock.db.get_value.side_effect = _get_value
        frappe_mock.db.exists.return_value = exists
        with patch.object(infra, "frappe", frappe_mock):
            return infra.resolve_oc_user("U1")

    def test_homologado_registrado_y_habilitado(self):
        state = self._run("ana@x.com")
        self.assertTrue(state["homologated"])
        self.assertTrue(state["registered"])
        self.assertTrue(state["enabled"])
        self.assertEqual(state["email"], "ana@x.com")

    def test_sin_mapeo(self):
        state = self._run(None)
        self.assertFalse(state["homologated"])
        self.assertIsNone(state["email"])

    def test_correo_no_registrado(self):
        state = self._run("ana@x.com", exists=False)
        self.assertTrue(state["homologated"])
        self.assertFalse(state["registered"])
        self.assertFalse(state["enabled"])

    def test_usuario_deshabilitado(self):
        state = self._run("ana@x.com", enabled=0)
        self.assertTrue(state["homologated"])
        self.assertTrue(state["registered"])
        self.assertFalse(state["enabled"])


class TestInsertAlertOnce(unittest.TestCase):

    def test_inserta_si_no_hay_abierta(self):
        frappe_mock = MagicMock()
        frappe_mock.db.sql.return_value = [(0,)]
        with patch.object(_alerts, "frappe", frappe_mock), \
             patch.object(_alerts, "insert_alert") as insert_alert:
            _alerts.insert_alert_once("D1", "msg", "now", "ErrorUrgente")
        insert_alert.assert_called_once_with(
            "D1", "msg", "now", alert_type="ErrorUrgente")

    def test_no_duplica_si_ya_esta_abierta(self):
        frappe_mock = MagicMock()
        frappe_mock.db.sql.return_value = [(1,)]
        with patch.object(_alerts, "frappe", frappe_mock), \
             patch.object(_alerts, "insert_alert") as insert_alert:
            _alerts.insert_alert_once("D1", "msg", "now", "ErrorUrgente")
        insert_alert.assert_not_called()

    def test_dedupe_usa_el_mensaje_sanitizado(self):
        frappe_mock = MagicMock()
        frappe_mock.db.sql.return_value = [(1,)]
        with patch.object(_alerts, "frappe", frappe_mock), \
             patch.object(_alerts, "insert_alert") as insert_alert:
            _alerts.insert_alert_once(
                "D1", "Ana  Perez", "now", "ErrorUrgente")
        self.assertEqual(frappe_mock.db.sql.call_args[0][1][2], "Ana Perez")
        insert_alert.assert_not_called()

    def test_add_assignment_alert_usa_error_urgente(self):
        frappe_mock = MagicMock()
        frappe_mock.utils.now.return_value = "now"
        with patch.object(infra, "frappe", frappe_mock), \
             patch.object(_alerts, "insert_alert_once") as insert_once:
            infra.add_assignment_alert("D1", "msg")
        insert_once.assert_called_once_with(
            "D1", "msg", "now", alert_type="ErrorUrgente")


if __name__ == "__main__":
    unittest.main()
