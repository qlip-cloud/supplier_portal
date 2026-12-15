# -*- coding: utf-8 -*-
"""
filter_sanitize.py (documenteme)
================================
Saneamiento de los filtros del listado y del export de facturas documenteme.

No importa Frappe: recibe el dict o el JSON que manda el front y devuelve un
dict con la forma de filtros de Frappe, aceptando solo campos y operadores
conocidos. Las claves/operadores/valores no permitidos se ignoran.
"""
import json
from datetime import datetime

DATE_FORMAT = "%Y-%m-%d"
MAX_TEXT_LENGTH = 140

TEXT_FIELDS = (
    "nvpro_ndoc",
    "nvpro_nomb",
    "nvfac_nume",
    "nvtip_docu",
    "nvfac_esta",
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


def normalize_filters(raw):
    """Parse + sanitize. Lanza ValueError si el JSON/estructura no es valida."""
    return sanitize_filters(parse_filter_json(raw))
