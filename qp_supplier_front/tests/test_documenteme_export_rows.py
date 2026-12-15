# -*- coding: utf-8 -*-
"""Tests del mapeo de filas del Excel de facturas documenteme."""
import unittest
from datetime import datetime

from qp_supplier_front.uses_cases.documenteme.export_rows import (
    HEADERS,
    row_from_arrived_final,
    row_from_detail,
)


def _detail(**overrides):
    row = {
        "name": "9001:FAC-1",
        "document_sync_line": "9001:FAC-1",
        "nvpro_ndoc": "9001",
        "nvpro_nomb": "Proveedor Uno",
        "nvtip_docu": "F",
        "nvfac_nume": "FAC-1",
        "nvfac_fech": "2026-07-03 10:00:00",
        "nvfac_stot": 1000,
        "nvfac_viva": 190,
        "nvfac_totp": 1190,
        "nvfac_esta": "V",
    }
    row.update(overrides)
    return row


def _line(**overrides):
    row = {
        "name": "9001:FAC-9",
        "nvpro_ndoc": "9001",
        "nvpro_nomb": "Proveedor Final",
        "nvtip_docu": "F",
        "nvfac_nume": "FAC-9",
        "nvfac_fech": "2026-07-04 08:30:00",
        "nvfac_orde": "OC1, OC2, OC1",
        "nvfac_rece": "REC1, REC2",
        "nvfac_stot": 2000,
        "nvfac_viva": 380,
        "nvfac_totp": 2380,
        "nvfac_esta": "A",
        "arrived_final": 1,
    }
    row.update(overrides)
    return row


class TestHeaders(unittest.TestCase):

    def test_titulos_y_orden(self):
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
            "Procesada en qlip",
        ])


class TestRowFromDetail(unittest.TestCase):

    def test_fila_completa_bc(self):
        row = row_from_detail(
            _detail(),
            arrived_final=False,
            backend="BC",
            orders=["OC1", "OC2"],
            receipts=["REC1"],
            factura_interna="CONF-1",
            factura_interna_code="INV-1",
            processing=False,
        )
        self.assertEqual(row, [
            "9001", "Proveedor Uno", "FAC", "FAC-1", "CONF-1",
            "03-07-2026", "OC1, OC2", "REC1",
            1000, 190, 1190, "Lista para Registro", "Sí",
        ])

    def test_factura_interna_gp_prioriza_code(self):
        row = row_from_detail(
            _detail(), backend="GP", factura_interna="CONF-1",
            factura_interna_code="INV-1")
        self.assertEqual(row[4], "INV-1")
        row = row_from_detail(
            _detail(), backend="GP", factura_interna="CONF-1",
            factura_interna_code="")
        self.assertEqual(row[4], "CONF-1")

    def test_estado_bcc_y_procesando(self):
        row = row_from_detail(_detail(nvfac_esta="BCC"), backend="GP")
        self.assertEqual(row[11], "Creada en GP")
        row = row_from_detail(_detail(nvfac_esta="BCC"), backend="BC")
        self.assertEqual(row[11], "Creada en BC")
        row = row_from_detail(
            _detail(nvfac_esta="V"), backend="BC", processing=True)
        self.assertEqual(row[11], "Procesando")

    def test_tipos_documento_y_arrived_final(self):
        self.assertEqual(
            row_from_detail(_detail(nvtip_docu="C"))[2], "NC")
        self.assertEqual(
            row_from_detail(_detail(nvtip_docu="D"))[2], "ND")
        # arrived_final=1 => llego final (procesada externamente) => No.
        self.assertEqual(
            row_from_detail(_detail(), arrived_final=1)[12], "No")
        # arrived_final=0/vacio => procesada en qlip => Si.
        self.assertEqual(
            row_from_detail(_detail(), arrived_final=0)[12], "Sí")
        self.assertEqual(
            row_from_detail(_detail(nvfac_fech=None))[5], "")
        self.assertEqual(
            row_from_detail(_detail(nvfac_fech=datetime(2026, 7, 3)))[5],
            "03-07-2026",
        )


class TestRowFromArrivedFinal(unittest.TestCase):

    def test_fila_desde_sync_line(self):
        row = row_from_arrived_final(_line(), backend="BC")
        self.assertEqual(row, [
            "9001", "Proveedor Final", "FAC", "FAC-9", "",
            "04-07-2026", "OC1, OC2", "REC1, REC2",
            2000, 380, 2380, "Aprobado", "No",
        ])

    def test_estado_y_tipo(self):
        row = row_from_arrived_final(
            _line(nvfac_esta="R", nvtip_docu="C", nvfac_orde="",
                  nvfac_rece=""),
            backend="BC",
        )
        self.assertEqual(row[2], "NC")
        self.assertEqual(row[6], "")
        self.assertEqual(row[7], "")
        self.assertEqual(row[11], "Rechazada")


if __name__ == "__main__":
    unittest.main()
