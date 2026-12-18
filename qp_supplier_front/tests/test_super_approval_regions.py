# -*- coding: utf-8 -*-
"""
test_super_approval_regions.py
==============================
Pruebas del superaprobador por region:

  - expansion de filas Region a sus gerentes
  - elegibilidad por tipo/region + umbrales/limites
  - gate de aprobacion (asignacion a todos los que competan, multi-region)
  - visibilidad dinamica de facturas PSA (admin todas, gerente su region)
  - resolucion de region de factura por OC -> sede -> region

Ejecutar con:
/workspace/development/mentum_localhost/env/bin/python -m pytest \
    qp_supplier_front/tests/test_super_approval_regions.py -v
"""
import unittest
from unittest.mock import MagicMock

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.infrastructure.adapters.master_setup_source import (
    RealMasterSetupSource,
)
from qp_supplier_front.services import documenteme_access
from qp_supplier_front.services.invoice_regions import (
    resolve_many_invoice_regions,
)
from qp_supplier_front.simulation.region_source import MemoryRegionSource
from qp_supplier_front.simulation.store import MemoryStore
from qp_supplier_front.uses_cases.documenteme.approve import approve_documents
from qp_supplier_front.uses_cases.documenteme.super_approval import (
    TYPE_ADMINISTRADOR,
    TYPE_REGION,
    classify,
    eligible_supervisors,
    expand_super_approver_rows,
    is_admin_supervisor,
    normalize_rows,
    normalize_tipo,
    supervisor_regions,
)


def _row(user=None, tipo=None, region=None, **overrides):
    data = {
        "user": user,
        "tipo": tipo,
        "region": region,
        "enabled": 1,
        "threshold_amount": 0,
        "limit_amount": 0,
        "threshold_percentage": 0,
        "limit_percentage": 0,
    }
    data.update(overrides)
    return data


def _rows_with_regions():
    return normalize_rows(
        [
            _row("admin1", tipo=TYPE_ADMINISTRADOR, threshold_percentage=10),
            _row(tipo=TYPE_REGION, region="NOR", threshold_percentage=10),
            _row(tipo=TYPE_REGION, region="SUR", threshold_percentage=10),
        ],
        {
            "NOR": ["ger_norte1", "ger_norte2"],
            "SUR": ["ger_sur"],
        },
    )


