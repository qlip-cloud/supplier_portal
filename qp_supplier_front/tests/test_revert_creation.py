# -*- coding: utf-8 -*-
"""
test_revert_creation.py
=======================
Pruebas de la reversion de una factura creada en BC (BCC -> E) desde la vista
documenteme:

- Nucleo puro: `uses_cases/documenteme/revert_creation.py`.
- Endpoint: `resources/documenteme/revert_creation.py`.

Casos cubiertos:
- Clasificacion local (sin PI/PIBC) vs requires_bc (con PI o PIBC).
- Solo BCC es revertible.
- Reversion local: campos a E, limpieza de eventos, historial con motivo.
- Reversion creada por nosotros: desvincula y queda solo manual; el aviso
  a BC es un placeholder que solo retorna (pendiente) y el flujo continua.
- Permisos y motivo obligatorio.

Frappe se inyecta como mock (sin base de datos), mismo patron que
`test_revert_reject.py`.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_revert_creation.py -v
"""
import json
import os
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

# @frappe.whitelist() debe ser decorador identidad para invocar el endpoint.
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
# parse_json real para el mock de frappe (si no, devuelve un MagicMock).
sys.modules["frappe"].parse_json = (
    lambda value: json.loads(value) if isinstance(value, str) else value
)
sys.modules.setdefault("requests", MagicMock())

from qp_supplier_front.uses_cases.documenteme.revert_creation import (  # noqa: E402
    BC_PENDING_MESSAGE,
    MODE_LOCAL,
    MODE_REQUIRES_BC,
    build_blocked_bc_reason,
    build_created_history_message,
    build_created_unlink_plan,
    build_history_message,
    build_local_revert_fields,
    can_force_revert,
    can_offer_revert,
    classify_revert,
    is_manual_only,
    requires_force,
    reversal_outcome,
    revert_skip_reason,
)
from qp_supplier_front.infrastructure.adapters import bc_reversal_adapter as adapter  # noqa: E402
from qp_supplier_front.resources.documenteme import revert_creation as resource  # noqa: E402

frappe = sys.modules["frappe"]


