# -*- coding: utf-8 -*-
"""
test_auto_assign_product_coverage.py
====================================
Pruebas del uso de `coverage_fn` (banco por producto) en la auto-asignacion:
si el banco por producto cubre la factura, no se asigna; si no cubre, se asigna.

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_auto_assign_product_coverage.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.auto_assign import auto_assign


def _candidate(**overrides):
    data = {
        "name": "DOC-1",
        "nvfac_nume": "FAC001",
        "nvfac_orde": "OC001",
        "nvfac_stot": 1000,
        "nvfac_conv": None,
        "nvtip_docu": None,
        "assigned_to": None,
        "has_assigned_users": False,
        "in_queue": True,
    }
    data.update(overrides)
    return data


def _callbacks(candidates, coverage_fn, is_service_supplier_fn=None):
    calls = []

    def add_assignees_fn(sync_line_name, assignees):
        calls.append((sync_line_name, list(assignees)))

    return calls, {
        "candidates_fn": lambda: list(candidates),
        "get_oc_context_fn": lambda order: {
            "oc_type": "01", "headquarter": "BOG"},
        "get_receipt_bank_fn": lambda order: [],
        "resolve_emails_fn": lambda *args, **kwargs: ["a@x.com"],
        "resolve_users_fn": lambda emails: list(emails),
        "add_assignees_fn": add_assignees_fn,
        "resolve_rule_fn": lambda invoice: None,
        "po_exists_fn": lambda order: True,
        "is_service_supplier_fn": is_service_supplier_fn,
        "coverage_fn": coverage_fn,
    }


class ProductCoverageAssignTest(unittest.TestCase):

    def test_cubierta_no_se_asigna(self):
        calls, callbacks = _callbacks(
            [_candidate()], coverage_fn=lambda invoice: True)
        assigned = auto_assign(**callbacks)
        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_no_cubierta_se_asigna(self):
        calls, callbacks = _callbacks(
            [_candidate()], coverage_fn=lambda invoice: False)
        assigned = auto_assign(**callbacks)
        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])

    def test_service_supplier_no_consulta_cobertura(self):
        def _boom(invoice):
            raise AssertionError("no debe consultar cobertura")

        calls, callbacks = _callbacks(
            [_candidate()],
            coverage_fn=_boom,
            is_service_supplier_fn=lambda invoice: True,
        )
        assigned = auto_assign(**callbacks)
        self.assertEqual(assigned, [])


if __name__ == "__main__":
    unittest.main()
