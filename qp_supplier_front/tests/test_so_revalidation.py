# -*- coding: utf-8 -*-
"""
test_so_revalidation.py
=======================
Reevaluacion automatica de facturas documenteme en estado SO ("Sin OC"):
- promocion SO -> E cuando la OC declarada ya es valida (existe + proveedor),
  con reasignacion al grupo de la OC e historial automatico.
- hook after_insert de Purchase Order: encola un job en segundo plano (post-commit) que promueve las huerfanas.
- backfill (patch) que aplica la misma revalidacion a las facturas trabadas.

Infraestructura con `frappe` mockeado: no requiere base de datos.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_so_revalidation.py -v
"""
import unittest
from unittest.mock import MagicMock, patch

import qp_supplier_front.resources.documenteme.auto_assign as infra_assign
import qp_supplier_front.resources.documenteme.so_revalidation as so_revalidation


def _frappe_mock():
    fm = MagicMock()
    fm.flags.in_import = False
    fm.flags.in_migrate = False
    fm.flags.in_patch = False
    return fm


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
        fm = _frappe_mock()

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
        self.assertEqual(reassign_mock.call_args[0][0], "805014438:FE11266")
        self.assertIsInstance(reassign_mock.call_args[1].get("cache"), dict)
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
        self.assertEqual(reassign_mock.call_args[0][0], "A")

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
        fm = _frappe_mock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]) as promote, \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=["LINE1"]) as assign, \
             patch.object(so_revalidation, "run_auto_approve",
                          return_value={"enqueued": 1}) as approve:
            result = so_revalidation.revalidate_pending_oc()

        promote.assert_called_once_with(doc_names=None, limit=None)
        assign.assert_called_once_with(doc_names=["D1"])
        approve.assert_called_once_with(enqueue=True, doc_names=["D1"])
        fm.db.commit.assert_called()
        self.assertEqual(result["promoted"], ["D1"])
        self.assertEqual(result["assigned"], ["LINE1"])

    def test_sin_promociones_no_asigna_ni_encola(self):
        fm = _frappe_mock()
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
        fm = _frappe_mock()
        with patch.object(so_revalidation, "frappe", fm), \
             patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]), \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=[]), \
             patch.object(so_revalidation, "run_auto_approve") as approve:
            so_revalidation.revalidate_pending_oc(auto_approve=False)

        approve.assert_not_called()


class TestPurchaseOrderHook(unittest.TestCase):
    """Hook after_insert de PO: solo encola, sin tocar la base."""

    def test_after_insert_encola_job_despues_del_commit(self):
        fm = _frappe_mock()
        with patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.after_purchase_order_insert(
                {"name": "54395"})

        self.assertIsNone(result)
        args, kwargs = fm.enqueue.call_args
        self.assertEqual(args[0], so_revalidation.REVALIDATE_ORDER_JOB_METHOD)
        self.assertEqual(kwargs.get("order_name"), "54395")
        self.assertEqual(kwargs.get("queue"), "long")
        self.assertTrue(kwargs.get("enqueue_after_commit"))
        fm.db.sql.assert_not_called()
        fm.get_all.assert_not_called()

    def test_after_insert_sin_nombre_no_encola(self):
        fm = _frappe_mock()
        with patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.after_purchase_order_insert({})

        self.assertIsNone(result)
        fm.enqueue.assert_not_called()

    def test_after_insert_en_migrate_no_encola(self):
        fm = _frappe_mock()
        fm.flags.in_migrate = True
        with patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.after_purchase_order_insert(
                {"name": "54395"})

        self.assertIsNone(result)
        fm.enqueue.assert_not_called()

    def test_after_insert_error_al_encolar_loguea_sin_romper(self):
        fm = _frappe_mock()
        fm.enqueue.side_effect = RuntimeError("redis caido")
        with patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.after_purchase_order_insert(
                {"name": "54395"})

        self.assertIsNone(result)
        fm.log_error.assert_called_once()