class TestPureCore(unittest.TestCase):

    def test_solo_bcc_es_revertible(self):
        self.assertTrue(can_offer_revert("BCC"))
        for state in ("E", "V", "A", "R", "PA", "PR", "FE", "", None):
            self.assertFalse(can_offer_revert(state), state)

    def test_skip_reason(self):
        self.assertEqual(revert_skip_reason("BCC"), "")
        self.assertIn("no esta creada", revert_skip_reason("E"))
        self.assertIn("no esta creada", revert_skip_reason(None))

    def test_clasificacion(self):
        self.assertEqual(classify_revert(False), MODE_LOCAL)
        self.assertEqual(classify_revert(True), MODE_REQUIRES_BC)

    def test_local_revert_fields(self):
        fields = build_local_revert_fields()
        self.assertEqual(fields["nvfac_esta"], "E")
        self.assertEqual(fields["qp_is_event_completed"], 0)
        self.assertIsNone(fields["qp_event_sequence"])
        self.assertIsNone(fields["qp_event_pending_code"])
        self.assertIsNone(fields["qp_event_next_at"])
        self.assertEqual(fields["qp_event_attempts"], 0)
        self.assertEqual(fields["qp_reverted_manual_only"], 1)

    def test_is_manual_only(self):
        self.assertTrue(is_manual_only({"qp_reverted_manual_only": 1}))
        self.assertTrue(is_manual_only({"qp_reverted_manual_only": True}))
        self.assertFalse(is_manual_only({"qp_reverted_manual_only": 0}))
        self.assertFalse(is_manual_only({"qp_reverted_manual_only": "0"}))
        self.assertFalse(is_manual_only({}))
        self.assertFalse(is_manual_only(None))
        self.assertFalse(is_manual_only("no-dict"))

    def test_mensajes_de_historial(self):
        self.assertIn("Motivo: se reprocesa", build_history_message("se reprocesa"))
        message = build_created_history_message("0045130", "reversion BC")
        self.assertIn("0045130", message)
        self.assertIn("Motivo: reversion BC", message)
        self.assertIn("pendiente", message)
        notified = build_created_history_message(
            "0045130", "reversion BC", bc_notified=True
        )
        self.assertIn("notificado", notified)
        forced = build_created_history_message(
            "0045130", "reversion BC", bc_forced=True
        )
        self.assertIn("forzado por Administrator", forced)

    def test_skip_reason_backend_gp(self):
        self.assertIn("creada en GP", revert_skip_reason("E", backend="GP"))
        self.assertNotIn("BC", revert_skip_reason("E", backend="GP"))

    def test_mensajes_de_historial_gp_no_nombran_bc(self):
        message = build_created_history_message(
            "0001", "reversion GP", backend="GP")
        self.assertIn("Creada en GP", message)
        self.assertIn("documento GP 0001", message)
        self.assertNotIn("BC", message)
        local = build_history_message("reversion GP", backend="GP")
        self.assertIn("Creada en GP", local)
        self.assertNotIn("BC", local)

    def test_gate_resultado_bc(self):
        self.assertEqual(
            reversal_outcome({"outcome": "deleted"}), "deleted"
        )
        self.assertEqual(
            reversal_outcome({"outcome": "not_found"}), "not_found"
        )
        self.assertEqual(reversal_outcome({"outcome": "error"}), "error")
        self.assertEqual(reversal_outcome({"outcome": "skipped"}), "skipped")
        self.assertEqual(reversal_outcome(None), "skipped")
        self.assertEqual(reversal_outcome(True), "deleted")
        self.assertEqual(reversal_outcome(False), "error")
        self.assertEqual(reversal_outcome({"outcome": "raro"}), "error")
        self.assertEqual(reversal_outcome({}), "error")
        self.assertTrue(requires_force("not_found"))
        self.assertTrue(requires_force("error"))
        self.assertFalse(requires_force("deleted"))
        self.assertFalse(requires_force("skipped"))
        self.assertTrue(can_force_revert(["Administrator"]))
        self.assertFalse(can_force_revert(["Administrador Documenteme"]))
        self.assertFalse(can_force_revert([]))
        not_found = build_blocked_bc_reason({
            "outcome": "not_found", "status_code": 404, "no": "0026033",
        })
        self.assertIn("0026033", not_found)
        self.assertIn("no existe", not_found)
        self.assertIn("Administrator", not_found)
        error = build_blocked_bc_reason({
            "outcome": "error", "status_code": 500, "no": "0041334",
            "detail": "boom",
        })
        self.assertIn("0041334", error)
        self.assertIn("500", error)
        self.assertIn("Administrator", error)

    def test_plan_de_desvinculacion(self):
        plan = build_created_unlink_plan("0045130", True, ["0045130"])
        self.assertEqual(plan["old_bc_number"], "0045130")
        self.assertTrue(plan["unlink_invoice"])
        self.assertEqual(plan["unlink_pibc"], ["0045130"])


class _FakeDoc(object):

    def __init__(self, state="BCC", name="D1", nume="FVEC1"):
        self.doctype = "qp_SP_DocumentDetail"
        self.name = name
        self.nvfac_esta = state
        self.nvfac_nume = nume
        self.document_sync_line = nume
        self.qp_event_sequence = "A"
        self.qp_event_pending_code = "030"
        self.qp_event_next_at = "2026-01-01 00:00:00"
        self.qp_event_attempts = 3
        self.qp_is_event_completed = 1
        self.saved = False

    def get(self, key, default=None):
        return getattr(self, key, default)

    def save(self):
        self.saved = True


