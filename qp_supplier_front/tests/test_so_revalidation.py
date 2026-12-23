# -*- coding: utf-8 -*-
"""
test_so_revalidation.py
=======================
Reevaluacion automatica de facturas documenteme en estado SO ("Sin OC"):
- promocion SO -> E cuando la OC declarada ya es valida (existe + proveedor),
  con reasignacion al grupo de la OC e historial automatico.
- job periodico acotado con lock (sin N+1 de consultas).
- backfill (patch) que aplica la misma revalidacion a las facturas trabadas.

Infraestructura con `frappe` mockeado: no requiere base de datos.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_so_revalidation.py -v
"""
import unittest
from unittest.mock import MagicMock, patch

import qp_supplier_front.resources.documenteme.auto_assign as infra_assign
import qp_supplier_front.resources.documenteme.so_revalidation as so_revalidation


def _so_doc(name="805014438:FE11266", orde="54395", tax_id="805014438",
            state="SO", doc_type="F", conv="2"):
    return {
        "name": name,
        "nvfac_nume": name.split(":")[-1],
        "nvpro_ndoc": tax_id,
        "nvfac_orde": orde,
        "nvfac_esta": state,
        "nvfac_conv": conv,
        "nvtip_docu": doc_type,
        "document_sync_line": name,
    }


