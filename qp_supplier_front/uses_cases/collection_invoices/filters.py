# -*- coding: utf-8 -*-
"""
filters.py (uses_cases/collection_invoices)
===========================================
Nucleo puro de normalizacion de filtros del listado de facturas de collection
(qp_SP_PurchaseInvoice).

- Solo acepta claves conocidas (el front envia filtros arbitrarios).
- Fuerza el alcance del flujo `qp_sync_flow="COLLECTION"` en servidor.
- Traduce el estado de UI (`nvfac_esta`) al campo real (`qp_status`).
- Traduce el filtro virtual `nvtip_docu`: collection solo genera facturas
  (F); C/D no devuelven resultados.
- Traduce `nvpro_nomb` a los proveedores cuyo nombre coincide, usando el
  resolvedor inyectado (en real consulta Supplier/cuenta de cobro; en memoria
  usa el store).
"""

COLLECTION_SYNC_FLOW = "COLLECTION"

DIRECT_FILTER_FIELDS = ("nvpro_ndoc", "nvfac_nume", "nvfac_fech")
IGNORED_FILTER_KEYS = (
    "nvfac_esta",
    "qp_status",
    "nvpro_nomb",
    "nvtip_docu",
    "qp_sync_flow",
    "name",
    "doctype",
    "order_by",
)


def _is_empty(value):
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    text = str(value).strip()
    return text == "" or text == "0"


def _filter_value(value):
    """Extrae el valor escalar de un filtro Frappe [operador, valor]."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return value[1]
    return value


def extract_like_term(value):
    """Texto buscado a partir de un valor directo o filtro `like`."""
    raw = _filter_value(value)
    if isinstance(raw, dict):
        raw = raw.get("value")
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.startswith("%"):
        text = text.lstrip("%")
    if text.endswith("%"):
        text = text.rstrip("%")
    return text.strip()


def _impossible(result):
    result["name"] = ["in", []]
    result["qp_sync_flow"] = COLLECTION_SYNC_FLOW
    return result


def normalize_filters(raw_filters=None, supplier_ids_for_name=None,
                      supplier_id=None):
    """Normaliza los filtros recibidos del front para qp_SP_PurchaseInvoice.

    supplier_ids_for_name: callable(term) -> lista de ids de proveedor que
    coinciden con el nombre. Si no se provee, el filtro nvpro_nomb no puede
    resolver ningun proveedor (devuelve lista vacia).
    supplier_id: id de proveedor de la pagina (scope), si existe fuerza
    nvpro_ndoc a ese valor.
    """
    raw = raw_filters if isinstance(raw_filters, dict) else {}
    result = {}

    for field in DIRECT_FILTER_FIELDS:
        value = raw.get(field)
        if not _is_empty(value):
            result[field] = value

    status_value = raw.get("qp_status")
    if _is_empty(status_value):
        status_value = raw.get("nvfac_esta")
    if not _is_empty(status_value):
        result["qp_status"] = _filter_value(status_value)

    tipo_value = _filter_value(raw.get("nvtip_docu"))
    tipo_text = str(tipo_value or "").strip().upper()
    if tipo_text in ("C", "D"):
        return _impossible(result)
    if tipo_text and tipo_text not in ("0", "F"):
        return _impossible(result)

    name_filter = raw.get("nvpro_nomb")
    if not _is_empty(name_filter):
        term = extract_like_term(name_filter)
        ids = []
        if term and callable(supplier_ids_for_name):
            ids = supplier_ids_for_name(term) or []
        if not ids:
            return _impossible(result)
        result["supplier"] = ["in", sorted(set(ids))]

    if supplier_id:
        result["nvpro_ndoc"] = supplier_id

    result["qp_sync_flow"] = COLLECTION_SYNC_FLOW
    return result
