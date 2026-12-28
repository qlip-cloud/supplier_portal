# -*- coding: utf-8 -*-
"""
test_collection_receipt_selection.py
====================================
Pruebas de la seleccion manual de recibos del banco en cuentas de cobro
(collection):

- recurso whitelist `resources/collection_accounts/receipt_selection.py`
  (get_bank / apply: aplicar, liberar, exceder, definitivo, 409, permisos);
- flujo en memoria: validacion blocking, aplicar recibos, aprobar con la
  seleccion aplicada, rechazo que libera recibos y enriquecimiento del banco.

Ejecutar con:
  python -m pytest qp_supplier_front/tests/test_collection_receipt_selection.py -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

# @frappe.whitelist() debe ser identidad para llamar las funciones directo.
sys.modules["frappe"] = MagicMock()
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules["frappe"].parse_json = lambda value: (
    json.loads(value) if isinstance(value, str) else value
)

from qp_supplier_front.infrastructure.adapters.data_facade import (  # noqa: E402
    DataFacade,
)
from qp_supplier_front.resources.collection_accounts import (  # noqa: E402
    _collection_invoice_base as base,
    collection_invoices as collection_invoices_resource,
    receipt_selection as infra,
    runtime as collection_runtime,
)
from qp_supplier_front.simulation import (  # noqa: E402
    collection_invoices_memory as mem,
    collection_seeds as seeds,
    references_memory as ref,
    session,
)
from qp_supplier_front.simulation.store import MemoryStore  # noqa: E402


def _doc(nvfac_nume="FAC1", nvfac_stot=100, nvfac_esta="E",
         name="PI-1", nvfac_orde="PO1"):
    return {
        "name": name,
        "nvfac_nume": nvfac_nume,
        "nvfac_orde": nvfac_orde,
        "nvfac_stot": nvfac_stot,
        "nvfac_esta": nvfac_esta,
        "nvfac_conv": "2",
    }


def _bank(rows):
    return [
        {
            "name": name,
            "amount": amount,
            "date": "2026-01-01",
            "qp_invoice": qp_invoice,
            "claimed_by_me": qp_invoice == "FAC1",
            "selectable": True,
        }
        for name, amount, qp_invoice in rows
    ]


def _bundle(bank, doc=None, claim=None, release=None, data=None):
    return {
        "data": data,
        "receipt_bank_for_invoice_fn": lambda po, nume: bank,
        "claim_receipts_fn": claim or (lambda doc, names: []),
        "release_receipts_fn": release or (lambda doc, names: None),
        "approve_callbacks": {
            "get_docs_fn": lambda names: [doc or _doc()],
        },
    }


class _Base(unittest.TestCase):

    def _setup(self, bank, claim=None, release=None, data=None, doc=None,
               permission=True):
        frappe_mock = sys.modules["frappe"]
        frappe_mock.reset_mock()
        frappe_mock.response = {}
        bundle = _bundle(bank, doc=doc, claim=claim, release=release, data=data)
        patches = [
            patch.object(infra.runtime, "resolve", lambda: bundle),
            patch.object(infra, "_has_permission", lambda: permission),
        ]
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])
        return frappe_mock

    def _message(self, frappe_mock):
        return frappe_mock.response["message"]


class TestCollectionGetBank(_Base):

    def test_devuelve_banco_y_clasificacion(self):
        frappe_mock = self._setup(
            bank=_bank([("R1", 40, None), ("R2", 60, "FAC1")]))
        infra.get_bank("PI-1")
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        data = message["data"]
        self.assertEqual(data["stot"], 100)
        self.assertEqual(len(data["receipts"]), 2)
        self.assertEqual(data["classification"], "parcial")
        self.assertEqual(data["current_sum"], 60)

    def test_estado_definitivo_recibos_no_seleccionables(self):
        frappe_mock = self._setup(
            bank=_bank([("R1", 40, "FAC1")]),
            doc=_doc(nvfac_esta="BCC"),
        )
        infra.get_bank("PI-1")
        data = self._message(frappe_mock)["data"]
        self.assertEqual(
            [row["selectable"] for row in data["receipts"]], [False]
        )

    def test_sin_permisos_403(self):
        frappe_mock = self._setup(bank=[], permission=False)
        infra.get_bank("PI-1")
        self.assertEqual(self._message(frappe_mock)["status"], 403)


class TestCollectionApply(_Base):

    def test_aplicar_parcial_reclama(self):
        claim_calls = []
        bank = _bank([("R1", 40, None), ("R2", 60, None)])
        frappe_mock = self._setup(
            bank=bank,
            claim=lambda doc, names: claim_calls.append(names) or [],
        )
        infra.apply("PI-1", '["R1"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["classification"], "parcial")
        self.assertEqual(claim_calls, [["R1"]])

    def test_aplicar_completo_reclama(self):
        claim_calls = []
        bank = _bank([("R1", 40, None), ("R2", 60, None)])
        frappe_mock = self._setup(
            bank=bank,
            claim=lambda doc, names: claim_calls.append(names) or [],
        )
        infra.apply("PI-1", '["R1", "R2"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        self.assertIn("Recibos aplicados", message["msg"])
        self.assertEqual(claim_calls, [["R1", "R2"]])

    def test_excede_aplica_igual(self):
        claim_calls = []
        bank = _bank([("R1", 140, None)])
        frappe_mock = self._setup(
            bank=bank,
            claim=lambda doc, names: claim_calls.append(names) or [],
        )
        infra.apply("PI-1", '["R1"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        self.assertIn("excede", message["msg"])
        self.assertEqual(claim_calls, [["R1"]])

    def test_estado_definitivo_bloquea(self):
        claim_calls = []
        frappe_mock = self._setup(
            bank=_bank([("R1", 40, None)]),
            doc=_doc(nvfac_esta="BCC"),
            claim=lambda doc, names: claim_calls.append(names) or [],
        )
        infra.apply("PI-1", '["R1"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 400)
        self.assertIn("definitivo", message["msg"])
        self.assertEqual(claim_calls, [])

    def test_recibo_tomado_en_paralelo_409(self):
        frappe_mock = self._setup(
            bank=_bank([("R1", 40, None)]),
            claim=lambda doc, names: ["R1"],
        )
        infra.apply("PI-1", '["R1"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 409)
        self.assertIn("otra factura", message["msg"])

    def test_sin_seleccion_sin_aplicados_bloquea(self):
        frappe_mock = self._setup(bank=_bank([("R1", 40, None)]))
        infra.apply("PI-1", "[]")
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 400)
        self.assertIn("al menos un recibo", message["msg"])

    def test_desmarcar_uno_libera_el_previo(self):
        claim_calls = []
        release_calls = []
        bank = _bank([("R1", 40, None), ("R2", 60, "FAC1")])
        frappe_mock = self._setup(
            bank=bank,
            claim=lambda doc, names: claim_calls.append(names) or [],
            release=lambda doc, names: release_calls.append(names),
        )
        infra.apply("PI-1", '["R1"]')
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["classification"], "parcial")
        self.assertEqual(claim_calls, [["R1"]])
        self.assertEqual(release_calls, [["R2"]])

    def test_sin_seleccion_libera_todos(self):
        claim_calls = []
        release_calls = []
        bank = _bank([("R1", 40, "FAC1"), ("R2", 60, "FAC1")])
        frappe_mock = self._setup(
            bank=bank,
            claim=lambda doc, names: claim_calls.append(names) or [],
            release=lambda doc, names: release_calls.append(names),
        )
        infra.apply("PI-1", "[]")
        message = self._message(frappe_mock)
        self.assertEqual(message["status"], 200)
        self.assertIn("liberaron", message["msg"])
        self.assertEqual(release_calls, [["R1", "R2"]])
        self.assertEqual(claim_calls, [])

    def test_sin_permisos_403(self):
        frappe_mock = self._setup(bank=[], permission=False)
        infra.apply("PI-1", '["R1"]')
        self.assertEqual(self._message(frappe_mock)["status"], 403)


class TestCollectionReceiptSelectionSim(unittest.TestCase):

    def setUp(self):
        session.reset()
        self.store = MemoryStore()
        seeds.seed_collection_scenario(self.store)
        self.addCleanup(session.reset)

    def _patches(self):
        return [
            patch.object(collection_runtime, "is_simulation_enabled",
                         return_value=True),
            patch.object(base, "frappe", MagicMock()),
            patch("qp_supplier_front.simulation.session.store",
                  return_value=self.store),
        ]

    def test_validacion_bloquea_sin_recibos_aplicados(self):
        patches = self._patches()
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])
        violations = base.collect_document_violations(["PI-SIM-0001"])
        self.assertEqual(len(violations), 1)
        self.assertTrue(violations[0]["blocking"])
        self.assertIn("aplicar", violations[0]["violations"][0].lower())

    def test_aplicar_recibos_y_validar_completo(self):
        fraud = sys.modules["frappe"]
        fraud.response = {}
        fraud.reset_mock()
        patches = self._patches() + [
            patch.object(infra, "_has_permission", lambda: True),
        ]
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

        infra.apply("PI-SIM-0001", '["REC-CA1-1", "REC-CA1-2"]')
        message = fraud.response["message"]
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["classification"], "completo")
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseReceipt", "REC-CA1-1", "qp_invoice"),
            "PI-SIM-0001",
        )

        violations = base.collect_document_violations(["PI-SIM-0001"])
        self.assertEqual(violations, [])

    def test_aprobar_sin_recibos_aplicados_bloquea(self):
        patches = self._patches()
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

        result = base.approve_collection_invoices_core(
            ["PI-SIM-0001"], backend="BC"
        )
        self.assertEqual(result["approved"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn(
            "seleccionar y aplicar", result["errors"][0]["error"].lower()
        )
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseInvoice", "PI-SIM-0001", "qp_status"),
            "V",
        )

    def test_caso_relajado_auto_aplica_al_aprobar(self):
        patches = self._patches()
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

        violations = base.collect_document_violations(["PI-SIM-0002"])
        self.assertEqual(len(violations), 1)
        self.assertFalse(violations[0]["blocking"])

        result = base.approve_collection_invoices_core(
            ["PI-SIM-0002"], force=True, backend="BC"
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseReceipt", "REC-CA2-1", "qp_invoice"),
            "PI-SIM-0002",
        )

    def test_aprobar_usa_recibos_aplicados(self):
        patches = self._patches()
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

        doc = mem.memory_get_docs(self.store, ["PI-SIM-0001"])[0]
        ref.memory_claim_receipts(
            self.store, doc, ["REC-CA1-1", "REC-CA1-2"]
        )
        result = base.approve_collection_invoices_core(
            ["PI-SIM-0001"], backend="BC"
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseInvoice", "PI-SIM-0001", "qp_status"),
            "BCC",
        )
        ca = self.store.get("qp_SP_CollectionAccounts", "CA-SIM-0001")
        self.assertEqual(ca["status"], "Facturado")
        # Los recibos aplicados siguen vinculados a la factura.
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseReceipt", "REC-CA1-1", "qp_invoice"),
            "PI-SIM-0001",
        )

    def test_rechazo_libera_recibos_aplicados(self):
        doc = mem.memory_get_docs(self.store, ["PI-SIM-0002"])[0]
        ref.memory_claim_receipts(self.store, doc, ["REC-CA2-1"])
        self.assertEqual(
            self.store.get_value(
                "qp_SP_PurchaseReceipt", "REC-CA2-1", "qp_invoice"),
            "PI-SIM-0002",
        )
        mem.memory_reject(self.store, ["PI-SIM-0002"], "No aplica")
        self.assertFalse(
            self.store.get_value(
                "qp_SP_PurchaseReceipt", "REC-CA2-1", "qp_invoice")
        )

    def test_render_row_simulado_devuelve_la_fila(self):
        fraud = sys.modules["frappe"]
        fraud.response = {}
        fraud.get_roles.return_value = []
        fraud.session.user = "Administrator"
        fraud.render_template.return_value = "<tr>fila</tr>"
        patches = self._patches() + [
            patch.object(collection_invoices_resource, "_has_permission",
                         lambda: True),
        ]
        start = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

        collection_invoices_resource.render_row("PI-SIM-0001")
        message = fraud.response["message"]
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"], "<tr>fila</tr>")

    def test_enriquecimiento_banco_muestra_todos_y_definitivo_sin_seleccion(self):
        data = DataFacade(store=self.store)
        self.store.set_value(
            "qp_SP_PurchaseReceipt", "REC-CA1-3", "qp_invoice", "OTRA-FACTURA"
        )
        rows = self.store.query(
            "qp_SP_PurchaseInvoice", filters={"name": "PI-SIM-0001"}
        )
        base.attach_reception_info(rows, data=data)
        row = rows[0]
        detail = row["recepciones_detalle"]
        self.assertEqual(len(detail), 3)
        by_name = {item["name"]: item for item in detail}
        self.assertFalse(by_name["REC-CA1-3"]["selectable"])
        self.assertTrue(by_name["REC-CA1-1"]["selectable"])
        self.assertEqual(
            len(row["recepciones"]), 2
        )

        doc = mem.memory_get_docs(self.store, ["PI-SIM-0001"])[0]
        ref.memory_claim_receipts(self.store, doc, ["REC-CA1-1"])
        rows_bcc = self.store.query(
            "qp_SP_PurchaseInvoice", filters={"name": "PI-SIM-0001"}
        )
        rows_bcc[0]["qp_status"] = "BCC"
        base.attach_reception_info(rows_bcc, data=data)
        detail_bcc = rows_bcc[0]["recepciones_detalle"]
        self.assertEqual(
            [item["name"] for item in detail_bcc], ["REC-CA1-1"]
        )
        self.assertFalse(detail_bcc[0]["selectable"])
        self.assertTrue(rows_bcc[0]["hide_unselected_recibos"])


if __name__ == "__main__":
    unittest.main()
