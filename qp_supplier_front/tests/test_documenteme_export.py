# -*- coding: utf-8 -*-
"""Tests del servicio de exportacion Excel de facturas documenteme."""
import sys
import types
import unittest
from io import BytesIO
from unittest.mock import MagicMock, patch

if "frappe" not in sys.modules:
    sys.modules["frappe"] = MagicMock()

from qp_supplier_front.infrastructure.adapters.data_facade import (  # noqa: E402
    DataFacade,
)
from qp_supplier_front.services import documenteme_export as export_service  # noqa: E402
from qp_supplier_front.simulation.store import MemoryStore  # noqa: E402

ADMIN = "Administrador Documenteme"
SEDE = "Administrador Sede Documenteme"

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
QLIP = 12


def _detail(number, supplier="9001", supplier_name="Prov Uno", state="V",
            fech="2026-01-10", line=None, order="OC1", **overrides):
    row = {
        "name": "{}:{}".format(supplier, number),
        "document_sync_line": line if line is not None else "{}:{}".format(
            supplier, number),
        "nvpro_ndoc": supplier,
        "nvpro_nomb": supplier_name,
        "nvtip_docu": "F",
        "nvfac_nume": number,
        "nvfac_fech": fech,
        "nvfac_stot": 100,
        "nvfac_viva": 19,
        "nvfac_totp": 119,
        "nvfac_esta": state,
        "nvfac_orde": order,
        "nvfac_rece": "",
    }
    row.update(overrides)
    return row


def _line(supplier="9001", number="FAC-9", arrived_final=1, state="A",
          fech="2026-01-11", order="OC1", rece="REC1", **overrides):
    row = {
        "name": "{}:{}".format(supplier, number),
        "nvpro_ndoc": supplier,
        "nvpro_nomb": "Prov Final",
        "nvtip_docu": "F",
        "nvfac_nume": number,
        "nvfac_fech": fech,
        "nvfac_stot": 200,
        "nvfac_viva": 38,
        "nvfac_totp": 238,
        "nvfac_esta": state,
        "nvfac_orde": order,
        "nvfac_rece": rece,
        "arrived_final": arrived_final,
        "assigned_to": None,
        "creation": "2026-01-11 08:00:00",
    }
    row.update(overrides)
    return row


class FakeReferences(object):
    def __init__(self, valid_orders=None, receipts=None):
        self.valid_orders = set(valid_orders or [])
        self.receipts = list(receipts or [])

    def po_belongs_to_supplier(self, purchase_order, tax_id):
        return purchase_order in self.valid_orders

    def po_belongs_to_supplier_many(self, purchase_orders, tax_id):
        return [
            order for order in purchase_orders
            if order in self.valid_orders
        ]

    def receipts_for(self, purchase_order, qp_invoice=None):
        return [
            receipt for receipt in self.receipts
            if receipt.get("qp_supplier_oc") == purchase_order
            and (qp_invoice is None
                 or receipt.get("qp_invoice") == qp_invoice)
        ]

    def receipts_for_many(self, purchase_orders, qp_invoice=None):
        orders = set(purchase_orders or [])
        return [
            receipt for receipt in self.receipts
            if receipt.get("qp_supplier_oc") in orders
            and (qp_invoice is None
                 or receipt.get("qp_invoice") == qp_invoice)
        ]


