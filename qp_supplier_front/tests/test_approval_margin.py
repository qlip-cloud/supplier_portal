# -*- coding: utf-8 -*-
"""
test_approval_margin.py
=======================
Pruebas del margen de error de aprobacion configurable:
- reglas puras de tolerancia y elegibilidad (OC no inventariable),
- solver y empaquetado exact-first con fallback simetrico,
- resolucion de configuracion + tipos de OC (memoria y real).

Ejecutar con: python -m pytest qp_supplier_front/tests/test_approval_margin.py -q
"""
import unittest
from unittest.mock import MagicMock

from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
    ApprovalMarginResolver,
)
from qp_supplier_front.infrastructure.adapters.master_setup_source import (
    MARGIN_SCOPE_COLLECTION,
    MARGIN_SCOPE_DOCUMENTEME,
    RealMasterSetupSource,
)
from qp_supplier_front.simulation import seeds
from qp_supplier_front.simulation.store import MemoryStore
from qp_supplier_front.uses_cases.documenteme.approval_margin import (
    margin_epsilon_for_invoice,
    margin_tolerance,
)
from qp_supplier_front.uses_cases.documenteme.approve import (
    get_registrable_warnings,
    validate_registrable,
)
from qp_supplier_front.uses_cases.documenteme.auto_assign import (
    should_auto_assign,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    DEFAULT_EPSILON,
    pack_oc_group,
    solve_receipt_bank,
)
from qp_supplier_front.uses_cases.documenteme.receipt_selection import (
    classify_selection,
    validate_apply,
)


def _receipt(name, amount, date="2026-01-01", qp_invoice=None):
    return {
        "name": name,
        "amount": amount,
        "date": date,
        "qp_invoice": qp_invoice,
    }


def _invoice(name, total, orders="OC1"):
    return {"nvfac_nume": name, "nvfac_stot": total, "nvfac_orde": orders}


class TestMarginTolerance(unittest.TestCase):

    def test_calcula_porcentaje_simbolico(self):
        self.assertEqual(margin_tolerance(100, 5), 5.0)
        self.assertEqual(margin_tolerance(200, 5), 10.0)

    def test_porcentaje_cero_o_negativo_sin_margen(self):
        self.assertIsNone(margin_tolerance(100, 0))
        self.assertIsNone(margin_tolerance(100, -5))

    def test_tolerancia_menor_al_piso_absoluto_no_extiende(self):
        self.assertIsNone(margin_tolerance(0.1, 5))
        self.assertIsNone(margin_tolerance(0, 5))

    def test_inventariable_no_permite_margen(self):
        invoice = _invoice("F1", 100, "OC1")
        self.assertIsNone(margin_epsilon_for_invoice(
            invoice, 5, {"OC1": True}
        ))

    def test_no_inventariable_permite_margen(self):
        invoice = _invoice("F1", 100, "OC1")
        self.assertEqual(margin_epsilon_for_invoice(
            invoice, 5, {"OC1": False}
        ), 5.0)

    def test_multi_oc_con_alguna_inventariable_bloquea(self):
        invoice = _invoice("F1", 100, "OC1, OC2")
        self.assertIsNone(margin_epsilon_for_invoice(
            invoice, 5, {"OC1": False, "OC2": True}
        ))
        self.assertEqual(margin_epsilon_for_invoice(
            invoice, 5, {"OC1": False, "OC2": False}
        ), 5.0)

    def test_oc_desconocida_o_ausente_bloquea(self):
        invoice = _invoice("F1", 100, "OC1")
        self.assertIsNone(margin_epsilon_for_invoice(invoice, 5, {}))
        self.assertIsNone(margin_epsilon_for_invoice(
            invoice, 5, {"OC1": None}
        ))
        self.assertIsNone(margin_epsilon_for_invoice(
            _invoice("F1", 100, ""), 5, {"OC1": False}
        ))

    def test_porcentaje_cero_bloquea_aunque_sea_no_inventariable(self):
        invoice = _invoice("F1", 100, "OC1")
        self.assertIsNone(margin_epsilon_for_invoice(
            invoice, 0, {"OC1": False}
        ))


