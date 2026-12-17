# -*- coding: utf-8 -*-
"""
tests/test_collection_assign.py
===============================
Pruebas de la asignacion manual de collection (resources/collection_accounts/
assign.py) con facade en memoria y frappe mockeado.
"""
import unittest
from unittest.mock import MagicMock, patch

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.simulation.store import MemoryStore


class _ResponseCatcher(object):
    def __init__(self):
        self.calls = []

    def __call__(self, status, msg="", data=None):
        self.calls.append({"status": status, "msg": msg, "data": data})


class TestCollectionAssign(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.data = DataFacade(store=self.store)
        self.store.insert("User", {
            "name": "ana@local", "first_name": "Ana", "last_name": "Perez",
            "enabled": 1,
        })
        self.store.insert("User", {
            "name": "off@local", "first_name": "Off", "last_name": "User",
            "enabled": 0,
        })
        self.store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-1", "nvfac_nume": "PI-1", "qp_status": "V",
            "qp_sync_flow": "COLLECTION", "subtotal": 100, "total": 100,
        })
        self.store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-2", "nvfac_nume": "PI-2", "qp_status": "BCC",
            "qp_sync_flow": "COLLECTION", "subtotal": 100, "total": 100,
        })
        self.store.insert("qp_SP_PurchaseInvoiceAssignedUser", {
            "name": "ROW-OLD", "parent": "PI-1",
            "parenttype": "qp_SP_PurchaseInvoice", "user": "old@local",
        })

        self.catcher = _ResponseCatcher()
        self.fake_frappe = MagicMock()
        self.fake_frappe.get_roles.return_value = ["Administrador Documenteme"]
        self.fake_frappe.db.rollback = MagicMock()

    def _import(self):
        from qp_supplier_front.resources.collection_accounts import assign
        return assign

    def test_requested_users_normaliza_json_y_legacy(self):
        assign = self._import()
        self.assertEqual(
            assign._requested_users('["a@x", "a@x", "b@x"]', None),
            ["a@x", "b@x"],
        )
        self.assertEqual(
            assign._requested_users("a@x", "b@x"),
            ["a@x", "b@x"],
        )
        self.assertEqual(assign._requested_users(None, None), [])

    def test_assign_reemplaza_usuarios(self):
        assign = self._import()
        with patch.object(assign, "runtime") as runtime_mock, \
                patch.object(assign, "frappe", self.fake_frappe), \
                patch.object(assign, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            assign.assign('["PI-1"]', users='["ana@local"]')

        self.assertEqual(self.catcher.calls[-1]["status"], 200)
        rows = self.store.query(
            "qp_SP_PurchaseInvoiceAssignedUser",
            filters={"parent": "PI-1"},
        )
        self.assertEqual([row.get("user") for row in rows], ["ana@local"])
        self.assertNotIn("ROW-OLD", [
            row.get("name") for row in
            self.store.query("qp_SP_PurchaseInvoiceAssignedUser")
        ])

    def test_assign_usuario_invalido(self):
        assign = self._import()
        with patch.object(assign, "runtime") as runtime_mock, \
                patch.object(assign, "frappe", self.fake_frappe), \
                patch.object(assign, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            assign.assign('["PI-1"]', users='["off@local"]')

        self.assertEqual(self.catcher.calls[-1]["status"], 400)
        rows = self.store.query(
            "qp_SP_PurchaseInvoiceAssignedUser",
            filters={"parent": "PI-1"},
        )
        self.assertEqual([row.get("user") for row in rows], ["old@local"])

    def test_bcc_solo_admin_vision_total(self):
        assign = self._import()
        self.fake_frappe.get_roles.return_value = [
            "Administrador Compras Documenteme",
        ]
        with patch.object(assign, "runtime") as runtime_mock, \
                patch.object(assign, "frappe", self.fake_frappe), \
                patch.object(assign, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            assign.assign('["PI-2"]', users='["ana@local"]')

        self.assertEqual(self.catcher.calls[-1]["status"], 403)
        self.assertEqual(self.catcher.calls[-1]["data"]["forbidden"], ["PI-2"])

    def test_get_document_data_expone_campos_del_modal(self):
        assign = self._import()
        with patch.object(assign, "runtime") as runtime_mock, \
                patch.object(assign, "frappe", self.fake_frappe), \
                patch.object(assign, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            assign.get_document_data('["PI-1"]')

        call = self.catcher.calls[-1]
        self.assertEqual(call["status"], 200)
        self.assertEqual(call["data"][0]["nvfac_nume"], "PI-1")


if __name__ == "__main__":
    unittest.main()
