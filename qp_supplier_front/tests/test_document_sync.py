# -*- coding: utf-8 -*-
"""
test_document_sync.py
=====================
Pruebas unitarias para services/document_sync.py:

  - create_sync_line: reutiliza una SyncLine existente del mismo proveedor
    y numero (formato legacy siempre, incluso si el autoname cambio a
    {nvpro_ndoc}:{nvfac_nume}), evitando duplicar lineas ni forzar una
    re-sincronizacion del detalle.
  - build_sync_line_name: formato del nombre de la SyncLine.
  - create_document_detail (rama update): limpia los child rows cargados en
    memoria despues de borrarlos en BD, para que save() no re-persista rows
    viejos ni valide File links ya eliminados (LinkValidationError).

Ejecutar con: python -m unittest qp_supplier_front.tests.test_document_sync -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()

from qp_supplier_front.services import document_sync as ds  # noqa: E402


def _doc_data(nvfac_nume="SETT0501159", nvpro_ndoc="900162414"):
    return {
        "Nvfac_nume": nvfac_nume,
        "Nvpro_ndoc": nvpro_ndoc,
        "Nvfac_esta": "E",
        "Nvfac_orde": "48740",
    }


class _FakeLine(object):
    """Linea minima con get/save para probar el bookkeeping sin ORM."""

    def __init__(self, name, document_sync_log="LOG-0", **values):
        self.name = name
        self.document_sync_log = document_sync_log
        self.saved = []
        self.inserted = []
        for field, value in values.items():
            setattr(self, field, value)

    def get(self, field, default=None):
        return getattr(self, field, default)

    def save(self, **kwargs):
        self.saved.append(kwargs)

    def insert(self, **kwargs):
        self.inserted.append(kwargs)


def _fake_line_from_doc_data(name, doc_data=None, **overrides):
    doc_data = doc_data or _doc_data()
    values = {
        "nvfac_cont": doc_data.get("Nvfac_cont"),
        "nvtip_docu": doc_data.get("Nvtip_docu"),
        "nvfac_nume": doc_data.get("Nvfac_nume"),
        "nvfac_cufe": doc_data.get("Nvfac_cufe"),
        "nvpro_nomb": doc_data.get("Nvpro_nomb"),
        "nvpro_ndoc": doc_data.get("Nvpro_ndoc"),
        "nvfac_fech": doc_data.get("Nvfac_fech"),
        "nvmon_codi": doc_data.get("Nvmon_codi"),
        "nvfac_totp": doc_data.get("Nvfac_totp"),
        "nvfac_esta": doc_data.get("Nvfac_esta"),
        "nvfac_rfec": doc_data.get("Nvfac_rfec"),
        "nvfac_orde": doc_data.get("Nvfac_orde"),
        "nvfac_rece": doc_data.get("Nvfac_rece"),
        "nvfac_refe": doc_data.get("Nvfac_refe"),
        "nvsuc_codi": doc_data.get("Nvsuc_codi"),
        "nvfac_venc": doc_data.get("Nvfac_venc"),
        "nvfac_viva": doc_data.get("Nvfac_viva"),
        "nvpro_ufac": doc_data.get("Nvpro_ufac"),
        "nvfac_vinc": doc_data.get("Nvfac_vinc"),
        "nvfac_vicb": doc_data.get("Nvfac_vicb"),
        "nvfac_ueve": doc_data.get("Nvfac_ueve"),
        "nvfac_stot": doc_data.get("Nvfac_stot"),
        "nvfac_vicl": doc_data.get("Nvfac_vicl"),
        "nvfac_vinp": doc_data.get("Nvfac_vinp"),
        "nvfac_vibu": doc_data.get("Nvfac_vibu"),
        "nvfac_vicu": doc_data.get("Nvfac_vicu"),
        "nvfac_vadv": doc_data.get("Nvfac_vadv"),
        "is_completed": 0,
        "arrived_final": 0,
    }
    values.update(overrides)
    return _FakeLine(name, **values)


class TestBuildSyncLineName(unittest.TestCase):

    def test_con_proveedor_usa_prefijo(self):
        self.assertEqual(
            ds.build_sync_line_name("900162414", "SETT0501159"),
            "900162414:SETT0501159",
        )

    def test_sin_proveedor_solo_nume(self):
        self.assertEqual(ds.build_sync_line_name("", "SETT0501159"), "SETT0501159")
        self.assertEqual(ds.build_sync_line_name(None, "SETT0501159"), "SETT0501159")


class TestCreateSyncLine(unittest.TestCase):

    def _run(self, frappe_mock, doc_data=None):
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            return ds.create_sync_line("LOG-1", doc_data or _doc_data())

    def test_crea_linea_nueva_con_name_prefijado(self):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = False
        frappe_mock.get_all.return_value = []

        line = MagicMock()
        frappe_mock.new_doc.return_value = line

        self._run(frappe_mock)

        frappe_mock.new_doc.assert_called_once_with("qp_SP_DocumentSyncLine")
        line.insert.assert_called_once_with(ignore_permissions=True)

    def test_reutiliza_linea_prefijada_existente(self):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        existing = _fake_line_from_doc_data(
            "900162414:SETT0501159", document_sync_log="LOG-OLD")
        frappe_mock.get_doc.return_value = existing

        self._run(frappe_mock)

        frappe_mock.get_doc.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159"
        )
        self.assertEqual(existing.saved, [])
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159",
            "document_sync_log", "LOG-1",
        )
        frappe_mock.new_doc.assert_not_called()

    def test_reutiliza_linea_legacy_mismo_proveedor(self):
        """Si existe una linea con name = nvfac_nume (formato legacy) del mismo
        proveedor, se reutiliza en vez de duplicarla con prefijo."""
        frappe_mock = MagicMock()
        # 1er exists (name prefijado) -> False; luego _get_existing_sync_line lo
        # encuentra por (nvpro_ndoc, nvfac_nume).
        frappe_mock.db.exists.side_effect = lambda doctype, name: name == "SETT0501159"
        frappe_mock.get_all.return_value = ["SETT0501159"]
        existing = _fake_line_from_doc_data(
            "SETT0501159", document_sync_log="LOG-OLD")
        frappe_mock.get_doc.return_value = existing

        self._run(frappe_mock)

        frappe_mock.get_doc.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "SETT0501159"
        )
        self.assertEqual(existing.saved, [])
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "SETT0501159",
            "document_sync_log", "LOG-1",
        )
        frappe_mock.new_doc.assert_not_called()

    def test_cambio_de_negocio_si_guarda_con_version(self):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        existing = _fake_line_from_doc_data(
            "900162414:SETT0501159", document_sync_log="LOG-OLD",
            nvfac_esta="V")
        frappe_mock.get_doc.return_value = existing

        self._run(frappe_mock)

        self.assertEqual(existing.saved, [{"ignore_permissions": True}])
        frappe_mock.db.set_value.assert_not_called()

    def test_datetime_y_float_equivalentes_no_crean_version(self):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        doc_data = _doc_data()
        doc_data["Nvfac_fech"] = "2026-08-25T10:00:00"
        doc_data["Nvfac_totp"] = 1000
        existing = _fake_line_from_doc_data(
            "900162414:SETT0501159", doc_data=doc_data,
            document_sync_log="LOG-OLD",
            nvfac_fech="2026-08-25 10:00:00.000000",
            nvfac_totp="1000.0")
        frappe_mock.get_doc.return_value = existing

        self._run(frappe_mock, doc_data=doc_data)

        self.assertEqual(existing.saved, [])
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159",
            "document_sync_log", "LOG-1",
        )

    def test_no_reutiliza_linea_de_otro_proveedor(self):
        """Lineas de otro proveedor con el mismo nvfac_nume no se reutilizan."""
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = False
        frappe_mock.get_all.return_value = []
        line = MagicMock()
        frappe_mock.new_doc.return_value = line

        self._run(frappe_mock)

        frappe_mock.new_doc.assert_called_once_with("qp_SP_DocumentSyncLine")
        line.insert.assert_called_once_with(ignore_permissions=True)


class TestCreateDocumentDetailUpdate(unittest.TestCase):

    def test_rama_update_limpia_children_en_memoria(self):
        """Al re-sincronizar un detalle existente, los child rows cargados en
        memoria por get_doc se vacian antes de re-poblar, para que save() no
        valide links a File ya borrados."""
        frappe_mock = MagicMock()

        detail = MagicMock()
        detail.detail_lines = ["viejo_line"]
        detail.attached_files = ["viejo_attach"]
        detail.allowance_charges = ["viejo_ac"]
        frappe_mock.get_doc.return_value = detail
        frappe_mock.db.sql_list.return_value = ["file_id_1", "file_id_2"]

        doc_data = _doc_data()
        detail_name = ds._get_existing_detail_name = MagicMock(return_value="SETT0501146")

        with patch.dict(sys.modules, {"frappe": frappe_mock}), \
             patch.object(ds, "_get_existing_detail_name", return_value="SETT0501146"), \
             patch.object(ds, "create_detail_line",
                          side_effect=lambda item: MagicMock()):
            ds.create_document_detail(
                "900162414:SETT0501146", doc_data, []
            )

        self.assertEqual(detail.detail_lines, [])
        self.assertEqual(detail.attached_files, [])
        self.assertEqual(detail.allowance_charges, [])
        detail.save.assert_called_once_with(ignore_permissions=True)


class TestResolveSyncState(unittest.TestCase):
    """El re-sync no debe retroceder estados locales que ya avanzaron el
    flujo (BCC/PA/A/R), aunque documenteme aun reporte V/E/T."""

    def test_avanzado_local_no_retrocede_con_origen_analisis(self):
        self.assertEqual(ds._resolve_sync_state("BCC", "V", None), "BCC")
        self.assertEqual(ds._resolve_sync_state("PA", "V", None), "PA")
        self.assertEqual(ds._resolve_sync_state("A", "V", None), "A")
        self.assertEqual(ds._resolve_sync_state("R", "V", None), "R")

    def test_origen_definitivo_prevalece(self):
        self.assertEqual(ds._resolve_sync_state("BCC", "A", None), "A")
        self.assertEqual(ds._resolve_sync_state("PA", "R", None), "R")

    def test_origen_con_ueve_final_define_estado(self):
        self.assertEqual(ds._resolve_sync_state("BCC", "V", "033"), "A")
        self.assertEqual(ds._resolve_sync_state("PA", "V", "031"), "R")

    def test_origen_intermedio_conserva_avanzado(self):
        self.assertEqual(ds._resolve_sync_state("BCC", "V", "030"), "BCC")
        self.assertEqual(ds._resolve_sync_state("PA", "E", "032"), "PA")
        self.assertEqual(ds._resolve_sync_state("A", "E", "032"), "A")

    def test_sin_estado_avanzado_toma_origen(self):
        self.assertEqual(ds._resolve_sync_state("E", "V", None), "V")
        self.assertEqual(ds._resolve_sync_state("V", "E", None), "E")
        self.assertEqual(ds._resolve_sync_state(None, "V", None), "V")

    def test_toma_estado_local(self):
        doc = MagicMock()
        doc.get.side_effect = {"nvfac_esta": "BCC"}.get
        document_data = {
            "Nvfac_esta": "V",
            "Nvfac_ueve": None,
            "Nvfac_cont": 1,
        }
        ds._set_document_detail_fields(doc, document_data)
        self.assertEqual(doc.nvfac_esta, "BCC")

    def test_toma_estado_origen_sin_avance(self):
        doc = MagicMock()
        doc.get.side_effect = {"nvfac_esta": "E"}.get
        document_data = {
            "Nvfac_esta": "V",
            "Nvfac_ueve": None,
            "Nvfac_cont": 1,
        }
        ds._set_document_detail_fields(doc, document_data)
        self.assertEqual(doc.nvfac_esta, "V")


class TestCreateSyncLines(unittest.TestCase):

    def test_crea_linea_para_todos_los_estados_de_notificacion(self):
        docs = [
            {"Nvfac_nume": "F0", "Nvpro_ndoc": "N", "Nvfac_ueve": None},
            {"Nvfac_nume": "F1", "Nvpro_ndoc": "N", "Nvfac_ueve": "030"},
            {"Nvfac_nume": "F2", "Nvpro_ndoc": "N", "Nvfac_ueve": "032"},
            {"Nvfac_nume": "F3", "Nvpro_ndoc": "N", "Nvfac_ueve": "031"},
            {"Nvfac_nume": "F4", "Nvpro_ndoc": "N", "Nvfac_ueve": "033"},
        ]
        with patch.object(ds, "create_sync_line") as create:
            ds.create_sync_lines("LOG", docs)
        self.assertEqual(create.call_count, len(docs))


class TestReconcileDetailFromLine(unittest.TestCase):

    def _run(self, current, doc_data, detail_name="D1"):
        frappe_mock = MagicMock()
        frappe_mock.db.get_value.return_value = current
        with patch.dict(sys.modules, {"frappe": frappe_mock}), \
             patch.object(ds, "_get_existing_detail_name",
                          return_value=detail_name), \
             patch.object(ds, "_record_origin_history") as record:
            result = ds.reconcile_detail_from_line(doc_data)
        return result, frappe_mock, record

    def _doc(self, state, ueve):
        return {
            "Nvfac_nume": "F1", "Nvpro_ndoc": "N",
            "Nvfac_esta": state, "Nvfac_ueve": ueve,
        }

    def test_actualiza_ueve_intermedio_conservando_estado(self):
        result, frappe_mock, record = self._run(
            {"nvfac_esta": "BCC", "nvfac_ueve": None},
            self._doc("E", "030"),
        )
        self.assertEqual(result, "D1")
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentDetail", "D1",
            {"nvfac_esta": "BCC", "nvfac_ueve": "030"},
        )
        record.assert_called_once()

    def test_origen_final_manda(self):
        result, frappe_mock, _record = self._run(
            {"nvfac_esta": "BCC", "nvfac_ueve": None},
            self._doc("E", "033"),
        )
        self.assertEqual(result, "D1")
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentDetail", "D1",
            {"nvfac_esta": "A", "nvfac_ueve": "033"},
        )

    def test_no_degrada_final_local(self):
        result, frappe_mock, record = self._run(
            {"nvfac_esta": "A", "nvfac_ueve": "033"},
            self._doc("E", "032"),
        )
        self.assertIsNone(result)
        frappe_mock.db.set_value.assert_not_called()
        record.assert_not_called()

    def test_sin_cambios_no_escribe_ni_duplica_historial(self):
        result, frappe_mock, record = self._run(
            {"nvfac_esta": "E", "nvfac_ueve": "030"},
            self._doc("E", "030"),
        )
        self.assertIsNone(result)
        frappe_mock.db.set_value.assert_not_called()
        record.assert_not_called()

    def test_detalle_inexistente_no_hace_nada(self):
        result, frappe_mock, _adapter = self._run(
            {"nvfac_esta": "E", "nvfac_ueve": None},
            self._doc("E", "030"),
            detail_name=None,
        )
        self.assertIsNone(result)
        frappe_mock.db.set_value.assert_not_called()

    def test_linea_no_completada_no_reconcilia(self):
        line = MagicMock()
        line.get.return_value = 0
        with patch.object(ds, "reconcile_detail_from_line") as reconcile:
            ds._reconcile_completed_line(line, self._doc("E", "030"))
        reconcile.assert_not_called()

    def test_conflicto_de_finales_conserva_local_y_alerta(self):
        frappe_mock = MagicMock()
        frappe_mock.db.get_value.return_value = {
            "nvfac_esta": "A", "nvfac_ueve": "033"}
        with patch.dict(sys.modules, {"frappe": frappe_mock}), \
             patch.object(ds, "_get_existing_detail_name",
                          return_value="D1"), \
             patch.object(ds, "_record_origin_history") as history, \
             patch.object(ds, "_record_final_conflict") as conflict:
            result = ds.reconcile_detail_from_line(self._doc("E", "031"))
        self.assertIsNone(result)
        frappe_mock.db.set_value.assert_not_called()
        history.assert_not_called()
        conflict.assert_called_once()


class TestResolveUeveEnDetalle(unittest.TestCase):

    def _doc(self, state, ueve):
        doc = MagicMock()
        doc.get.side_effect = {"nvfac_esta": state, "nvfac_ueve": ueve}.get
        return doc

    def test_guarda_ueve_de_origen(self):
        doc = self._doc("E", None)
        ds._set_document_detail_fields(doc, {
            "Nvfac_esta": "E", "Nvfac_ueve": "030",
            "Nvfac_cont": 1, "Nvfac_nume": "F1", "Nvpro_ndoc": "N",
        })
        self.assertEqual(doc.nvfac_ueve, "030")

    def test_no_baja_ueve_final_local(self):
        doc = self._doc("A", "033")
        ds._set_document_detail_fields(doc, {
            "Nvfac_esta": "E", "Nvfac_ueve": "032",
            "Nvfac_cont": 1, "Nvfac_nume": "F1", "Nvpro_ndoc": "N",
        })
        self.assertEqual(doc.nvfac_esta, "A")
        self.assertEqual(doc.nvfac_ueve, "033")

    def test_conflicto_de_finales_conserva_estado_local(self):
        doc = self._doc("A", "033")
        ds._set_document_detail_fields(doc, {
            "Nvfac_esta": "E", "Nvfac_ueve": "031",
            "Nvfac_cont": 1, "Nvfac_nume": "F1", "Nvpro_ndoc": "N",
        })
        self.assertEqual(doc.nvfac_esta, "A")
        self.assertEqual(doc.nvfac_ueve, "033")


if __name__ == "__main__":
    unittest.main()

class _AttrDoc(dict):
    def __getattr__(self, name):
        return self.get(name)

    def __setattr__(self, name, value):
        self[name] = value


class TestManualPurchaseOrderPreservation(unittest.TestCase):
    """La OC manual y el estado SO frente al re-sync real."""

    def test_origen_vacio_preserva_oc_manual_y_so(self):
        doc = _AttrDoc(nvfac_esta="SO", qp_manual_purchase_order="OC-MANUAL")
        ds._set_document_detail_fields(
            doc, {"Nvfac_esta": "E", "Nvfac_orde": ""})
        self.assertEqual(doc["nvfac_orde"], "OC-MANUAL")
        self.assertEqual(doc["nvfac_esta"], "SO")

    def test_origen_con_oc_se_suma_a_la_manual_y_sale_de_so(self):
        doc = _AttrDoc(nvfac_esta="SO", qp_manual_purchase_order="OC-MANUAL")
        ds._set_document_detail_fields(
            doc, {"Nvfac_esta": "E", "Nvfac_orde": "OC-REAL"})
        self.assertEqual(doc["nvfac_orde"], "OC-REAL, OC-MANUAL")
        self.assertEqual(doc["nvfac_esta"], "E")

    def test_usuario_gestiono_oc_no_reinyecta_origen(self):
        # El usuario quito la OC del origen: el re-sync no debe volver a
        # agregarla (puede ser un error en el envio).
        doc = _AttrDoc(
            nvfac_esta="E",
            nvfac_orde="OC-NUEVA",
            qp_manual_purchase_order="OC-NUEVA",
            qp_manual_po_assigned_at="2026-12-01 10:00:00",
        )
        ds._set_document_detail_fields(
            doc, {"Nvfac_esta": "E", "Nvfac_orde": "OC-ORIGEN"})
        self.assertEqual(doc["nvfac_orde"], "OC-NUEVA")
        self.assertEqual(doc["nvfac_esta"], "E")

    def test_resolve_sync_state_protege_so(self):
        self.assertEqual(ds._resolve_sync_state("SO", "E", None), "SO")
        self.assertEqual(ds._resolve_sync_state("SO", "A", None), "A")


class TestCreateSyncLogSummary(unittest.TestCase):

    def test_response_se_guarda_como_resumen_sin_listado(self):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        log_doc = MagicMock()
        frappe_mock.new_doc.return_value = log_doc
        response = {
            "Result": 0,
            "Description": "",
            "LDocuments": [
                {"Nvfac_nume": "FV-SECRETA-1"},
                {"Nvfac_nume": "FV-SECRETA-2"},
            ],
        }
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.create_sync_log("SUP-1", "900", "ep", "payload-corto",
                               response, 200)
        self.assertNotIn("FV-SECRETA", log_doc.response)
        parsed = json.loads(log_doc.response)
        self.assertEqual(parsed["documents"], 2)
        self.assertEqual(log_doc.payload, "payload-corto")
        log_doc.insert.assert_called_once_with(ignore_permissions=True)


class TestSyncLineBookkeeping(unittest.TestCase):

    def test_mark_line_completed_usa_db_set_value_sin_version(self):
        frappe_mock = MagicMock()
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.mark_line_completed("900162414:SETT0501159")
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159",
            "is_completed", 1,
        )
        frappe_mock.get_doc.assert_not_called()

    def test_mark_arrived_final_usa_db_set_value_sin_version(self):
        frappe_mock = MagicMock()
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.mark_arrived_final("900162414:SETT0501159")
        self.assertEqual(frappe_mock.db.set_value.call_count, 2)
        frappe_mock.db.set_value.assert_any_call(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159",
            "arrived_final", 1,
        )
        frappe_mock.db.set_value.assert_any_call(
            "qp_SP_DocumentSyncLine", "900162414:SETT0501159",
            "is_completed", 1,
        )
        frappe_mock.get_doc.assert_not_called()


class TestLogSyncAttemptChildDirecto(unittest.TestCase):

    def test_inserta_child_directo_con_resumen_compacto(self):
        frappe_mock = MagicMock()
        frappe_mock.generate_hash.return_value = "ATT-1"
        frappe_mock.db.sql.return_value = []
        response = {
            "Result": 0,
            "Description": "",
            "Document": {"Detalle": [{"Nvdet_cont": 1}]},
            "lAttached": [{
                "Nvdoc_nomb": "f.pdf", "Nvdoc_tipo": "PDF",
                "Nvdoc_file": "JVBERi0xLjQK" + ("A" * 200000),
            }],
        }
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.log_sync_attempt("900162414:SETT0501159", "Success", None,
                                response)
        insert_calls = [
            call for call in frappe_mock.db.sql.call_args_list
            if "INSERT INTO `tabqp_SP_DetailSyncAttempt`" in call[0][0]
        ]
        self.assertEqual(len(insert_calls), 1)
        params = insert_calls[0][0][1]
        self.assertIn("900162414:SETT0501159", params)
        self.assertIn("Success", params)
        self.assertTrue(any("detail_lines" in str(p) for p in params))
        self.assertTrue(all("AAAA" not in str(p) for p in params))
        self.assertTrue(any(len(str(p)) == 40 for p in params))
        frappe_mock.get_doc.assert_not_called()

    def test_intento_repetido_actualiza_contador_y_fecha(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import (
            attempt_fingerprint,
            summarize_response,
        )
        frappe_mock = MagicMock()
        response = {"Result": 1, "Description": "No se encuentran documentos"}
        summary = summarize_response(response)
        fingerprint = attempt_fingerprint("Error", "No se encuentran documentos",
                                          summary)
        frappe_mock.db.sql.return_value = [{
            "name": "ROW-OLD", "fingerprint": fingerprint,
            "attempt_count": 2, "idx": 1,
        }]
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.log_sync_attempt("900162414:SETT0501159", "Error",
                                "No se encuentran documentos", response)
        sql_calls = frappe_mock.db.sql.call_args_list
        insert_calls = [
            call for call in sql_calls
            if "INSERT INTO `tabqp_SP_DetailSyncAttempt`" in call[0][0]
        ]
        update_calls = [
            call for call in sql_calls
            if "UPDATE `tabqp_SP_DetailSyncAttempt`" in call[0][0]
        ]
        self.assertEqual(insert_calls, [])
        self.assertEqual(len(update_calls), 1)
        params = update_calls[0][0][1]
        self.assertIn("ROW-OLD", params)
        self.assertIn(3, params)