class TestRevertCreationResource(unittest.TestCase):

    def setUp(self):
        frappe.reset_mock()
        frappe.get_doc.side_effect = None
        frappe.session.user = "admin@x.com"
        frappe.get_roles.return_value = ["Administrador Documenteme"]
        # reset_mock no limpia side_effect/return_value de los mocks anidados.
        frappe.db.exists.side_effect = None
        frappe.db.exists.return_value = None
        frappe.db.get_value.return_value = None
        frappe.get_all.return_value = []
        self.doc = _FakeDoc()
        frappe.get_doc.return_value = self.doc

    def _patched(self):
        return (
            patch.object(resource, "response"),
            patch.object(resource, "RealTimelineAdapter"),
            patch.object(resource, "clear_document_assignment"),
        )

    def test_has_creation_usa_get_value_para_el_filtro(self):
        # Regresión: en esta version de Frappe `db.exists(doctype, dict)` no
        # acepta filtros y falla con "'dict' object has no attribute 'strip'".
        def _exists(dt, dn=None, cache=False):
            if isinstance(dn, dict):
                raise AttributeError("'dict' object has no attribute 'strip'")
            return None

        frappe.db.exists.side_effect = _exists
        frappe.db.get_value.return_value = "PIBC1"
        self.assertTrue(resource._has_creation("D1"))
        frappe.db.get_value.return_value = None
        self.assertFalse(resource._has_creation("D1"))

    def test_preview_local(self):
        with patch.object(resource, "response") as response:
            resource.preview("D1")
        self.assertEqual(response.call_args[0][0], 200)
        self.assertEqual(response.call_args[0][2]["mode"], MODE_LOCAL)

    def test_preview_requiere_bc(self):
        frappe.db.exists.return_value = "PI1"
        with patch.object(resource, "response") as response:
            resource.preview("D1")
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(data["mode"], MODE_REQUIRES_BC)
        self.assertEqual(data["message"], BC_PENDING_MESSAGE)

    def test_revierte_local_a_e(self):
        r1, r2, r3 = self._patched()
        with r1 as response, r2 as timeline, r3 as clear:
            resource.revert_creation("D1", "se reprocesa")
        self.assertEqual(self.doc.nvfac_esta, "E")
        self.assertEqual(self.doc.qp_is_event_completed, 0)
        self.assertIsNone(self.doc.qp_event_sequence)
        self.assertIsNone(self.doc.qp_event_next_at)
        self.assertTrue(self.doc.saved)
        timeline.return_value.add_assignment.assert_called_once()
        clear.assert_called_once()
        self.assertEqual(response.call_args[0][0], 200)
        self.assertTrue(response.call_args[0][2]["performed"])

    def test_requires_bc_sin_servicio_revierte_local(self):
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink", return_value="0045130") as unlink, \
                r1 as response, r2 as timeline, r3:
            # El notificador placeholder solo retorna: el proceso continua.
            resolve.return_value = {
                "reversal_notifier_fn": lambda doc, motive: None
            }
            resource.revert_creation("D1", "motivo")
        unlink.assert_called_once()
        self.assertTrue(self.doc.saved)
        self.assertEqual(self.doc.nvfac_esta, "E")
        self.assertEqual(self.doc.qp_reverted_manual_only, 1)
        timeline.return_value.add_assignment.assert_called_once()
        self.assertEqual(response.call_args[0][0], 200)
        self.assertTrue(response.call_args[0][2]["performed"])
        self.assertNotIn("bc_notified", response.call_args[0][2])

    def test_requires_bc_notificado_queda_en_historial(self):
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink",
                             return_value="0045130"), \
                r1, r2 as timeline, r3:
            resolve.return_value = {
                "reversal_notifier_fn": lambda doc, motive: {
                    "outcome": "deleted", "status_code": 204, "no": "0045130"
                }
            }
            resource.revert_creation("D1", "motivo")
        message = timeline.return_value.add_assignment.call_args[0][1]
        self.assertIn("Aviso a BC: notificado", message)

    def test_requires_bc_error_bloquea_reversion(self):
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink") as unlink, \
                r1 as response, r2 as timeline, r3:
            resolve.return_value = {
                "reversal_notifier_fn": lambda doc, motive: {
                    "outcome": "error", "status_code": 500, "no": "0045130",
                    "detail": "boom",
                }
            }
            resource.revert_creation("D1", "motivo")
        unlink.assert_not_called()
        self.assertFalse(self.doc.saved)
        timeline.return_value.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)
        self.assertIn("Administrator", response.call_args[0][1])

    def test_requires_bc_error_con_forzar_admin_revierte(self):
        frappe.get_roles.return_value = ["Administrator"]
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink",
                             return_value="0045130"), \
                r1 as response, r2 as timeline, r3:
            resolve.return_value = {
                "reversal_notifier_fn": lambda doc, motive: {
                    "outcome": "error", "status_code": 500, "no": "0045130",
                    "detail": "boom",
                }
            }
            resource.revert_creation("D1", "motivo", force="1")
        self.assertTrue(self.doc.saved)
        self.assertEqual(response.call_args[0][0], 200)
        message = timeline.return_value.add_assignment.call_args[0][1]
        self.assertIn("forzado por Administrator", message)

    def test_404_sin_forzar_bloquea_reversion(self):
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink") as unlink, \
                r1 as response, r2 as timeline, r3:
            resolve.return_value = {
                "reversal_notifier_fn": lambda doc, motive: {
                    "outcome": "not_found", "status_code": 404,
                    "no": "0026033",
                }
            }
            resource.revert_creation("D1", "motivo")
        unlink.assert_not_called()
        self.assertFalse(self.doc.saved)
        timeline.return_value.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)
        self.assertIn("no existe", response.call_args[0][1])
        self.assertIn("Administrator", response.call_args[0][1])

    def test_administrador_documenteme_no_puede_forzar(self):
        frappe.get_roles.return_value = ["Administrador Documenteme"]
        notifier = MagicMock()
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "response") as response:
            resolve.return_value = {"reversal_notifier_fn": notifier}
            resource.revert_creation("D1", "motivo", force="1")
        self.assertEqual(response.call_args[0][0], 403)
        self.assertFalse(notifier.called)
        self.assertFalse(self.doc.saved)

    def test_apply_created_unlink_desvincula_sin_borrar(self):
        self.doc = _FakeDoc()
        frappe.db.exists.side_effect = [True]
        frappe.db.get_value.return_value = "0045130"
        frappe.get_all.return_value = ["0045130"]
        with patch.object(
                resource, "claimed_receipt_names", return_value=["R1"]
        ) as claimed, patch.object(resource, "release_receipts") as release, \
                patch.object(
                    resource, "release_invoice_consumptions"
                ) as release_consumptions:
            old_number = resource._apply_created_unlink(self.doc)
        self.assertEqual(old_number, "0045130")
        claimed.assert_called_once()
        release.assert_called_once()
        release_consumptions.assert_called_once_with(
            self.doc, frappe_module=frappe
        )
        frappe.db.set_value.assert_any_call(
            "qp_SP_PurchaseInvoice",
            "D1",
            {"invoice_id": None, "confirmation_id": None},
        )
        frappe.db.set_value.assert_any_call(
            "qp_SP_PurchaseInvoiceBC",
            "0045130",
            "purchase_invoice",
            None,
        )

    def test_requires_bc_sin_notificador_inyectado_revierte_local(self):
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        with patch.object(resource.runtime, "resolve") as resolve, \
                r1 as response, r2, r3:
            resolve.return_value = {}
            resource.revert_creation("D1", "motivo")
        self.assertTrue(self.doc.saved)
        self.assertEqual(self.doc.nvfac_esta, "E")
        self.assertEqual(response.call_args[0][0], 200)
        self.assertTrue(response.call_args[0][2]["performed"])

    def test_exige_motivo(self):
        with patch.object(resource, "response") as response:
            resource.revert_creation("D1", "   ")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(self.doc.saved)

    def test_bloquea_estado_no_bcc(self):
        self.doc.nvfac_esta = "E"
        with patch.object(resource, "response") as response:
            resource.revert_creation("D1", "motivo")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(self.doc.saved)

    def test_permite_administrator_y_admin_documenteme(self):
        for roles in (["Administrator"], ["Administrador Documenteme"]):
            frappe.get_roles.return_value = roles
            self.doc = _FakeDoc()
            frappe.get_doc.return_value = self.doc
            r1, r2, r3 = self._patched()
            with r1 as response, r2, r3:
                resource.revert_creation("D1", "motivo")
            self.assertEqual(response.call_args[0][0], 200, roles)
            self.assertTrue(self.doc.saved, roles)

    def test_rechaza_sede_y_compras(self):
        for roles in (
            ["Administrador Sede Documenteme"],
            ["Administrador Compras Documenteme"],
        ):
            frappe.get_roles.return_value = roles
            with patch.object(resource, "response") as response:
                resource.revert_creation("D1", "motivo")
            self.assertEqual(response.call_args[0][0], 403, roles)
        self.assertFalse(self.doc.saved)

    # ------------------------------------------------------------------
    # Reversion por lote (dropdown "Revertir" -> "Creadas")
    # ------------------------------------------------------------------

    def _docs_by_name(self, docs):
        frappe.get_doc.side_effect = (
            lambda doctype, name=None: docs[name]
        )

    def test_validate_parte_revertibles(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(state="E", name="D2"),
        }
        self._docs_by_name(docs)
        with patch.object(resource, "response") as response:
            resource.validate('["D1", "D2"]')
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(
            [item["name"] for item in data["revertible"]], ["D1"]
        )
        self.assertEqual(
            [item["name"] for item in data["skipped"]], ["D2"]
        )
        self.assertFalse(data["bc_pending"])

    def test_validate_marca_bc_pending(self):
        frappe.db.exists.return_value = "PI1"
        self._docs_by_name({"D1": _FakeDoc(name="D1")})
        with patch.object(resource, "response") as response:
            resource.validate('["D1"]')
        data = response.call_args[0][2]
        self.assertTrue(data["bc_pending"])
        self.assertEqual(
            data["revertible"][0]["mode"], MODE_REQUIRES_BC
        )
        self.assertEqual(data["message"], BC_PENDING_MESSAGE)

    def test_validate_sin_seleccion_responde_400(self):
        with patch.object(resource, "response") as response:
            resource.validate()
        self.assertEqual(response.call_args[0][0], 400)

    def test_revierte_lote_de_dos(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(name="D2"),
        }
        self._docs_by_name(docs)
        r1, r2, r3 = self._patched()
        with r1 as response, r2 as timeline, r3:
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="lote"
            )
        self.assertTrue(docs["D1"].saved)
        self.assertTrue(docs["D2"].saved)
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(sorted(data["reverted"]), ["D1", "D2"])
        self.assertEqual(data["skipped"], [])
        self.assertEqual(
            timeline.return_value.add_assignment.call_count, 2
        )

    def test_lote_omite_las_no_revertibles(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(state="E", name="D2"),
        }
        self._docs_by_name(docs)
        r1, r2, r3 = self._patched()
        with r1 as response, r2, r3:
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="lote"
            )
        self.assertTrue(docs["D1"].saved)
        self.assertFalse(docs["D2"].saved)
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], ["D1"])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["name"], "D2")

    def test_lote_sin_reversibles_responde_400(self):
        docs = {"D1": _FakeDoc(state="E", name="D1")}
        self._docs_by_name(docs)
        r1, r2, r3 = self._patched()
        with r1 as response, r2, r3:
            resource.revert_creation(
                doc_names='["D1"]', motive="lote"
            )
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(docs["D1"].saved)
        data = response.call_args[0][2]
        self.assertEqual(data["performed"], False)

    def test_lote_requires_bc_desvincula_y_continua(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(name="D2"),
        }
        self._docs_by_name(docs)
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        notifier = MagicMock(
            return_value={"outcome": "deleted", "status_code": 204}
        )
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(
                    resource,
                    "_apply_created_unlink",
                    return_value="0045130",
                ) as unlink, r1 as response, r2, r3:
            resolve.return_value = {"reversal_notifier_fn": notifier}
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="lote"
            )
        self.assertEqual(unlink.call_count, 2)
        self.assertEqual(notifier.call_count, 2)
        self.assertTrue(docs["D1"].saved)
        self.assertTrue(docs["D2"].saved)
        data = response.call_args[0][2]
        self.assertEqual(data["modes"]["D1"], MODE_REQUIRES_BC)
        self.assertEqual(response.call_args[0][0], 200)

    def test_lote_bc_error_omite_la_bloqueada_y_revierte_la_otra(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(name="D2"),
        }
        self._docs_by_name(docs)
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        notifier = MagicMock(side_effect=[
            {"outcome": "deleted", "status_code": 204},
            {"outcome": "error", "status_code": 500, "no": "0045130"},
        ])
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(
                    resource,
                    "_apply_created_unlink",
                    return_value="0045130",
                ) as unlink, r1 as response, r2, r3:
            resolve.return_value = {"reversal_notifier_fn": notifier}
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="lote"
            )
        self.assertEqual(unlink.call_count, 1)
        self.assertTrue(docs["D1"].saved)
        self.assertFalse(docs["D2"].saved)
        self.assertEqual(response.call_args[0][0], 200)
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], ["D1"])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertEqual(data["skipped"][0]["name"], "D2")
        self.assertIn("Administrator", data["skipped"][0]["reason"])

    def test_lote_bc_todos_bloqueados_respuesta_400(self):
        docs = {
            "D1": _FakeDoc(name="D1"),
            "D2": _FakeDoc(name="D2"),
        }
        self._docs_by_name(docs)
        frappe.db.exists.return_value = "PI1"
        r1, r2, r3 = self._patched()
        notifier = MagicMock(return_value={
            "outcome": "error", "status_code": 500, "no": "0045130",
            "detail": "boom",
        })
        with patch.object(resource.runtime, "resolve") as resolve, \
                patch.object(resource, "_apply_created_unlink") as unlink, \
                r1 as response, r2 as timeline, r3:
            resolve.return_value = {"reversal_notifier_fn": notifier}
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="lote"
            )
        unlink.assert_not_called()
        self.assertFalse(docs["D1"].saved)
        self.assertFalse(docs["D2"].saved)
        timeline.return_value.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], [])
        self.assertEqual(len(data["skipped"]), 2)

    def test_lote_permiso_403(self):
        frappe.get_roles.return_value = ["Administrador Sede Documenteme"]
        with patch.object(resource, "response") as response:
            resource.revert_creation(doc_names='["D1"]', motive="m")
        self.assertEqual(response.call_args[0][0], 403)
        self.assertFalse(self.doc.saved)

    def test_validate_permiso_403(self):
        frappe.get_roles.return_value = ["Administrador Compras Documenteme"]
        with patch.object(resource, "response") as response:
            resource.validate('["D1"]')
        self.assertEqual(response.call_args[0][0], 403)

    def test_lote_motivo_obligatorio(self):
        with patch.object(resource, "response") as response:
            resource.revert_creation(doc_names='["D1"]', motive="   ")
        self.assertEqual(response.call_args[0][0], 400)
        self.assertFalse(self.doc.saved)

    def test_lote_deduplica_nombres(self):
        doc = _FakeDoc(name="D1")
        frappe.get_doc.side_effect = lambda doctype, name=None: doc
        r1, r2, r3 = self._patched()
        with r1 as response, r2 as timeline, r3:
            resource.revert_creation(
                doc_names='["D1", "D1", ""]', motive="m"
            )
        data = response.call_args[0][2]
        self.assertEqual(data["reverted"], ["D1"])
        self.assertEqual(
            timeline.return_value.add_assignment.call_count, 1
        )

    def test_lote_error_inesperado_revierte_todo(self):
        frappe.get_doc.side_effect = (
            lambda doctype, name=None: _FakeDoc(name=name)
        )
        calls = {"n": 0}

        def fail_on_second(doc):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")

        with patch.object(
            resource, "_apply_local_revert", side_effect=fail_on_second
        ), patch.object(resource, "RealTimelineAdapter"), \
                patch.object(resource, "response") as response:
            resource.revert_creation(
                doc_names='["D1", "D2"]', motive="m"
            )
        self.assertEqual(response.call_args[0][0], 500)
        self.assertTrue(frappe.db.rollback.called)
        self.assertFalse(frappe.db.commit.called)

    def test_single_conserva_performed_y_mode(self):
        r1, r2, r3 = self._patched()
        with r1 as response, r2, r3:
            resource.revert_creation("D1", "m")
        data = response.call_args[0][2]
        self.assertTrue(data["performed"])
        self.assertEqual(data["mode"], MODE_LOCAL)


