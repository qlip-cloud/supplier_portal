# -*- coding: utf-8 -*-
"""
test_product_selection.py
=========================
Pruebas del nucleo puro de seleccion manual por producto.

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_product_selection.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.product_bank import (
    homologate_invoice_lines,
    invoice_line_qty_rate,
)
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    classify_product_selection,
    product_selection_amount,
    validate_product_apply,
)


def _row(receipt_item, item_code, rate, available=100, qty=100):
    return {
        "receipt_item": receipt_item,
        "item_code": item_code,
        "rate": rate,
        "available_qty": available,
        "qty": qty,
    }


def _line(item_code, qty, rate):
    return {"item_code": item_code, "qty": qty, "rate": rate}


class ProductSelectionAmountTest(unittest.TestCase):

    def test_monto(self):
        rows = {"R1": _row("R1", "A", 10), "R2": _row("R2", "B", 20)}
        amount = product_selection_amount(
            [{"receipt_item": "R1", "qty": 5},
             {"receipt_item": "R2", "qty": 2}],
            rows,
        )
        self.assertEqual(amount, 90)


class ClassifyProductSelectionTest(unittest.TestCase):

    def _rows(self):
        return {
            "R1": _row("R1", "A", 10),
            "R2": _row("R2", "B", 20),
        }

    def test_completo(self):
        info = classify_product_selection(
            [_line("A", 50, 10), _line("B", 10, 20)],
            [{"receipt_item": "R1", "qty": 50},
             {"receipt_item": "R2", "qty": 10}],
            self._rows(),
        )
        self.assertTrue(info["covered"])
        self.assertEqual(info["classification"], "completo")
        self.assertEqual(info["missing"], [])

    def test_parcial_por_cantidad(self):
        info = classify_product_selection(
            [_line("A", 80, 10)],
            [{"receipt_item": "R1", "qty": 50}],
            self._rows(),
        )
        self.assertFalse(info["covered"])
        self.assertEqual(info["classification"], "parcial")
        self.assertEqual(info["missing"], ["A"])

    def test_precio_distinto_no_cubre(self):
        rows = {"R1": _row("R1", "A", 11)}
        info = classify_product_selection(
            [_line("A", 10, 10)],
            [{"receipt_item": "R1", "qty": 10}],
            rows,
        )
        self.assertFalse(info["covered"])
        self.assertEqual(info["missing"], ["A"])

    def test_excede(self):
        info = classify_product_selection(
            [_line("A", 10, 10)],
            [{"receipt_item": "R1", "qty": 40}],
            self._rows(),
        )
        self.assertEqual(info["classification"], "excede")


class ValidateProductApplyTest(unittest.TestCase):

    def _rows(self):
        return {
            "R1": _row("R1", "A", 10, available=50),
            "R2": _row("R2", "B", 20, available=10),
        }

    def _doc(self, **overrides):
        doc = {"nvfac_esta": "E", "nvfac_nume": "F1"}
        doc.update(overrides)
        return doc

    def test_ok(self):
        ok, error, info = validate_product_apply(
            self._doc(),
            [{"receipt_item": "R1", "qty": 20}],
            self._rows(),
            [_line("A", 20, 10)],
        )
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(info["classification"], "completo")

    def test_estado_definitivo(self):
        ok, error, info = validate_product_apply(
            self._doc(nvfac_esta="A"),
            [{"receipt_item": "R1", "qty": 1}],
            self._rows(),
            [_line("A", 1, 10)],
        )
        self.assertFalse(ok)
        self.assertIn("definitivo", error)

    def test_sin_seleccion(self):
        ok, error, info = validate_product_apply(
            self._doc(), [], self._rows(), [_line("A", 1, 10)])
        self.assertFalse(ok)

    def test_linea_inexistente(self):
        ok, error, info = validate_product_apply(
            self._doc(),
            [{"receipt_item": "R9", "qty": 1}],
            self._rows(),
            [_line("A", 1, 10)],
        )
        self.assertFalse(ok)
        self.assertIn("no disponible", error)

    def test_cantidad_cero(self):
        ok, error, info = validate_product_apply(
            self._doc(),
            [{"receipt_item": "R1", "qty": 0}],
            self._rows(),
            [_line("A", 1, 10)],
        )
        self.assertFalse(ok)

    def test_cantidad_sobre_disponible(self):
        ok, error, info = validate_product_apply(
            self._doc(),
            [{"receipt_item": "R1", "qty": 60}],
            self._rows(),
            [_line("A", 60, 10)],
        )
        self.assertFalse(ok)
        self.assertIn("insuficiente", error)


class InvoiceLineStotTest(unittest.TestCase):
    """El monto autoritativo de la linea es nvdet_stot (cuadra con nvfac_stot)."""

    def test_linea_normal_usa_valor_unitario(self):
        qty, rate = invoice_line_qty_rate(
            {"nvdet_tcan": 2, "nvdet_valo": 100, "nvdet_stot": 200})
        self.assertEqual((qty, rate), (2, 100))

    def test_linea_descuadrada_usa_stot(self):
        # Caso real SETT0501384: 1 x 126320 pero stot 1216434.09.
        qty, rate = invoice_line_qty_rate(
            {"nvdet_tcan": 1, "nvdet_valo": 126320,
             "nvdet_stot": 1216434.09})
        self.assertEqual(qty, 1)
        self.assertAlmostEqual(rate, 1216434.09)

    def test_sin_stot_usa_valor_unitario(self):
        qty, rate = invoice_line_qty_rate(
            {"nvdet_tcan": 3, "nvdet_valo": 50})
        self.assertEqual((qty, rate), (3, 50))

    def test_homologacion_usa_stot(self):
        lines, missing = homologate_invoice_lines(
            [{"nvpro_codi": "0001002", "nvdet_tcan": 1,
              "nvdet_valo": 126320, "nvdet_stot": 1216434.09}],
            {"0001002": "6010102018"},
        )
        self.assertEqual(missing, [])
        self.assertAlmostEqual(lines[0]["rate"], 1216434.09)


if __name__ == "__main__":
    unittest.main()
