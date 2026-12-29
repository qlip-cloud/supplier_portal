# -*- coding: utf-8 -*-
"""
naming.py (uses_cases/collection_invoices)
==========================================
Nucleo puro de identificacion de la cuenta de cobro.

El numero de factura del proveedor no es unico por si solo (otro proveedor
puede usar el mismo numero), asi que el name del documento se compone con el
NIT del proveedor + el numero de factura. Al usuario se le muestra solo el
numero de factura (nvfac_nume), nunca la clave compuesta.

Sin imports a Frappe.
"""


def normalize_invoice_number(value):
    """Recorta el numero de factura; cadena vacia si no hay valor."""
    return (value or "").strip()


def build_collection_account_name(nit, invoice_number):
    """Construye el name unico de qp_SP_CollectionAccounts.

    Formato ``<nit>:<numero de factura>`` (misma convencion que las claves
    compuestas del sync documenteme). Retorna cadena vacia si no hay numero
    de factura; el llamador decide como reportar el error.
    """
    number = normalize_invoice_number(invoice_number)
    if not number:
        return ""
    return "{}:{}".format((nit or "").strip(), number)