class _BcDB(object):

    def __init__(self, flow="BC"):
        self.s = {"invoice_id": "0041332", "qp_sync_flow": flow}

    def exists(self, doctype, name):
        return doctype == "qp_SP_PurchaseInvoice" and name == "D1"

    def get_value(self, doctype, name_or_filters, field):
        return self.s.get(field) if doctype == "qp_SP_PurchaseInvoice" else None

    def set_value(self, doctype, name, field_or_dict, value=None, **kw):
        if doctype == "qp_SP_PurchaseInvoice" and isinstance(field_or_dict, dict):
            self.s.update({k: x for k, x in field_or_dict.items() if k in self.s})

    def commit(self):
        pass

    def rollback(self):
        pass


class _BcEnv(object):

    name = "env_davita"

    def get_url_with_company(self, url):
        return (
            "https://api.businesscentral.dynamics.com/v2.0/TENANT/PRUEBAS/"
            "ODataV4/Company('DAVITA')/" + url
        )


class _BcEndpoint(object):

    def __init__(self, post=False):
        self.setup = "md_bc"
        self.type_url = "with_company"
        self.request = "POST" if post else "DELETE"
        self.url = "FacturaCompra(Document_Type='{document_type}',No='{no}')"


class _BcSetup(object):
    enviroment = "env_davita"


