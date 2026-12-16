# -*- coding: utf-8 -*-
"""
tests/test_collection_export.py
================================
Tests del servicio y endpoint de exportacion Excel de facturas de collection.
"""
import json
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.resources.collection_accounts import (
    export as export_module,
)
from qp_supplier_front.services import collection_export
from qp_supplier_front.simulation import collection_seeds as seeds
from qp_supplier_front.simulation.store import MemoryStore
from qp_supplier_front.uses_cases.collection_invoices.export_rows import (
    HEADERS,
)

NIT = 0
PROVEEDOR = 1
TIPO = 2
FACTURA = 3
INTERNA = 4
FECHA = 5
OC = 6
RECEPCION = 7
SUBTOTAL = 8
IVA = 9
TOTAL = 10
ESTADO = 11


class TestCollectionExportService(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_collection_scenario(self.store)
        self.data = DataFacade(store=self.store)

    def test_exporta_todas_las_facturas_collection_enriquecidas(self):
        rows = collection_export.collect_export_rows({}, data=self.data)
        self.assertEqual(len(rows), 3)
        by_invoice = dict((row[FACTURA], row) for row in rows)
        self.assertIn("PI-SIM-0001", by_invoice)
        row = by_invoice["PI-SIM-0001"]
        self.assertEqual(row[NIT], seeds.SIM_NIT)
        self.assertEqual(row[PROVEEDOR], "Proveedor Simulación")
        self.assertEqual(row[TIPO], "FAC")
        self.assertEqual(row[INTERNA], "")
        self.assertEqual(row[FECHA], "01-09-2026")
        self.assertEqual(row[OC], "PO-CA-0001")
        self.assertEqual(row[SUBTOTAL], 600000)
        self.assertEqual(row[IVA], 0)
        self.assertEqual(row[TOTAL], 600000)
        self.assertEqual(row[ESTADO], "Lista para Registro")

    def test_filtros_aplican_a_toda_la_exportacion(self):
        rows = collection_export.collect_export_rows(
            {"qp_status": "E", "qp_sync_flow": "COLLECTION"},
            data=self.data,
        )
        self.assertEqual(
            sorted(row[FACTURA] for row in rows),
            ["PI-SIM-0002", "PI-SIM-0003"],
        )

    def test_exporta_mas_de_una_pagina(self):
        for index in range(20):
            self.store.insert("qp_SP_PurchaseInvoice", {
                "name": "PI-EXTRA-{:02d}".format(index),
                "nvfac_nume": "FAC-EXTRA-{:02d}".format(index),
                "qp_status": "V",
                "qp_sync_flow": "COLLECTION",
                "nvpro_ndoc": seeds.SIM_NIT,
                "subtotal": 10, "tax": 0, "total": 10,
                "registration_date": "2026-09-05",
            })
        rows = collection_export.collect_export_rows(
            {"qp_sync_flow": "COLLECTION"}, data=self.data
        )
        self.assertEqual(len(rows), 23)


class TestCollectionExportWorkbook(unittest.TestCase):

    def test_genera_xlsx_con_encabezados_de_collection(self):
        rows = [["9001", "=HYPERLINK(\"x\")", "FAC", "FAC-1", "",
                 "03-07-2026", "OC1", "REC1", 100, 19, 119,
                 "Lista para Registro"]]
        content = collection_export.build_workbook_bytes(rows)
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(content))
        sheet = book.active
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers, HEADERS)
        self.assertEqual(sheet.cell(row=2, column=2).value,
                         "'=HYPERLINK(\"x\")")
        self.assertEqual(sheet.cell(row=2, column=9).value, 100)

    def test_nombre_de_archivo_xlsx(self):
        name = collection_export.build_filename()
        self.assertTrue(name.startswith("facturas_collection_"))
        self.assertTrue(name.endswith(".xlsx"))


class TestCollectionExportEndpoint(unittest.TestCase):

    def setUp(self):
        self.catcher = []
        self.fake_frappe = MagicMock()
        self.fake_frappe.local = SimpleNamespace(
            response=SimpleNamespace()
        )

        def response(status, msg="", data=None):
            self.catcher.append({
                "status": status, "msg": msg, "data": data,
            })

        self.response = response

    def _call(self, **kwargs):
        with patch.object(export_module, "runtime") as runtime_mock, \
                patch.object(export_module, "frappe", self.fake_frappe), \
                patch.object(export_module, "response", self.response), \
                patch.object(
                    export_module, "get_sync_backend",
                    return_value="GP",
                ), \
                patch.object(
                    export_module, "collect_export_rows",
                    return_value=[["row"]],
                ) as collect_mock, \
                patch.object(
                    export_module, "build_workbook_bytes",
                    return_value=b"xlsx-bytes",
                ), \
                patch.object(
                    export_module, "build_filename",
                    return_value="facturas_collection_x.xlsx",
                ):
            runtime_mock.resolve.return_value = {"data": None}
            export_module.export_excel(**kwargs)
            return collect_mock

    def test_exportacion_exitosa_descarga_xlsx(self):
        collect_mock = self._call(
            filters=json.dumps({"qp_status": "V"}),
            supplier_id="9001",
        )
        self.assertEqual(self.catcher, [])
        self.assertEqual(
            collect_mock.call_args[0][0],
            {
                "qp_status": "V",
                "nvpro_ndoc": "9001",
                "qp_sync_flow": "COLLECTION",
            },
        )
        self.assertEqual(collect_mock.call_args[1]["backend"], "GP")
        response = self.fake_frappe.local.response
        self.assertEqual(response.filename, "facturas_collection_x.xlsx")
        self.assertEqual(response.filecontent, b"xlsx-bytes")
        self.assertEqual(response.type, "download")

    def test_json_invalido_responde_400(self):
        with patch.object(export_module, "runtime") as runtime_mock, \
                patch.object(export_module, "frappe", self.fake_frappe), \
                patch.object(export_module, "response", self.response):
            runtime_mock.resolve.return_value = {"data": None}
            export_module.export_excel(filters="{bad json")
        self.assertEqual(self.catcher[-1]["status"], 400)
        self.assertEqual(self.catcher[-1]["msg"], "Filtros invalidos")
        self.assertFalse(
            hasattr(self.fake_frappe.local.response, "filename")
        )

    def test_fuerza_collection_aunque_el_front_mande_otro_flujo(self):
        collect_mock = self._call(
            filters=json.dumps({"qp_sync_flow": "BC"}),
        )
        self.assertEqual(
            collect_mock.call_args[0][0]["qp_sync_flow"],
            "COLLECTION",
        )


if __name__ == "__main__":
    unittest.main()
