# -*- coding: utf-8 -*-
"""
tests/test_collection_front_filters.py
======================================
Pruebas unitarias de los filtros de collection (nucleo puro) y del
enriquecimiento del nombre de proveedor. Sin Frappe real: usa MemoryStore /
DataFacade.
"""
import unittest

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.resources.collection_accounts import (
    _collection_invoice_base as base,
)
from qp_supplier_front.simulation.store import MemoryStore
from qp_supplier_front.uses_cases.collection_invoices.filters import (
    extract_like_term,
    normalize_filters,
    sanitize_filters,
)


class TestCollectionFilters(unittest.TestCase):

    def test_fuerza_sync_flow_collection(self):
        result = normalize_filters({"qp_sync_flow": "BC"})
        self.assertEqual(result["qp_sync_flow"], "COLLECTION")

        result = normalize_filters({})
        self.assertEqual(result["qp_sync_flow"], "COLLECTION")

    def test_ignora_claves_no_permitidas(self):
        result = normalize_filters({
            "doctype": "User",
            "name": ["like", "x%"],
            "order_by": "password",
            "nvfac_nume": ["like", "FAC%"],
        })
        self.assertNotIn("doctype", result)
        self.assertNotIn("name", result)
        self.assertNotIn("order_by", result)
        self.assertEqual(result["nvfac_nume"], ["like", "FAC%"])

    def test_mapea_nvfac_esta_a_qp_status(self):
        result = normalize_filters({"nvfac_esta": ["like", "V%"]})
        self.assertEqual(result["qp_status"], ["like", "V%"])
        self.assertNotIn("nvfac_esta", result)

        result = normalize_filters({
            "nvfac_esta": ["like", "V%"],
            "qp_status": ["like", "A%"],
        })
        self.assertEqual(result["qp_status"], ["like", "A%"])

        # Un valor escalar (forma vieja) se ignora como filtro invalido.
        result = normalize_filters({"nvfac_esta": "V"})
        self.assertNotIn("qp_status", result)

    def test_ignora_valores_vacios_y_select_cero(self):
        result = normalize_filters({
            "nvpro_ndoc": ["like", ""],
            "nvfac_nume": ["like", "   "],
            "qp_status": "0",
            "nvtip_docu": ["like", "0%"],
        })
        self.assertEqual(result, {"qp_sync_flow": "COLLECTION"})

    def test_tipo_documento_factura_no_filtra_y_otros_vacios(self):
        result = normalize_filters({"nvtip_docu": ["like", "F%"]})
        self.assertNotIn("name", result)
        self.assertEqual(result["qp_sync_flow"], "COLLECTION")

        for tipo in ("C", "D"):
            result = normalize_filters({"nvtip_docu": ["like", tipo + "%"]})
            self.assertEqual(result["name"], ["in", []])
            self.assertEqual(result["qp_sync_flow"], "COLLECTION")

        result = normalize_filters({"nvtip_docu": ["like", "X%"]})
        self.assertEqual(result["name"], ["in", []])

    def test_sanea_operadores_fechas_y_longitud(self):
        self.assertEqual(
            sanitize_filters({
                "nvpro_ndoc": ["=", "900"],
                "nvfac_esta": ["not in", ["A"]],
                "nvfac_fech": ["like", "2026%"],
                "nvfac_nume": ["like", "x" * 141],
            }),
            {},
        )
        self.assertEqual(
            sanitize_filters({
                "nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]],
            }),
            {"nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]]},
        )
        self.assertEqual(
            sanitize_filters({
                "nvfac_fech": ["between", ["2026-02-01", "2026-01-01"]],
            }),
            {},
        )
        self.assertEqual(
            sanitize_filters({
                "nas": ["like", "x%"],
                "nvfac_esta": ["LIKE", "A%"],
            }),
            {"nvfac_esta": ["like", "A%"]},
        )

    def test_normalize_acepta_json_y_rechaza_invalido(self):
        result = normalize_filters('{"nvfac_esta": ["like", "V%"]}')
        self.assertEqual(result["qp_status"], ["like", "V%"])
        with self.assertRaises(ValueError):
            normalize_filters("{bad json")
        with self.assertRaises(ValueError):
            normalize_filters('["no", "dict"]')

    def test_nombre_proveedor_resuelve_ids(self):
        calls = []

        def resolver(term):
            calls.append(term)
            return ["SUP-2", "SUP-1"]

        result = normalize_filters(
            {"nvpro_nomb": ["like", "%Proveedor Uno%"]},
            supplier_ids_for_name=resolver,
        )
        self.assertEqual(calls, ["Proveedor Uno"])
        self.assertEqual(result["supplier"], ["in", ["SUP-1", "SUP-2"]])

    def test_nombre_proveedor_sin_coincidencias_vacio(self):
        result = normalize_filters(
            {"nvpro_nomb": ["like", "%NoExiste%"]},
            supplier_ids_for_name=lambda term: [],
        )
        self.assertEqual(result["name"], ["in", []])
        self.assertEqual(result["qp_sync_flow"], "COLLECTION")

    def test_supplier_id_fuerza_nit(self):
        result = normalize_filters({
            "nvpro_ndoc": ["like", "999%"],
        }, supplier_id="9001")
        self.assertEqual(result["nvpro_ndoc"], "9001")
        self.assertEqual(result["qp_sync_flow"], "COLLECTION")

    def test_extract_like_term(self):
        self.assertEqual(extract_like_term(["like", "%abc%"]), "abc")
        self.assertEqual(extract_like_term("abc%"), "abc")
        self.assertEqual(extract_like_term(None), "")


class TestCollectionSupplierInfo(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.data = DataFacade(store=self.store)
        self.store.insert("Supplier", {
            "name": "SUP-1",
            "tax_id": "9001",
            "supplier_name": "Proveedor Uno S.A.",
        })
        self.store.insert("Supplier", {
            "name": "SUP-2",
            "tax_id": "9002",
            "supplier_name": "Comercial Dos",
        })
        self.store.insert("qp_SP_CollectionAccounts", {
            "name": "CA-1",
            "supplier_id": "SUP-1",
            "supplier": "Proveedor Uno S.A.",
        })

    def test_resolver_ids_por_nombre(self):
        ids = base.resolve_supplier_ids_by_name("proveedor", data=self.data)
        self.assertEqual(ids, ["SUP-1"])

        ids = base.resolve_supplier_ids_by_name("Dos", data=self.data)
        self.assertEqual(ids, ["SUP-2"])

        ids = base.resolve_supplier_ids_by_name("9001", data=self.data)
        self.assertEqual(ids, ["SUP-1"])

    def test_attach_supplier_info_por_supplier_y_fallback_cuenta(self):
        rows = [
            {"name": "PI-1", "supplier": "SUP-1", "nvpro_ndoc": "9001"},
            {"name": "PI-2", "supplier": "SUP-9",
             "collection_account": "CA-1", "nvpro_ndoc": "9001"},
            {"name": "PI-3", "supplier": "SUP-X", "nvpro_ndoc": "9999"},
        ]
        base.attach_supplier_info(rows, data=self.data)
        self.assertEqual(rows[0]["nvpro_nomb"], "Proveedor Uno S.A.")
        self.assertEqual(rows[1]["nvpro_nomb"], "Proveedor Uno S.A.")
        self.assertEqual(rows[2]["nvpro_nomb"], "SUP-X")


class TestCollectionReceptionEnrichment(unittest.TestCase):

    def test_deriva_detalle_y_ordenes(self):
        from qp_supplier_front.simulation import (
            collection_seeds as seeds,
        )
        from qp_supplier_front.simulation.store import MemoryStore

        store = MemoryStore()
        seeds.seed_collection_scenario(store)
        data = DataFacade(store=store)
        rows = store.query(
            "qp_SP_PurchaseInvoice",
            filters={"name": "PI-SIM-0001"},
        )
        base.attach_reception_info(rows, data=data)
        row = rows[0]
        self.assertEqual(row["ordenes_compra"], ["PO-CA-0001"])
        self.assertTrue(row["detail_lines"])
        self.assertEqual(row["detail_lines"][0]["nvdet_stot"], 600000)
        self.assertEqual(
            row["recepciones_detalle_por_oc"][0]["numero"], "PO-CA-0001"
        )
        self.assertEqual(row["allowance_charges"], [])


if __name__ == "__main__":
    unittest.main()