class TestRevertCreationBcIntegration(unittest.TestCase):
    """S14/S15: el flujo llama al DELETE real antes de desvincular."""

    def tearDown(self):
        frappe.get_doc.side_effect = None
        frappe.get_all.return_value = []

    def _flow(self, code, post=False, flow="BC", roles=None, force=None):
        db = _BcDB(flow)
        doc = _FakeDoc()
        doc.nvtip_docu = "F"
        frappe.reset_mock()
        frappe.get_roles.return_value = roles or ["Administrador Documenteme"]
        frappe.session.user = "u@x.com"
        objects = {
            "qp_SP_DocumentDetail": doc,
            "qp_md_Endpoint": _BcEndpoint(post=post),
            "qp_md_Setup": _BcSetup(),
            "qp_md_Enviroment": _BcEnv(),
        }
        frappe.get_doc.side_effect = lambda doctype, name=None: objects[doctype]
        frappe.get_all.return_value = []
        timeline = MagicMock()
        calls = []

        def http(url, headers):
            calls.append((url, headers, dict(db.s)))
            return MagicMock(
                status_code=code, text="{}", json=lambda: {"status": code}
            )

        with patch.object(frappe, "db", db), \
             patch.object(resource, "claimed_receipt_names", return_value=[]), \
             patch.object(resource, "release_receipts"), \
             patch.object(
                 resource, "release_invoice_consumptions", create=True
             ), \
             patch.object(resource, "clear_document_assignment"), \
             patch.object(resource, "RealTimelineAdapter", return_value=timeline), \
             patch.object(resource, "response") as response, \
             patch.object(resource.runtime, "resolve",
                          return_value={"reversal_notifier_fn": adapter.notify_reversal}), \
             patch.object(adapter, "_default_token_getter", lambda env: "TOK"), \
             patch.object(adapter, "_default_http_delete", http), \
             patch.object(adapter, "_default_log", lambda *a: None):
            resource.revert_creation("D1", "motivo", force=force)
        return doc, db, response, calls, timeline

    def test_notifica_antes_de_desvincular_y_204_confirmado(self):
        doc, db, response, calls, timeline = self._flow(204)
        self.assertEqual(
            calls[0][0],
            "https://api.businesscentral.dynamics.com/v2.0/TENANT/PRUEBAS/"
            "ODataV4/Company('DAVITA')/"
            "FacturaCompra(Document_Type='Invoice',No='0041332')",
        )
        self.assertEqual(calls[0][1]["If-Match"], "*")
        self.assertEqual(calls[0][1]["Authorization"], "Bearer TOK")
        self.assertEqual(calls[0][2]["invoice_id"], "0041332")
        self.assertIsNone(db.s["invoice_id"])
        self.assertIn(
            "Aviso a BC: notificado",
            timeline.add_assignment.call_args[0][1],
        )
        self.assertEqual(response.call_args[0][0], 200)

    def test_404_bloquea_sin_forzar(self):
        doc, db, response, calls, timeline = self._flow(404)
        self.assertEqual(len(calls), 1)
        self.assertEqual(db.s["invoice_id"], "0041332")
        self.assertFalse(doc.saved)
        timeline.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)
        self.assertIn("Administrator", response.call_args[0][1])

    def test_404_administrator_puede_forzar(self):
        doc, db, response, calls, timeline = self._flow(
            404, roles=["Administrator"], force=1,
        )
        self.assertEqual(len(calls), 1)
        self.assertIsNone(db.s["invoice_id"])
        self.assertTrue(doc.saved)
        self.assertIn(
            "forzado por Administrator",
            timeline.add_assignment.call_args[0][1],
        )
        self.assertEqual(response.call_args[0][0], 200)

    def test_500_bloquea_sin_forzar(self):
        doc, db, response, calls, timeline = self._flow(500)
        self.assertEqual(db.s["invoice_id"], "0041332")
        self.assertFalse(doc.saved)
        timeline.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)
        self.assertTrue(frappe.log_error.called)

    def test_endpoint_no_delete_bloquea_sin_forzar(self):
        doc, db, response, calls, timeline = self._flow(204, post=True)
        self.assertEqual(calls, [])
        self.assertFalse(doc.saved)
        timeline.add_assignment.assert_not_called()
        self.assertEqual(response.call_args[0][0], 400)

    def test_gp_skipped_revierte_local_sin_llamar_bc(self):
        doc, db, response, calls, timeline = self._flow(204, flow="GP")
        self.assertEqual(calls, [])
        self.assertTrue(doc.saved)
        self.assertIsNone(db.s["invoice_id"])
        message = timeline.add_assignment.call_args[0][1]
        self.assertIn("Creada en GP", message)
        self.assertNotIn("BC", message)
        self.assertEqual(response.call_args[0][0], 200)


class TestRevertCreationUiGuard(unittest.TestCase):

    def test_force_checkbox_solo_admin_y_cableado(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        tpl = open(os.path.join(
            base, "templates/modal/revert_creation.html"
        )).read()
        self.assertIn("{% if can_force_revert_creation %}", tpl)
        guarded = tpl.split("{% if can_force_revert_creation %}")[1].split(
            "{% endif %}"
        )[0]
        self.assertIn('id="revert_creation_force"', guarded)
        self.assertIn('id="revert-creation-force-wrap"', guarded)
        index_py = open(os.path.join(
            base, "www/monitor/documenteme/index.py"
        )).read()
        self.assertIn("can_force_revert(user_roles)", index_py)
        index_js = open(os.path.join(
            base, "www/monitor/documenteme/index.js"
        )).read()
        self.assertIn('$("#revert_creation_force").length', index_js)
        self.assertIn("args.force = 1", index_js)
        self.assertIn('$("#revert-creation-force-wrap").show()', index_js)


if __name__ == "__main__":
    unittest.main()
