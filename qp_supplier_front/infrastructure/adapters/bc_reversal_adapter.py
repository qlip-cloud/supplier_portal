# -*- coding: utf-8 -*-
"""
bc_reversal_adapter.py (documenteme)
====================================
Notificador de reversion de documentos de compra en Business Central.

CONTRATO PENDIENTE
------------------
BC aun no expone el servicio para reversar una factura de compra creada por
el portal. Cuando lo haga, este adaptador es el unico punto a completar:

  1. Resolver el endpoint configurado en `qp_md_Endpoint` con
     `REVERSAL_ENDPOINT_CODE`.
  2. Construir el payload (minimo estable: vendorNumber/NoFacturaProveedor/
     invoiceDate/postingDate y, si existe, el numero BC del documento).
  3. Enviar y normalizar la respuesta a `{"status": "reverted", ...}` o
     `{"status": "error", "detail": ...}`. "No encontrada" debe tratarse como
     exito (idempotente).

Mientras el contrato no exista, `notify_reversal` devuelve `unavailable` y el
flujo de reversion queda fail-closed: no modifica la factura.
"""

REVERSAL_ENDPOINT_CODE = "revert_purchase_invoice"

STATUS_REVERTED = "reverted"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ERROR = "error"

UNAVAILABLE_DETAIL = "Servicio de reversion BC no disponible"


def notify_reversal(doc, motive, frappe_module=None):
    """Solicita a BC reversar el documento de compra de la factura.

    Retorna un dict con `status` (reverted | unavailable | error) y `detail`.
    Hoy siempre responde `unavailable`: inyectar la implementacion real no
    requiere cambios en el endpoint ni en el front.
    """
    return {
        "status": STATUS_UNAVAILABLE,
        "detail": UNAVAILABLE_DETAIL,
    }