class Base(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.facade = DataFacade(store=self.store)
        self.refs = FakeReferences()
        self.processing = False
        self.patcher = patch.object(
            export_service, "is_processing",
            side_effect=lambda name: self.processing)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def insert_assigned(self, line_name, user):
        self.store.insert("qp_SP_SyncLineAssignedUser", {
            "name": "ASSIGN-{}".format(line_name),
            "parent": line_name,
            "parenttype": "qp_SP_DocumentSyncLine",
            "user": user,
        })

    def collect(self, roles, filters=None, include=False, user="u@x.com",
                backend="BC"):
        return export_service.collect_export_rows(
            filters, roles, user, include_arrived_final=include,
            data=self.facade, backend=backend, references=self.refs,
        )


class TestPermissions(Base):
    def setUp(self):
        Base.setUp(self)
        self.store.insert("qp_SP_DocumentDetail", _detail("FAC-1"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            number="FAC-1", arrived_final=0))
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-2", supplier="9002", supplier_name="Prov Dos", line="L2"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9002", "FAC-2", arrived_final=0))
        self.insert_assigned("9001:FAC-1", "sede@x.com")

    def test_admin_ve_todas(self):
        rows = self.collect([ADMIN])
        self.assertEqual(
            sorted(row[FACTURA] for row in rows), ["FAC-1", "FAC-2"])

    def test_sede_solo_ve_asignadas(self):
        rows = self.collect([SEDE], user="sede@x.com")
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-1"])

    def test_sede_sin_asignaciones_no_ve_nada(self):
        rows = self.collect([SEDE], user="sin@x.com")
        self.assertEqual(rows, [])

    def test_sede_no_puede_incluir_arrived_final(self):
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-FINAL", arrived_final=1))
        rows = self.collect([SEDE], user="sede@x.com", include=True)
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-1"])


class TestFilters(Base):
    def setUp(self):
        Base.setUp(self)
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-1", supplier_name="Alfa Uno", state="A",
            fech="2026-01-10"))
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-2", supplier="9002", supplier_name="Beta Dos", state="R",
            fech="2026-02-20", line="L2"))

    def test_filtro_estado(self):
        rows = self.collect(
            [ADMIN], {"nvfac_esta": ["like", "R%"]})
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-2"])

    def test_filtro_nombre_contains(self):
        rows = self.collect(
            [ADMIN], {"nvpro_nomb": ["like", "%Beta%"]})
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-2"])

    def test_filtro_fecha_between_y_desde(self):
        rows = self.collect(
            [ADMIN],
            {"nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]]})
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-1"])
        rows = self.collect(
            [ADMIN], {"nvfac_fech": [">=", "2026-02-01"]})
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-2"])

    def test_filtros_invalidos_se_ignoran(self):
        rows = self.collect(
            [ADMIN], {
                "document_sync_line": ["like", "X%"],
                "nvfac_esta": ["not in", ["A"]],
            })
        self.assertEqual(len(rows), 2)

    def test_exporta_todas_las_filas_no_solo_la_pagina(self):
        for index in range(20):
            number = "FAC-{:03d}".format(index)
            self.store.insert("qp_SP_DocumentDetail", _detail(
                number, line="L-{}".format(number)))

        rows = self.collect([ADMIN], {"nvfac_esta": ["like", "V%"]})
        self.assertEqual(len(rows), 20)


class TestArrivedFinalInclusion(Base):
    def setUp(self):
        Base.setUp(self)
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-1", line="L1", state="V"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-1", arrived_final=0, state="V", name="L1"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-2", arrived_final=1, state="R"))
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-3", line="L3", state="A"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-3", arrived_final=1, state="A", name="L3"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-4", arrived_final=0, state="A"))

    def test_sin_incluir_solo_visibles(self):
        rows = self.collect([ADMIN])
        self.assertEqual(
            sorted(row[FACTURA] for row in rows), ["FAC-1", "FAC-3"])

    def test_admin_incluye_arrived_final_sin_duplicar_detalle(self):
        rows = self.collect([ADMIN], include=True)
        by_invoice = dict((row[FACTURA], row) for row in rows)
        self.assertEqual(sorted(by_invoice), ["FAC-1", "FAC-2", "FAC-3"])
        # arrived_final=1 => proceso externo => "No"; 0 => en qlip => "Sí".
        self.assertEqual(by_invoice["FAC-2"][QLIP], "No")
        self.assertEqual(by_invoice["FAC-2"][INTERNA], "")
        self.assertEqual(by_invoice["FAC-2"][OC], "OC1")
        self.assertEqual(by_invoice["FAC-2"][RECEPCION], "REC1")
        self.assertEqual(by_invoice["FAC-1"][QLIP], "Sí")
        self.assertEqual(by_invoice["FAC-3"][QLIP], "No")

    def test_filtros_aplican_a_arrived_final(self):
        rows = self.collect(
            [ADMIN], {"nvfac_esta": ["like", "R%"]}, include=True)
        self.assertEqual([row[FACTURA] for row in rows], ["FAC-2"])

    def test_incluir_arrived_final_multi_oc_y_recepciones(self):
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-5", arrived_final=1, state="A",
            order="OC1, OC2", rece="REC1, REC2"))
        rows = self.collect(
            [ADMIN], {"nvfac_nume": ["like", "FAC-5%"]}, include=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][OC], "OC1, OC2")
        self.assertEqual(rows[0][RECEPCION], "REC1, REC2")