class TestRevalidateOcForOrder(unittest.TestCase):
    """Job en segundo plano: busca huerfanas, promueve, asigna y encola."""

    def _run(self, fm, order_name="54395"):
        with patch.object(so_revalidation, "frappe", fm):
            return so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                order_name)

    def test_busca_huerfanas_por_oc_y_dispara_flujo(self):
        fm = _frappe_mock()
        fm.get_all.return_value = [
            {"name": "DETAIL-1", "nvfac_orde": "54395"}]
        with patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]) as promote, \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=["LINE1"]) as assign, \
             patch.object(so_revalidation, "run_auto_approve",
                          return_value={"enqueued": 1}) as approve, \
             patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                "54395")

        fm.get_all.assert_called_once_with(
            "qp_SP_DocumentDetail",
            filters={
                "nvfac_esta": "SO",
                "nvfac_orde": ["like", "%54395%"],
            },
            fields=["name", "nvfac_orde"],
        )
        promote.assert_called_once_with(doc_names=["DETAIL-1"], limit=None)
        assign.assert_called_once_with(doc_names=["D1"])
        approve.assert_called_once_with(enqueue=True, doc_names=["D1"])
        self.assertEqual(fm.db.commit.call_count, 2)
        self.assertEqual(result["promoted"], ["D1"])
        self.assertEqual(result["assigned"], ["LINE1"])

    def test_sin_huerfanas_no_dispara_nada(self):
        fm = _frappe_mock()
        fm.get_all.return_value = []
        with patch.object(so_revalidation, "promote_pending_oc_with_valid_po") as promote, \
             patch.object(so_revalidation, "run_auto_assign") as assign, \
             patch.object(so_revalidation, "run_auto_approve") as approve, \
             patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                "54395")

        promote.assert_not_called()
        assign.assert_not_called()
        approve.assert_not_called()
        fm.db.commit.assert_not_called()
        self.assertEqual(result["promoted"], [])

    def test_ignora_oc_que_solo_coincide_parcialmente(self):
        fm = _frappe_mock()
        fm.get_all.return_value = [
            {"name": "OTRA", "nvfac_orde": "154395"},
            {"name": "MULTI", "nvfac_orde": "100, 54395"},
        ]
        with patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=[]) as promote, \
             patch.object(so_revalidation, "frappe", fm):
            so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                "54395")

        promote.assert_called_once_with(doc_names=["MULTI"], limit=None)

    def test_en_migrate_no_dispara_autoaprobacion(self):
        fm = _frappe_mock()
        fm.flags.in_migrate = True
        fm.get_all.return_value = [
            {"name": "DETAIL-1", "nvfac_orde": "54395"}]
        with patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=["D1"]), \
             patch.object(so_revalidation, "run_auto_assign",
                          return_value=[]), \
             patch.object(so_revalidation, "run_auto_approve") as approve, \
             patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.revalidate_pending_oc()

        approve.assert_not_called()
        self.assertEqual(result["promoted"], ["D1"])

    def test_si_la_oc_no_es_valida_no_asigna_ni_encola(self):
        fm = _frappe_mock()
        fm.get_all.return_value = [
            {"name": "DETAIL-1", "nvfac_orde": "54395"}]
        with patch.object(so_revalidation, "promote_pending_oc_with_valid_po",
                          return_value=[]) as promote, \
             patch.object(so_revalidation, "run_auto_assign") as assign, \
             patch.object(so_revalidation, "run_auto_approve") as approve, \
             patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                "54395")

        promote.assert_called_once()
        assign.assert_not_called()
        approve.assert_not_called()
        fm.db.commit.assert_not_called()
        self.assertEqual(result["promoted"], [])

    def test_error_hace_rollback_y_loguea(self):
        fm = _frappe_mock()
        fm.get_all.side_effect = RuntimeError("boom")
        with patch.object(so_revalidation, "frappe", fm):
            result = so_revalidation.revalidate_oc_for_order.__wrapped__.__wrapped__(
                "54395")

        self.assertTrue(result.get("error"))
        fm.db.rollback.assert_called_once()
        fm.log_error.assert_called_once()


class TestBackfillPatch(unittest.TestCase):

    def test_patch_revalida_todo_sin_limite(self):
        import qp_supplier_front.patches.promote_pending_oc_with_valid_po as patch_mod

        fm = _frappe_mock()
        fm.db.table_exists.return_value = True
        with patch.object(patch_mod, "frappe", fm), \
             patch.object(so_revalidation, "revalidate_pending_oc",
                          return_value={"promoted": ["D1"]}) as reval:
            patch_mod.execute()

        reval.assert_called_once_with(limit=None, auto_approve=False)
        fm.db.commit.assert_called()


class TestHookWiring(unittest.TestCase):

    def test_purchase_order_after_insert_dispara_revalidacion(self):
        import qp_supplier_front.hooks as hooks

        after_insert = hooks.doc_events["Purchase Order"]["after_insert"]
        self.assertIsInstance(after_insert, list)
        self.assertIn(
            "qp_supplier_front.services.inbound_api_log.log_inbound_api_request",
            after_insert,
        )
        self.assertIn(
            "qp_supplier_front.resources.documenteme.so_revalidation."
            "after_purchase_order_insert",
            after_insert,
        )

    def test_no_hay_job_periodico_de_revalidacion(self):
        import qp_supplier_front.hooks as hooks

        all_jobs = []
        for jobs in hooks.scheduler_events.get("cron", {}).values():
            all_jobs.extend(jobs or [])
        self.assertNotIn(
            "qp_supplier_front.resources.documenteme.so_revalidation."
            "run_so_revalidation_job",
            all_jobs,
        )