class TestPromotePendingOc(unittest.TestCase):

    def _frappe_mock(self, docs, pos, suppliers, current_states=None):
        fm = MagicMock()

        def get_all(doctype, filters=None, fields=None, **kwargs):
            if doctype == "qp_SP_DocumentDetail":
                return list(docs)
            if doctype == "Purchase Order":
                return list(pos)
            if doctype == "Supplier":
                return list(suppliers)
            return []

        fm.get_all.side_effect = get_all

        states = current_states if current_states is not None else {}

        def get_value(doctype, name, field=None, **kwargs):
            if doctype == "qp_SP_DocumentDetail" and field == "nvfac_esta":
                return states.get(name, "SO")
            return None

        fm.db.get_value.side_effect = get_value
        return fm

    def _run(self, fm, doc_names=None, limit=None, promoted_result=None,
             previous=("juan.rojas1@davita.com",),
             users=("cesar.collmeneses@davita.com",),
             reassigned=True, reason=None):
        reassign = {"reassigned": bool(reassigned)}
        if reassigned:
            reassign["previous"] = list(previous)
            reassign["users"] = list(users)
        elif reason:
            reassign["reason"] = reason
        timeline = MagicMock()
        with patch.object(infra_assign, "frappe", fm), \
             patch.object(infra_assign, "RealTimelineAdapter",
                          return_value=timeline), \
             patch.object(infra_assign, "reassign_to_oc_group",
                          return_value=reassign) as reassign_mock:
            result = infra_assign.promote_pending_oc_with_valid_po(
                doc_names=doc_names, limit=limit)
        return result, timeline, reassign_mock

    def test_so_con_oc_valida_pasa_a_e_y_reasigna(self):
        docs = [_so_doc()]
        fm = self._frappe_mock(
            docs,
            pos=[{"name": "54395", "supplier": "SUP-1"}],
            suppliers=[{"name": "SUP-1", "tax_id": "805014438"}],
        )

        result, timeline, reassign_mock = self._run(fm)

        self.assertEqual(result, ["805014438:FE11266"])
        reassign_mock.assert_called_once_with("805014438:FE11266")
        timeline.set_state.assert_called_once_with(
            "805014438:FE11266", "E", old_state="SO",
            origin="automatic")
        args, kwargs = timeline.add_assignment.call_args
        self.assertEqual(args[0], "805014438:FE11266")
        self.assertIn("54395", args[1])
        self.assertIn("cesar.collmeneses@davita.com", args[1])
        self.assertEqual(kwargs.get("origin"), "automatic")

    def test_consulta_po_y_proveedores_en_lote_sin_n_plus_1(self):
        docs = [
            _so_doc(name="A", orde="54395", tax_id="805014438"),
            _so_doc(name="B", orde="99999", tax_id="805014438"),
            _so_doc(name="C", orde="77777", tax_id="900999"),
        ]
        fm = self._frappe_mock(
            docs,
            pos=[
                {"name": "54395", "supplier": "SUP-1"},
                {"name": "77777", "supplier": "SUP-OTHER"},
            ],
            suppliers=[
                {"name": "SUP-1", "tax_id": "805014438"},
                {"name": "SUP-2", "tax_id": "900999"},
            ],
            current_states={"A": "SO", "B": "SO", "C": "SO"},
        )

        result, timeline, reassign_mock = self._run(fm)

        self.assertEqual(result, ["A"])
        self.assertEqual(fm.get_all.call_count, 3)
        doctypes = [call[0][0] for call in fm.get_all.call_args_list]
        self.assertEqual(doctypes, [
            "qp_SP_DocumentDetail", "Purchase Order", "Supplier"])
        timeline.set_state.assert_called_once()
        reassign_mock.assert_called_once_with("A")

    def test_so_sin_oc_valida_no_se_promueve(self):
        docs = [_so_doc(name="B", orde="99999")]
        fm = self._frappe_mock(docs, pos=[], suppliers=[])
        result, timeline, reassign_mock = self._run(fm)

        self.assertEqual(result, [])
        timeline.set_state.assert_not_called()
        reassign_mock.assert_not_called()

    def test_oc_de_otro_proveedor_no_promueve(self):
        docs = [_so_doc(name="C", orde="77777", tax_id="900999")]
        fm = self._frappe_mock(
            docs,
            pos=[{"name": "77777", "supplier": "SUP-OTHER"}],
            suppliers=[{"name": "SUP-2", "tax_id": "900999"}],
        )
        result, timeline, _ = self._run(fm)

        self.assertEqual(result, [])
        timeline.set_state.assert_not_called()

    def test_respeta_limite_de_promociones(self):
        docs = [
            _so_doc(name="A", orde="54395"),
            _so_doc(name="B", orde="54395"),
        ]
        fm = self._frappe_mock(
            docs,
            pos=[{"name": "54395", "supplier": "SUP-1"}],
            suppliers=[{"name": "SUP-1", "tax_id": "805014438"}],
            current_states={"A": "SO", "B": "SO"},
        )
        result, timeline, reassign_mock = self._run(fm, limit=1)

        self.assertEqual(result, ["A"])
        self.assertEqual(timeline.set_state.call_count, 1)
        self.assertEqual(reassign_mock.call_count, 1)

    def test_estado_cambiado_concurrentemente_no_se_pisa(self):
        docs = [_so_doc(name="A")]
        fm = self._frappe_mock(
            docs,
            pos=[{"name": "54395", "supplier": "SUP-1"}],
            suppliers=[{"name": "SUP-1", "tax_id": "805014438"}],
            current_states={"A": "E"},
        )
        result, timeline, reassign_mock = self._run(fm)

        self.assertEqual(result, [])
        timeline.set_state.assert_not_called()
        reassign_mock.assert_not_called()

    def test_sin_candidatos_no_consulta_po_ni_proveedores(self):
        fm = self._frappe_mock([], pos=[], suppliers=[])
        result, timeline, _ = self._run(fm)

        self.assertEqual(result, [])
        self.assertEqual(fm.get_all.call_count, 1)
        timeline.set_state.assert_not_called()

    def test_solo_consulta_detalles_solicitados(self):
        docs = [_so_doc(name="A")]
        fm = self._frappe_mock(
            docs,
            pos=[{"name": "54395", "supplier": "SUP-1"}],
            suppliers=[{"name": "SUP-1", "tax_id": "805014438"}],
        )
        result, _, _ = self._run(fm, doc_names=["A"])
        self.assertEqual(result, ["A"])
        detail_call = fm.get_all.call_args_list[0]
        self.assertEqual(detail_call[0][0], "qp_SP_DocumentDetail")
        self.assertEqual(detail_call[1]["filters"]["name"], ["in", ["A"]])


class TestRunAutoAssignWiring(unittest.TestCase):
    """La regla central corre en run_auto_assign antes del nucleo."""

    def test_promueve_so_antes_de_ejecutar_el_nucleo(self):
        with patch.object(infra_assign, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]) as promote, \
             patch.object(infra_assign, "auto_assign_core",
                          return_value=[]) as core, \
             patch("qp_supplier_front.infrastructure.adapters."
                   "master_setup_source.RealMasterSetupSource",
                   MagicMock()):
            infra_assign.run_auto_assign.__wrapped__.__wrapped__(["D1"])

        promote.assert_called_once_with(doc_names=["D1"])
        core.assert_called_once()


class TestPromotionMessage(unittest.TestCase):

    def test_reasignado_incluye_previos_y_nuevos(self):
        message = infra_assign._build_promotion_message(
            ["54395"],
            {"reassigned": True,
             "previous": ["juan@x.com"], "users": ["cesar@x.com"]},
        )
        self.assertIn("54395", message)
        self.assertIn("Reasignado de: juan@x.com a: cesar@x.com", message)

    def test_sin_grupo_avisa_que_conserva_asignados(self):
        message = infra_assign._build_promotion_message(
            ["54395"], {"reassigned": False, "reason": "sin_grupo"})
        self.assertIn("No se encontro grupo", message)

    def test_sin_contexto_valido_solo_informa_la_oc(self):
        message = infra_assign._build_promotion_message(
            ["54395"], {"reassigned": False, "reason": "sin_oc_valida"})
        self.assertIn("54395", message)
        self.assertNotIn("Reasignado", message)