class TestDetailEnrichment(Base):
    def setUp(self):
        Base.setUp(self)
        self.store.insert("qp_SP_DocumentDetail", _detail(
            "FAC-1", line="L1", order="OC1"))
        self.store.insert("qp_SP_DocumentSyncLine", _line(
            "9001", "FAC-1", arrived_final=1, state="V", name="L1"))
        self.store.insert("qp_SP_PurchaseInvoiceBC", {
            "name": "PIBC-1",
            "purchase_invoice": "9001:FAC-1",
            "confirmation_id": "CONF-1",
            "invoice_id": "INV-1",
        })
        self.refs = FakeReferences(
            valid_orders=["OC1"],
            receipts=[{
                "name": "PR1", "supplier_delivery_note": "REC-1",
                "qp_supplier_oc": "OC1", "qp_invoice": "FAC-1",
            }],
        )

    def test_factura_interna_bc_y_gp(self):
        row_bc = self.collect([ADMIN], backend="BC")[0]
        self.assertEqual(row_bc[INTERNA], "CONF-1")
        row_gp = self.collect([ADMIN], backend="GP")[0]
        self.assertEqual(row_gp[INTERNA], "INV-1")

    def test_oc_valida_y_recepcion_asignada(self):
        row = self.collect([ADMIN])[0]
        self.assertEqual(row[OC], "OC1")
        self.assertEqual(row[RECEPCION], "REC-1")

    def test_arrived_final_de_sync_line_ligada(self):
        row = self.collect([ADMIN])[0]
        self.assertEqual(row[QLIP], "No")

    def test_procesando_en_estado_v(self):
        self.processing = True
        row = self.collect([ADMIN])[0]
        self.assertEqual(row[ESTADO], "Procesando")


class TestGetAllFiltered(unittest.TestCase):

    def test_recorre_lotes_hasta_agotar(self):
        from qp_supplier_front.services.pagination import get_all_filtered
        store = MemoryStore()
        facade = DataFacade(store=store)
        for index in range(5):
            store.insert("qp_SP_DocumentDetail", {
                "name": "DOC-{}".format(index),
                "nvfac_esta": "A",
            })
        rows = get_all_filtered(
            "qp_SP_DocumentDetail", "creation", {"nvfac_esta": "A"},
            data=facade, fields=["name", "nvfac_esta"], batch_size=2,
        )
        self.assertEqual(
            sorted(row["name"] for row in rows),
            ["DOC-0", "DOC-1", "DOC-2", "DOC-3", "DOC-4"],
        )


class TestWorkbook(unittest.TestCase):

    def test_genera_xlsx_con_encabezados_y_filas(self):
        rows = [["9001", "=HYPERLINK(\"x\")", "FAC", "FAC-1", "",
                 "03-07-2026", "OC1", "REC1", 100, 19, 119,
                 "Lista para Registro", "No"]]
        content = export_service.build_workbook_bytes(rows)
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(content))
        sheet = book.active
        headers = [cell.value for cell in sheet[1]]
        self.assertEqual(headers, export_service.HEADERS)
        self.assertEqual(sheet.cell(row=2, column=1).value, "9001")
        self.assertEqual(sheet.cell(row=2, column=2).value,
                         "'=HYPERLINK(\"x\")")
        self.assertEqual(sheet.cell(row=2, column=4).value, "FAC-1")
        self.assertEqual(sheet.cell(row=2, column=9).value, 100)
        self.assertEqual(sheet.cell(row=2, column=13).value, "No")

    def test_nombre_de_archivo_xlsx(self):
        name = export_service.build_filename()
        self.assertTrue(name.startswith("facturas_documenteme_"))
        self.assertTrue(name.endswith(".xlsx"))


if __name__ == "__main__":
    unittest.main()
