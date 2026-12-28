# -*- coding: utf-8 -*-
"""Regresion: la paginacion AJAX debe pasar can_super_approve al template."""

import sys
import unittest
from unittest.mock import MagicMock, patch

_frappe_mock = MagicMock()
_frappe_mock.whitelist.side_effect = lambda *args, **kwargs: (lambda fn: fn)
sys.modules["frappe"] = _frappe_mock

from qp_supplier_front.resources.utils import pagination  # noqa: E402


class TestRenderPaginationSuperApprove(unittest.TestCase):

    def _render(self, roles=None, sort_field=None, sort_dir=None):
        captured = {}

        def fake_render(template, context):
            captured.update(context)
            return "ok"

        with patch.object(pagination, "frappe") as frappe_mock, \
                patch.object(pagination, "response"), \
                patch.object(
                    pagination, "get_assigned_sync_lines_filters",
                    return_value={}), \
                patch.object(
                    pagination, "get_assigned_sync_line_names",
                    return_value=[]), \
                patch.object(
                    pagination, "get_paginated_filtered",
                    return_value=[]) as get_paginated, \
                patch.object(
                    pagination, "can_super_approve_current_user",
                    return_value=True), \
                patch.object(
                    pagination, "is_sede_documenteme",
                    return_value=False), \
                patch.object(
                    pagination, "get_sync_backend",
                    return_value="BC"):
            frappe_mock.get_roles.return_value = roles or []
            frappe_mock.session.user = "ruth.torin@mentum.com.co"
            frappe_mock.render_template.side_effect = fake_render
            pagination.render_pagination(
                0, "documenteme_sales_invoices", "qp_SP_DocumentDetail",
                "", "", "creation", '{"name":"SETT0501145"}',
                sort_field=sort_field, sort_dir=sort_dir,
            )
            captured["get_paginated_call"] = get_paginated.call_args

        return captured

    def test_incluye_can_super_approve_en_el_contexto(self):
        self.assertTrue(self._render().get("can_super_approve"))

    def test_administrador_documenteme_puede_asignar_bc(self):
        captured = self._render(roles=["Administrador Documenteme"])
        self.assertTrue(captured.get("can_assign_bc"))

    def test_sin_rol_admin_no_puede_asignar_bc(self):
        captured = self._render(roles=["Administrador Compras Documenteme"])
        self.assertFalse(captured.get("can_assign_bc"))

    def test_can_external_close_con_rol_cierre(self):
        captured = self._render(
            roles=["Cierre Externo Documenteme",
                   "Administrador Sede Documenteme"])
        self.assertTrue(captured.get("can_external_close"))
        self.assertFalse(captured.get("can_revert_rejection"))
        self.assertFalse(captured.get("can_revert_creation"))

    def test_can_external_close_sin_rol_cierre(self):
        captured = self._render(roles=["Administrador Sede Documenteme"])
        self.assertFalse(captured.get("can_external_close"))

    def test_pasa_clausula_de_ordenamiento_validada(self):
        captured = self._render(sort_field="nvpro_ndoc", sort_dir="asc")
        kwargs = captured["get_paginated_call"].kwargs
        self.assertEqual(
            kwargs.get("order_by_clause"), "nvpro_ndoc asc, name asc")

    def test_campo_de_orden_invalido_usa_default(self):
        captured = self._render(sort_field="campo_malo", sort_dir="asc")
        kwargs = captured["get_paginated_call"].kwargs
        self.assertEqual(
            kwargs.get("order_by_clause"), "creation desc, name desc")


class _Row(dict):

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


class TestRenderRowPassesSuperFlag(unittest.TestCase):

    def test_render_row_pasa_can_super_approve_al_enriquecer_y_al_template(self):
        doc = _Row(name="DOC1", nvfac_nume="FAC1", nvfac_esta="PSA")
        captured = {}

        def fake_render(template, context):
            captured.update(context)
            return "html"

        with patch.object(pagination, "frappe") as frappe_mock, \
                patch.object(pagination, "response") as response_mock, \
                patch.object(
                    pagination, "get_assigned_sync_lines_filters",
                    return_value={}), \
                patch.object(
                    pagination, "get_assigned_sync_line_names",
                    return_value=[]), \
                patch.object(
                    pagination, "get_paginated_filtered",
                    return_value=[doc]), \
                patch.object(
                    pagination, "enrich_document_list") as enrich_mock, \
                patch.object(
                    pagination, "can_super_approve_current_user",
                    return_value=True), \
                patch.object(pagination, "is_processing", return_value=False), \
                patch.object(
                    pagination, "can_revert_rejection", return_value=False), \
                patch.object(
                    pagination, "is_sede_documenteme", return_value=False), \
                patch.object(
                    pagination, "can_reassign_documenteme", return_value=False), \
                patch.object(
                    pagination, "can_assign_bc_invoices", return_value=False), \
                patch.object(
                    pagination, "can_see_all_documenteme", return_value=False), \
                patch.object(
                    pagination, "get_sync_backend", return_value="BC"):
            frappe_mock.get_roles.return_value = []
            frappe_mock.session.user = "super@example.com"
            frappe_mock.render_template.side_effect = fake_render
            pagination.render_row("DOC1")
            enrich_mock.assert_called_once_with(
                [doc], "qp_SP_DocumentDetail", can_super_approve=True)
            response_mock.assert_called_once_with(200, "", "html")
        self.assertTrue(captured.get("can_super_approve"))


class TestRenderPaginationPassesSuperFlag(unittest.TestCase):

    def test_render_pagination_pasa_can_super_approve_a_enrich_detail(self):
        doc = _Row(
            name="DOC1", document_sync_line="L1", nvfac_nume="FAC1",
            nvfac_esta="PSA", nvfac_orde="", nvfac_stot=100,
        )

        with patch.object(pagination, "frappe") as frappe_mock, \
                patch.object(pagination, "response"), \
                patch.object(
                    pagination, "get_assigned_sync_lines_filters",
                    return_value={}), \
                patch.object(
                    pagination, "get_assigned_sync_line_names",
                    return_value=[]), \
                patch.object(
                    pagination, "get_paginated_filtered",
                    return_value=[doc]), \
                patch.object(
                    pagination, "enrich_document_detail") as enrich_mock, \
                patch.object(
                    pagination, "can_super_approve_current_user",
                    return_value=True), \
                patch.object(pagination, "is_processing", return_value=False), \
                patch.object(
                    pagination, "can_revert_rejection", return_value=False), \
                patch.object(
                    pagination, "is_sede_documenteme", return_value=False), \
                patch.object(
                    pagination, "can_reassign_documenteme", return_value=False), \
                patch.object(
                    pagination, "can_assign_bc_invoices", return_value=False), \
                patch.object(
                    pagination, "can_see_all_documenteme", return_value=False), \
                patch.object(
                    pagination, "get_sync_backend", return_value="BC"):
            frappe_mock.get_roles.return_value = []
            frappe_mock.session.user = "super@example.com"
            frappe_mock.get_all.return_value = []
            frappe_mock.db.get_value.return_value = None
            frappe_mock.render_template.return_value = "ok"
            pagination.render_pagination(
                0, "documenteme_sales_invoices", "qp_SP_DocumentDetail",
                "", "", "creation", '{"name":"DOC1"}',
            )
            enrich_mock.assert_called_once_with(
                doc, include_products=None, can_super_approve=True)


if __name__ == "__main__":
    unittest.main()