class TestReceiptBankMargin(unittest.TestCase):

    def test_sin_fallback_mantiene_solo_exacto(self):
        receipts = [_receipt("R1", 104)]
        self.assertIsNone(solve_receipt_bank(100, receipts, DEFAULT_EPSILON))

    def test_fallback_permite_por_arriba_y_por_abajo(self):
        receipts = [_receipt("R1", 104)]
        self.assertIsNotNone(solve_receipt_bank(
            100, receipts, DEFAULT_EPSILON, fallback_epsilon=5.0
        ))
        receipts = [_receipt("R1", 96)]
        self.assertIsNotNone(solve_receipt_bank(
            100, receipts, DEFAULT_EPSILON, fallback_epsilon=5.0
        ))
        receipts = [_receipt("R1", 106)]
        self.assertIsNone(solve_receipt_bank(
            100, receipts, DEFAULT_EPSILON, fallback_epsilon=5.0
        ))

    def test_exacto_tiene_prioridad_sobre_marginal(self):
        receipts = [
            _receipt("R_MARGIN", 104, date="2026-01-01"),
            _receipt("R_EXACT", 100, date="2026-01-02"),
        ]
        matched = solve_receipt_bank(
            100, receipts, DEFAULT_EPSILON, fallback_epsilon=5.0
        )
        self.assertEqual([r["name"] for r in matched], ["R_EXACT"])

    def test_pack_exactos_primero_y_luego_margen_con_sobrantes(self):
        invoices = [_invoice("A", 100), _invoice("B", 104)]
        receipts = [_receipt("R1", 100), _receipt("R2", 102)]
        eps = {"A": 5.0, "B": 5.2}
        packed = pack_oc_group(
            invoices, receipts, DEFAULT_EPSILON, 4, 8,
            fallback_epsilon_fn=lambda inv: eps.get(inv.get("nvfac_nume")),
        )
        self.assertEqual(
            [r["name"] for r in packed.get("A") or []], ["R1"]
        )
        self.assertEqual(
            [r["name"] for r in packed.get("B") or []], ["R2"]
        )

    def test_pack_exacto_no_cede_recibo_a_factura_marginal(self):
        invoices = [_invoice("A", 100), _invoice("B", 105)]
        receipts = [_receipt("R1", 100), _receipt("R2", 4)]
        eps = {"A": 5.0, "B": 5.25}
        packed = pack_oc_group(
            invoices, receipts, DEFAULT_EPSILON, 4, 8,
            fallback_epsilon_fn=lambda inv: eps.get(inv.get("nvfac_nume")),
        )
        self.assertEqual(
            [r["name"] for r in packed.get("A") or []], ["R1"]
        )
        self.assertIsNone(packed.get("B"))

    def test_pack_sin_fallback_conserva_comportamiento(self):
        invoices = [_invoice("A", 100)]
        receipts = [_receipt("R1", 100)]
        self.assertEqual(
            [r["name"] for r in pack_oc_group(
                invoices, receipts, DEFAULT_EPSILON, 4, 8
            ).get("A") or []],
            ["R1"],
        )


