# -*- coding: utf-8 -*-
"""
test_approve_validate_resource.py
=================================
Pruebas del recurso whitelist de pre-validacion de la aprobacion manual:
resources/documenteme/approve.py (validate).

Se verifica que la respuesta conserve las violaciones (comportamiento previo)
y agregue la descripcion del tipoFacturaDoc (`invoice_types`) que muestra el
front antes de confirmar (solo backend GP).

Frappe se inyecta como mock en sys.modules y `@frappe.whitelist()` se
reemplaza por un decorador identidad para poder llamar al recurso directo.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_approve_validate_resource.py -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules["frappe"].parse_json = lambda value: (
    json.loads(value) if isinstance(value, str) else value
)

from qp_supplier_front.resources.documenteme import approve as infra  # noqa: E402


class TestValidate(unittest.TestCase):

    def setUp(self):
        self.frappe = sys.modules["frappe"]
        self.frappe.reset_mock()
        self.frappe.response = {}

    def _message(self):
        return self.frappe.response["message"]

    def _patch(self, target, **kwargs):
        patcher = patch.object(infra, target, **kwargs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_agrega_tipos_de_envio_a_las_violaciones(self):
        violations = [{"nvfac_nume": "FAC1", "violations": ["recepcion"]}]
        types = [{
            "name": "DOC1",
            "nvfac_nume": "FAC1",
            "tipo": 1,
            "label": "Envío (con recepciones)",
            "error": "",
        }]
        self._patch("_has_permission", new=lambda roles: True)
        self._patch("resolve_backend", new=lambda backend=None: "GP")
        self._patch("collect_document_violations", return_value=violations)
        self._patch("collect_invoice_types", return_value=types)

        infra.validate('["DOC1"]')

        message = self._message()
        self.assertEqual(message["status"], 200)
        # El comportamiento previo (violaciones) se conserva.
        self.assertEqual(message["data"]["violations"], violations)
        # El aviso nuevo lleva la descripcion, no el numero.
        self.assertEqual(message["data"]["invoice_types"], types)
        self.assertEqual(
            message["data"]["invoice_types"][0]["label"],
            "Envío (con recepciones)",
        )

    def test_sin_permisos_403(self):
        self._patch("_has_permission", new=lambda roles: False)

        infra.validate('["DOC1"]')

        self.assertEqual(self._message()["status"], 403)


if __name__ == "__main__":
    unittest.main()
