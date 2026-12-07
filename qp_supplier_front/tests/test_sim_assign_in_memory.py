# -*- coding: utf-8 -*-
"""
test_sim_assign_in_memory.py
=============================
Asignacion automatica simulada en memoria: las facturas de credito con OC
sin combinacion exacta de recepciones (banco) quedan asignadas a los usuarios
de qp_SP_AssignmentConfig; las cubiertas de credito no. En BC el contado se
asigna SIEMPRE (su aprobacion automatica esta deshabilitada temporalmente).

Ejecutar con: python -m unittest qp_supplier_front.tests.test_sim_assign_in_memory -v
"""
import unittest

from qp_supplier_front.simulation import assign_memory
from qp_supplier_front.simulation import references_memory
from qp_supplier_front.simulation import seeds
from qp_supplier_front.simulation.store import MemoryStore

SIM_NIT = "999999999"


def _seed_doc(store, nume, estado, orde, stot, conv):
    name = "{}:{}".format(SIM_NIT, nume)
    store.insert("qp_SP_DocumentDetail", {
        "name": name,
        "nvfac_nume": nume,
        "nvpro_ndoc": SIM_NIT,
        "nvfac_esta": estado,
        "nvfac_ueve": "",
        "nvfac_orde": orde,
        "nvfac_stot": stot,
        "nvfac_totp": stot,
        "nvfac_conv": conv,
        "document_sync_line": name,
    })
    store.insert("qp_SP_DocumentSyncLine", {
        "name": name,
        "nvfac_nume": nume,
        "assigned_to": None,
        "is_completed": 1,
    })


class TestSimAssignInMemory(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_scenario(self.store)
        # Cubierta (no se asigna) y descubiertas (se asignan).
        _seed_doc(self.store, "SIM-POB-0001", "E", "PO-POB-0001", 1000, "2")
        _seed_doc(self.store, "SIM-POB-0003", "E", "PO-POB-0003", 2500, "2")
        _seed_doc(self.store, "SIM-POC-0001", "E", "PO-POC-0001", 1000, "2")
        # Contado con OC y contado sin OC: en BC el contado se asigna siempre
        # (su aprobacion automatica esta deshabilitada), asi que ambos entran.
        _seed_doc(self.store, "SIM-FAC-0003", "E", "PO-SIM-0001", 400000, "1")
        _seed_doc(self.store, "SIM-FAC-0004", "E", "", 600000, "1")

    def test_asigna_solo_descubiertas(self):
        assigned = assign_memory.run_auto_assign(self.store)
        self.assertEqual(
            sorted(assigned),
            ["999999999:SIM-FAC-0003",
             "999999999:SIM-FAC-0004",
             "999999999:SIM-POB-0003",
             "999999999:SIM-POC-0001"],
        )

    def test_add_assignees_es_idempotente_y_agrega_child(self):
        line = "999999999:SIM-POB-0003"
        assign_memory.run_auto_assign(self.store)
        assign_memory.run_auto_assign(self.store)
        rows = self.store.query(
            "qp_SP_SyncLineAssignedUser", filters={"parent": line})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["user"], seeds.ASSIGNEE_EMAIL)

    def test_contado_y_descubiertas_reciben_asignacion_y_credito_cubierto_no(self):
        assign_memory.run_auto_assign(self.store)
        for nume in ("SIM-POB-0003", "SIM-POC-0001",
                     "SIM-FAC-0003", "SIM-FAC-0004"):
            self.assertGreater(self.store.count(
                "qp_SP_SyncLineAssignedUser",
                filters={"parent": "{}:{}".format(SIM_NIT, nume)}), 0)
        # Credito cubierto: no se asigna.
        self.assertEqual(self.store.count(
            "qp_SP_SyncLineAssignedUser",
            filters={"parent": "{}:{}".format(SIM_NIT, "SIM-POB-0001")}), 0)