class TestApprovalMarginResolverMemory(unittest.TestCase):

    def _resolver(self, scope=MARGIN_SCOPE_DOCUMENTEME):
        from qp_supplier_front.infrastructure.adapters.data_facade import (
            DataFacade,
        )
        return ApprovalMarginResolver(scope=scope, data=DataFacade(store=self.store))

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_master_setup(
            self.store,
            documenteme_approval_margin_enabled=1,
            documenteme_approval_margin_percent=5,
            collection_approval_margin_enabled=1,
            collection_approval_margin_percent=10,
        )
        seeds.seed_oc_type(self.store, "OC-NI", is_inventariable=False)
        seeds.seed_oc_type(self.store, "OC-INV", is_inventariable=True)
        seeds.seed_purchase_order(self.store, "OC-NI",
                                  oc_type="OC-NI")
        seeds.seed_purchase_order(self.store, "OC-INV",
                                  oc_type="OC-INV")
        seeds.seed_purchase_order(self.store, "OC-UNKNOWN",
                                  oc_type="OC-NOPE")

    def test_no_inventariable_devuelve_margen(self):
        resolver = self._resolver()
        self.assertEqual(resolver.epsilon_for(_invoice("F1", 100, "OC-NI")), 5.0)

    def test_inventariable_bloquea_margen(self):
        resolver = self._resolver()
        self.assertIsNone(resolver.epsilon_for(_invoice("F1", 100, "OC-INV")))

    def test_oc_inexistente_o_tipo_desconocido_bloquea(self):
        resolver = self._resolver()
        self.assertIsNone(resolver.epsilon_for(
            _invoice("F1", 100, "NO-EXISTE")))
        self.assertIsNone(resolver.epsilon_for(
            _invoice("F1", 100, "OC-UNKNOWN")))

    def test_multi_oc_mixta_bloquea(self):
        resolver = self._resolver()
        self.assertIsNone(resolver.epsilon_for(
            _invoice("F1", 100, "OC-NI, OC-INV")))

    def test_collection_tiene_su_propia_config(self):
        resolver = self._resolver(scope=MARGIN_SCOPE_COLLECTION)
        self.assertEqual(
            resolver.epsilon_for(_invoice("F1", 100, "OC-NI")), 10.0)

    def test_check_apagado_bloquea_aunque_haya_porcentaje(self):
        store = MemoryStore()
        seeds.seed_master_setup(
            store,
            documenteme_approval_margin_enabled=0,
            documenteme_approval_margin_percent=5,
        )
        seeds.seed_oc_type(store, "OC-NI", is_inventariable=False)
        seeds.seed_purchase_order(store, "OC-NI", oc_type="OC-NI")
        from qp_supplier_front.infrastructure.adapters.data_facade import (
            DataFacade,
        )
        resolver = ApprovalMarginResolver(
            scope=MARGIN_SCOPE_DOCUMENTEME, data=DataFacade(store=store)
        )
        self.assertIsNone(resolver.epsilon_for(_invoice("F1", 100, "OC-NI")))

    def test_porcentaje_cero_bloquea(self):
        store = MemoryStore()
        seeds.seed_master_setup(
            store,
            documenteme_approval_margin_enabled=1,
            documenteme_approval_margin_percent=0,
        )
        seeds.seed_oc_type(store, "OC-NI", is_inventariable=False)
        seeds.seed_purchase_order(store, "OC-NI", oc_type="OC-NI")
        from qp_supplier_front.infrastructure.adapters.data_facade import (
            DataFacade,
        )
        resolver = ApprovalMarginResolver(
            scope=MARGIN_SCOPE_DOCUMENTEME, data=DataFacade(store=store)
        )
        self.assertIsNone(resolver.epsilon_for(_invoice("F1", 100, "OC-NI")))


