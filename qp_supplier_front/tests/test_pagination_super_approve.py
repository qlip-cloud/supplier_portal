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


if __name__ == "__main__":
    unittest.main()
