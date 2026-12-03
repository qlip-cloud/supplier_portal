# -*- coding: utf-8 -*-
"""
bc_reversal_adapter.py (documenteme)
====================================
Paso de notificacion de reversion de documentos de compra a Business Central.

PLACEHOLDER
-----------
BC aun no expone el servicio para reversar una factura de compra creada por
el portal. Por ahora `notify_reversal` **solo retorna** y el flujo de
reversion continua localmente (desvincula lo derivado y vuelve la factura a
"E", dejandola solo para aprobacion o rechazo manual).

Cuando BC entregue el contrato, este adaptador es el unico punto a completar:

  1. Resolver el endpoint configurado en `qp_md_Endpoint` con
     `REVERSAL_ENDPOINT_CODE`.
  2. Construir el payload (minimo estable: vendorNumber/NoFacturaProveedor/
     invoiceDate/postingDate y, si existe, el numero BC del documento).
  3. Enviar y normalizar la respuesta. "No encontrada" debe tratarse como
     exito (idempotente).

El endpoint de reversion ya llama a esta funcion siempre que la factura
tenga creacion en BC; no hace falta tocar el endpoint ni el front.
"""

REVERSAL_ENDPOINT_CODE = "revert_purchase_invoice"


def notify_reversal(doc, motive, frappe_module=None):
    """Notifica a BC la reversion del documento (placeholder).

    Hoy solo retorna para que el proceso continue. Cuando exista el servicio,
    implementar aqui el envio. El valor de retorno no condiciona el flujo
    actual.
    """
    return None