class TestNormalizeAndExpand(unittest.TestCase):

    def test_tipo_default_administrador(self):
        self.assertEqual(normalize_tipo(None), TYPE_ADMINISTRADOR)
        self.assertEqual(normalize_tipo(""), TYPE_ADMINISTRADOR)
        self.assertEqual(normalize_tipo("Region"), TYPE_REGION)
        self.assertEqual(normalize_tipo("región"), TYPE_REGION)

    def test_expand_region_a_una_fila_por_gerente(self):
        raw = [
            _row("admin1", tipo=TYPE_ADMINISTRADOR, threshold_percentage=10),
            _row(
                tipo=TYPE_REGION, region="NOR",
                threshold_percentage=10, limit_percentage=20,
            ),
        ]
        expanded = expand_super_approver_rows(raw, {
            "NOR": ["ger1", "ger2"],
        })
        self.assertEqual(len(expanded), 3)
        self.assertEqual(expanded[0]["user"], "admin1")
        self.assertEqual(expanded[0]["tipo"], TYPE_ADMINISTRADOR)
        self.assertEqual(expanded[0]["region"], "")
        self.assertEqual(
            [(row["user"], row["tipo"], row["region"]) for row in expanded[1:]],
            [("ger1", TYPE_REGION, "NOR"), ("ger2", TYPE_REGION, "NOR")],
        )
        self.assertEqual(expanded[1]["limit_percentage"], 20.0)

    def test_expand_region_sin_gerentes_no_emite_filas(self):
        expanded = expand_super_approver_rows(
            [_row(tipo=TYPE_REGION, region="SUR")], {"NOR": ["ger1"]}
        )
        self.assertEqual(expanded, [])

    def test_normalize_acepta_filas_ya_expandidas(self):
        rows = normalize_rows([
            _row("ger1", tipo=TYPE_REGION, region="NOR",
                 threshold_percentage=10),
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["user"], "ger1")
        self.assertEqual(rows[0]["region"], "NOR")


class TestRealMasterSetupSourceExpansion(unittest.TestCase):

    def test_expande_region_con_gerentes_reales(self):
        frappe_mock = MagicMock()
        frappe_mock.get_all.side_effect = [
            [
                _row("admin1", tipo=TYPE_ADMINISTRADOR,
                     threshold_percentage=10),
                _row(tipo=TYPE_REGION, region="NOR",
                     threshold_percentage=10),
            ],
            [
                {"parent": "NOR", "user": "ger1"},
                {"parent": "NOR", "user": "ger2"},
            ],
        ]
        source = RealMasterSetupSource(frappe_module=frappe_mock)
        rows = source.super_approvers()
        self.assertEqual(
            [(row["user"], row["tipo"], row["region"]) for row in rows],
            [
                ("admin1", TYPE_ADMINISTRADOR, ""),
                ("ger1", TYPE_REGION, "NOR"),
                ("ger2", TYPE_REGION, "NOR"),
            ],
        )

    def test_fila_administrador_no_consulta_regiones(self):
        frappe_mock = MagicMock()
        frappe_mock.get_all.return_value = [
            _row("admin1", tipo=TYPE_ADMINISTRADOR, threshold_percentage=10),
        ]
        source = RealMasterSetupSource(frappe_module=frappe_mock)
        rows = source.super_approvers()
        self.assertEqual(len(rows), 1)
        self.assertEqual(frappe_mock.get_all.call_count, 1)


class TestEligibilityByRegion(unittest.TestCase):

    def test_admin_ve_cualquier_region_y_regional_solo_la_suya(self):
        rows = _rows_with_regions()
        self.assertEqual(
            eligible_supervisors(rows, 500, 12, invoice_regions=["NOR"]),
            ["admin1", "ger_norte1", "ger_norte2"],
        )
        self.assertEqual(
            eligible_supervisors(rows, 500, 12, invoice_regions=["SUR"]),
            ["admin1", "ger_sur"],
        )

    def test_multi_oc_incluye_todas_las_regiones_involucradas(self):
        rows = _rows_with_regions()
        supervisors = eligible_supervisors(
            rows, 500, 12, invoice_regions=["NOR", "SUR"]
        )
        self.assertEqual(
            supervisors,
            ["admin1", "ger_norte1", "ger_norte2", "ger_sur"],
        )

    def test_sin_region_involucrada_solo_administradores(self):
        rows = _rows_with_regions()
        self.assertEqual(
            eligible_supervisors(rows, 500, 12, invoice_regions=[]),
            ["admin1"],
        )
        self.assertEqual(
            eligible_supervisors(rows, 500, 12, invoice_regions=["OESTE"]),
            ["admin1"],
        )

    def test_gerente_regional_conserva_umbral_y_limite(self):
        rows = normalize_rows(
            [
                _row(
                    tipo=TYPE_REGION, region="NOR",
                    threshold_percentage=10, limit_percentage=20,
                ),
            ],
            {"NOR": ["ger1"]},
        )
        self.assertEqual(
            eligible_supervisors(rows, 500, 5, invoice_regions=["NOR"]), []
        )
        self.assertEqual(
            eligible_supervisors(rows, 500, 12, invoice_regions=["NOR"]),
            ["ger1"],
        )
        self.assertEqual(
            eligible_supervisors(rows, 500, 25, invoice_regions=["NOR"]), []
        )

    def test_clasificacion_autoriza_solo_su_region(self):
        rows = _rows_with_regions()
        receipts = [{"name": "R1", "amount": 4400}]
        autorizado = classify(
            rows, 5000, receipts, user="ger_norte1",
            invoice_regions=["NOR"],
        )
        self.assertTrue(autorizado["authorized"])
        self.assertIn("ger_norte2", autorizado["supervisors"])
        self.assertIn("admin1", autorizado["supervisors"])

        prohibido = classify(
            rows, 5000, receipts, user="ger_sur",
            invoice_regions=["NOR"],
        )
        self.assertFalse(prohibido["authorized"])


class TestVisibility(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.store.insert("qp_SP_MasterSetup", {
            "name": "MASTER-SETUP",
            "super_approvers": [
                _row("admin@x.com", tipo=TYPE_ADMINISTRADOR,
                     threshold_percentage=10),
                _row(tipo=TYPE_REGION, region="NOR",
                     threshold_percentage=10),
                _row(tipo=TYPE_REGION, region="SUR",
                     threshold_percentage=10),
            ],
        })
        self.store.insert("qp_SP_RegionUser", {
            "name": "ru1", "parent": "NOR", "parenttype": "qp_SP_Region",
            "user": "ger_nor@x.com",
        })
        self.store.insert("qp_SP_RegionUser", {
            "name": "ru2", "parent": "SUR", "parenttype": "qp_SP_Region",
            "user": "ger_sur@x.com",
        })
        self.store.insert("qp_md_headquarter", {
            "name": "HQ_NOR", "code": "HQ_NOR", "region": "NOR",
        })
        self.store.insert("qp_md_headquarter", {
            "name": "HQ_SUR", "code": "HQ_SUR", "region": "SUR",
        })
        self.store.insert("qp_md_headquarter", {
            "name": "HQ_NOREG", "code": "HQ_NOREG", "region": "",
        })
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "PO_NOR", "qp_headquarter": "HQ_NOR",
        })
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "PO_SUR", "qp_headquarter": "HQ_SUR",
        })
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "PO_NOREG", "qp_headquarter": "HQ_NOREG",
        })
        docs = [
            ("D_NOR", "L_NOR", "PO_NOR"),
            ("D_SUR", "L_SUR", "PO_SUR"),
            ("D_MIX", "L_MIX", "PO_NOR, PO_SUR"),
            ("D_NOREG", "L_NOREG", "PO_NOREG"),
        ]
        for name, line, orders in docs:
            self.store.insert("qp_SP_DocumentDetail", {
                "name": name,
                "document_sync_line": line,
                "nvfac_orde": orders,
                "nvfac_esta": "PSA",
            })
        self.store.insert("qp_SP_DocumentDetail", {
            "name": "D_OTHER",
            "document_sync_line": "L_OTHER",
            "nvfac_orde": "PO_NOR",
            "nvfac_esta": "V",
        })
        self.store.insert("qp_SP_SyncLineAssignedUser", {
            "name": "sa1",
            "parent": "L_ASSIGNED",
            "parenttype": "qp_SP_DocumentSyncLine",
            "user": "ger_nor@x.com",
        })
        self.data = DataFacade(store=self.store)

    def _visible(self, user):
        return documenteme_access.get_super_approval_sync_line_names(
            user, data=self.data
        )

    def test_admin_ve_todas_las_psa(self):
        self.assertCountEqual(
            self._visible("admin@x.com"),
            ["L_NOR", "L_SUR", "L_MIX", "L_NOREG"],
        )

    def test_gerente_regional_ve_su_region_y_multi_oc_involucrada(self):
        self.assertCountEqual(
            self._visible("ger_nor@x.com"), ["L_NOR", "L_MIX"]
        )
        self.assertCountEqual(
            self._visible("ger_sur@x.com"), ["L_SUR", "L_MIX"]
        )

    def test_usuario_no_configurado_no_ve_psa(self):
        self.assertEqual(self._visible("normal@x.com"), [])

    def test_visible_aunque_no_este_asignada_en_sync_line(self):
        # Las PSA no tienen assigned_users sembrados; igual se ven por config.
        self.assertIn("L_NOR", self._visible("ger_nor@x.com"))

    def test_nombres_accesibles_unen_asignadas_y_psa(self):
        names = documenteme_access.get_accessible_sync_line_names(
            "ger_nor@x.com", data=self.data
        )
        self.assertCountEqual(names, ["L_ASSIGNED", "L_NOR", "L_MIX"])


