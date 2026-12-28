# -*- coding: utf-8 -*-
"""
test_documenteme_role_permission.py
===================================
Pruebas del predicado de permisos de administracion documenteme/collection.

Regla: basta con tener UNO de los roles permitidos
({"Administrador Documenteme", "Administrador Sede Documenteme"}), aunque el
usuario tenga ademas "Administrador Compras Documenteme", que NO otorga el
permiso por si solo. "Administrator" equivale a "Administrador Documenteme".

Se cubre services/role_resolver.has_allowed_role y el cableado en los tres
_has_permission (aprobacion documenteme, rechazo documenteme y collection).

Ejecutar con: python -m pytest qp_supplier_front/tests/test_documenteme_role_permission.py -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock

sys.modules["frappe"] = MagicMock()
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules["frappe"].parse_json = lambda value: (
    json.loads(value) if isinstance(value, str) else value
)

from qp_supplier_front.services.role_resolver import has_allowed_role  # noqa: E402

ALLOWED_ROLES = {"Administrador Documenteme", "Administrador Sede Documenteme"}

SEDE = "Administrador Sede Documenteme"
COMPRAS = "Administrador Compras Documenteme"
ADMIN = "Administrador Documenteme"


class TestHasAllowedRole(unittest.TestCase):

    def test_un_solo_rol_permitido_alcanza(self):
        self.assertTrue(has_allowed_role([SEDE], ALLOWED_ROLES))
        self.assertTrue(has_allowed_role([ADMIN], ALLOWED_ROLES))

    def test_compras_no_otorga_permiso(self):
        self.assertFalse(has_allowed_role([COMPRAS], ALLOWED_ROLES))

    def test_sede_mas_compras_conserva_el_permiso_de_sede(self):
        self.assertTrue(has_allowed_role([SEDE, COMPRAS], ALLOWED_ROLES))
        self.assertTrue(has_allowed_role([COMPRAS, SEDE], ALLOWED_ROLES))

    def test_compras_mas_administrador_conserva_el_permiso(self):
        self.assertTrue(has_allowed_role([COMPRAS, ADMIN], ALLOWED_ROLES))

    def test_administrator_equivale_a_administrador_documenteme(self):
        self.assertTrue(has_allowed_role(["Administrator"], ALLOWED_ROLES))

    def test_sin_roles_o_none_no_otorga_permiso(self):
        self.assertFalse(has_allowed_role([], ALLOWED_ROLES))
        self.assertFalse(has_allowed_role(None, ALLOWED_ROLES))
        self.assertFalse(has_allowed_role(["Cliente"], ALLOWED_ROLES))


class TestPredicadosDePermiso(unittest.TestCase):
    """Los tres _has_permission usan la misma regla."""

    def _modules(self):
        from qp_supplier_front.resources.collection_accounts import (
            _collection_invoice_base,
        )
        from qp_supplier_front.resources.documenteme import (
            _approve_base,
            _reject_base,
        )
        return (
            ("aprobacion", _approve_base),
            ("rechazo", _reject_base),
            ("collection", _collection_invoice_base),
        )

    def test_sede_mas_compras_pasa(self):
        for name, module in self._modules():
            self.assertTrue(
                module._has_permission([SEDE, COMPRAS]),
                "{} deberia permitir Sede + Compras".format(name),
            )

    def test_compras_solo_no_pasa(self):
        for name, module in self._modules():
            self.assertFalse(
                module._has_permission([COMPRAS]),
                "{} no deberia permitir Compras solo".format(name),
            )

    def test_roles_permitidos_y_administrator_pasan(self):
        for name, module in self._modules():
            for roles in ([SEDE], [ADMIN], ["Administrator"]):
                self.assertTrue(
                    module._has_permission(roles),
                    "{} deberia permitir {}".format(name, roles),
                )
            self.assertFalse(
                module._has_permission([]),
                "{} no deberia permitir sin roles".format(name),
            )


class TestReceiptSelectionRealPredicate(unittest.TestCase):
    """Sede + Compras pasa el gate real de receipt_selection.apply/get_bank.

    test_receipt_selection_resource.py parchea _has_permission, por lo que no
    cubre la resolucion de roles; aqui se usa el predicado real.
    """

    def _run(self, roles, action):
        from unittest.mock import patch

        from qp_supplier_front.resources.documenteme import receipt_selection as infra

        frappe_mock = sys.modules["frappe"]
        frappe_mock.reset_mock()
        frappe_mock.response = {}
        frappe_mock.get_all.return_value = [
            {
                "name": "DOC1",
                "nvfac_nume": "FAC1",
                "nvfac_orde": "PO1",
                "nvfac_stot": 100,
                "nvfac_esta": "E",
                "nvfac_conv": "2",
            }
        ]
        frappe_mock.get_roles.return_value = list(roles)
        bundle = {
            "data": None,
            "receipt_bank_for_invoice_fn": lambda po, nume: [
                {
                    "name": "R1",
                    "amount": 100,
                    "date": "2026-01-01",
                    "qp_invoice": None,
                    "claimed_by_me": False,
                    "selectable": True,
                }
            ],
            "claim_receipts_fn": lambda doc, names: [],
            "release_receipts_fn": lambda doc, names: None,
            "has_claimed_receipts_fn": lambda nume: False,
            "claimed_invoice_numbers_fn": lambda: set(),
        }
        with patch.object(infra.runtime, "resolve", lambda: bundle):
            if action == "apply":
                infra.apply("DOC1", '["R1"]')
            else:
                infra.get_bank("DOC1")
        return frappe_mock.response["message"].get("status")

    def test_sede_mas_compras_pasa_el_endpoint(self):
        self.assertEqual(self._run([SEDE, COMPRAS], "apply"), 200)
        self.assertEqual(self._run([SEDE, COMPRAS], "get_bank"), 200)

    def test_compras_solo_sigue_en_403(self):
        self.assertEqual(self._run([COMPRAS], "apply"), 403)


class TestRolCierreExterno(unittest.TestCase):

    def test_rol_cierre_es_rol_documenteme_y_respeta_prioridad(self):
        from qp_supplier_front.services.role_resolver import get_active_role
        from qp_supplier_front.services.documenteme_access import (
            ROLE_CIERRE_DOCUMENTEME,
        )

        self.assertEqual(
            get_active_role([ROLE_CIERRE_DOCUMENTEME]),
            ROLE_CIERRE_DOCUMENTEME,
        )
        self.assertEqual(
            get_active_role([ROLE_CIERRE_DOCUMENTEME, SEDE]), SEDE)
        self.assertEqual(
            get_active_role([ROLE_CIERRE_DOCUMENTEME, ADMIN]), ADMIN)
        self.assertEqual(
            get_active_role(
                [ROLE_CIERRE_DOCUMENTEME, SEDE, COMPRAS]),
            COMPRAS,
        )


class TestSinRegresiones(unittest.TestCase):

    def test_ninguna_combinacion_que_pasaba_ahora_falla(self):
        import itertools

        from qp_supplier_front.services.role_resolver import get_active_role

        roles = [ADMIN, SEDE, COMPRAS, "Administrator"]
        for size in range(len(roles) + 1):
            for combo in itertools.combinations(roles, size):
                active = get_active_role(list(combo))
                if active in ALLOWED_ROLES:
                    self.assertTrue(
                        has_allowed_role(list(combo), ALLOWED_ROLES),
                        "regresion con {}".format(combo),
                    )


if __name__ == "__main__":
    unittest.main()
