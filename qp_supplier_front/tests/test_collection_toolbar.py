# -*- coding: utf-8 -*-
"""
tests/test_collection_toolbar.py
================================
Structural checks for the collection monitor toolbar (parity with
test_documenteme_toolbar).
"""
import os
import unittest

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))
TEMPLATE_PATH = os.path.join(
    APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
    "index.html",
)


def _toolbar_html():
    with open(TEMPLATE_PATH, "r") as template:
        content = template.read()
    start = content.index('<div class="dm-toolbar-actions">')
    end = content.index("</div>\n            </div>\n        </div>", start)
    return content[start:end]


class TestCollectionToolbar(unittest.TestCase):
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

    def test_actions_dropdown_contains_assign_observations_and_optional_export(self):
        actions_pos = self.toolbar.index('id="actions-document"')
        refresh_pos = self.toolbar.index('id="refresh_filter_list"')
        actions_block = self.toolbar[actions_pos:refresh_pos]
        self.assertIn(">Acciones</button>", actions_block)
        self.assertIn('data-toggle="dropdown"', actions_block)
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
        for button_id in (
            "assign-document", "observations-document",
            "export-document-excel",
        ):
            standalone = (
                '<button type="button" class="btn btn-primary btn-sm rounded" '
                'id="{}"'.format(button_id)
            )
            self.assertNotIn(standalone, self.toolbar)


if __name__ == "__main__":
    unittest.main()