class TestRevalidatePendingOc(unittest.TestCase):

    def test_promociona_asigna_y_encola_aprobacion(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]) as promote, \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=["LINE1"]) as assign, \
             patch.object(so_revalidation, "run_auto_approve",
                          return_value={"enqueued": 1}) as approve:
            result = so_revalidation.revalidate_pending_oc()

        promote.assert_called_once_with(doc_names=None, limit=200)
        assign.assert_called_once_with(doc_names=["D1"])
        approve.assert_called_once_with(enqueue=True, doc_names=["D1"])
        fm.db.commit.assert_called()
        self.assertEqual(result["promoted"], ["D1"])
        self.assertEqual(result["assigned"], ["LINE1"])

    def test_sin_promociones_no_asigna_ni_encola(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=[]) as promote, \
             patch.object(so_revalidation, "run_auto_assign") as assign, \
             patch.object(so_revalidation, "run_auto_approve") as approve:
            result = so_revalidation.revalidate_pending_oc()

        promote.assert_called_once()
        assign.assert_not_called()
        approve.assert_not_called()
        fm.db.commit.assert_not_called()
        self.assertEqual(result["promoted"], [])

    def test_puede_omitir_autoaprobacion(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]), \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=[]), \
             patch.object(so_revalidation, "run_auto_approve") as approve:
            so_revalidation.revalidate_pending_oc(auto_approve=False)

        approve.assert_not_called()


class TestSoRevalidationJob(unittest.TestCase):

    def test_si_lock_tomado_no_ejecuta(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation.sync_lock, "acquire",
                          return_value=None), \
             patch.object(so_revalidation.sync_lock, "release") as release, \
             patch.object(so_revalidation, "revalidate_pending_oc") as reval:
            result = so_revalidation.run_so_revalidation_job.__wrapped__()

        self.assertTrue(result["skipped"])
        reval.assert_not_called()
        release.assert_not_called()

    def test_ejecuta_y_libera_el_lock(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation.sync_lock, "acquire",
                          return_value={"token": "T1"}), \
             patch.object(so_revalidation.sync_lock, "release") as release, \
             patch.object(so_revalidation, "revalidate_pending_oc",
                          return_value={"promoted": ["D1"]}) as reval:
            result = so_revalidation.run_so_revalidation_job.__wrapped__()

        reval.assert_called_once()
        fm.db.commit.assert_called_once()
        release.assert_called_once_with(
            so_revalidation.LOCK_DOMAIN, "T1")
        self.assertEqual(result["promoted"], ["D1"])

    def test_error_hace_rollback_log_y_libera_lock(self):
        fm = MagicMock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation.sync_lock, "acquire",
                          return_value={"token": "T2"}), \
             patch.object(so_revalidation.sync_lock, "release") as release, \
             patch.object(so_revalidation, "revalidate_pending_oc",
                          side_effect=RuntimeError("boom")):
            result = so_revalidation.run_so_revalidation_job.__wrapped__()

        self.assertTrue(result.get("error"))
        fm.db.rollback.assert_called_once()
        fm.log_error.assert_called_once()
        release.assert_called_once_with(
            so_revalidation.LOCK_DOMAIN, "T2")


class TestBackfillPatch(unittest.TestCase):

    def test_patch_revalida_todo_sin_limite(self):
        import qp_supplier_front.patches.promote_pending_oc_with_valid_po as patch_mod

        fm = MagicMock()
        fm.db.table_exists.return_value = True
        with patch.object(patch_mod, "frappe", fm), \
             patch.object(so_revalidation, "revalidate_pending_oc",
                          return_value={"promoted": ["D1"]}) as reval:
            patch_mod.execute()

        reval.assert_called_once_with(limit=None)
        fm.db.commit.assert_called()


class TestSchedulerHook(unittest.TestCase):

    def test_job_registrado_diario_a_las_doce(self):
        import qp_supplier_front.hooks as hooks

        job = (
            "qp_supplier_front.resources.documenteme.so_revalidation."
            "run_so_revalidation_job"
        )
        cron = hooks.scheduler_events.get("cron", {})
        self.assertIn(job, cron.get("0 12 * * *") or [])
        self.assertNotIn(job, cron.get("*/10 * * * *") or [])
