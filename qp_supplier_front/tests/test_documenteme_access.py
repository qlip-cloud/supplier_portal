# -*- coding: utf-8 -*-
"""
test_documenteme_access.py
==========================
Pruebas unitarias para services/documenteme_access.py:

  - can_see_all_documenteme: roles que ven todas las facturas.
  - can_reassign_documenteme: roles que pueden reasignar facturas.
  - is_sede_documenteme: deteccion del rol sede.
  - get_assigned_sync_lines_filters: aplica la restriccion por asignacion
    (ve todo vs. solo asignadas).
  - get_assigned_sync_line_names: consulta sync lines asignadas al usuario.

Ejecutar con: python -m pytest qp_supplier_front/tests/test_documenteme_access.py -v
"""
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()

from qp_supplier_front.services import documenteme_access  # noqa: E402


SEE_ALL = "Administrador Documenteme"
COMPRAS = "Administrador Compras Documenteme"
SEDE = "Administrador Sede Documenteme"
CIERRE = "Cierre Externo Documenteme"


class TestCanSeeAllDocumenteme(unittest.TestCase):

    def test_administrador_documenteme_ve_todo(self):
        self.assertTrue(documenteme_access.can_see_all_documenteme([SEE_ALL]))

    def test_administrador_compras_no_ve_todo(self):
        self.assertFalse(documenteme_access.can_see_all_documenteme([COMPRAS]))

    def test_administrator_ve_todo(self):
        self.assertTrue(documenteme_access.can_see_all_documenteme(["Administrator"]))

    def test_sede_no_ve_todo(self):
        self.assertFalse(documenteme_access.can_see_all_documenteme([SEDE]))

    def test_sin_roles_no_ve_todo(self):
        self.assertFalse(documenteme_access.can_see_all_documenteme([]))

    def test_none_no_ve_todo(self):
        self.assertFalse(documenteme_access.can_see_all_documenteme(None))


class TestCanReassignDocumenteme(unittest.TestCase):

    def test_administrador_documenteme_puede_reasignar(self):
        self.assertTrue(documenteme_access.can_reassign_documenteme([SEE_ALL]))

    def test_administrador_compras_puede_reasignar(self):
        self.assertTrue(documenteme_access.can_reassign_documenteme([COMPRAS]))

    def test_administrator_puede_reasignar(self):
        self.assertTrue(
            documenteme_access.can_reassign_documenteme(["Administrator"]))

    def test_sede_no_puede_reasignar(self):
        self.assertFalse(documenteme_access.can_reassign_documenteme([SEDE]))

    def test_sede_con_compras_puede_reasignar(self):
        self.assertTrue(
            documenteme_access.can_reassign_documenteme([COMPRAS, SEDE]))

    def test_sin_roles_no_puede_reasignar(self):
        self.assertFalse(documenteme_access.can_reassign_documenteme([]))

    def test_none_no_puede_reasignar(self):
        self.assertFalse(documenteme_access.can_reassign_documenteme(None))


class TestCanAssignBcInvoices(unittest.TestCase):

    def test_administrador_documenteme_puede_asignar_bc(self):
        self.assertTrue(
            documenteme_access.can_assign_bc_invoices([SEE_ALL]))

    def test_administrator_puede_asignar_bc(self):
        self.assertTrue(
            documenteme_access.can_assign_bc_invoices(["Administrator"]))

    def test_compras_no_puede_asignar_bc(self):
        self.assertFalse(
            documenteme_access.can_assign_bc_invoices([COMPRAS]))

    def test_sede_no_puede_asignar_bc(self):
        self.assertFalse(
            documenteme_access.can_assign_bc_invoices([SEDE]))

    def test_sin_roles_no_puede_asignar_bc(self):
        self.assertFalse(
            documenteme_access.can_assign_bc_invoices([]))

    def test_none_no_puede_asignar_bc(self):
        self.assertFalse(
            documenteme_access.can_assign_bc_invoices(None))


class TestIsSedeDocumenteme(unittest.TestCase):

    def test_solo_sede_true(self):
        self.assertTrue(documenteme_access.is_sede_documenteme([SEDE]))

    def test_sede_con_compras_sigue_restringida(self):
        # Compras ya no otorga vision total: sede + compras sigue restringida.
        self.assertTrue(documenteme_access.is_sede_documenteme([COMPRAS, SEDE]))

    def test_sin_roles_false(self):
        self.assertFalse(documenteme_access.is_sede_documenteme([]))

    def test_none_false(self):
        self.assertFalse(documenteme_access.is_sede_documenteme(None))


