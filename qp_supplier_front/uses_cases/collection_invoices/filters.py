# -*- coding: utf-8 -*-
"""
filters.py (uses_cases/collection_invoices)
===========================================
Nucleo puro de saneamiento y normalizacion de filtros del listado de
facturas de collection (qp_SP_PurchaseInvoice).

- Parsea JSON y valida estructura (ValueError -> 400 "Filtros invalidos").
- Acepta solo campos/operadores/valores conocidos (mismas reglas que
  documenteme.filter_sanitize): texto con `like` (max 140), fechas con
  `between`/`>=`/`<=` y fechas validas con inicio <= fin.
- Fuerza el alcance del flujo `qp_sync_flow="COLLECTION"` en servidor.
- Traduce el estado de UI (`nvfac_esta`) al campo real (`qp_status`).
- Traduce el filtro virtual `nvtip_docu`: collection solo genera facturas
  (F); C/D no devuelven resultados.
- Traduce `nvpro_nomb` a los proveedores cuyo nombre coincide, usando el
  resolvedor inyectado (en real consulta Supplier/cuenta de cobro; en memoria
  usa el store).
"""
import json
from datetime import datetime

COLLECTION_SYNC_FLOW = "COLLECTION"

DATE_FORMAT = "%Y-%m-%d"
MAX_TEXT_LENGTH = 140

TEXT_FIELDS = (
    "nvpro_ndoc",
    "nvpro_nomb",
    "nvfac_nume",
    "nvtip_docu",
    "nvfac_esta",
    "qp_status",
)
DATE_FIELDS = ("nvfac_fech",)
ALLOWED_FIELDS = TEXT_FIELDS + DATE_FIELDS
ALLOWED_TEXT_OPERATORS = ("like",)
ALLOWED_DATE_OPERATORS = ("between", ">=", "<=")


def parse_filter_json(raw):
    """Convierte el parametro `filters` (JSON o dict) en dict."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            raise ValueError("Filtros invalidos")
        if not isinstance(parsed, dict):
            raise ValueError("Filtros invalidos")
        return parsed
    raise ValueError("Filtros invalidos")


def _valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        datetime.strptime(value.strip(), DATE_FORMAT)
        return True
    except Exception:
        return False


def _sanitize_text(operator, value):
    if operator not in ALLOWED_TEXT_OPERATORS:
        return None
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > MAX_TEXT_LENGTH:
        return None
    return ["like", value]


def _sanitize_date(operator, value):
    if operator not in ALLOWED_DATE_OPERATORS:
        return None
    if operator == "between":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        start, end = value[0], value[1]
        if not (_valid_date(start) and _valid_date(end)):
            return None
        start = start.strip()
        end = end.strip()
        if start > end:
            return None
        return ["between", [start, end]]
    if not _valid_date(value):
        return None
    return [operator, value.strip()]


def sanitize_filters(raw):
    """Devuelve solo los filtros permitidos y con formato valido."""
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for field, condition in raw.items():
        if field not in ALLOWED_FIELDS:
            continue
        if not isinstance(condition, (list, tuple)) or len(condition) != 2:
            continue
        operator, value = condition
        if not isinstance(operator, str):
            continue
        operator = operator.strip().lower()
        if field in DATE_FIELDS:
            sanitized = _sanitize_date(operator, value)
        else:
            sanitized = _sanitize_text(operator, value)
        if sanitized is None:
            continue
        clean[field] = sanitized
    return clean


def extract_like_term(value):
    """Texto buscado a partir de un valor directo o filtro `like`."""
    raw = value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        raw = value[1]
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


def _tipo_documento_value(condition):
    term = extract_like_term(condition).strip().upper()
    if not term:
        return ""
    return term


def normalize_filters(raw_filters=None, supplier_ids_for_name=None,
                      supplier_id=None):
    """Parsea, sanea y traduce los filtros para qp_SP_PurchaseInvoice.

    supplier_ids_for_name: callable(term) -> lista de ids de proveedor que
    coinciden con el nombre. Si no se provee, el filtro nvpro_nomb no puede
    resolver ningun proveedor (devuelve lista vacia).
    supplier_id: id de proveedor de la pagina (scope), si existe fuerza
    nvpro_ndoc a ese valor.
    """
    raw = parse_filter_json(raw_filters)
    clean = sanitize_filters(raw)
    result = {}

    for field in ("nvpro_ndoc", "nvfac_nume", "nvfac_fech"):
        if field in clean:
            result[field] = clean[field]

    status_condition = clean.get("qp_status") or clean.get("nvfac_esta")
    if status_condition:
        result["qp_status"] = status_condition

    tipo_condition = clean.get("nvtip_docu")
    if tipo_condition:
        tipo_text = _tipo_documento_value(tipo_condition)
        if tipo_text in ("C", "D") or (
            tipo_text and tipo_text not in ("0", "F")
        ):
            return _impossible(result)

    name_condition = clean.get("nvpro_nomb")
    if name_condition:
        term = extract_like_term(name_condition)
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