class TestApprovalCoreMarginWiring(unittest.TestCase):

    def _doc(self):
        return {
            "name": "D1",
            "nvfac_nume": "F1",
            "nvpro_ndoc": "999",
            "nvfac_esta": "E",
            "nvfac_conv": "2",
            "nvfac_orde": "OC1",
            "nvfac_stot": 100,
            "nvtip_docu": "F",
        }

    def _bank_fn(self, order):
        return [_receipt("R1", 97)]

    def test_warning_de_cobertura_acepta_margen(self):
        doc = self._doc()
        without_margin = get_registrable_warnings(
            doc, lambda order: True, self._bank_fn,
            epsilon=DEFAULT_EPSILON,
        )
        self.assertTrue(without_margin)
        with_margin = get_registrable_warnings(
            doc, lambda order: True, self._bank_fn,
            epsilon=DEFAULT_EPSILON,
            margin_fn=lambda invoice: 5.0,
        )
        self.assertEqual(with_margin, [])

    def test_validate_registrable_acepta_margen(self):
        doc = self._doc()
        ok, error = validate_registrable(
            doc, lambda order: True, self._bank_fn,
            margin_fn=lambda invoice: 5.0,
        )
        self.assertTrue(ok, error)

    def test_validate_registrable_sin_margen_rechaza(self):
        ok, _error = validate_registrable(
            self._doc(), lambda order: True, self._bank_fn,
        )
        self.assertFalse(ok)

    def test_should_auto_assign_respeta_margen(self):
        invoice = {
            "name": "D1",
            "nvfac_nume": "F1",
            "nvfac_orde": "OC1",
            "nvfac_stot": 100,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }
        bank = [_receipt("R1", 97)]
        self.assertTrue(should_auto_assign(
            invoice, bank, DEFAULT_EPSILON
        ))
        self.assertFalse(should_auto_assign(
            invoice, bank, DEFAULT_EPSILON, margin_epsilon=5.0
        ))

    def test_clasificacion_seleccion_usa_margen(self):
        self.assertEqual(
            classify_selection(100, 104, DEFAULT_EPSILON), "excede"
        )
        self.assertEqual(
            classify_selection(
                100, 104, DEFAULT_EPSILON, margin_epsilon=5.0
            ),
            "completo",
        )
        self.assertEqual(
            classify_selection(
                100, 96, DEFAULT_EPSILON, margin_epsilon=5.0
            ),
            "completo",
        )

    def test_validate_apply_usa_margen(self):
        doc = self._doc()
        bank = [_receipt("R1", 104, qp_invoice=None)]
        ok, error, classification = validate_apply(
            doc, ["R1"], bank, DEFAULT_EPSILON, margin_epsilon=5.0
        )
        self.assertTrue(ok, error)
        self.assertEqual(classification, "completo")


class TestCollectionMarginWiring(unittest.TestCase):

    def _doc(self):
        return {
            "name": "PI1",
            "nvfac_nume": "F1",
            "nvfac_orde": "OC1",
            "nvfac_stot": 100,
            "nvfac_esta": "E",
            "nvfac_conv": "2",
            "nvtip_docu": "F",
        }

    def _bank_fn(self, order):
        return [_receipt("R1", 97)]

    def test_evaluate_document_acepta_margen(self):
        from qp_supplier_front.uses_cases.collection_invoices.mapping import (
            evaluate_document,
        )
        doc = self._doc()
        ok, _error = evaluate_document(
            doc, lambda order: True, self._bank_fn
        )
        self.assertFalse(ok)
        ok, error = evaluate_document(
            doc, lambda order: True, self._bank_fn,
            margin_fn=lambda invoice: 5.0,
        )
        self.assertTrue(ok, error)

    def test_collect_validation_violations_acepta_margen(self):
        from qp_supplier_front.uses_cases.collection_invoices.mapping import (
            collect_validation_violations,
        )
        doc = self._doc()
        without_margin = collect_validation_violations(
            [doc], lambda order: True, self._bank_fn
        )
        self.assertTrue(without_margin)
        with_margin = collect_validation_violations(
            [doc], lambda order: True, self._bank_fn,
            margin_fn=lambda invoice: 5.0,
        )
        self.assertEqual(with_margin, [])


