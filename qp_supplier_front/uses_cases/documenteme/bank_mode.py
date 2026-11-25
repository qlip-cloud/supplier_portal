# -*- coding: utf-8 -*-
"""
bank_mode.py (documenteme)
==========================
Nucleo puro del modo de banco de recepciones (por monto vs por producto).

No importa Frappe: recibe el valor crudo de `qp_SP_MasterSetup` y devuelve el
modo normalizado. El modo por producto se ata a la HOMOLOGACION del proveedor,
no al backend: GP funciona hoy; BC en cuanto cargue su homologacion.

Fail-safe: valor ausente/desconocido (columna no migrada, lectura fallida) se
interpreta como banco por recepcion, para no cambiar el comportamiento actual.
"""

BANK_MODE_RECEIPT = "Por Recepcion"
BANK_MODE_PRODUCT = "Por Producto"
DEFAULT_BANK_MODE = BANK_MODE_RECEIPT


def normalize_bank_mode(value):
    """Normaliza el modo configurado. Ausente/desconocido -> por recepcion."""
    if not value:
        return DEFAULT_BANK_MODE
    text = " ".join(str(value).strip().lower().split())
    if text == "por producto":
        return BANK_MODE_PRODUCT
    return DEFAULT_BANK_MODE


def is_product_bank(value):
    """True si el modo configurado es banco por producto."""
    return normalize_bank_mode(value) == BANK_MODE_PRODUCT
