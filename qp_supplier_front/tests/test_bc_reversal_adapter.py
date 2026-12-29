# -*- coding: utf-8 -*-
"""
test_bc_reversal_adapter.py
===========================
Pruebas del aviso de reversion a BC dentro del flujo de revertir creacion
(`infrastructure/adapters/bc_reversal_adapter.py`).

Sin Frappe real: se inyecta un frappe falso y las funciones de transporte
(HTTP DELETE y token) como callbacks.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_bc_reversal_adapter.py -v
"""
import json
import unittest
from unittest.mock import patch

from qp_supplier_front.infrastructure.adapters import bc_reversal_adapter


class _FakeResponse(object):

    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body) if body is not None else ""

    def json(self):
        if self._body is None:
            raise ValueError("sin json")
        return self._body


class _FakeEnvironment(object):

    name = "2ec6e55d0d"

    def __init__(self):
        self.received = None

    def get_url_with_company(self, endpoint_url):
        self.received = endpoint_url
        return (
            "https://api.businesscentral.dynamics.com/v2.0/TENANT/PRUEBAS/"
            "ODataV4/Company('DAVITA')/" + endpoint_url
        )


class _FakeEndpoint(object):

    def __init__(
        self,
        url="FacturaCompra(Document_Type='{document_type}',No='{no}')",
    ):
        self.setup = "md_bc"
        self.type_url = "with_company"
        self.request = "DELETE"
        self.url = url


class _FakeSetup(object):
    enviroment = "2ec6e55d0d"


class _FakeDB(object):

    def __init__(self, pi_invoice_id=None, pi_sync_flow="BC", pibc_name=None):
        self.pi_invoice_id = pi_invoice_id
        self.pi_sync_flow = pi_sync_flow
        self.pibc_name = pibc_name
        self.calls = []

    def get_value(self, doctype, name_or_filters, field):
        self.calls.append((doctype, name_or_filters, field))
        if doctype == "qp_SP_PurchaseInvoice":
            if field == "invoice_id":
                return self.pi_invoice_id
            if field == "qp_sync_flow":
                return self.pi_sync_flow
        if doctype == "qp_SP_PurchaseInvoiceBC":
            return self.pibc_name
        return None


class _FakeFrappe(object):

    def __init__(self, db=None, endpoint=None, environment=None,
                 get_doc_error=None):
        self.db = db or _FakeDB()
        self.endpoint = endpoint or _FakeEndpoint()
        self.environment = environment or _FakeEnvironment()
        self.get_doc_error = get_doc_error
        self.errors = []

    def get_doc(self, doctype, name=None):
        if self.get_doc_error:
            raise self.get_doc_error
        if doctype == "qp_md_Endpoint":
            return self.endpoint
        if doctype == "qp_md_Setup":
            return _FakeSetup()
        if doctype == "qp_md_Enviroment":
            return self.environment
        raise AssertionError("doctype inesperado: {}".format(doctype))

    def log_error(self, message=None, title=None):
        self.errors.append((title, message))


class TestPureHelpers(unittest.TestCase):

    def test_render_reversal_url(self):
        url = bc_reversal_adapter.render_reversal_url(
            "FacturaCompra(Document_Type='{document_type}',No='{no}')",
            "Invoice",
            "0041332",
        )
        self.assertEqual(
            url,
            "FacturaCompra(Document_Type='Invoice',No='0041332')",
        )

    def test_render_sin_url_falla(self):
        with self.assertRaises(ValueError):
            bc_reversal_adapter.render_reversal_url("", "Invoice", "0041332")

    def test_resolve_document_type(self):
        self.assertEqual(
            bc_reversal_adapter.resolve_document_type("C"), "Credit Memo"
        )
        self.assertEqual(
            bc_reversal_adapter.resolve_document_type("F"), "Invoice"
        )
        self.assertEqual(
            bc_reversal_adapter.resolve_document_type(None), "Invoice"
        )

    def test_classify_delete_response(self):
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(204), "deleted"
        )
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(200), "deleted"
        )
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(404), "not_found"
        )
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(400), "error"
        )
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(500), "error"
        )
        self.assertEqual(
            bc_reversal_adapter.classify_delete_response(None), "error"
        )