class TestSimAssignRolesInMemory(unittest.TestCase):

    def test_role_users_resuelve_por_rol_en_store(self):
        store = MemoryStore()
        store.insert("Has Role", {
            "name": "HR-1",
            "parent": "rol@sim.local",
            "parenttype": "User",
            "role": "ROL1",
        })
        store.insert("Has Role", {
            "name": "HR-2",
            "parent": "rol@sim.local",
            "parenttype": "User",
            "role": "ROL2",
        })
        self.assertEqual(assign_memory._role_users(store, ["ROL1"]), ["rol@sim.local"])
        self.assertEqual(assign_memory._role_users(store, ["ROL3"]), [])
        self.assertEqual(assign_memory._role_users(store, []), [])

    def test_assignee_emails_wildcard_incluye_usuarios_por_rol(self):
        store = MemoryStore()
        store.insert("qp_SP_AssignmentConfig", {
            "name": "C-NA", "oc_type": "No aplica", "headquarter": "",
        })
        store.insert("qp_SP_AssignmentConfigRole", {
            "name": "R1",
            "parent": "C-NA",
            "parenttype": "qp_SP_AssignmentConfig",
            "role": "ROL1",
        })
        store.insert("qp_SP_AssignmentConfigRole", {
            "name": "R2",
            "parent": "C-NA",
            "parenttype": "qp_SP_AssignmentConfig",
            "role": "ROL2",
        })
        store.insert("Has Role", {
            "name": "HR-1",
            "parent": "rol@sim.local",
            "parenttype": "User",
            "role": "ROL1",
        })
        emails = assign_memory._assignee_emails(store, None, None)
        self.assertEqual(emails, ["rol@sim.local"])


class TestSimAssignReceiptPreferenceInMemory(unittest.TestCase):

    def _seed_store(self):
        store = MemoryStore()
        seeds.seed_oc_type(store, "COMPRA")
        for email in ("ambos@sim.local", "con@sim.local", "sin@sim.local"):
            seeds.seed_user(store, email)
        seeds.seed_assignment_config(
            store, "CFG-PREF", oc_type="COMPRA", headquarter="",
            user_emails=["ambos@sim.local", "con@sim.local", "sin@sim.local"],
            user_preferences={
                "ambos@sim.local": "Ambos",
                "con@sim.local": "Con Recepcion",
                "sin@sim.local": "Sin Recepcion",
            },
        )
        return store

    def _assigned_users(self, store, line):
        return sorted(store.query(
            "qp_SP_SyncLineAssignedUser",
            filters={"parent": line},
            pluck="user",
        ))

    def test_assignee_emails_filtra_por_preferencia(self):
        store = self._seed_store()

        self.assertEqual(
            assign_memory._assignee_emails(
                store, "COMPRA", "", has_receipt=True),
            ["ambos@sim.local", "con@sim.local"],
        )
        self.assertEqual(
            assign_memory._assignee_emails(
                store, "COMPRA", "", has_receipt=False),
            ["ambos@sim.local", "sin@sim.local"],
        )
        self.assertEqual(
            assign_memory._assignee_emails(store, "COMPRA", ""),
            ["ambos@sim.local", "con@sim.local", "sin@sim.local"],
        )

    def test_run_auto_assign_asigna_segun_recepcion(self):
        store = self._seed_store()
        seeds.seed_purchase_order(
            store, "PO-CON", headquarter="", oc_type="COMPRA")
        seeds.seed_purchase_order(
            store, "PO-SIN", headquarter="", oc_type="COMPRA")
        seeds.seed_purchase_receipt(store, "REC-CON", "PO-CON", 100)
        _seed_doc(store, "PREF-CON", "E", "PO-CON", 1000, "2")
        _seed_doc(store, "PREF-SIN", "E", "PO-SIN", 1000, "2")

        assigned = assign_memory.run_auto_assign(store)

        self.assertEqual(sorted(assigned), [
            "{}:PREF-CON".format(SIM_NIT),
            "{}:PREF-SIN".format(SIM_NIT),
        ])
        self.assertEqual(
            self._assigned_users(store, "{}:PREF-CON".format(SIM_NIT)),
            ["ambos@sim.local", "con@sim.local"],
        )
        self.assertEqual(
            self._assigned_users(store, "{}:PREF-SIN".format(SIM_NIT)),
            ["ambos@sim.local", "sin@sim.local"],
        )


