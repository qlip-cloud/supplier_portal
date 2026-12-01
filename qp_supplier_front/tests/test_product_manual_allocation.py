# -*- coding: utf-8 -*-
"""
test_product_manual_allocation.py
=================================
Pruebas del camino manual del banco por producto
(`_product_selection_violations` y `make_manual_product_allocation`).

Caso QA SETT0501454: una factura de credito con OC sin recepciones no puede
bloquearse con "debe aplicar productos" porque no hay nada que aplicar; debe
quedar como aviso forceable (igual que el banco por monto) y la aprobacion
debe poder enviarla (GP tipo 2 / BC contra la OC).

Frappe se inyecta en sys.modules como mock (sin base de datos).
Ejecutar con: python -m pytest qp_supplier_front/tests/test_product_manual_allocation.py -v
"""
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()

from qp_supplier_front.resources.documenteme import _approve_base as infra  # noqa: E402
from qp_supplier_front.infrastructure.adapters import (  # noqa: E402
    receipt_consumption_adapter as adapter,
)


def _doc(name="DOC1", nume="FAC001", orders="OC1", **overrides):
    data = {
        "name": name,
        "nvfac_nume": nume,
        "nvfac_orde": orders,
        "nvfac_esta": "E",
        "nvfac_conv": "2",
        "nvtip_docu": "F",
        "nvfac_stot": 100,
    }
    data.update(overrides)
    return data


def _line(available_qty):
    return {"receipt_item": "R1", "available_qty": available_qty}


class TestProductSelectionViolations(unittest.TestCase):

    def _run(self, doc, reserved, available):
        frappe_mock = MagicMock()
        with patch.object(infra, "frappe", frappe_mock), \
                patch.object(adapter, "list_for_invoice", lambda *a, **k: reserved), \
                patch.object(adapter, "available_lines", lambda *a, **k: available), \
                patch.object(
                    adapter, "allocation_for_invoice",
                    lambda *a, **k: [
                        {"qty": r.get("qty"), "rate": r.get("unit_price"),
                         "item_code": r.get("item_code")}
                        for r in reserved]):
            return infra._product_selection_violations([doc])

    def test_oc_sin_recepciones_no_bloquea(self):
        violations = self._run(_doc(), [], [])
        self.assertEqual(len(violations), 1)
        self.assertFalse(violations[0]["blocking"])
        self.assertIn(
            "No se encontraron recepciones", violations[0]["violations"][0])

    def test_recepciones_consumidas_no_bloquea(self):
        violations = self._run(_doc(), [], [_line(0)])
        self.assertEqual(len(violations), 1)
        self.assertFalse(violations[0]["blocking"])

    def test_con_recepciones_disponibles_sin_reservas_bloquea(self):
        violations = self._run(_doc(), [], [_line(5)])
        self.assertEqual(len(violations), 1)
        self.assertTrue(violations[0]["blocking"])
        self.assertIn(
            "debe aplicar en la factura los productos",
            violations[0]["violations"][0])

    def test_con_reservas_no_reporta(self):
        reserved = [{"receipt_item": "R1", "qty": 1, "unit_price": 100}]
        self.assertEqual(self._run(_doc(), reserved, [_line(5)]), [])


class TestManualProductAllocation(unittest.TestCase):

    def _run(self, doc, segments, available):
        frappe_mock = MagicMock()
        allocation_fn = infra.make_manual_product_allocation(
            "GP", is_service_supplier_fn=None, is_home_delivery_fn=None)
        with patch.object(infra, "frappe", frappe_mock), \
                patch.object(
                    adapter, "allocation_for_invoice",
                    lambda *a, **k: segments), \
                patch.object(adapter, "available_lines", lambda *a, **k: available):
            return allocation_fn([doc])

    def test_oc_sin_recepciones_pasa_sin_asignacion(self):
        doc = _doc()
        valid, errors, allocation = self._run(doc, [], [])
        self.assertEqual([d["name"] for d in valid], ["DOC1"])
        self.assertEqual(errors, [])
        self.assertEqual(allocation, {})

    def test_recepciones_disponibles_sin_reservas_error(self):
        valid, errors, allocation = self._run(_doc(), [], [_line(5)])
        self.assertEqual(valid, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("debe aplicar en la factura los productos",
                      errors[0]["error"])
        self.assertEqual(allocation, {})

    def test_con_reservas_envia_lo_aplicado(self):
        segments = [{"receipt_item": "R1", "qty": 1, "rate": 100}]
        valid, errors, allocation = self._run(_doc(), segments, [_line(5)])
        self.assertEqual([d["name"] for d in valid], ["DOC1"])
        self.assertEqual(errors, [])
        self.assertEqual(allocation["DOC1"], segments)


if __name__ == "__main__":
    unittest.main()