class TestDocumentemeMarginAutoAssignMemory(unittest.TestCase):

    def _seed(self, enabled=1, percent=5, oc_type="OC-NI", inventariable=False,
              receipt=97, doc_total=100):
        from qp_supplier_front.simulation import seeds

        store = MemoryStore()
        seeds.seed_master_setup(
            store,
            documenteme_approval_margin_enabled=enabled,
            documenteme_approval_margin_percent=percent,
            documenteme_backend="BC",
        )
        seeds.seed_oc_type(store, oc_type, is_inventariable=inventariable)
        seeds.seed_user(store, seeds.ASSIGNEE_EMAIL)
        headquarter = "HQ01" if inventariable else ""
        if headquarter:
            seeds.seed_sede(store, headquarter)
        seeds.seed_assignment_config(
            store, "CFG-MARGIN", oc_type=oc_type, headquarter=headquarter,
            user_emails=[seeds.ASSIGNEE_EMAIL],
        )
        seeds.seed_purchase_order(
            store, "PO-M1", oc_type=oc_type,
            headquarter=headquarter or "HQ01",
        )
        seeds.seed_purchase_receipt(store, "REC-M1", "PO-M1", receipt)
        name = "999999999:SIM-M1"
        store.insert("qp_SP_DocumentDetail", {
            "name": name,
            "nvfac_nume": "SIM-M1",
            "nvpro_ndoc": "999999999",
            "nvfac_esta": "E",
            "nvfac_ueve": "",
            "nvfac_orde": "PO-M1",
            "nvfac_stot": doc_total,
            "nvfac_totp": doc_total * 2,
            "nvfac_conv": "2",
            "nvtip_docu": "F",
            "document_sync_line": name,
        })
        store.insert("qp_SP_DocumentSyncLine", {
            "name": name,
            "nvfac_nume": "SIM-M1",
            "assigned_to": None,
            "is_completed": 1,
        })
        return store, name

    def test_auto_assign_no_asigna_factura_cubierta_por_margen(self):
        from qp_supplier_front.simulation import assign_memory
        store, _name = self._seed()
        self.assertEqual(assign_memory.run_auto_assign(store), [])

    def test_auto_assign_asigna_si_margen_deshabilitado(self):
        from qp_supplier_front.simulation import assign_memory
        store, name = self._seed(enabled=0)
        self.assertEqual(assign_memory.run_auto_assign(store), [name])

    def test_auto_assign_asigna_si_oc_es_inventariable(self):
        from qp_supplier_front.simulation import assign_memory
        store, name = self._seed(inventariable=True)
        self.assertEqual(assign_memory.run_auto_assign(store), [name])

    def test_base_es_subtotal_y_no_total(self):
        from qp_supplier_front.simulation import assign_memory
        # stot=100 (5% = 5); totp=200 (5% = 10). Recibo 93 -> difiere 7 del
        # subtotal: debe asignarse aunque 7 < 10.
        store, name = self._seed(doc_total=100, receipt=93)
        self.assertEqual(assign_memory.run_auto_assign(store), [name])


class TestEnrichMarginMemory(unittest.TestCase):

    def _seed(self, enabled=1):
        from qp_supplier_front.simulation import seeds

        store = MemoryStore()
        seeds.seed_master_setup(
            store,
            documenteme_approval_margin_enabled=enabled,
            documenteme_approval_margin_percent=5,
        )
        seeds.seed_oc_type(store, "OC-NI", is_inventariable=False)
        seeds.seed_purchase_order(store, "PO-M1", oc_type="OC-NI")
        seeds.seed_purchase_receipt(store, "REC-M1", "PO-M1", 97)
        store.insert("qp_SP_DocumentDetail", {
            "name": "999999999:SIM-M1",
            "nvfac_nume": "SIM-M1",
            "nvpro_ndoc": "999999999",
            "nvfac_esta": "E",
            "nvfac_ueve": "",
            "nvfac_orde": "PO-M1",
            "nvfac_stot": 100,
            "nvfac_totp": 200,
            "nvfac_conv": "2",
            "nvtip_docu": "F",
            "nvfac_fech": "2026-08-25T10:00:00",
            "document_sync_line": "999999999:SIM-M1",
        })
        return store

    def test_enrich_expone_tolerancia_y_promueve_a_v(self):
        from qp_supplier_front.infrastructure.adapters.data_facade import (
            DataFacade,
        )
        from qp_supplier_front.services.enrich_document_detail import (
            enrich_document_detail,
        )
        from qp_supplier_front.simulation.reference_source import (
            MemoryReferenceSource,
        )
        store = self._seed()
        data = DataFacade(store=store)
        doc = store.get("qp_SP_DocumentDetail", "999999999:SIM-M1")
        enrich_document_detail(
            doc, data=data, references=MemoryReferenceSource(store)
        )
        self.assertEqual(doc["approval_tolerance"], 5.0)
        self.assertEqual(doc["nvfac_esta"], "V")

    def test_enrich_sin_margen_no_promueve(self):
        from qp_supplier_front.infrastructure.adapters.data_facade import (
            DataFacade,
        )
        from qp_supplier_front.services.enrich_document_detail import (
            enrich_document_detail,
        )
        from qp_supplier_front.simulation.reference_source import (
            MemoryReferenceSource,
        )
        store = self._seed(enabled=0)
        data = DataFacade(store=store)
        doc = store.get("qp_SP_DocumentDetail", "999999999:SIM-M1")
        enrich_document_detail(
            doc, data=data, references=MemoryReferenceSource(store)
        )
        self.assertEqual(doc["approval_tolerance"], DEFAULT_EPSILON)
        self.assertEqual(doc["nvfac_esta"], "E")


