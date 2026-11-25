# -*- coding: utf-8 -*-
"""
test_bank_mode.py
=================
Pruebas del modo de banco (Por Recepcion / Por Producto) y su lectura desde
MasterSetup (real y memoria).

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_bank_mode.py -v
"""
import unittest

from qp_supplier_front.infrastructure.adapters.master_setup_source import (
    RealMasterSetupSource,
)
from qp_supplier_front.simulation.master_setup_source import (
    MemoryMasterSetupSource,
)
from qp_supplier_front.uses_cases.documenteme.bank_mode import (
    BANK_MODE_PRODUCT,
    BANK_MODE_RECEIPT,
    is_product_bank,
    normalize_bank_mode,
)


class NormalizeBankModeTest(unittest.TestCase):

    def test_vacio_es_por_recepcion(self):
        self.assertEqual(normalize_bank_mode(None), BANK_MODE_RECEIPT)
        self.assertEqual(normalize_bank_mode(""), BANK_MODE_RECEIPT)

    def test_producto_normaliza(self):
        self.assertEqual(normalize_bank_mode("Por Producto"), BANK_MODE_PRODUCT)
        self.assertEqual(normalize_bank_mode("  por   producto "), BANK_MODE_PRODUCT)

    def test_desconocido_es_por_recepcion(self):
        self.assertEqual(normalize_bank_mode("otra cosa"), BANK_MODE_RECEIPT)
        self.assertEqual(normalize_bank_mode(1), BANK_MODE_RECEIPT)

    def test_is_product_bank(self):
        self.assertTrue(is_product_bank("Por Producto"))
        self.assertFalse(is_product_bank("Por Recepcion"))
        self.assertFalse(is_product_bank(None))


class _DB(object):
    def __init__(self, value=None, error=None):
        self._value = value
        self._error = error

    def get_single_value(self, doctype, field):
        if self._error:
            raise self._error
        return self._value


class _Frappe(object):
    def __init__(self, db):
        self.db = db


class RealSourceBankModeTest(unittest.TestCase):

    def test_lee_modo_producto(self):
        source = RealMasterSetupSource(
            frappe_module=_Frappe(_DB("Por Producto"))
        )
        self.assertEqual(source.bank_mode(), BANK_MODE_PRODUCT)

    def test_lee_modo_recepcion(self):
        source = RealMasterSetupSource(
            frappe_module=_Frappe(_DB("Por Recepcion"))
        )
        self.assertEqual(source.bank_mode(), BANK_MODE_RECEIPT)

    def test_columna_ausente_fail_safe(self):
        source = RealMasterSetupSource(
            frappe_module=_Frappe(_DB(error=Exception("no column")))
        )
        self.assertEqual(source.bank_mode(), BANK_MODE_RECEIPT)


class _Store(object):
    def __init__(self, rows):
        self._rows = rows

    def query(self, doctype):
        return self._rows


class MemorySourceBankModeTest(unittest.TestCase):

    def test_lee_modo_del_store(self):
        source = MemoryMasterSetupSource(
            _Store([{"documenteme_bank_mode": "Por Producto"}])
        )
        self.assertEqual(source.bank_mode(), BANK_MODE_PRODUCT)

    def test_sin_fila_fail_safe(self):
        source = MemoryMasterSetupSource(_Store([]))
        self.assertEqual(source.bank_mode(), BANK_MODE_RECEIPT)

    def test_valor_vacio_fail_safe(self):
        source = MemoryMasterSetupSource(
            _Store([{"documenteme_bank_mode": None}])
        )
        self.assertEqual(source.bank_mode(), BANK_MODE_RECEIPT)


if __name__ == "__main__":
    unittest.main()
