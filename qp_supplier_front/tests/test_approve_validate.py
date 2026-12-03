# -*- coding: utf-8 -*-
"""
test_approve_validate.py
========================
Regresion: la pre-validacion de aprobacion por lote (`approve.validate`)
recibia los dicts de `split_approvable` y los pasaba a
`collect_document_violations`, que espera nombres. Eso terminaba en
`AttributeError: 'dict' object has no attribute 'strip'` al armar el filtro
`name in (...)`.

Ejecutar con: python -m pytest qp_supplier_front/tests/test_approve_validate.py -v
"""
import sys
import unittest
from unittest.mock import MagicMock, patch

for _module_name in (
    "frappe",
    "frappe.utils",
    "frappe.model",
    "frappe.model.document",
):
    sys.modules[_module_name] = MagicMock()

# @frappe.whitelist() debe ser decorador identidad para invocar el endpoint.
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules.setdefault("requests", MagicMock())

from qp_supplier_front.resources.documenteme import approve as resource  # noqa: E402


class TestApproveValidate(unittest.TestCase):

    def test_pasa_nombres_a_collect_no_los_dicts(self):
        response = MagicMock()
        approvable = [
            {"name": "D1", "nvfac_nume": "F1", "nvfac_esta": "E"},
            {"name": "D3", "nvfac_nume": "F3", "nvfac_esta": "V"},
        ]
        skipped = [{
            "name": "D2", "nvfac_nume": "F2", "state": "R",
            "reason": "La factura esta rechazada; primero debe revertirse",
        }]
        with patch.object(resource, "_has_permission", return_value=True), \
                patch.object(resource, "parse_json", side_effect=lambda v: v), \
                patch.object(
                    resource, "split_approvable",
                    return_value=(approvable, skipped),
                ), \
                patch.object(
                    resource, "collect_document_violations",
                    return_value=[],
                ) as collect, \
                patch.object(resource, "resolve_backend", return_value="BC"), \
                patch.object(resource, "response", response):
            resource.validate(["D1", "D2", "D3"])

        self.assertEqual(collect.call_args[0][0], ["D1", "D3"])
        self.assertEqual(collect.call_args[1]["backend"], "BC")
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(data["approvable"], approvable)
        self.assertEqual(data["skipped"], skipped)

    def test_sin_aprobables_pasa_lista_vacia(self):
        response = MagicMock()
        skipped = [{"name": "D2", "reason": "rechazada"}]
        with patch.object(resource, "_has_permission", return_value=True), \
                patch.object(resource, "parse_json", side_effect=lambda v: v), \
                patch.object(
                    resource, "split_approvable", return_value=([], skipped)
                ), \
                patch.object(
                    resource, "collect_document_violations",
                    return_value=[],
                ) as collect, \
                patch.object(resource, "resolve_backend", return_value="BC"), \
                patch.object(resource, "response", response):
            resource.validate(["D2"])

        self.assertEqual(collect.call_args[0][0], [])
        self.assertEqual(response.call_args[0][0], 200)


if __name__ == "__main__":
    unittest.main()