class TestCollectionMarginMemory(unittest.TestCase):

    def _seed(self, enabled=1, percent=5):
        from qp_supplier_front.simulation import seeds

        store = MemoryStore()
        seeds.seed_master_setup(
            store,
            collection_approval_margin_enabled=enabled,
            collection_approval_margin_percent=percent,
        )
        seeds.seed_oc_type(store, "OC-NI", is_inventariable=False)
        seeds.seed_user(store, seeds.ASSIGNEE_EMAIL)
        seeds.seed_assignment_config(
            store, "CFG-MARGIN", oc_type="OC-NI", headquarter="",
            user_emails=[seeds.ASSIGNEE_EMAIL],
        )
        seeds.seed_purchase_order(store, "PO-M1", oc_type="OC-NI")
        seeds.seed_purchase_receipt(store, "REC-M1", "PO-M1", 97)
        store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-M1",
            "nvfac_nume": "PI-M1",
            "nvpro_ndoc": "999999999",
            "nvfac_fech": "2026-08-25",
            "nvfac_cufe": "",
            "nvfac_conv": "2",
            "purchase_order_id": "PO-M1",
            "nvfac_rece": "",
            "subtotal": 100,
            "tax": 0,
            "total": 100,
            "currency": "COP",
            "qp_status": "E",
            "qp_sync_flow": "COLLECTION",
            "collection_account": "CA-M1",
        })
        return store

    def test_evaluate_cubre_por_margen_collection(self):
        from qp_supplier_front.simulation import collection_invoices_memory
        store = self._seed()
        result = collection_invoices_memory.memory_evaluate_purchase_invoice(
            store, "PI-M1")
        self.assertTrue(result["ok"])
        self.assertEqual(
            store.get("qp_SP_PurchaseInvoice", "PI-M1")["qp_status"], "V"
        )

    def test_evaluate_sin_margen_collection_asigna(self):
        from qp_supplier_front.simulation import collection_invoices_memory
        store = self._seed(enabled=0)
        result = collection_invoices_memory.memory_evaluate_purchase_invoice(
            store, "PI-M1")
        self.assertFalse(result["ok"])
        self.assertEqual(
            store.get("qp_SP_PurchaseInvoice", "PI-M1")["qp_status"], "E"
        )
        self.assertGreater(store.count(
            "qp_SP_PurchaseInvoiceAssignedUser",
            filters={"parent": "PI-M1"},
        ), 0)


class TestRealMasterSetupSourceMargin(unittest.TestCase):

    def _source(self, values):
        frappe_mock = MagicMock()
        frappe_mock.db.get_single_value.side_effect = \
            lambda doctype, field: values.get(field)
        return RealMasterSetupSource(frappe_module=frappe_mock)

    def test_lee_check_y_porcentaje(self):
        source = self._source({
            "documenteme_approval_margin_enabled": 1,
            "documenteme_approval_margin_percent": 5,
            "collection_approval_margin_enabled": 0,
            "collection_approval_margin_percent": 3,
        })
        self.assertEqual(source.approval_margin("documenteme"),
                         {"enabled": True, "percent": 5.0})
        self.assertEqual(source.approval_margin("collection"),
                         {"enabled": False, "percent": 3.0})

    def test_error_de_lectura_devuelve_deshabilitado(self):
        frappe_mock = MagicMock()
        frappe_mock.db.get_single_value.side_effect = Exception("no column")
        source = RealMasterSetupSource(frappe_module=frappe_mock)
        self.assertEqual(source.approval_margin("documenteme"),
                         {"enabled": False, "percent": 0.0})

    def test_scope_desconocido_deshabilitado(self):
        source = self._source({})
        self.assertEqual(source.approval_margin("otro"),
                         {"enabled": False, "percent": 0.0})


if __name__ == "__main__":
    unittest.main()
