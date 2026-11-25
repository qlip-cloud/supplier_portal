# -*- coding: utf-8 -*-
"""
test_product_bank_allocation.py
===============================
Pruebas de la asignacion por producto cableada en el core de aprobacion
(`_allocate_products`) con callbacks falsos (sin DB).

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_product_bank_allocation.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.approve import _allocate_products
from qp_supplier_front.uses_cases.documenteme.receipt_bank import DEFAULT_EPSILON


def _doc(name, lines, orders="OC1", conv=None, tipo="F", missing=None):
    return {
        "name": name,
        "nvfac_nume": name,
        "nvfac_orde": orders,
        "nvfac_esta": "V",
        "nvfac_conv": conv,
        "nvtip_docu": tipo,
        "nvfac_stot": 0,
        "test_lines": lines,
        "test_missing": missing or [],
    }


def _line(item_code, qty, rate):
    return {"item_code": item_code, "qty": qty, "rate": rate}


def _seg(receipt_item, item_code, qty, rate, receipt="REC-1", idx=1):
    return {
        "receipt": receipt,
        "oc": "OC1",
        "receipt_item": receipt_item,
        "item_code": item_code,
        "qty": qty,
        "rate": rate,
        "idx": idx,
        "uom": "UN",
        "available_qty": qty,
    }


def _allocate(docs, available):
    return _allocate_products(
        docs,
        po_exists_fn=lambda order: True,
        receipt_bank_fn=lambda order: [],
        epsilon=DEFAULT_EPSILON,
        get_invoice_lines_fn=lambda doc: (
            doc.get("test_lines"), doc.get("test_missing") or []),
        get_available_lines_fn=lambda orders: available,
        resolve_rule_fn=None,
        is_service_supplier_fn=None,
        resolve_supplier_rule_fn=None,
        po_supplier_match_fn=None,
        is_home_delivery_fn=None,
        cash_without_po_blocks=False,
    )


class AllocateProductsTest(unittest.TestCase):

    def test_cubre_factura(self):
        doc = _doc("DOC-1", [_line("A", 50, 10), _line("B", 50, 20)])
        available = [_seg("R1", "A", 100, 10), _seg("R2", "B", 100, 20)]
        valid, errors, allocation = _allocate([doc], available)
        self.assertEqual([d["name"] for d in valid], ["DOC-1"])
        self.assertEqual(errors, [])
        self.assertEqual(
            sorted(row["item_code"] for row in allocation["DOC-1"]),
            ["A", "B"],
        )

    def test_falta_homologacion_bloquea(self):
        doc = _doc("DOC-1", [], missing=["Z"])
        valid, errors, allocation = _allocate([doc], [])
        self.assertEqual(valid, [])
        self.assertIn("Faltan homologaciones", errors[0]["error"])
        self.assertEqual(allocation, {})

    def test_precio_distinto_no_cubre(self):
        doc = _doc("DOC-1", [_line("A", 10, 99)])
        available = [_seg("R1", "A", 100, 10)]
        valid, errors, allocation = _allocate([doc], available)
        self.assertEqual(valid, [])
        self.assertIn("precio", errors[0]["error"])

    def test_cantidad_insuficiente_no_cubre(self):
        doc = _doc("DOC-1", [_line("A", 100, 10)])
        available = [_seg("R1", "A", 65, 10)]
        valid, errors, allocation = _allocate([doc], available)
        self.assertEqual(valid, [])
        self.assertIn("cantidad", errors[0]["error"])

    def test_sobrante_queda_para_la_segunda(self):
        docs = [
            _doc("DOC-1", [_line("A", 50, 10)]),
            _doc("DOC-2", [_line("A", 50, 10)]),
            _doc("DOC-3", [_line("A", 50, 10)]),
        ]
        available = [_seg("R1", "A", 100, 10)]
        valid, errors, allocation = _allocate(docs, available)
        self.assertEqual(
            sorted(d["name"] for d in valid), ["DOC-1", "DOC-2"])
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["nvfac_nume"], "DOC-3")

    def test_nota_credito_exenta(self):
        doc = _doc("DOC-1", [], tipo="C")
        valid, errors, allocation = _allocate([doc], [])
        self.assertEqual([d["name"] for d in valid], ["DOC-1"])
        self.assertEqual(allocation, {})


if __name__ == "__main__":
    unittest.main()
