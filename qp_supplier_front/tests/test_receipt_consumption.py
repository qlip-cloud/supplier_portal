# -*- coding: utf-8 -*-
"""
test_receipt_consumption.py
===========================
Pruebas del nucleo puro de consumo por linea de recepcion.

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_receipt_consumption.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.receipt_consumption import (
    available_by_item,
    consumed_by_line,
    is_active,
    line_amount,
    plan_reservation,
    with_availability,
)


def _line(name, item_code, qty, rate=10.0):
    return {
        "receipt": "REC-1",
        "receipt_item": name,
        "item_code": item_code,
        "qty": qty,
        "rate": rate,
    }


class IsActiveTest(unittest.TestCase):

    def test_estados(self):
        self.assertTrue(is_active("Reservado"))
        self.assertTrue(is_active("Consumido"))
        self.assertFalse(is_active("Cancelado"))
        self.assertFalse(is_active(None))
        self.assertFalse(is_active(""))


class ConsumedByLineTest(unittest.TestCase):

    def test_suma_solo_activos(self):
        consumptions = [
            {"receipt_item": "R1", "qty": 25, "status": "Reservado"},
            {"receipt_item": "R1", "qty": 10, "status": "Consumido"},
            {"receipt_item": "R1", "qty": 5, "status": "Cancelado"},
            {"receipt_item": "R2", "qty": 40, "status": "Reservado"},
        ]
        self.assertEqual(consumed_by_line(consumptions), {"R1": 35.0, "R2": 40.0})


class WithAvailabilityTest(unittest.TestCase):

    def test_descuenta_y_no_muta(self):
        lines = [_line("R1", "ITEM-A", 100)]
        result = with_availability(
            lines,
            [{"receipt_item": "R1", "qty": 60, "status": "Reservado"}],
        )
        self.assertEqual(result[0]["consumed_qty"], 60.0)
        self.assertEqual(result[0]["available_qty"], 40.0)
        self.assertNotIn("available_qty", lines[0])

    def test_no_negativo(self):
        result = with_availability(
            [_line("R1", "ITEM-A", 10)],
            [{"receipt_item": "R1", "qty": 15, "status": "Consumido"}],
        )
        self.assertEqual(result[0]["available_qty"], 0.0)

    def test_multiples_recepciones_suman_por_producto(self):
        lines = [
            _line("R1", "ITEM-A", 100),
            _line("R2", "ITEM-A", 100),
        ]
        result = with_availability(lines, [])
        self.assertEqual(available_by_item(result), {"ITEM-A": 200.0})


class PlanReservationTest(unittest.TestCase):

    def setUp(self):
        self.lines_by_row = {
            "R1": {"receipt_item": "R1", "available_qty": 25},
            "R2": {"receipt_item": "R2", "available_qty": 40},
        }

    def test_ok_toma_de_dos_recibos(self):
        ok, error, failed = plan_reservation(
            [{"receipt_item": "R1", "qty": 25}, {"receipt_item": "R2", "qty": 40}],
            self.lines_by_row,
        )
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(failed, [])

    def test_excede_disponible(self):
        ok, error, failed = plan_reservation(
            [{"receipt_item": "R1", "qty": 26}], self.lines_by_row)
        self.assertFalse(ok)
        self.assertIn("R1", failed)

    def test_linea_inexistente(self):
        ok, error, failed = plan_reservation(
            [{"receipt_item": "R9", "qty": 1}], self.lines_by_row)
        self.assertFalse(ok)
        self.assertEqual(failed, ["R9"])

    def test_cantidad_cero(self):
        ok, error, failed = plan_reservation(
            [{"receipt_item": "R1", "qty": 0}], self.lines_by_row)
        self.assertFalse(ok)

    def test_duplicados_suman(self):
        ok, error, failed = plan_reservation(
            [
                {"receipt_item": "R1", "qty": 20},
                {"receipt_item": "R1", "qty": 10},
            ],
            self.lines_by_row,
        )
        self.assertFalse(ok)
        self.assertEqual(failed, ["R1"])

    def test_vacio(self):
        ok, error, failed = plan_reservation([], self.lines_by_row)
        self.assertFalse(ok)
        self.assertEqual(failed, [])


class LineAmountTest(unittest.TestCase):

    def test_monto(self):
        self.assertEqual(line_amount({"qty": 2, "unit_price": 3.5}), 7.0)
        self.assertEqual(line_amount({"qty": None, "unit_price": 5}), 0.0)


if __name__ == "__main__":
    unittest.main()
