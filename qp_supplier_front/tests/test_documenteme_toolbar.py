# -*- coding: utf-8 -*-
"""
tests/test_documenteme_toolbar.py
=================================
Structural checks for the documenteme monitor toolbar.
"""
import os
import unittest

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))
TEMPLATE_PATH = os.path.join(
    APP_ROOT, "qp_supplier_front", "www", "monitor", "documenteme",
    "index.html",
)


def _toolbar_html():
    with open(TEMPLATE_PATH, "r") as template:
        content = template.read()
    start = content.index('<div class="dm-toolbar-actions">')
    end = content.index('<div class="dm-sync-progress"', start)
    return content[start:end]


class TestDocumentemeToolbar(unittest.TestCase):
    def setUp(self):
        self.toolbar = _toolbar_html()

    def test_primary_buttons_remain_outside_actions_dropdown(self):
        reject_pos = self.toolbar.index('id="reject-document"')
        approve_pos = self.toolbar.index('id="approve-document"')
        actions_pos = self.toolbar.index('id="actions-document"')
        refresh_pos = self.toolbar.index('id="refresh_filter_list"')
        self.assertLess(reject_pos, approve_pos)
        self.assertLess(approve_pos, actions_pos)
        self.assertLess(actions_pos, refresh_pos)

    def test_revert_button_stays_outside_actions_dropdown(self):
        if 'id="revert-document"' not in self.toolbar:
            self.skipTest("branch without revert action")
        revert_pos = self.toolbar.index('id="revert-document"')
        actions_pos = self.toolbar.index('id="actions-document"')
        self.assertLess(revert_pos, actions_pos)

    def test_actions_dropdown_contains_assign_observations_and_optional_export(self):
        actions_pos = self.toolbar.index('id="actions-document"')
        refresh_pos = self.toolbar.index('id="refresh_filter_list"')
        actions_block = self.toolbar[actions_pos:refresh_pos]
        self.assertIn(">Acciones</button>", actions_block)
        expected = ['id="assign-document"', 'id="observations-document"']
        if 'id="export-document-excel"' in self.toolbar:
            expected.insert(1, 'id="export-document-excel"')
        positions = [actions_block.index(token) for token in expected]
        self.assertEqual(positions, sorted(positions))
        for token in expected:
            match = actions_block.index(token)
            anchor = actions_block.rfind("<", 0, match)
            tag = actions_block[anchor:actions_block.index(">", match) + 1]
            self.assertIn('class="dropdown-item"', tag)

    def test_actions_have_no_standalone_toolbar_button(self):
        for button_id in ("observations-document", "export-document-excel"):
            standalone = (
                '<button type="button" class="btn btn-primary btn-sm rounded" '
                'id="{}"'.format(button_id)
            )
            self.assertNotIn(standalone, self.toolbar)

    def test_batch_observations_modal_se_incluye_una_sola_vez(self):
        with open(TEMPLATE_PATH, "r") as template:
            content = template.read()
        self.assertEqual(
            content.count(
                'templates/modal/batch_observations.html"'
            ),
            1,
        )

    def test_mensajes_bcc_siguen_al_backend_configurado(self):
        with open(TEMPLATE_PATH, "r") as template:
            content = template.read()
        self.assertIn('data-documenteme-backend="{{ documenteme_backend }}"', content)
        self.assertIn(
            'Creada en {{ "GP" if documenteme_backend == "GP" else "BC" }}',
            content,
        )
        js_path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor",
            "documenteme", "index.js",
        )
        with open(js_path, "r") as handler:
            js = handler.read()
        self.assertNotIn(
            "Las facturas creadas en BC no se pueden aprobar", js)
        self.assertNotIn(
            "Las facturas creadas en BC no se pueden rechazar", js)
        self.assertNotIn('"BCC": "Creada en GP"', js)
        self.assertNotIn('"BCC": "Creada en BC"', js)


if __name__ == "__main__":
    unittest.main()
