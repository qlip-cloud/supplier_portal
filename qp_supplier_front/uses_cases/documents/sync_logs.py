# -*- coding: utf-8 -*-
"""
sync_logs.py (uses_cases - documents)
=====================================
Nucleo puro para compactar y deduplicar los logs del sync de documenteme
(`qp_SP_DetailSyncAttempt`, `qp_SP_DocumentSyncLog`). Sin frappe, sin base.

Reglas:
  - Nunca se guarda la respuesta completa ni contenido binario/base64
    (p. ej. `lAttached[].Nvdoc_file`): solo un resumen acotado.
  - Intentos repetidos con la misma firma (status + mensaje + resumen de
    respuesta) se colapsan en una fila con contador y fecha del ultimo
    intento; una firma distinta agrega una fila nueva.
"""

import hashlib
import json

MAX_SUMMARY_LENGTH = 2000
MAX_STRING_LENGTH = 300
MAX_LIST_ITEMS = 50
TRUNCATED_SUFFIX = "...[truncado]"

_BINARY_KEY_MARKERS = ("base64", "file", "content", "archivo")


def _truncate(text, limit=MAX_SUMMARY_LENGTH):
    text = str(text)
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(TRUNCATED_SUFFIX))
    return text[:keep] + TRUNCATED_SUFFIX


def _is_binary_key(key):
    lowered = str(key).lower()
    return any(marker in lowered for marker in _BINARY_KEY_MARKERS)


def _sanitize(value, depth=0):
    if depth > 6:
        return _truncate(str(value), MAX_STRING_LENGTH)
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            if _is_binary_key(key):
                continue
            clean[str(key)] = _sanitize(item, depth + 1)
        return clean
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, depth + 1) for item in value[:MAX_LIST_ITEMS]]
    if isinstance(value, str):
        return _truncate(value, MAX_STRING_LENGTH)
    return value


def _serialize(payload):
    serialized = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, default=str
    )
    return _truncate(serialized)


def _parse_json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _first_message(response):
    return (
        response.get("Description")
        or response.get("Message")
        or response.get("message")
        or response.get("Error")
        or response.get("error")
        or ""
    )


def _detail_summary(response):
    document = response.get("Document")
    if not isinstance(document, dict):
        document = {}
    detalle = document.get("Detalle")
    if not isinstance(detalle, list):
        detalle = []
    attachments = []
    for item in (response.get("lAttached") or []):
        if isinstance(item, dict):
            attachments.append({
                "name": item.get("Nvdoc_nomb"),
                "type": item.get("Nvdoc_tipo"),
            })
    return {
        "Result": response.get("Result"),
        "Description": _first_message(response),
        "detail_lines": len(detalle),
        "attachments": attachments,
    }


def summarize_documents_response(response):
    """Resumen del listado (`qp_SP_DocumentSyncLog.response`).

    No conserva las facturas del listado completo; solo resultado, mensaje y
    cantidad de documentos.
    """
    if response is None:
        return ""
    parsed = response
    if isinstance(response, str):
        parsed = _parse_json(response)
        if parsed is None:
            return _truncate(response)
    if isinstance(parsed, dict):
        documents = parsed.get("LDocuments")
        if documents is None:
            documents = parsed.get("lDocuments")
        count = len(documents) if isinstance(documents, list) else 0
        return _serialize({
            "Result": parsed.get("Result"),
            "Description": _first_message(parsed),
            "documents": count,
        })
    return _truncate(str(parsed))


def summarize_response(response):
    """Resumen compacto y acotado de la respuesta de detalle/evento."""
    if response is None:
        return ""
    parsed = response
    if isinstance(response, str):
        parsed = _parse_json(response)
        if parsed is None:
            return _truncate(response)
    if isinstance(parsed, dict) and isinstance(parsed.get("Document"), dict):
        return _serialize(_detail_summary(parsed))
    if isinstance(parsed, dict) and (
        "LDocuments" in parsed or "lDocuments" in parsed
    ):
        return summarize_documents_response(parsed)
    clean = _sanitize(parsed)
    if isinstance(clean, (dict, list)):
        return _serialize(clean)
    return _truncate(str(clean))


def attempt_fingerprint(status, error_message, response_summary):
    """Firma estable de un intento: status + mensaje + resumen respuesta."""
    payload = json.dumps(
        [str(status or ""), str(error_message or "").strip(),
         response_summary or ""],
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _row_get(row, field, default=None):
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(field, default)
    getter = getattr(row, "get", None)
    if callable(getter):
        try:
            return getter(field, default)
        except TypeError:
            return getter(field)
    return getattr(row, field, default)


def find_repeated_attempt(rows, fingerprint):
    """Fila existente con la misma firma, o None si no hay coincidencia."""
    if not fingerprint:
        return None
    for row in (rows or []):
        if _row_get(row, "fingerprint") == fingerprint:
            return row
    return None


def next_attempt_count(row):
    """Nuevo contador al repetirse un intento identico."""
    current = _row_get(row, "attempt_count")
    try:
        current = int(current)
    except (TypeError, ValueError):
        current = 0
    if current < 1:
        current = 1
    return current + 1