class TestMemoryPoSupplierMatch(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.store.insert("qp_SP_Supplier", {
            "name": "S1", "tax_id": SIM_NIT}, name="S1")
        self.store.insert("qp_SP_Supplier", {
            "name": "S2", "tax_id": "OTHER"}, name="S2")

    def _doc(self, po="OC1"):
        return {"nvfac_orde": po, "nvpro_ndoc": SIM_NIT}

    def _po(self, supplier):
        self.store.insert("qp_SP_PurchaseOrder", {
            "name": "OC1", "supplier": supplier}, name="OC1")

    def test_mismo_proveedor(self):
        self._po("S1")
        self.assertTrue(references_memory.memory_po_supplier_match(
            self.store, self._doc()))

    def test_otro_proveedor(self):
        self._po("S2")
        self.assertFalse(references_memory.memory_po_supplier_match(
            self.store, self._doc()))

    def test_po_sin_supplier_no_bloquea(self):
        self.store.insert("qp_SP_PurchaseOrder", {"name": "OC1"}, name="OC1")
        self.assertTrue(references_memory.memory_po_supplier_match(
            self.store, self._doc()))

    def test_sin_oc(self):
        self.assertFalse(references_memory.memory_po_supplier_match(
            self.store, self._doc(po="")))


if __name__ == "__main__":
    unittest.main()

class TestSimAssignWithoutPoInMemory(unittest.TestCase):
    """Credito sin OC con el flag assign_invoices_without_po en memoria."""

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_scenario(self.store)
        seeds.seed_user(self.store, "credito@sim.local",
                        full_name="Credito Sin OC")
        seeds.seed_assignment_config(
            self.store, "CFG-CRE", oc_type="", headquarter="",
            user_emails=["credito@sim.local"], invoice_type="Credito",
        )
        _seed_doc(self.store, "SIM-CRE-NOOC", "E", "", 1000, "2")
        _seed_doc(self.store, "SIM-CAS-NOOC", "E", "", 1000, "1")
        self._set_flag(1)

    def _set_flag(self, value):
        self.store.set_value(
            "qp_SP_MasterSetup", seeds.MASTER_SETUP_NAME,
            "assign_invoices_without_po", value,
        )

    def test_credito_sin_oc_se_asigna_y_marca_so(self):
        name = "{}:{}".format(SIM_NIT, "SIM-CRE-NOOC")
        assigned = assign_memory.run_auto_assign(self.store)

        self.assertIn(name, assigned)
        self.assertEqual(
            self.store.get_value(
                "qp_SP_DocumentDetail", name, "nvfac_esta"),
            "SO",
        )
        users = [
            row.get("user")
            for row in self.store.query(
                "qp_SP_SyncLineAssignedUser", filters={"parent": name})
        ]
        self.assertIn(seeds.ASSIGNEE_EMAIL, users)
        self.assertIn("credito@sim.local", users)

    def test_credito_sin_oc_no_registra_transicion_inicial(self):
        name = "{}:{}".format(SIM_NIT, "SIM-CRE-NOOC")

        assign_memory.run_auto_assign(self.store)

        entries = self.store.query(
            "qp_SP_TimelineEntry", filters={"parent": name})
        state_entries = [
            row for row in entries if row.get("entry_type") == "estado"]
        self.assertEqual(state_entries, [])

    def test_contado_no_recibe_el_grupo_de_credito(self):
        name = "{}:{}".format(SIM_NIT, "SIM-CAS-NOOC")
        assign_memory.run_auto_assign(self.store)

        users = [
            row.get("user")
            for row in self.store.query(
                "qp_SP_SyncLineAssignedUser", filters={"parent": name})
        ]
        self.assertIn(seeds.ASSIGNEE_EMAIL, users)
        self.assertNotIn("credito@sim.local", users)
        self.assertNotEqual(
            self.store.get_value(
                "qp_SP_DocumentDetail", name, "nvfac_esta"),
            "SO",
        )

    def test_credito_sin_oc_marca_so_aunque_no_haya_destinatarios(self):
        name = "{}:{}".format(SIM_NIT, "SIM-CRE-NOOC")
        self.store.delete("qp_SP_AssignmentConfig", "CFG-SIN-OC-CREDITO")
        self.store.delete("qp_SP_AssignmentConfig", "CFG-CRE")

        assigned = assign_memory.run_auto_assign(self.store)

        self.assertNotIn(name, assigned)
        self.assertEqual(
            self.store.get_value(
                "qp_SP_DocumentDetail", name, "nvfac_esta"),
            "SO",
        )

    def test_flag_off_credito_sin_oc_no_se_asigna(self):
        self._set_flag(0)
        name = "{}:{}".format(SIM_NIT, "SIM-CRE-NOOC")

        assigned = assign_memory.run_auto_assign(self.store)

        self.assertNotIn(name, assigned)
        self.assertEqual(
            self.store.get_value(
                "qp_SP_DocumentDetail", name, "nvfac_esta"),
            "E",
        )


class TestSimRejectWithoutPoInMemory(unittest.TestCase):
    """Credito sin OC con el flag: no entra al rechazo automatico."""

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_scenario(self.store)
        seeds.seed_user(self.store, "credito@sim.local",
                        full_name="Credito Sin OC")
        seeds.seed_assignment_config(
            self.store, "CFG-CRE", oc_type="", headquarter="",
            user_emails=["credito@sim.local"], invoice_type="Credito",
        )
        _seed_doc(self.store, "SIM-CRE-NOOC", "E", "", 1000, "2")

    def _run(self):
        from unittest.mock import patch
        from qp_supplier_front.simulation import reject_memory
        name = "{}:{}".format(SIM_NIT, "SIM-CRE-NOOC")
        with patch(
            "qp_supplier_front.resources.documenteme.runtime.is_simulation_enabled",
            return_value=True,
        ):
            result = reject_memory.run_reject(self.store, [name])
        return name, result

    def test_flag_on_no_rechaza(self):
        self.store.set_value(
            "qp_SP_MasterSetup", seeds.MASTER_SETUP_NAME,
            "assign_invoices_without_po", 1,
        )
        name, result = self._run()
        self.assertEqual(result.get("rejected"), [])
        self.assertEqual(
            self.store.get_value(
                "qp_SP_DocumentDetail", name, "nvfac_esta"),
            "E",
        )

    def test_flag_off_rechaza(self):
        self.store.set_value(
            "qp_SP_MasterSetup", seeds.MASTER_SETUP_NAME,
            "assign_invoices_without_po", 0,
        )
        name, result = self._run()
        self.assertIn("SIM-CRE-NOOC", result.get("rejected") or [])


class TestSimAssignOrderUserInMemory(unittest.TestCase):

    def _seed(self, config_users=None, homologated=True, user_id="U1"):
        store = MemoryStore()
        seeds.seed_supplier(store, SIM_NIT)
        seeds.seed_sede(store, "HQ01")
        seeds.seed_oc_type(store, "COMPRA")
        seeds.seed_user(store, "ana@sim.local", full_name="Ana")
        for email in (config_users or []):
            seeds.seed_user(store, email)
        if homologated:
            seeds.seed_oc_user_homologation(store, user_id, "ana@sim.local")
        seeds.seed_assignment_config(
            store, "CFG-OC-USER", oc_type="COMPRA", headquarter="",
            user_emails=config_users, is_oc_user=1,
        )
        seeds.seed_purchase_order(
            store, "PO-OC-USER", headquarter="HQ01", oc_type="COMPRA",
            user_id=user_id, user_fullname="Ana",
        )
        _seed_doc(store, "SIM-OC-USER", "E", "PO-OC-USER", 1000, "2")
        return store

    def _users(self, store):
        return sorted(store.query(
            "qp_SP_SyncLineAssignedUser",
            filters={"parent": "{}:SIM-OC-USER".format(SIM_NIT)},
            pluck="user",
        ))

    def test_homologado_asigna_solo_usuario_oc(self):
        store = self._seed(config_users=["config@sim.local"])
        assigned = assign_memory.run_auto_assign(store)
        self.assertIn("{}:SIM-OC-USER".format(SIM_NIT), assigned)
        self.assertEqual(self._users(store), ["ana@sim.local"])

    def test_no_homologado_asigna_configurados_y_alerta(self):
        store = self._seed(
            config_users=["config@sim.local"], homologated=False)
        assign_memory.run_auto_assign(store)
        self.assertEqual(self._users(store), ["config@sim.local"])
        alerts = store.query(
            "qp_SP_Alert",
            filters={"parent": "{}:SIM-OC-USER".format(SIM_NIT),
                     "status": "Abierta"},
            pluck="alert_message",
        )
        self.assertEqual(alerts, [
            "No se asignó al usuario U1 (Ana) porque no está homologado."])

    def test_sin_homologacion_ni_configurados_alerta_configuracion(self):
        store = self._seed(config_users=[], homologated=False)
        assign_memory.run_auto_assign(store)
        self.assertEqual(self._users(store), [])
        alerts = sorted(store.query(
            "qp_SP_Alert",
            filters={"parent": "{}:SIM-OC-USER".format(SIM_NIT),
                     "status": "Abierta"},
            pluck="alert_message",
        ))
        self.assertEqual(alerts, [
            "La configuración No aplica/COMPRA no tiene usuarios configurados.",
            "No se asignó al usuario U1 (Ana) porque no está homologado.",
        ])
