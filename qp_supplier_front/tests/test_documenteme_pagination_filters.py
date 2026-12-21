# -*- coding: utf-8 -*-
"""Regresion: render_pagination sanea filtros solo para documenteme."""
import sys
import unittest
from unittest.mock import MagicMock, patch

_frappe_mock = MagicMock()
_frappe_mock.whitelist.side_effect = lambda *args, **kwargs: (lambda fn: fn)
sys.modules["frappe"] = _frappe_mock

from qp_supplier_front.resources.utils import pagination  # noqa: E402


class TestRenderPaginationFilters(unittest.TestCase):

    def _render(self, doctype, filters):
        captured = {}

        def fake_get_paginated(*args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return []

        with patch.object(pagination, "frappe") as frappe_mock, \
                patch.object(pagination, "response") as response_mock, \
                patch.object(
                    pagination, "get_assigned_sync_lines_filters",
                    side_effect=lambda roles, user, fn, flt: dict(
                        flt or {}, document_sync_line=["in", ["L1"]])), \
                patch.object(
                    pagination, "get_assigned_sync_line_names",
                    return_value=["L1"]), \
                patch.object(
                    pagination, "get_paginated_filtered",
                    side_effect=fake_get_paginated), \
                patch.object(
                    pagination, "get_paginated",
                    side_effect=fake_get_paginated), \
                patch.object(
                    pagination, "can_super_approve_current_user",
                    return_value=False), \
                patch.object(
                    pagination, "is_sede_documenteme",
                    return_value=False), \
                patch.object(
                    pagination, "get_sync_backend",
                    return_value="BC"):
            frappe_mock.get_roles.return_value = ["Administrador Documenteme"]
            frappe_mock.session.user = "u@x.com"
            frappe_mock.render_template.return_value = "ok"
            pagination.render_pagination(
                0, "documenteme_sales_invoices", doctype, "", "", "creation",
                filters,
            )

        return captured, response_mock

    def test_documenteme_descarta_claves_y_operadores_no_permitidos(self):
        captured, _ = self._render(
            "qp_SP_DocumentDetail",
            '{"nvpro_ndoc":["like","900%"],'
            '"document_sync_line":["like","X%"],'
            '"nvfac_esta":["not in",["A"]]}',
        )
        filters = captured["args"][3]
        self.assertEqual(
            filters,
            {"nvpro_ndoc": ["like", "900%"],
             "document_sync_line": ["in", ["L1"]]},
        )

    def test_otro_doctype_conserva_sus_filtros(self):
        captured, _ = self._render(
            "qp_SP_PurchaseInvoice",
            '{"qp_sync_flow":["like","COLLECTION%"],'
            '"name":["in",["A"]]}',
        )
        filters = captured["args"][4]
        self.assertEqual(
            filters,
            {"qp_sync_flow": ["like", "COLLECTION%"],
             "name": ["in", ["A"]]},
        )

    def test_json_invalido_responde_400(self):
        captured, response_mock = self._render(
            "qp_SP_DocumentDetail", "{bad json")
        response_mock.assert_called_once()
        self.assertEqual(response_mock.call_args[0][0], 400)


class _Doc(dict):
    def __getattr__(self, name):
        return self.get(name)


class TestRenderPaginationSupplierFlag(unittest.TestCase):

    def test_enriquece_proveedor_no_registrado_antes_de_renderizar(self):
        doc = _Doc(
            name="9001:F1", nvpro_ndoc="9001", nvpro_nomb="Proveedor X",
            nvfac_esta="E", document_sync_line="9001:F1",
        )
        seen = []

        def fake_mark(docs):
            seen.extend(docs)
            for item in docs:
                item["supplier_not_registered"] = True
            return docs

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
                    pagination, "enrich_supplier_registration",
                    side_effect=fake_mark), \
                patch.object(
                    pagination, "enrich_document_detail"), \
                patch.object(
                    pagination, "can_super_approve_current_user",
                    return_value=False), \
                patch.object(
                    pagination, "is_sede_documenteme",
                    return_value=False), \
                patch.object(
                    pagination, "get_sync_backend",
                    return_value="GP"):
            frappe_mock.get_roles.return_value = ["Administrador Documenteme"]
            frappe_mock.session.user = "u@x.com"
            frappe_mock.get_all.return_value = []
            frappe_mock.db.get_value.return_value = None
            frappe_mock.render_template.return_value = "ok"
            pagination.render_pagination(
                0, "documenteme_sales_invoices", "qp_SP_DocumentDetail",
                "", "", "creation", "{}",
            )
            context = frappe_mock.render_template.call_args[0][1]

        self.assertEqual(seen, [doc])
        self.assertTrue(
            context["documenteme_sales_invoices"][0]
            ["supplier_not_registered"]
        )


if __name__ == "__main__":
    unittest.main()
