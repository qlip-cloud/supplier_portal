# -*- coding: utf-8 -*-
"""Tests del mapeo puro de filas del Excel de facturas de collection."""
import unittest
from datetime import datetime

from qp_supplier_front.uses_cases.collection_invoices.export_rows import (
    HEADERS,
    row_from_invoice,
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


def _invoice(**overrides):
    row = {
        "name": "PI-1",
        "qp_status": "V",
        "nvpro_ndoc": "9001",
        "nvpro_nomb": "Proveedor Uno",
        "nvfac_nume": "FAC-1",
        "invoice_id": "INV-BC-1",
        "nvfac_fech": "2026-07-03 10:00:00",
        "ordenes_compra": ["OC1", "OC2"],
        "recepciones": ["REC1", "REC2"],
        "subtotal": 1000,
        "tax": 190,
        "total": 1190,
    }
    row.update(overrides)
    return row


class TestHeaders(unittest.TestCase):

    def test_titulos_y_orden_sin_columna_qlip(self):
        self.assertEqual(HEADERS, [
            "NIT",
            "Proveedor",
            "Tipo Doc.",
            "Factura Proveedor",
            "Factura Interna",
            "Fecha",
            "Orden de compra",
            "Recepción",
            "Subtotal",
            "IVA",
            "Total",
            "Estado",
        ])


class TestRowFromInvoice(unittest.TestCase):

    def test_fila_completa_bc(self):
        row = row_from_invoice(_invoice(), backend="BC")
        self.assertEqual(row, [
            "9001", "Proveedor Uno", "FAC", "FAC-1", "INV-BC-1",
            "03-07-2026", "OC1, OC2", "REC1, REC2",
            1000, 190, 1190, "Lista para Registro",
        ])

    def test_estado_bcc_bc_y_gp(self):
        self.assertEqual(
            row_from_invoice(_invoice(qp_status="BCC"), backend="BC")[ESTADO],
            "Creada en BC",
        )
        self.assertEqual(
            row_from_invoice(_invoice(qp_status="BCC"), backend="GP")[ESTADO],
            "Creada en GP",
        )

    def test_fallbacks_y_datos_vacios(self):
        row = row_from_invoice({
            "name": "PI-2",
            "qp_status": "E",
            "nvpro_ndoc": "9002",
            "supplier": "SUP-2",
            "nvfac_nume": "",
            "purchase_order_id": "OC-9",
            "registration_date": "2026-08-10",
            "subtotal": None,
            "tax": "",
            "total": 50,
        })
        self.assertEqual(row[NIT], "9002")
        self.assertEqual(row[PROVEEDOR], "SUP-2")
        self.assertEqual(row[TIPO], "FAC")
        self.assertEqual(row[FACTURA], "PI-2")
        self.assertEqual(row[INTERNA], "")
        self.assertEqual(row[FECHA], "10-08-2026")
        self.assertEqual(row[OC], "OC-9")
        self.assertEqual(row[RECEPCION], "")
        self.assertEqual(row[SUBTOTAL], 0)
        self.assertEqual(row[IVA], 0)
        self.assertEqual(row[TOTAL], 50)
        self.assertEqual(row[ESTADO], "En Validación")

    def test_fecha_datetime_y_vacia(self):
        self.assertEqual(
            row_from_invoice(_invoice(nvfac_fech=datetime(2026, 7, 3)))[FECHA],
            "03-07-2026",
        )
        self.assertEqual(
            row_from_invoice(_invoice(nvfac_fech=None))[FECHA], ""
        )


if __name__ == "__main__":
    unittest.main()
