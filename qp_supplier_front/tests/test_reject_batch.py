# -*- coding: utf-8 -*-
"""
test_reject_batch.py
====================
Pruebas del rechazo por lote con omision de facturas no rechazables:

- `_reject_base.build_reject_selection` (particion + acceso).
- `resources/documenteme/reject.validate` (pre-validacion para el front).

Frappe se inyecta como mock (sin base de datos).
Ejecutar con: python -m unittest qp_supplier_front.tests.test_reject_batch -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

for _module_name in ("frappe", "frappe.utils", "frappe.model",
                     "frappe.model.document"):
    sys.modules[_module_name] = MagicMock()

sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules["frappe"].parse_json = (
    lambda value: json.loads(value) if isinstance(value, str) else value
)
sys.modules.setdefault("requests", MagicMock())

from qp_supplier_front.resources.documenteme import _reject_base as base  # noqa: E402
from qp_supplier_front.resources.documenteme import reject as resource  # noqa: E402

frappe = sys.modules["frappe"]


class _FakeDoc(object):

    def __init__(self, name, nume, state, sync_line="L1"):
        self.name = name
        self.nvfac_nume = nume
        self.nvfac_esta = state
        self.document_sync_line = sync_line

    def get(self, key, default=None):
        return getattr(self, key, default)


class TestBuildRejectSelection(unittest.TestCase):

    def setUp(self):
        frappe.reset_mock()
        frappe.session.user = "admin@x.com"
        frappe.get_roles.return_value = ["Administrador Documenteme"]

    def _docs(self):
        docs = {
            "D1": _FakeDoc("D1", "F1", "E"),
            "D2": _FakeDoc("D2", "F2", "R"),
            "D3": _FakeDoc("D3", "F3", "V"),
        }
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        return docs

    def test_parte_rechazables_y_omitidas(self):
        docs = self._docs()
        rechazables, skipped, forbidden = base.build_reject_selection(
            json.dumps(["D1", "D2", "D3"])
        )
        self.assertEqual([doc.name for doc in rechazables], ["D1", "D3"])
        self.assertEqual([item["name"] for item in skipped], ["D2"])
        self.assertEqual(skipped[0]["state"], "R")
        self.assertIn("no se puede rechazar", skipped[0]["reason"])
        self.assertEqual(forbidden, [])

    def test_restringido_marca_prohibidas(self):
        frappe.get_roles.return_value = ["Administrador Sede Documenteme"]
        docs = {"D1": _FakeDoc("D1", "F1", "E", sync_line="L1")}
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        with patch.object(
            base, "get_assigned_sync_line_names", return_value=[]
        ):
            rechazables, skipped, forbidden = base.build_reject_selection(
                json.dumps(["D1"])
            )
        self.assertEqual(rechazables, [])
        self.assertEqual(skipped, [])
        self.assertEqual(forbidden, ["D1"])


class TestRejectValidateResource(unittest.TestCase):

    def setUp(self):
        frappe.reset_mock()
        frappe.session.user = "admin@x.com"
        frappe.get_roles.return_value = ["Administrador Documenteme"]

    def test_devuelve_rechazables_y_omitidas(self):
        rechazables = [
            _FakeDoc("D1", "F1", "E"),
            _FakeDoc("D3", "F3", "V"),
        ]
        skipped = [{
            "name": "D2", "nvfac_nume": "F2", "state": "R",
            "reason": "La factura no se puede rechazar en su estado actual (R)",
        }]
        with patch.object(
            resource, "build_reject_selection",
            return_value=(rechazables, skipped, []),
        ), patch.object(resource, "response") as response:
            resource.validate(json.dumps(["D1", "D2", "D3"]))
        data = response.call_args[0][2]
        self.assertEqual(
            data["rejectable"],
            [
                {"name": "D1", "nvfac_nume": "F1", "nvfac_esta": "E"},
                {"name": "D3", "nvfac_nume": "F3", "nvfac_esta": "V"},
            ],
        )
        self.assertEqual(data["skipped"], skipped)
        self.assertEqual(response.call_args[0][0], 200)

    def test_sin_permiso_responde_403(self):
        frappe.get_roles.return_value = ["Administrador Compras Documenteme"]
        with patch.object(resource, "response") as response:
            resource.validate(json.dumps(["D1"]))
        self.assertEqual(response.call_args[0][0], 403)


class TestReleaseClaimedReceipts(unittest.TestCase):
    """El rechazo libera el banco por monto y el banco por producto."""

    def setUp(self):
        frappe.reset_mock()

    def _patched(self):
        return (
            patch(
                "qp_supplier_front.infrastructure.adapters."
                "receipt_claim_adapter.claimed_receipt_names",
                return_value=["R1"],
            ),
            patch(
                "qp_supplier_front.infrastructure.adapters."
                "receipt_claim_adapter.release_receipts",
            ),
            patch(
                "qp_supplier_front.infrastructure.adapters."
                "receipt_consumption_adapter.release_invoice_consumptions",
            ),
        )

    def test_libera_recibos_y_consumos(self):
        doc = _FakeDoc("D1", "F1", "E")
        p1, p2, p3 = self._patched()
        with p1 as claimed, p2 as release, p3 as release_consumptions:
            base._release_claimed_receipts(doc)
        claimed.assert_called_once_with("F1", frappe_module=frappe)
        release.assert_called_once_with(doc, ["R1"], frappe_module=frappe)
        release_consumptions.assert_called_once_with(
            doc, frappe_module=frappe
        )

    def test_sin_recibos_reclamados_igual_libera_consumos(self):
        doc = _FakeDoc("D1", "F1", "E")
        p1, p2, p3 = self._patched()
        with p1 as claimed, p2 as release, p3 as release_consumptions:
            claimed.return_value = []
            base._release_claimed_receipts(doc)
        release.assert_not_called()
        release_consumptions.assert_called_once_with(
            doc, frappe_module=frappe
        )


if __name__ == "__main__":
    unittest.main()