class TestInvoiceRegions(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.store.insert("qp_md_headquarter", {
            "name": "HQ1", "code": "HQ1", "region": "NOR",
        })
        self.store.insert("qp_md_headquarter", {
            "name": "HQ2", "code": "HQ2", "region": "SUR",
        })
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "PO1", "qp_headquarter": "HQ1",
        })
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "PO2", "qp_headquarter": "HQ2",
        })
        self.source = MemoryRegionSource(self.store)

    def test_resuelve_regiones_de_multiples_oc(self):
        docs = [
            {"nvfac_orde": "PO1"},
            {"nvfac_orde": "PO1, PO2"},
            {"nvfac_orde": "PO2"},
            {"nvfac_orde": ""},
        ]
        self.assertEqual(
            resolve_many_invoice_regions(docs, self.source),
            [["NOR"], ["NOR", "SUR"], ["SUR"], []],
        )


def _doc(**overrides):
    data = {
        "name": "DOC1",
        "nvfac_nume": "FAC001",
        "nvfac_orde": "PO1",
        "nvtip_docu": "F",
        "nvfac_conv": "2",
        "nvfac_esta": "V",
        "nvfac_stot": 5000,
        "document_sync_line": "FAC001",
        "invoice_regions": ["NOR"],
    }
    data.update(overrides)
    return data