class TestNotifyReversal(unittest.TestCase):

    def _notify(
        self,
        status_code=204,
        body=None,
        pi_invoice_id="0041332",
        pi_sync_flow="BC",
        pibc_name=None,
        nvtip_docu="F",
        endpoint=None,
        get_doc_error=None,
    ):
        environment = _FakeEnvironment()
        frappe = _FakeFrappe(
            db=_FakeDB(pi_invoice_id, pi_sync_flow, pibc_name),
            endpoint=endpoint,
            environment=environment,
            get_doc_error=get_doc_error,
        )
        calls = []

        def http_delete(url, headers):
            calls.append((url, headers))
            return _FakeResponse(status_code, body)

        doc = {"name": "D1", "nvtip_docu": nvtip_docu}
        result = bc_reversal_adapter.notify_reversal(
            doc,
            "motivo",
            frappe_module=frappe,
            http_delete_fn=http_delete,
            token_getter=lambda environment_name: "TOKEN123",
            log_fn=lambda payload, data, raw: None,
        )
        return result, frappe, environment, calls

    def test_delete_factura_exitosa(self):
        result, frappe, environment, calls = self._notify(status_code=204)
        self.assertEqual(result["outcome"], "deleted")
        self.assertEqual(result["status_code"], 204)
        self.assertTrue(result["notified"])
        self.assertEqual(result["no"], "0041332")
        self.assertEqual(len(calls), 1)
        url, headers = calls[0]
        self.assertEqual(
            environment.received,
            "FacturaCompra(Document_Type='Invoice',No='0041332')",
        )
        self.assertTrue(
            url.endswith(
                "/Company('DAVITA')/"
                "FacturaCompra(Document_Type='Invoice',No='0041332')"
            )
        )
        self.assertEqual(headers["Authorization"], "Bearer TOKEN123")
        self.assertEqual(headers["If-Match"], "*")
        self.assertEqual(frappe.errors, [])

    def test_delete_nota_credito_usa_credit_memo(self):
        result, frappe, environment, calls = self._notify(
            nvtip_docu="C",
        )
        self.assertEqual(result["outcome"], "deleted")
        self.assertEqual(
            environment.received,
            "FacturaCompra(Document_Type='Credit Memo',No='0041332')",
        )

    def test_404_es_not_found_y_no_se_trata_como_exito(self):
        body = {
            "error": {
                "code": "BadRequest_ResourceNotFound",
                "message": (
                    "Resource not found for the segment 'FacturaCompra'. "
                    "CorrelationId:  1a2cc2f7-65e3-4e0f-9dcf-5a07e33bc7f1."
                ),
            }
        }
        result, frappe, environment, calls = self._notify(
            status_code=404, body=body,
        )
        self.assertEqual(result["outcome"], "not_found")
        self.assertEqual(result["status_code"], 404)
        self.assertFalse(result["notified"])
        self.assertIn("Resource not found", result["detail"])
        self.assertEqual(len(calls), 1)

    def test_200_tambien_es_exito(self):
        result, frappe, environment, calls = self._notify(status_code=200)
        self.assertEqual(result["outcome"], "deleted")
        self.assertTrue(result["notified"])
        self.assertEqual(len(calls), 1)

    def test_500_es_error(self):
        result, frappe, environment, calls = self._notify(
            status_code=500, body={"error": {"code": "InternalServerError"}},
        )
        self.assertEqual(result["outcome"], "error")
        self.assertEqual(result["status_code"], 500)
        self.assertFalse(result["notified"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(frappe.errors)

    def test_flujo_gp_no_llama_bc(self):
        result, frappe, environment, calls = self._notify(
            pi_sync_flow="GP",
        )
        self.assertEqual(result["outcome"], "skipped")
        self.assertEqual(calls, [])

    def test_pibc_sin_pi_usa_numero_de_la_pibc(self):
        result, frappe, environment, calls = self._notify(
            pi_invoice_id=None, pi_sync_flow=None, pibc_name="0049999",
        )
        self.assertEqual(result["outcome"], "deleted")
        self.assertEqual(
            environment.received,
            "FacturaCompra(Document_Type='Invoice',No='0049999')",
        )

    def test_sin_numero_bc_no_llama(self):
        result, frappe, environment, calls = self._notify(
            pi_invoice_id=None, pibc_name=None,
        )
        self.assertEqual(result["outcome"], "skipped")
        self.assertEqual(calls, [])

    def test_endpoint_mal_configurado_no_lanza(self):
        endpoint = _FakeEndpoint()
        endpoint.type_url = "without_company"
        result, frappe, environment, calls = self._notify(endpoint=endpoint)
        self.assertEqual(result["outcome"], "error")
        self.assertIn("type_url", result["detail"])
        self.assertEqual(calls, [])
        self.assertTrue(frappe.errors)

    def test_error_leyendo_config_no_lanza(self):
        result, frappe, environment, calls = self._notify(
            get_doc_error=RuntimeError("no existe endpoint"),
        )
        self.assertEqual(result["outcome"], "error")
        self.assertIn("no existe endpoint", result["detail"])
        self.assertEqual(calls, [])
        self.assertTrue(frappe.errors)

    def test_excepcion_http_devuelve_outcome_error(self):
        frappe = _FakeFrappe(
            db=_FakeDB(pi_invoice_id="0041332", pi_sync_flow="BC"),
        )

        def fail_http(url, headers):
            raise ConnectionError("bc down")

        result = bc_reversal_adapter.notify_reversal(
            {"name": "D1", "nvtip_docu": "F"},
            "motivo",
            frappe_module=frappe,
            http_delete_fn=fail_http,
            token_getter=lambda environment_name: "TOK",
            log_fn=lambda payload, data, raw: None,
        )
        self.assertEqual(result["outcome"], "error")
        self.assertIn("bc down", result["detail"])
        self.assertFalse(result["notified"])
        self.assertTrue(frappe.errors)

    def test_excepcion_token_devuelve_outcome_error_sin_http(self):
        frappe = _FakeFrappe(
            db=_FakeDB(pi_invoice_id="0041332", pi_sync_flow="BC"),
        )
        calls = []

        def fail_token(environment_name):
            raise RuntimeError("token caido")

        result = bc_reversal_adapter.notify_reversal(
            {"name": "D1", "nvtip_docu": "F"},
            "motivo",
            frappe_module=frappe,
            http_delete_fn=lambda url, headers: calls.append(1),
            token_getter=fail_token,
            log_fn=lambda payload, data, raw: None,
        )
        self.assertEqual(result["outcome"], "error")
        self.assertIn("token caido", result["detail"])
        self.assertEqual(calls, [])
        self.assertTrue(frappe.errors)

    def test_default_transport_usa_requests_delete_con_timeout(self):
        environment = _FakeEnvironment()
        frappe = _FakeFrappe(
            db=_FakeDB(pi_invoice_id="0041332", pi_sync_flow="BC"),
            environment=environment,
        )
        response = _FakeResponse(status_code=204, body={})
        with patch("requests.delete", return_value=response) as delete:
            result = bc_reversal_adapter.notify_reversal(
                {"name": "D1", "nvtip_docu": "F"},
                "motivo",
                frappe_module=frappe,
                token_getter=lambda environment_name: "TOK",
                log_fn=lambda payload, data, raw: None,
            )
        self.assertEqual(result["outcome"], "deleted")
        self.assertEqual(
            delete.call_args[1]["timeout"],
            bc_reversal_adapter.DELETE_TIMEOUT_SECONDS,
        )
        self.assertEqual(delete.call_args[1]["headers"]["If-Match"], "*")
        self.assertTrue(
            delete.call_args[0][0].endswith(
                "/Company('DAVITA')/"
                "FacturaCompra(Document_Type='Invoice',No='0041332')"
            )
        )


if __name__ == "__main__":
    unittest.main()
