# -*- coding: utf-8 -*-
"""
item_codes.py (documenteme)
===========================
Normalizacion de codigos de producto para la homologacion.

Los codigos de producto llegan con distinto formato segun el origen: la
factura del proveedor puede traer el codigo en minusculas o con espacios
("582759_A Back") mientras que la homologacion o la recepcion lo guardan en
mayusculas ("582759_A BACK"). Los codigos de articulo son identificadores sin
distincion de mayusculas, asi que la comparacion se hace sobre una clave
normalizada (trim + upper) para no reportar como faltante una homologacion
que existe.

Sin imports a Frappe: funciones puras y testables en aislamiento.
"""


def normalize_item_code(code):
    """Clave de comparacion de un codigo de producto (trim + upper + texto)."""
    if code is None:
        return ""
    return str(code).strip().upper()


def normalize_homologation_map(homologation_map):
    """Reindexa `{supplier_item_code: bc_item_code}` por codigo normalizado."""
    normalized = {}
    for key, value in (homologation_map or {}).items():
        normalized_key = normalize_item_code(key)
        if normalized_key:
            normalized[normalized_key] = value
    return normalized