class TestApproveGateRegions(unittest.TestCase):

    NOW = "2026-12-17 10:00:00"

    def _run(self, docs, rows, current_user=None):
        calls = {"sent": [], "pending": [], "errors": []}

        def get_docs_fn(doc_names):
            return [dict(doc) for doc in docs if doc["name"] in doc_names]

        def get_lines_fn(doc):
            return [{
                "name": "L1",
                "item_code": "ITEM1",
                "qty": 1,
                "rate": 5000.0,
                "idx": 1,
                "receiving_no": "R1",
                "order_no": "PO1",
            }], ""

        def send_request_fn(endpoint_code, payload):
            calls["sent"].append(payload)
            return {"Result": 0, "invoices": [
                {"doc_number": "BC1", "error": ""} for _ in payload
            ]}, 200

        def mark_pending_super_fn(doc, info, requested_by, now):
            calls["pending"].append({
                "name": doc.get("name"),
                "supervisors": info.get("supervisors"),
            })

        def mark_error_fn(doc, error):
            calls["errors"].append((doc.get("name"), error))

        result = approve_documents(
            [doc["name"] for doc in docs],
            get_docs_fn=get_docs_fn,
            get_lines_fn=get_lines_fn,
            get_headquarter_fn=lambda po: "HQ",
            po_exists_fn=lambda po: True,
            receipt_bank_fn=lambda po: [
                {"name": "R1", "amount": 4400, "date": "", "qp_invoice": None}
            ],
            selected_receipts={"DOC1": ["R1"]},
            send_request_fn=send_request_fn,
            parse_doc_numbers_fn=lambda response: [
                {"doc_number": "BC1", "error": ""}
            ],
            persist_invoice_fn=lambda doc, doc_number, now: None,
            mark_registered_fn=lambda doc, doc_number: None,
            mark_error_fn=mark_error_fn,
            mark_pending_super_fn=mark_pending_super_fn,
            commit_fn=lambda: None,
            now=self.NOW,
            super_approvers_fn=lambda: rows,
            current_user=current_user,
            get_invoice_regions_fn=lambda doc: doc.get("invoice_regions") or [],
        )
        return result, calls

    def test_usuario_normal_asigna_a_admin_y_gerentes_de_regiones(self):
        rows = _rows_with_regions()
        result, calls = self._run(
            [_doc(invoice_regions=["NOR", "SUR"])],
            rows,
            current_user="normal",
        )
        self.assertEqual(result["approved"], [])
        self.assertEqual(calls["sent"], [])
        self.assertEqual(
            calls["pending"][0]["supervisors"],
            ["admin1", "ger_norte1", "ger_norte2", "ger_sur"],
        )

    def test_gerente_regional_aprueba_factura_de_su_region(self):
        rows = _rows_with_regions()
        result, calls = self._run(
            [_doc(invoice_regions=["NOR"])], rows,
            current_user="ger_norte1",
        )
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(len(calls["sent"]), 1)

    def test_gerente_regional_no_aprueba_factura_de_otra_region(self):
        rows = _rows_with_regions()
        result, calls = self._run(
            [_doc(invoice_regions=["NOR"])], rows,
            current_user="ger_sur",
        )
        self.assertEqual(result["approved"], [])
        self.assertEqual(calls["sent"], [])
        self.assertEqual(len(result["errors"]), 1)

    def test_administrador_aprueba_sin_region(self):
        rows = _rows_with_regions()
        result, calls = self._run(
            [_doc(invoice_regions=[])], rows,
            current_user="admin1",
        )
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(len(calls["sent"]), 1)