class TestCanCloseExternalDocumenteme(unittest.TestCase):

    def test_rol_cierre_solo_habilita(self):
        self.assertTrue(
            documenteme_access.can_close_external_documenteme([CIERRE]))

    def test_rol_cierre_complementa_sede_y_compras(self):
        for roles in ([CIERRE, SEDE], [CIERRE, COMPRAS],
                      [CIERRE, SEDE, COMPRAS]):
            self.assertTrue(
                documenteme_access.can_close_external_documenteme(roles),
                roles)

    def test_admin_ve_todo_sigue_habilitado(self):
        for roles in (["Administrator"], [SEE_ALL]):
            self.assertTrue(
                documenteme_access.can_close_external_documenteme(roles),
                roles)

    def test_sin_rol_cierre_no_habilita(self):
        for roles in ([SEDE], [COMPRAS], [SEDE, COMPRAS], [], None):
            self.assertFalse(
                documenteme_access.can_close_external_documenteme(roles),
                roles)

    def test_rol_cierre_no_cambia_vision_ni_reasignacion(self):
        self.assertFalse(
            documenteme_access.can_see_all_documenteme([CIERRE]))
        self.assertFalse(
            documenteme_access.can_see_all_documenteme([CIERRE, SEDE]))
        self.assertFalse(
            documenteme_access.can_reassign_documenteme([CIERRE]))
        self.assertFalse(
            documenteme_access.can_reassign_documenteme([CIERRE, SEDE]))

    def test_rol_cierre_no_otorga_aprobacion_ni_asignacion_bc(self):
        self.assertFalse(documenteme_access.can_assign_bc_invoices([CIERRE]))
        self.assertFalse(documenteme_access.is_sede_documenteme([CIERRE]))


class TestCanAccessDocumentDocumenteme(unittest.TestCase):

    def test_ve_todo_accede_siempre(self):
        for roles in (["Administrator"], [SEE_ALL]):
            self.assertTrue(
                documenteme_access.can_access_document_documenteme(
                    roles, [], "L1"))
            self.assertTrue(
                documenteme_access.can_access_document_documenteme(
                    roles, None, None))

    def test_restringido_accede_solo_si_esta_asignada(self):
        roles = [CIERRE, SEDE]
        self.assertTrue(
            documenteme_access.can_access_document_documenteme(
                roles, ["L1", "L2"], "L2"))
        self.assertFalse(
            documenteme_access.can_access_document_documenteme(
                roles, ["L1"], "L2"))
        self.assertFalse(
            documenteme_access.can_access_document_documenteme(
                roles, [], "L1"))
        self.assertFalse(
            documenteme_access.can_access_document_documenteme(
                roles, ["L1"], None))


class TestGetAssignedSyncLinesFilters(unittest.TestCase):

    def _run(self, user_roles, user, assigned_names, filters=None):
        return documenteme_access.get_assigned_sync_lines_filters(
            user_roles, user, lambda u: assigned_names, filters
        )

    def test_ve_todo_no_modifica_filtros(self):
        result = self._run([SEE_ALL], "user@x.com", ["L1"], {"nvpro_ndoc": "902"})
        self.assertEqual(result, {"nvpro_ndoc": "902"})

    def test_ve_todo_no_llama_asignadas(self):
        called = {"v": False}

        def assigned_fn(user):
            called["v"] = True
            return ["L1"]

        result = documenteme_access.get_assigned_sync_lines_filters(
            [SEE_ALL], "user@x.com", assigned_fn, {"nvpro_ndoc": "1"}
        )
        self.assertFalse(called["v"])
        self.assertEqual(result, {"nvpro_ndoc": "1"})

    def test_compras_aplica_filtro_por_asignacion(self):
        result = self._run([COMPRAS], "user@x.com", ["L1"])
        self.assertEqual(result["document_sync_line"], ["in", ["L1"]])

    def test_sede_con_asignadas_filtra_por_in(self):
        result = self._run([SEDE], "user@x.com", ["L1", "L2"], {"nvpro_ndoc": "1"})
        self.assertEqual(result["document_sync_line"], ["in", ["L1", "L2"]])
        self.assertEqual(result["nvpro_ndoc"], "1")

    def test_sede_sin_asignadas_filtra_vacio(self):
        result = self._run([SEDE], "user@x.com", [], {"nvpro_ndoc": "1"})
        self.assertEqual(result["document_sync_line"], ["in", []])

    def test_sin_filtros_base_agrega_filtro(self):
        result = self._run([SEDE], "user@x.com", ["L1"])
        self.assertEqual(result["document_sync_line"], ["in", ["L1"]])

    def test_sede_no_mutafiltro_original(self):
        base = {"nvpro_ndoc": "1"}
        self._run([SEDE], "user@x.com", ["L1"], base)
        self.assertEqual(base, {"nvpro_ndoc": "1"})


class TestGetAssignedSyncLineNames(unittest.TestCase):

    def _run(self, frappe_mock):
        with patch.dict("sys.modules", {"frappe": frappe_mock}):
            return documenteme_access.get_assigned_sync_line_names("user@x.com")

    def test_combina_child_rows_y_assigned_to(self):
        frappe_mock = MagicMock()
        frappe_mock.get_all.side_effect = [
            [{"parent": "F1"}, {"parent": "F2"}],
            [{"name": "F2"}, {"name": "F3"}],
        ]

        result = self._run(frappe_mock)

        self.assertCountEqual(result, ["F1", "F2", "F3"])

    def test_sin_asignaciones_vacio(self):
        frappe_mock = MagicMock()
        frappe_mock.get_all.side_effect = [[], []]

        result = self._run(frappe_mock)

        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
