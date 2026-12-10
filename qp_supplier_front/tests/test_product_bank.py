# -*- coding: utf-8 -*-
"""
test_product_bank.py
====================
Pruebas del nucleo puro del banco por producto.

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_product_bank.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.product_bank import (
    REASON_NOT_RECEIVED,
    REASON_PRICE_MISMATCH,
    REASON_QTY_SHORTFALL,
    allocate_invoice,
    allocation_amount,
    consolidate_invoice_lines,
    homologate_invoice_lines,
    pack_invoices,
)


def _seg(receipt_item, item_code, qty, rate, receipt="REC-1", idx=1, oc="OC1"):
    return {
        "receipt": receipt,
        "oc": oc,
        "receipt_item": receipt_item,
        "item_code": item_code,
        "qty": qty,
        "rate": rate,
        "idx": idx,
        "uom": "UN",
        "available_qty": qty,
    }


def _line(item_code, qty, rate, source_code=None):
    return {
        "item_code": item_code,
        "qty": qty,
        "rate": rate,
        "source_code": source_code or item_code,
    }


class HomologateTest(unittest.TestCase):

    def test_traduce_y_reporta_faltantes(self):
        detail = [
            {"nvpro_codi": "A", "nvdet_tcan": 50, "nvdet_valo": 10},
            {"nvpro_codi": "Z", "nvdet_tcan": 1, "nvdet_valo": 1},
        ]
        lines, missing = homologate_invoice_lines(
            detail, {"A": "ITEM-A"})
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["item_code"], "ITEM-A")
        self.assertEqual(lines[0]["qty"], 50)
        self.assertEqual(missing, ["Z"])

    def test_match_ignora_mayusculas_y_espacios(self):
        # Caso real SETT0501467: factura "582759_A Back" vs homologacion
        # "582759_A BACK". No debe reportarse como faltante.
        detail = [
            {"nvpro_codi": " 582759_A Back ", "nvdet_tcan": 15000,
             "nvdet_valo": 76.15},
        ]
        lines, missing = homologate_invoice_lines(
            detail, {"582759_A BACK": "582759_A BACK"})
        self.assertEqual(missing, [])
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["item_code"], "582759_A BACK")
        self.assertEqual(lines[0]["source_code"], "582759_A Back")


class ConsolidateTest(unittest.TestCase):

    def test_suma_mismo_producto_y_precio(self):
        result = consolidate_invoice_lines([
            _line("A", 10, 5), _line("A", 5, 5),
        ])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["qty"], 15)
        self.assertEqual(result[0]["rate"], 5)

    def test_precios_distintos_no_se_mezclan(self):
        result = consolidate_invoice_lines([
            _line("A", 10, 5), _line("A", 10, 7),
        ])
        self.assertEqual(len(result), 2)

    def test_ignora_cantidad_cero(self):
        result = consolidate_invoice_lines([_line("A", 0, 5)])
        self.assertEqual(result, [])


class AllocateTest(unittest.TestCase):

    def test_ejemplo_dos_facturas_consumen_sobrante(self):
        available = [
            _seg("R1", "A", 100, 10),
            _seg("R2", "B", 100, 20),
            _seg("R3", "C", 100, 30),
        ]
        first = allocate_invoice([_line("A", 50, 10), _line("B", 50, 20)], available)
        self.assertTrue(first["ok"])
        self.assertEqual(first["deltas"]["R1"], 50)
        self.assertEqual(first["deltas"]["R2"], 50)
        self.assertNotIn("R3", first["deltas"])

        second = allocate_invoice([_line("A", 50, 10), _line("B", 50, 20), _line("C", 100, 30)], available)
        self.assertTrue(second["ok"])
        self.assertEqual(second["deltas"]["R3"], 100)

    def test_precio_distinto_no_asigna(self):
        available = [_seg("R1", "A", 100, 10)]
        result = allocate_invoice([_line("A", 10, 11)], available)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], REASON_PRICE_MISMATCH)

    def test_cantidad_mayor_no_asigna(self):
        available = [_seg("R1", "A", 65, 10)]
        result = allocate_invoice([_line("A", 100, 10)], available)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], REASON_QTY_SHORTFALL)

    def test_no_recibido(self):
        available = [_seg("R1", "B", 10, 10)]
        result = allocate_invoice([_line("A", 5, 10)], available)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], REASON_NOT_RECEIVED)

    def test_suma_entre_dos_recepciones(self):
        available = [
            _seg("R1", "A", 25, 10, receipt="REC-1", idx=1),
            _seg("R2", "A", 40, 10, receipt="REC-2", idx=1),
        ]
        result = allocate_invoice([_line("A", 65, 10)], available)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["allocation"]), 2)
        self.assertEqual(allocation_amount(result["allocation"]), 650)

    def test_todo_o_nada_no_consume_si_falta_una_linea(self):
        available = [
            _seg("R1", "A", 100, 10),
            _seg("R2", "B", 10, 20),
        ]
        result = allocate_invoice([_line("A", 50, 10), _line("B", 50, 20)], available)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], REASON_QTY_SHORTFALL)
        self.assertEqual(result["deltas"], {})

    def test_no_bloquea_las_65_si_requiere_100(self):
        available = [
            _seg("R1", "A", 25, 10, receipt="REC-1"),
            _seg("R2", "A", 40, 10, receipt="REC-2"),
        ]
        result = allocate_invoice([_line("A", 100, 10)], available)
        self.assertFalse(result["ok"])
        self.assertEqual(result["allocation"], [])


class PackInvoicesTest(unittest.TestCase):

    def test_reparte_y_sobrante_libre(self):
        available = [
            _seg("R1", "A", 100, 10),
            _seg("R2", "B", 100, 20),
            _seg("R3", "C", 100, 30),
        ]
        invoices = [
            {"name": "F1", "lines": [_line("A", 50, 10), _line("B", 50, 20)]},
            {"name": "F2", "lines": [_line("A", 50, 10), _line("B", 50, 20), _line("C", 100, 30)]},
        ]
        allocations, failures = pack_invoices(invoices, available)
        self.assertEqual(set(allocations), {"F1", "F2"})
        self.assertEqual(failures, {})

    def test_segunda_factura_sin_saldo_falla(self):
        available = [_seg("R1", "A", 100, 10)]
        invoices = [
            {"name": "F1", "lines": [_line("A", 100, 10)]},
            {"name": "F2", "lines": [_line("A", 100, 10)]},
        ]
        allocations, failures = pack_invoices(invoices, available)
        self.assertEqual(set(allocations), {"F1"})
        self.assertEqual(failures["F2"]["reason"], REASON_QTY_SHORTFALL)

    def test_la_que_falla_no_consume_nada(self):
        available = [_seg("R1", "A", 100, 10)]
        invoices = [
            {"name": "F1", "lines": [_line("A", 100, 10), _line("B", 1, 10)]},
            {"name": "F2", "lines": [_line("A", 100, 10)]},
        ]
        allocations, failures = pack_invoices(invoices, available)
        self.assertEqual(set(allocations), {"F2"})
        self.assertIn("F1", failures)


class WholeReceiptPreferenceTest(unittest.TestCase):
    """Si un recibo cubre toda la factura, se prefiere sobre partir el reparto."""

    def test_prefiere_recibo_que_cubre_completo(self):
        available = [
            _seg("R1A", "A", 40, 10, receipt="REC-A"),
            _seg("R2A", "A", 60, 10, receipt="REC-B"),
            _seg("R3A", "A", 100, 10, receipt="REC-C"),
        ]
        result = allocate_invoice([_line("A", 100, 10)], available)
        self.assertTrue(result["ok"])
        self.assertEqual(
            {row["receipt"] for row in result["allocation"]}, {"REC-C"})
        self.assertEqual(result["deltas"], {"R3A": 100})

    def test_menor_sobrante_entre_varios_completos(self):
        available = [
            _seg("REX", "A", 150, 10, receipt="REC-X"),
            _seg("REY", "A", 100, 10, receipt="REC-Y"),
        ]
        result = allocate_invoice([_line("A", 100, 10)], available)
        self.assertTrue(result["ok"])
        self.assertEqual(
            {row["receipt"] for row in result["allocation"]}, {"REC-Y"})
        self.assertEqual(result["deltas"], {"REY": 100})

    def test_recibo_completo_requiere_todas_las_lineas(self):
        available = [
            _seg("R1A", "A", 100, 10, receipt="REC-A"),
            _seg("R1B", "B", 10, 20, receipt="REC-A"),
            _seg("R2A", "A", 100, 10, receipt="REC-B"),
            _seg("R2B", "B", 100, 20, receipt="REC-B"),
        ]
        result = allocate_invoice(
            [_line("A", 50, 10), _line("B", 50, 20)], available)
        self.assertTrue(result["ok"])
        self.assertEqual(
            {row["receipt"] for row in result["allocation"]}, {"REC-B"})

    def test_sin_recibo_completo_cae_a_reparto_multi_recibo(self):
        available = [
            _seg("R1", "A", 25, 10, receipt="REC-1"),
            _seg("R2", "A", 40, 10, receipt="REC-2"),
        ]
        result = allocate_invoice([_line("A", 65, 10)], available)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["allocation"]), 2)

    def test_sobrante_del_recibo_completo_queda_libre(self):
        available = [
            _seg("REX", "A", 150, 10, receipt="REC-X"),
            _seg("REY", "A", 100, 10, receipt="REC-Y"),
        ]
        invoices = [
            {"name": "F1", "lines": [_line("A", 100, 10)]},
            {"name": "F2", "lines": [_line("A", 100, 10)]},
        ]
        allocations, failures = pack_invoices(invoices, available)
        self.assertEqual(failures, {})
        self.assertEqual(
            {row["receipt"] for row in allocations["F1"]}, {"REC-Y"})
        self.assertEqual(
            {row["receipt"] for row in allocations["F2"]}, {"REC-X"})


if __name__ == "__main__":
    unittest.main()
