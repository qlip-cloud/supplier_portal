# -*- coding: utf-8 -*-
"""
test_revert_reject.py
=====================
Pruebas del revertir rechazo que no viajo a documenteme:

- Nucleo puro: `uses_cases/documenteme/revert_reject.py`.
- Endpoint: `resources/documenteme/revert_reject.py`.

Casos cubiertos:
- Rechazo directo (check desmarcado) y contado -> reversible.
- Rechazo notificado (secuencia/ueve final/event logs) -> no reversible.
- Otros estados (E/A/PR/BCC/FE) -> no reversible.
- Permisos, motivo obligatorio y persistencia a "E".

Frappe se inyecta como mock (sin base de datos), mismo patron que
`test_finalize_external.py`.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_revert_reject.py -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

_sys_mods_saved = {}
for _module_name in (
    "frappe",
    "frappe.utils",
    "frappe.model",
    "frappe.model.document",
):
    _sys_mods_saved[_module_name] = sys.modules.get(_module_name)
    sys.modules[_module_name] = MagicMock()

# @frappe.whitelist() debe ser decorador identidad para poder invocar el
# endpoint directamente desde el test.
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
# parse_json real para el mock de frappe (si no, devuelve un MagicMock).
sys.modules["frappe"].parse_json = (
    lambda value: json.loads(value) if isinstance(value, str) else value
)
sys.modules.setdefault("requests", MagicMock())

from qp_supplier_front.uses_cases.documenteme.revert_reject import (  # noqa: E402
    build_revert_fields,
    can_revert_rejection,
    revert_skip_reason,
)
from qp_supplier_front.resources.documenteme import revert_reject as resource  # noqa: E402

frappe = sys.modules["frappe"]


class TestPureCore(unittest.TestCase):

    def test_rechazo_directo_es_reversible(self):
        # Check desmarcado: R directo, sin secuencia, sin ueve final.
        self.assertTrue(can_revert_rejection("R", "", None, 1, False))

    def test_rechazo_contado_es_reversible(self):
        # El contado comparte la firma del rechazo directo (sin eventos).
        self.assertTrue(can_revert_rejection("R", "", "", 1, False))

    def test_rechazo_notificado_por_secuencia_no_es_reversible(self):
        self.assertFalse(can_revert_rejection("R", "", "R", 1, False))

    def test_rechazo_notificado_por_ueve_final_no_es_reversible(self):
        for code in ("031", "033"):
            self.assertFalse(can_revert_rejection("R", code, "", 1, False))

    def test_rechazo_con_event_logs_no_es_reversible(self):
        self.assertFalse(can_revert_rejection("R", "", "", 1, True))

    def test_rechazo_no_completado_no_es_reversible(self):
        self.assertFalse(can_revert_rejection("R", "", "", 0, False))

    def test_estados_no_rechazados_no_son_reversibles(self):
        for state in ("E", "V", "A", "PR", "BCC", "PA", "FE", "", None):
            self.assertFalse(
                can_revert_rejection(state, "", "", 1, False), state
            )

    def test_skip_reason_por_caso(self):
        self.assertEqual(
            revert_skip_reason("R", "", None, 1, False), ""
        )
        self.assertIn(
            "no esta rechazada", revert_skip_reason("E", "", None, 0, False)
        )
        self.assertIn(
            "en proceso", revert_skip_reason("R", "", "R", 0, False)
        )
        self.assertIn(
            "notificado", revert_skip_reason("R", "031", "R", 1, False)
        )
        self.assertIn(
            "notificado", revert_skip_reason("R", "", None, 1, True)
        )

    def test_build_revert_fields(self):
        fields = build_revert_fields()
        self.assertEqual(fields["nvfac_esta"], "E")
        self.assertEqual(fields["qp_is_event_completed"], 0)
        self.assertIsNone(fields["qp_reject_orig_state"])
        self.assertEqual(fields["qp_reject_is_invoice_error"], 0)
        self.assertIsNone(fields["qp_event_sequence"])
        self.assertIsNone(fields["qp_event_pending_code"])
        self.assertIsNone(fields["qp_event_next_at"])
        self.assertEqual(fields["qp_event_attempts"], 0)


class _FakeDoc(object):

    def __init__(self, state="R", ueve="", event_sequence=None,
                 is_event_completed=1, name="D1", nume="F1"):
        self.doctype = "qp_SP_DocumentDetail"
        self.name = name
        self.nvfac_esta = state
        self.nvfac_nume = nume
        self.nvfac_ueve = ueve
        self.qp_event_sequence = event_sequence
        self.qp_event_pending_code = None
        self.qp_event_next_at = None
        self.qp_event_attempts = 0
        self.qp_is_event_completed = is_event_completed
        self.qp_reject_orig_state = "E"
        self.qp_reject_is_invoice_error = 0
        self.saved = False

    def get(self, key, default=None):
        return getattr(self, key, default)

    def save(self):
        self.saved = True


class TestRevertResource(unittest.TestCase):

    def setUp(self):
        frappe.reset_mock()
        # reset_mock no limpia side_effect en todas las versiones: el test de
        # error lo deja seteado y contaminaria los siguientes.
        frappe.get_doc.side_effect = None
        frappe.session.user = "admin@x.com"
        frappe.get_roles.return_value = ["Administrador Documenteme"]
        frappe.db.exists.return_value = None

    def _patched(self):
        return (
            patch.object(resource, "response"),
            patch.object(resource, "RealTimelineAdapter"),
        )

    def test_revierte_rechazo_directo_a_e(self):
        doc = _FakeDoc()
        frappe.get_doc.return_value = doc
        r1, r2 = self._patched()
        with r1 as response, r2 as timeline:
            resource.revert_reject("D1", "se reprocesa")
        self.assertEqual(doc.nvfac_esta, "E")
        self.assertEqual(doc.qp_is_event_completed, 0)
        self.assertIsNone(doc.qp_reject_orig_state)
        self.assertIsNone(doc.qp_event_sequence)
        self.assertTrue(doc.saved)
        timeline.return_value.add_assignment.assert_called_once()
        self.assertEqual(response.call_args[0][0], 200)

    def test_exige_motivo(self):
        doc = _FakeDoc()
        frappe.get_doc.return_value = doc
        with patch.object(resource, "response") as response:
            resource.revert_reject("D1", "   ")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(doc.saved)

    def test_bloquea_rechazo_notificado_por_ueve(self):
        doc = _FakeDoc(ueve="031")
        frappe.get_doc.return_value = doc
        with patch.object(resource, "response") as response:
            resource.revert_reject("D1", "motivo")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(doc.saved)

    def test_bloquea_rechazo_notificado_por_secuencia(self):
        doc = _FakeDoc(event_sequence="R")
        frappe.get_doc.return_value = doc
        with patch.object(resource, "response") as response:
            resource.revert_reject("D1", "motivo")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(doc.saved)

    def test_bloquea_si_hay_event_logs(self):
        doc = _FakeDoc()
        frappe.get_doc.return_value = doc
        frappe.db.exists.return_value = "LOG1"
        with patch.object(resource, "response") as response:
            resource.revert_reject("D1", "motivo")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(doc.saved)

    def test_permite_administrator_y_admin_documenteme(self):
        for roles in (["Administrator"], ["Administrador Documenteme"]):
            frappe.get_roles.return_value = roles
            doc = _FakeDoc()
            frappe.get_doc.return_value = doc
            r1, r2 = self._patched()
            with r1 as response, r2:
                resource.revert_reject("D1", "motivo")
            self.assertEqual(response.call_args[0][0], 200, roles)

    def test_rechaza_sede_y_compras(self):
        for roles in (
            ["Administrador Sede Documenteme"],
            ["Administrador Compras Documenteme"],
        ):
            frappe.get_roles.return_value = roles
            with patch.object(resource, "response") as response:
                resource.revert_reject("D1", "motivo")
            self.assertEqual(response.call_args[0][0], 403, roles)

    def test_revierte_lote_de_dos(self):
        docs = {
            "D1": _FakeDoc(name="D1", nume="F1"),
            "D2": _FakeDoc(name="D2", nume="F2"),
        }
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        r1, r2 = self._patched()
        with r1 as response, r2 as timeline:
            resource.revert_reject(json.dumps(["D1", "D2"]), "lote")
        self.assertEqual(docs["D1"].nvfac_esta, "E")
        self.assertEqual(docs["D2"].nvfac_esta, "E")
        data = response.call_args[0][2]
        self.assertEqual(len(data["reverted"]), 2)
        self.assertEqual(data["skipped"], [])
        self.assertEqual(timeline.return_value.add_assignment.call_count, 2)
        self.assertEqual(response.call_args[0][0], 200)

    def test_lote_omite_las_no_reversibles(self):
        docs = {
            "D1": _FakeDoc(name="D1", nume="F1"),
            "D2": _FakeDoc(name="D2", nume="F2", ueve="031"),
        }
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        r1, r2 = self._patched()
        with r1 as response, r2:
            resource.revert_reject(json.dumps(["D1", "D2"]), "lote")
        self.assertEqual(docs["D1"].nvfac_esta, "E")
        self.assertEqual(docs["D2"].nvfac_esta, "R")
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], ["D1"])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["nvfac_nume"], "F2")
        self.assertEqual(response.call_args[0][0], 200)

    def test_lote_sin_reversibles_responde_400(self):
        docs = {
            "D1": _FakeDoc(name="D1", nume="F1", ueve="031"),
            "D2": _FakeDoc(name="D2", nume="F2", state="E", is_event_completed=0),
        }
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        with patch.object(resource, "response") as response:
            resource.revert_reject(json.dumps(["D1", "D2"]), "lote")
        self.assertEqual(response.call_args[0][0], 400)
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], [])
        self.assertEqual(len(data["skipped"]), 2)

    def test_validate_parte_reversibles(self):
        docs = {
            "D1": _FakeDoc(name="D1", nume="F1"),
            "D2": _FakeDoc(name="D2", nume="F2", ueve="031"),
        }
        frappe.get_doc.side_effect = lambda doctype, name: docs[name]
        with patch.object(resource, "response") as response:
            resource.validate(json.dumps(["D1", "D2"]))
        data = response.call_args[0][2]
        self.assertEqual([item["name"] for item in data["revertible"]], ["D1"])
        self.assertEqual([item["name"] for item in data["skipped"]], ["D2"])
        self.assertEqual(response.call_args[0][0], 200)

    def test_validate_sin_seleccion_responde_400(self):
        with patch.object(resource, "response") as response:
            resource.validate("")
        self.assertEqual(response.call_args[0][0], 400)

    def test_error_controlado_hace_rollback(self):
        frappe.get_doc.side_effect = Exception("boom")
        with patch.object(resource, "response") as response:
            resource.revert_reject("D1", "motivo")
        self.assertEqual(response.call_args[0][0], 500)
        frappe.db.rollback.assert_called_once()


if __name__ == "__main__":
    unittest.main()