class TestApprovalMarginWithSuperApproval(unittest.TestCase):

    NOW = "2026-12-18 10:00:00"

    def _run(self, receipt_amount, rows):
        calls = {"sent": [], "pending": [], "errors": []}

        def get_docs_fn(doc_names):
            return [dict(_doc())]

        def get_lines_fn(doc):
            return [{
                "name": "L1",
                "item_code": "ITEM1",
                "qty": 1,
                "rate": 5000.0,
                "idx": 1,
                "receiving_no": "R1",
                "order_no": "PO1",
            }], ""

        def send_request_fn(endpoint_code, payload):
            calls["sent"].append(payload)
            return {"Result": 0, "invoices": [
                {"doc_number": "BC1", "error": ""} for _ in payload
            ]}, 200

        def mark_pending_super_fn(doc, info, requested_by, now):
            calls["pending"].append({
                "name": doc.get("name"),
                "supervisors": info.get("supervisors"),
            })

        def mark_error_fn(doc, error):
            calls["errors"].append((doc.get("name"), error))

        result = approve_documents(
            ["DOC1"],
            get_docs_fn=get_docs_fn,
            get_lines_fn=get_lines_fn,
            get_headquarter_fn=lambda po: "HQ",
            po_exists_fn=lambda po: True,
            receipt_bank_fn=lambda po: [
                {"name": "R1", "amount": receipt_amount, "date": "",
                 "qp_invoice": None}
            ],
            send_request_fn=send_request_fn,
            parse_doc_numbers_fn=lambda response: [
                {"doc_number": "BC1", "error": ""}
            ],
            persist_invoice_fn=lambda doc, doc_number, now: None,
            mark_registered_fn=lambda doc, doc_number: None,
            mark_error_fn=mark_error_fn,
            mark_pending_super_fn=mark_pending_super_fn,
            commit_fn=lambda: None,
            now=self.NOW,
            super_approvers_fn=lambda: rows,
            current_user="normal",
            get_invoice_regions_fn=lambda doc: ["NOR"],
            margin_fn=lambda doc: 500.0,
        )
        return result, calls

    def _rows(self):
        return normalize_rows(
            [_row(tipo=TYPE_REGION, region="NOR",
                  threshold_percentage=5)],
            {"NOR": ["ger_nor"]},
        )

    def test_margen_permite_aprobar_sin_super_si_no_alcanza_umbral(self):
        result, calls = self._run(4800, self._rows())
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(len(calls["sent"]), 1)
        self.assertEqual(calls["pending"], [])
        self.assertEqual(calls["errors"], [])

    def test_margen_valida_pero_super_gate_delega_si_alcanza_umbral(self):
        result, calls = self._run(4700, self._rows())
        self.assertEqual(result["approved"], [])
        self.assertEqual(calls["sent"], [])
        self.assertEqual(calls["pending"][0]["supervisors"], ["ger_nor"])
        self.assertEqual(result["pending_super"][0]["difference_amount"], 300.0)


if __name__ == "__main__":
    unittest.main()
