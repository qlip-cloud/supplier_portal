# -*- coding: utf-8 -*-
"""
test_auto_assign.py
===================
Pruebas unitarias para uses_cases/documenteme/auto_assign.py.

Nucleo puro: no requiere Frappe ni base de datos.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_auto_assign.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.auto_assign import (
    auto_assign,
    is_inventariable_oc_type,
    merge_user_preferences,
    resolve_assignee_emails,
    resolve_assignment,
    should_auto_assign,
    should_promote_pending_oc,
    valid_purchase_orders,
)


class TestIsInventariableOCType(unittest.TestCase):

    OC_TYPE_ROWS = [
        {"oc_type": "01", "is_inventariable": 1},
        {"oc_type": "02", "is_inventariable": 1},
        {"oc_type": "03", "is_inventariable": 0},
        {"oc_type": "04", "is_inventariable": 0},
    ]

    def test_oc_type_inventariable(self):
        self.assertTrue(is_inventariable_oc_type("01", self.OC_TYPE_ROWS))

    def test_oc_type_no_inventariable(self):
        self.assertFalse(is_inventariable_oc_type("03", self.OC_TYPE_ROWS))

    def test_oc_type_no_configurado_retorna_none(self):
        self.assertIsNone(is_inventariable_oc_type("99", self.OC_TYPE_ROWS))

    def test_sin_filas_retorna_none(self):
        self.assertIsNone(is_inventariable_oc_type("01", []))


class TestResolveAssigneeEmails(unittest.TestCase):

    OC_TYPE_ROWS = [
        {"oc_type": "01", "is_inventariable": 1},
        {"oc_type": "02", "is_inventariable": 1},
        {"oc_type": "03", "is_inventariable": 0},
        {"oc_type": "04", "is_inventariable": 0},
    ]

    ASSIGNMENT_ROWS = [
        {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com", "b@x.com"]},
        {"headquarter": "CAL", "oc_type": "01", "user_emails": ["e@x.com"]},
        {"headquarter": "BOG", "oc_type": "03", "user_emails": ["c@x.com"]},
        {"headquarter": None, "oc_type": "04", "user_emails": ["d@x.com"]},
    ]

    def test_inventariable_busca_par_exacto_sede(self):
        emails = resolve_assignee_emails("01", "BOG", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertEqual(emails, ["a@x.com", "b@x.com"])

    def test_inventariable_tipo_con_varias_sedes_elige_par_exacto(self):
        emails = resolve_assignee_emails("01", "CAL", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertEqual(emails, ["e@x.com"])

    def test_inventariable_sin_sede_configurada_retorna_vacio(self):
        emails = resolve_assignee_emails("02", "CAL", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertEqual(emails, [])

    def test_no_inventariable_busca_por_oc_type(self):
        emails = resolve_assignee_emails("03", "BOG", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertEqual(emails, ["c@x.com"])

    def test_no_inventariable_no_cruza_sedes(self):
        emails = resolve_assignee_emails("03", "CAL", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertEqual(emails, [])

    def test_no_inventariable_suma_sede_exacta_y_fila_sin_sede(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "03", "user_emails": ["bog@x.com"]},
            {"headquarter": "CAL", "oc_type": "03", "user_emails": ["cal@x.com"]},
            {"headquarter": "", "oc_type": "03", "user_emails": ["global@x.com"]},
            {"headquarter": "MED", "oc_type": "03", "user_emails": ["med@x.com"]},
        ]
        self.assertEqual(
            resolve_assignee_emails("03", "BOG", self.OC_TYPE_ROWS, rows),
            ["bog@x.com", "global@x.com"],
        )

    def test_no_inventariable_sin_sede_solo_fila_sin_sede(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "03", "user_emails": ["bog@x.com"]},
            {"headquarter": "", "oc_type": "03", "user_emails": ["global@x.com"]},
        ]
        self.assertEqual(
            resolve_assignee_emails("03", "", self.OC_TYPE_ROWS, rows),
            ["global@x.com"],
        )

    def test_no_inventariable_sin_sede_prefiere_especifica_sobre_fallback(self):
        rows = [
            {"headquarter": "", "oc_type": "03", "user_emails": ["ana@x.com"]},
            {"headquarter": "", "oc_type": "No aplica", "user_emails": ["beto@x.com"]},
        ]
        self.assertEqual(
            resolve_assignee_emails("03", "", self.OC_TYPE_ROWS, rows),
            ["ana@x.com"],
        )

    def test_oc_type_no_inventariable_sin_config_retorna_vacio(self):
        emails = resolve_assignee_emails("02", "CAL", self.OC_TYPE_ROWS, [])
        self.assertEqual(emails, [])

    def test_oc_type_sin_registrar_retorna_none(self):
        emails = resolve_assignee_emails("99", "BOG", self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS)
        self.assertIsNone(emails)

    def test_dedupe_emails_repetidos(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com", "b@x.com"]},
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com"]},
        ]
        emails = resolve_assignee_emails("01", "BOG", self.OC_TYPE_ROWS, rows)
        self.assertEqual(emails, ["a@x.com", "b@x.com"])

    def test_catch_all_para_contado_sin_oc(self):
        rows = [
            {"headquarter": "", "oc_type": "", "user_emails": ["a@x.com", "b@x.com"]},
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["c@x.com"]},
        ]
        emails = resolve_assignee_emails(None, None, self.OC_TYPE_ROWS, rows)
        self.assertEqual(emails, ["a@x.com", "b@x.com"])

    def test_catch_all_sin_fila_retorna_vacio(self):
        emails = resolve_assignee_emails(
            None, None, self.OC_TYPE_ROWS, self.ASSIGNMENT_ROWS
        )
        self.assertEqual(emails, [])

    def test_fallback_no_aplica_cuando_no_hay_match_especifico(self):
        rows = [
            {"headquarter": "", "oc_type": "No aplica", "user_emails": ["w@x.com"]},
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com"]},
        ]
        # No inventariable sin config exacta -> solo wildcard.
        self.assertEqual(
            resolve_assignee_emails("03", "CAL", self.OC_TYPE_ROWS, rows),
            ["w@x.com"],
        )
        # Inventariable sin par exacto (sede inexistente).
        self.assertEqual(
            resolve_assignee_emails("01", "CAL", self.OC_TYPE_ROWS, rows),
            ["w@x.com"],
        )
        # OC type no registrado.
        self.assertEqual(
            resolve_assignee_emails("99", "BOG", self.OC_TYPE_ROWS, rows),
            ["w@x.com"],
        )
        # Contado sin OC.
        self.assertEqual(
            resolve_assignee_emails(None, None, self.OC_TYPE_ROWS, rows),
            ["w@x.com"],
        )

    def test_no_aplica_no_se_suma_al_match_especifico(self):
        rows = [
            {"headquarter": "", "oc_type": "No aplica", "user_emails": ["w@x.com"]},
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com"]},
        ]
        # Hay match especifico (01/BOG): el fallback NO participa.
        self.assertEqual(
            resolve_assignee_emails("01", "BOG", self.OC_TYPE_ROWS, rows),
            ["a@x.com"],
        )

    def test_match_especifico_filtrado_no_cae_al_fallback(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["ana@x.com"],
             "user_preferences": {"ana@x.com": "Con Recepcion"}},
            {"headquarter": "", "oc_type": "No aplica", "user_emails": ["beto@x.com"]},
        ]
        self.assertEqual(
            resolve_assignee_emails(
                "01", "BOG", self.OC_TYPE_ROWS, rows, has_receipt=False),
            [],
        )

    def test_roles_se_expanden_via_callback_solo_de_la_fila_match(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com"],
             "user_roles": ["Alpla Compras"]},
            {"headquarter": "BOG", "oc_type": "03", "user_emails": ["c@x.com"],
             "user_roles": ["Alpla Finanzas"]},
        ]
        requested = []

        def roles_to_users_fn(roles):
            requested.append(list(roles))
            return ["a@x.com", "rol@x.com"]

        emails = resolve_assignee_emails(
            "01", "BOG", self.OC_TYPE_ROWS, rows, roles_to_users_fn
        )

        self.assertEqual(emails, ["a@x.com", "rol@x.com"])
        self.assertEqual(requested, [["Alpla Compras"]])

    def test_usuario_en_email_y_rol_se_asigna_una_vez(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["rol@x.com"],
             "user_roles": ["Alpla Compras"]},
        ]
        emails = resolve_assignee_emails(
            "01",
            "BOG",
            self.OC_TYPE_ROWS,
            rows,
            lambda roles: ["rol@x.com", "otro@x.com"],
        )
        self.assertEqual(emails, ["rol@x.com", "otro@x.com"])

    def test_fallback_roles_aplican_al_contado_sin_oc(self):
        rows = [
            {"headquarter": "CAL", "oc_type": "No aplica", "user_emails": [],
             "user_roles": ["Alpla Soporte"]},
        ]
        emails = resolve_assignee_emails(
            None, None, self.OC_TYPE_ROWS, rows, lambda roles: ["s@x.com"]
        )
        self.assertEqual(emails, ["s@x.com"])

    def test_sin_callback_sin_roles_mantiene_comportamiento(self):
        rows = [
            {"headquarter": "", "oc_type": "", "user_emails": ["a@x.com"],
             "user_roles": ["Alpla Finanzas"]},
        ]
        emails = resolve_assignee_emails(None, None, self.OC_TYPE_ROWS, rows)
        self.assertEqual(emails, ["a@x.com"])


class TestMergeUserPreferences(unittest.TestCase):

    def test_email_repetido_con_preferencias_distintas_queda_ambos(self):
        rows = [
            {"user_email": "a@x.com", "receipt_preference": "Sin Recepcion"},
            {"user_email": "a@x.com", "receipt_preference": "Con Recepcion"},
        ]
        self.assertEqual(
            merge_user_preferences(rows), {"a@x.com": "Ambos"})

    def test_email_repetido_con_misma_preferencia_se_conserva(self):
        rows = [
            {"user_email": "a@x.com", "receipt_preference": "Sin Recepcion"},
            {"user_email": "a@x.com", "receipt_preference": "Sin Recepcion"},
        ]
        self.assertEqual(
            merge_user_preferences(rows), {"a@x.com": "Sin Recepcion"})

    def test_emails_distintos_se_conservan(self):
        rows = [
            {"user_email": "a@x.com", "receipt_preference": "Con Recepcion"},
            {"user_email": "b@x.com", "receipt_preference": "Sin Recepcion"},
        ]
        self.assertEqual(merge_user_preferences(rows), {
            "a@x.com": "Con Recepcion",
            "b@x.com": "Sin Recepcion",
        })


class TestShouldAutoAssign(unittest.TestCase):

    def _invoice(self, **overrides):
        data = {
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }
        data.update(overrides)
        return data

    def _bank(self, amount):
        return [{"name": "R1", "amount": amount, "date": "2026-01-01", "qp_invoice": None}]

    def test_cumple_condicion(self):
        self.assertTrue(should_auto_assign(self._invoice(), self._bank(400)))

    def test_sin_orden_de_compra(self):
        self.assertFalse(should_auto_assign(self._invoice(nvfac_orde=None), self._bank(400)))

    def test_sin_recibos(self):
        self.assertTrue(should_auto_assign(self._invoice(), []))

    def test_recepciones_cubren_total_no_asigna(self):
        self.assertFalse(should_auto_assign(self._invoice(), self._bank(1000)))

    def test_recepciones_mayores_al_total_asigna(self):
        self.assertTrue(should_auto_assign(self._invoice(), self._bank(1200)))

    def test_recepciones_consumidas_por_otra_factura_asigna(self):
        bank = [{"name": "R1", "amount": 1000, "date": "2026-01-01", "qp_invoice": "FAC000"}]
        self.assertTrue(should_auto_assign(self._invoice(), bank))

    def test_ya_asignada(self):
        self.assertFalse(should_auto_assign(self._invoice(assigned_to="admin@x.com"), self._bank(400)))

    def test_ya_asignada_multiple(self):
        self.assertFalse(should_auto_assign(self._invoice(has_assigned_users=True), self._bank(400)))

    def test_fuera_de_cola(self):
        self.assertFalse(should_auto_assign(self._invoice(in_queue=False), self._bank(400)))


class TestAutoAssignOrchestration(unittest.TestCase):

    def _callbacks(self, oc_context, receipt_bank, emails, users, candidates,
                   resolve_rule_fn=None, po_exists_fn=None):
        calls = []

        def candidates_fn():
            return list(candidates)

        def get_oc_context_fn(purchase_order_number):
            return oc_context

        def get_receipt_bank_fn(purchase_order_number):
            return receipt_bank

        def resolve_emails_fn(oc_type, headquarter, has_receipt=None, invoice_type=None):
            return emails

        def resolve_users_fn(resolved_emails):
            return users

        def add_assignees_fn(sync_line_name, assignees):
            calls.append((sync_line_name, list(assignees)))

        return calls, {
            "candidates_fn": candidates_fn,
            "get_oc_context_fn": get_oc_context_fn,
            "get_receipt_bank_fn": get_receipt_bank_fn,
            "resolve_emails_fn": resolve_emails_fn,
            "resolve_users_fn": resolve_users_fn,
            "add_assignees_fn": add_assignees_fn,
            "resolve_rule_fn": resolve_rule_fn,
            "po_exists_fn": po_exists_fn,
        }

    def test_asigna_cuando_cumple_condicion(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=[{"name": "R1", "amount": 400, "date": "2026-01-01", "qp_invoice": None}],
            emails=["a@x.com", "b@x.com"],
            users=["a@x.com", "b@x.com"],
            candidates=candidates,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com", "b@x.com"])])

    def test_asigna_sin_recibo_de_compra(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=[],
            emails=["a@x.com", "b@x.com"],
            users=["a@x.com", "b@x.com"],
            candidates=candidates,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com", "b@x.com"])])

    def test_sin_usuarios_resueltos_no_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=[{"name": "R1", "amount": 400, "date": "2026-01-01", "qp_invoice": None}],
            emails=["a@x.com"],
            users=[],
            candidates=candidates,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_sin_oc_contexto_no_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context=None,
            receipt_bank=[{"name": "R1", "amount": 400, "date": "2026-01-01", "qp_invoice": None}],
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_ya_asignada_no_se_reescribe(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "assigned_to": "admin@x.com",
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=[{"name": "R1", "amount": 400, "date": "2026-01-01", "qp_invoice": None}],
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_contado_sin_regla_no_se_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": None,
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context=None,
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: None,
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_contado_no_action_no_se_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": None,
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context=None,
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: {"rule_code": "no_action"},
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_contado_se_asigna_siempre_con_flag_sin_oc(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": None,
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context=None,
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: None,
        )
        callbacks["cash_always_assign"] = True

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])

    def test_contado_se_asigna_siempre_con_flag_y_oc(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=[{"name": "R1", "amount": 1000, "date": "2026-01-01", "qp_invoice": None}],
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: None,
        )
        callbacks["cash_always_assign"] = True

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])

    def test_contado_rompe_regla_sin_oc_se_asigna_catch_all(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": None,
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context=None,
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: {"rule_code": "no_po"},
            po_exists_fn=lambda oc: bool(oc),
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])

    def test_contado_rompe_regla_no_receipt_con_oc_se_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "03", "headquarter": "BOG"},
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: {"rule_code": "no_receipt"},
            po_exists_fn=lambda oc: bool(oc),
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])

    def test_contado_cumple_regla_no_po_con_oc_no_se_asigna(self):
        candidates = [{
            "nvfac_nume": "FAC001",
            "nvfac_conv": "1",
            "nvfac_orde": "OC001",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }]
        calls, callbacks = self._callbacks(
            oc_context={"oc_type": "03", "headquarter": "BOG"},
            receipt_bank=None,
            emails=["a@x.com"],
            users=["a@x.com"],
            candidates=candidates,
            resolve_rule_fn=lambda doc: {"rule_code": "no_po"},
            po_exists_fn=lambda oc: bool(oc),
        )

        assigned = auto_assign(**callbacks)

        self.assertEqual(assigned, [])
        self.assertEqual(calls, [])

    def test_nota_credito_nunca_se_asigna(self):
        # NC (nvtip_docu == "C"): sin restriccion ni validacion, siempre se
        # aprueba. Aunque las condiciones de asignacion se cumplan, se salta.
        for nvtip in ("C", "F"):
            candidates = [{
                "nvfac_nume": "NC001",
                "nvtip_docu": nvtip,
                "nvfac_orde": "OC001",
                "nvfac_totp": 1000,
                "nvfac_stot": 1000,
                "assigned_to": None,
                "has_assigned_users": False,
                "in_queue": True,
            }]
            calls, callbacks = self._callbacks(
                oc_context={"oc_type": "01", "headquarter": "BOG"},
                receipt_bank=[],
                emails=["a@x.com"],
                users=["a@x.com"],
                candidates=candidates,
                resolve_rule_fn=lambda doc: {"rule_code": "no_po"},
                po_exists_fn=lambda oc: True,
            )
            assigned = auto_assign(**callbacks)
            if nvtip == "C":
                self.assertEqual(assigned, [])
                self.assertEqual(calls, [])
            else:
                self.assertEqual(assigned, ["NC001"])


if __name__ == "__main__":
    unittest.main()


class TestAutoAssignWithoutPo(unittest.TestCase):
    """Credito sin OC: flag assign_invoices_without_po (semantica A)."""

    def _callbacks(self, candidates, emails=None, users=None,
                   resolve_rule_fn=None, assign_without_po=True,
                   assign_when_no_action=None, receipt_bank=None,
                   oc_context=None, po_exists_fn=None):
        calls = []
        marked = []
        received = []

        def resolve_emails_fn(oc_type, headquarter, has_receipt=None,
                              invoice_type=None):
            received.append({
                "oc_type": oc_type,
                "headquarter": headquarter,
                "has_receipt": has_receipt,
                "invoice_type": invoice_type,
            })
            return list(emails or [])

        def add_assignees_fn(sync_line_name, assignees):
            calls.append((sync_line_name, list(assignees)))

        return calls, marked, received, {
            "candidates_fn": lambda names=None: list(candidates),
            "get_oc_context_fn": lambda po: oc_context,
            "get_receipt_bank_fn": lambda po: receipt_bank or [],
            "resolve_emails_fn": resolve_emails_fn,
            "resolve_users_fn": lambda resolved: list(resolved),
            "add_assignees_fn": add_assignees_fn,
            "resolve_rule_fn": resolve_rule_fn,
            "po_exists_fn": po_exists_fn or (lambda po: bool(po)),
            "assign_without_po": assign_without_po,
            "mark_pending_oc_fn": lambda name: marked.append(name),
            "assign_when_no_action": assign_when_no_action,
        }

    def _invoice(self, conv="2", orde=None, name="DETAIL-1",
                 assigned_to=None, has_assigned_users=False):
        return {
            "name": name,
            "nvfac_nume": "FAC001",
            "nvfac_orde": orde,
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "nvfac_conv": conv,
            "assigned_to": assigned_to,
            "has_assigned_users": has_assigned_users,
            "in_queue": True,
        }

    def test_flag_off_credito_sin_oc_no_asigna(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=["a@x.com"], assign_without_po=False)

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(marked, [])

    def test_flag_on_credito_sin_oc_asigna_catch_all(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=["a@x.com"])

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])
        self.assertEqual(marked, ["DETAIL-1"])
        self.assertEqual(received, [{
            "oc_type": None,
            "headquarter": None,
            "has_receipt": False,
            "invoice_type": "Credito",
        }])

    def test_flag_on_sin_destinatarios_no_asigna_pero_marca(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=[])

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(marked, ["DETAIL-1"])

    def test_flag_on_sin_usuarios_resueltos_marca_igual(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=["a@x.com"])
        callbacks["resolve_users_fn"] = lambda resolved: []

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(marked, ["DETAIL-1"])

    def test_flag_on_credito_con_oc_usa_flujo_normal(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(orde="OC001")], emails=["b@x.com"],
            oc_context={"oc_type": "01", "headquarter": "BOG"},
            receipt_bank=None)

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["b@x.com"])])
        self.assertEqual(marked, [])
        self.assertEqual(received[0]["invoice_type"], "Credito")
        self.assertEqual(received[0]["has_receipt"], False)

    def test_flag_on_credito_oc_inexistente_asigna_catch_all(self):
        # OC mal escrita (no existe): se trata como "sin OC" y se marca SO.
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(orde="OC REP 28996")], emails=["a@x.com"],
            po_exists_fn=lambda po: False)

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["a@x.com"])])
        self.assertEqual(marked, ["DETAIL-1"])
        self.assertEqual(received[0]["oc_type"], None)
        self.assertEqual(received[0]["headquarter"], None)
        self.assertEqual(received[0]["has_receipt"], False)
        self.assertEqual(received[0]["invoice_type"], "Credito")

    def test_flag_on_credito_oc_de_otro_proveedor_asigna_catch_all(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(orde="OC001")], emails=["a@x.com"],
            po_exists_fn=lambda po: True)
        callbacks["po_supplier_match_fn"] = lambda doc: False

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(marked, ["DETAIL-1"])

    def test_flag_on_contado_sin_oc_sin_regla_no_asigna(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(conv="1")], emails=["c@x.com"],
            resolve_rule_fn=lambda doc: None)

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(marked, [])

    def test_flag_on_contado_sin_oc_con_regla_asigna_con_tipo_contado(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(conv="1")], emails=["c@x.com"],
            resolve_rule_fn=lambda doc: {"rule_code": "no_po"})

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(received[0]["invoice_type"], "Contado")
        self.assertEqual(marked, [])

    def test_flag_on_ya_asignada_no_reasigna_pero_marca(self):
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice(assigned_to="u@x.com")], emails=["a@x.com"])

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(marked, ["DETAIL-1"])

    def test_knob_futuro_no_action_no_asigna(self):
        rule = lambda doc: {"rule_code": "no_action"}
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=["a@x.com"], resolve_rule_fn=rule,
            assign_when_no_action=False)

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(marked, [])

    def test_knob_futuro_no_action_con_default_asigna(self):
        rule = lambda doc: {"rule_code": "no_action"}
        calls, marked, received, callbacks = self._callbacks(
            [self._invoice()], emails=["a@x.com"], resolve_rule_fn=rule)

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(marked, ["DETAIL-1"])


class TestResolveAssignmentHierarchy(unittest.TestCase):
    """Jerarquia estricta especifica -> general sede -> general oc_type -> global."""

    ROWS = [
        {"headquarter": "BOG", "oc_type": "01", "user_emails": ["specific@x.com"]},
        {"headquarter": "BOG", "oc_type": "", "user_emails": ["sede@x.com"]},
        {"headquarter": "", "oc_type": "01", "user_emails": ["type@x.com"]},
        {"headquarter": "", "oc_type": "", "user_emails": ["global@x.com"]},
    ]

    def test_especifica_gana(self):
        plan = resolve_assignment("01", "BOG", [], self.ROWS)
        self.assertEqual(plan["level"], "specific")
        self.assertEqual(plan["emails"], ["specific@x.com"])

    def test_general_sede_gana_sobre_general_oc_type(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "", "user_emails": ["sede@x.com"]},
            {"headquarter": "", "oc_type": "01", "user_emails": ["type@x.com"]},
            {"headquarter": "", "oc_type": "", "user_emails": ["global@x.com"]},
        ]
        plan = resolve_assignment("01", "BOG", [], rows)
        self.assertEqual(plan["level"], "general_sede")
        self.assertEqual(plan["emails"], ["sede@x.com"])

    def test_general_oc_type_sin_sede(self):
        rows = [
            {"headquarter": "", "oc_type": "01", "user_emails": ["type@x.com"]},
            {"headquarter": "", "oc_type": "", "user_emails": ["global@x.com"]},
        ]
        plan = resolve_assignment("01", "BOG", [], rows)
        self.assertEqual(plan["level"], "general_oc_type")
        self.assertEqual(plan["emails"], ["type@x.com"])

    def test_global(self):
        rows = [{"headquarter": "", "oc_type": "", "user_emails": ["global@x.com"]}]
        plan = resolve_assignment("01", "BOG", [], rows)
        self.assertEqual(plan["level"], "global")
        self.assertEqual(plan["emails"], ["global@x.com"])

    def test_sin_match(self):
        rows = [{"headquarter": "CAL", "oc_type": "02", "user_emails": ["x@x.com"]}]
        plan = resolve_assignment("01", "BOG", [], rows)
        self.assertIsNone(plan["level"])
        self.assertEqual(plan["emails"], [])

    def test_is_oc_user_basta_una_fila_true(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["a@x.com"],
             "is_oc_user": 0},
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["b@x.com"],
             "is_oc_user": 1},
        ]
        plan = resolve_assignment("01", "BOG", [], rows)
        self.assertTrue(plan["is_oc_user"])
        self.assertEqual(plan["emails"], ["a@x.com", "b@x.com"])

    def test_invoice_type_filtra_antes_del_nivel(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "01", "user_emails": ["cash@x.com"],
             "invoice_type": "Contado"},
            {"headquarter": "BOG", "oc_type": "", "user_emails": ["sede@x.com"],
             "invoice_type": "Todos"},
        ]
        plan = resolve_assignment("01", "BOG", [], rows, invoice_type="Credito")
        self.assertEqual(plan["level"], "general_sede")
        self.assertEqual(plan["emails"], ["sede@x.com"])

    def test_no_inventariable_no_suma_especifica_y_generica(self):
        rows = [
            {"headquarter": "BOG", "oc_type": "03", "user_emails": ["specific@x.com"]},
            {"headquarter": "", "oc_type": "03", "user_emails": ["type@x.com"]},
        ]
        plan = resolve_assignment("03", "BOG", [], rows)
        self.assertEqual(plan["level"], "specific")
        self.assertEqual(plan["emails"], ["specific@x.com"])


class TestAutoAssignOrderUser(unittest.TestCase):
    """Orquestacion con usuario de la OC y alertas."""

    def _invoice(self, conv="2", name="D1"):
        return {
            "name": name,
            "nvfac_nume": "FAC001",
            "nvfac_orde": "OC001",
            "nvfac_stot": 1000,
            "nvfac_totp": 1000,
            "nvfac_conv": conv,
            "nvtip_docu": "F",
            "assigned_to": None,
            "has_assigned_users": False,
            "in_queue": True,
        }

    def _callbacks(self, plans, contexts, homologated=None, invoice=None,
                   receipt_bank=None, users=None, cash_always_assign=False):
        calls = []
        alerts = []
        invoice = invoice or self._invoice()
        contexts = contexts or {"OC001": {
            "oc_type": "01", "headquarter": "BOG"}}
        receipt_bank = receipt_bank or [
            {"name": "R1", "amount": 400, "date": "2026-01-01", "qp_invoice": None}]
        homologated = homologated or {}

        def plan_for(oc_type, headquarter, has_receipt=None, invoice_type=None):
            if callable(plans):
                return plans(oc_type, headquarter, has_receipt, invoice_type)
            return plans

        def resolve_users_fn(emails):
            return list(users) if users is not None else list(emails)

        def add_alert_fn(detail_name, message, alert_type):
            alerts.append((detail_name, message, alert_type))

        callbacks = {
            "candidates_fn": lambda names=None: [dict(invoice)],
            "get_oc_context_fn": lambda order: contexts.get(order),
            "get_receipt_bank_fn": lambda order: receipt_bank,
            "resolve_emails_fn": lambda *args, **kwargs: [],
            "resolve_assignment_fn": plan_for,
            "resolve_oc_user_fn": lambda user_id: homologated.get(user_id),
            "add_alert_fn": add_alert_fn,
            "resolve_users_fn": resolve_users_fn,
            "add_assignees_fn": lambda line, assignees: calls.append(
                (line, list(assignees))),
            "cash_always_assign": cash_always_assign,
        }
        return calls, alerts, callbacks

    def test_usuario_homologado_asigna_solo_usuario(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
            homologated={"U1": "ana@x.com"},
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["ana@x.com"])])
        self.assertEqual(alerts, [])

    def test_usuario_no_homologado_asigna_configurados_y_alerta(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["config@x.com"])])
        self.assertEqual(alerts, [(
            "D1",
            "No se asignó al usuario U1 (Ana) porque no está homologado.",
            "ErrorUrgente",
        )])

    def test_usuario_homologado_no_registrado_asigna_configurados_y_alerta(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        state = {"email": "ana@x.com", "homologated": True,
                 "registered": False, "enabled": False}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
            homologated={"U1": state},
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["config@x.com"])])
        self.assertEqual(alerts, [(
            "D1",
            "No se asignó al usuario Ana (ana@x.com) porque el correo no está "
            "registrado como usuario.",
            "ErrorUrgente",
        )])

    def test_usuario_homologado_deshabilitado_asigna_configurados_y_alerta(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        state = {"email": "ana@x.com", "homologated": True,
                 "registered": True, "enabled": False}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
            homologated={"U1": state},
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["config@x.com"])])
        self.assertEqual(alerts, [(
            "D1",
            "No se asignó al usuario Ana (ana@x.com) porque el usuario está "
            "deshabilitado.",
            "ErrorUrgente",
        )])

    def test_oc_sin_usuario_asigna_configurados(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(plan, {})

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["config@x.com"])])
        self.assertEqual(alerts, [])

    def test_is_oc_user_false_ignora_usuario(self):
        plan = {"level": "specific", "is_oc_user": False,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
            homologated={"U1": "ana@x.com"},
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["config@x.com"])])
        self.assertEqual(alerts, [])

    def test_nivel_sin_usuarios_alerta_configuracion(self):
        plan = {"level": "specific", "is_oc_user": False,
                "emails": [], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(plan, {})

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(alerts, [(
            "D1",
            "La configuración BOG/01 no tiene usuarios configurados.",
            "ErrorUrgente",
        )])

    def test_usuarios_filtrados_por_preferencia_no_alerta_configuracion(self):
        plan = {"level": "specific", "is_oc_user": False,
                "emails": [], "has_configured_users": True,
                "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(plan, {})

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(alerts, [])

    def test_no_homologado_con_configurados_filtrados_solo_alerta_homologacion(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": [], "has_configured_users": True,
                "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
        )

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(alerts, [(
            "D1",
            "No se asignó al usuario U1 (Ana) porque no está homologado.",
            "ErrorUrgente",
        )])

    def test_no_homologado_sin_configurados_dos_alertas(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": [], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
        )

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(alerts, [
            ("D1",
             "No se asignó al usuario U1 (Ana) porque no está homologado.",
             "ErrorUrgente"),
            ("D1",
             "La configuración BOG/01 no tiene usuarios configurados.",
             "ErrorUrgente"),
        ])

    def test_sin_nivel_no_alerta(self):
        plan = {"level": None, "is_oc_user": False,
                "emails": [], "sede": None, "oc_type": None}
        calls, alerts, callbacks = self._callbacks(plan, {})

        self.assertEqual(auto_assign(**callbacks), [])
        self.assertEqual(calls, [])
        self.assertEqual(alerts, [])

    def test_multi_oc_une_usuarios(self):
        invoice = self._invoice()
        invoice["nvfac_orde"] = "OC1, OC2"
        contexts = {
            "OC1": {"oc_type": "01", "headquarter": "BOG",
                    "oc_user_id": "U1", "oc_user_fullname": "Ana"},
            "OC2": {"oc_type": "03", "headquarter": "CAL",
                    "oc_user_id": "U2", "oc_user_fullname": "Beto"},
        }
        plans = {
            ("01", "BOG"): {"level": "specific", "is_oc_user": True,
                            "emails": [], "sede": "BOG", "oc_type": "01"},
            ("03", "CAL"): {"level": "specific", "is_oc_user": True,
                            "emails": [], "sede": "CAL", "oc_type": "03"},
        }

        def plan_for(oc_type, headquarter, has_receipt=None, invoice_type=None):
            return plans.get((oc_type, headquarter))

        calls, alerts, callbacks = self._callbacks(
            plan_for, contexts,
            homologated={"U1": "u1@x.com", "U2": "u2@x.com"},
            invoice=invoice,
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["u1@x.com", "u2@x.com"])])
        self.assertEqual(alerts, [])

    def test_contado_con_oc_usa_usuario(self):
        plan = {"level": "specific", "is_oc_user": True,
                "emails": ["config@x.com"], "sede": "BOG", "oc_type": "01"}
        calls, alerts, callbacks = self._callbacks(
            plan,
            {"OC001": {"oc_type": "01", "headquarter": "BOG",
                       "oc_user_id": "U1", "oc_user_fullname": "Ana"}},
            homologated={"U1": "ana@x.com"},
            invoice=self._invoice(conv="1"),
            cash_always_assign=True,
        )

        self.assertEqual(auto_assign(**callbacks), ["FAC001"])
        self.assertEqual(calls, [("FAC001", ["ana@x.com"])])
        self.assertEqual(alerts, [])


class TestValidPurchaseOrders(unittest.TestCase):
    """Helper compartido: OC de la factura que existen y son del proveedor."""

    def test_retorna_solo_oc_existentes_y_del_proveedor(self):
        invoice = {
            "nvfac_orde": "OC1, OC2, OC3",
            "nvpro_ndoc": "900",
        }
        valid = valid_purchase_orders(
            invoice,
            po_exists_fn=lambda order: order in ("OC1", "OC2", "OC3"),
            po_supplier_match_fn=lambda probe: probe.get("nvfac_orde") == "OC2",
        )
        self.assertEqual(valid, ["OC2"])

    def test_sin_oc_retorna_vacio(self):
        self.assertEqual(valid_purchase_orders({}, None, None), [])

    def test_oc_inexistente_no_es_valida(self):
        invoice = {"nvfac_orde": "OC1", "nvpro_ndoc": "900"}
        valid = valid_purchase_orders(
            invoice,
            po_exists_fn=lambda order: False,
            po_supplier_match_fn=lambda probe: True,
        )
        self.assertEqual(valid, [])


class TestShouldPromotePendingOc(unittest.TestCase):
    """SO con OC valida debe salir de Sin OC."""

    def test_so_con_oc_valida_se_promueve(self):
        self.assertTrue(should_promote_pending_oc(
            {"nvfac_esta": "SO"}, ["54395"]))

    def test_so_sin_oc_valida_no_se_promueve(self):
        self.assertFalse(should_promote_pending_oc(
            {"nvfac_esta": "SO"}, []))

    def test_estado_distinto_de_so_no_se_promueve(self):
        self.assertFalse(should_promote_pending_oc(
            {"nvfac_esta": "E"}, ["54395"]))

    def test_sin_documento_no_se_promueve(self):
        self.assertFalse(should_promote_pending_oc(None, ["54395"]))
