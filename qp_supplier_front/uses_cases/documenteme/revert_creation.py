# -*- coding: utf-8 -*-
"""
revert_creation.py (documenteme)
================================
Nucleo puro para revertir una factura creada en BC ("BCC") y devolverla a
analisis ("E") desde la vista del portal.

Hay dos situaciones distintas:

- **local**: la factura quedo en "BCC" porque BC respondio que ya existia
  ("ya existe la factura..."), pero no tenemos `qp_SP_PurchaseInvoice` ni
  `qp_SP_PurchaseInvoiceBC`. BC no tiene nada que reversar: la factura se
  devuelve a "E" localmente y queda lista para el reintento.
- **requires_bc**: la factura la creamos nosotros (hay PI y/o PIBC con su
  numero BC). Tambien se revierte localmente y se desvincula lo derivado; el
  aviso de reversion a BC se intenta via el notificador (contrato pendiente).
  La factura queda marcada como "solo accion manual": no participa de la
  aprobacion ni del rechazo automaticos.

Sin imports a Frappe: funciones puras y testables en aislamiento.
"""

STATE_CREATED_BC = "BCC"
STATE_REVERTED = "E"

MODE_LOCAL = "local"
MODE_REQUIRES_BC = "requires_bc"

BC_PENDING_MESSAGE = (
    "Esta factura fue creada por nosotros en BC. Se revertira localmente y "
    "quedara solo para aprobacion o rechazo manual; el aviso de reversion a "
    "BC queda pendiente hasta que el servicio este disponible."
)


def can_offer_revert(state):
    """True si la factura esta en el estado del que se puede revertir."""
    return (state or "") == STATE_CREATED_BC


def revert_skip_reason(state):
    """Motivo por el que la factura no se puede revertir, o "" si si puede."""
    if (state or "") != STATE_CREATED_BC:
        return (
            "La factura no esta creada en BC (estado actual: {})".format(
                state or "-"
            )
        )
    return ""


def classify_revert(has_creation):
    """Clasifica la reversion segun exista o no creacion local en BC.

    has_creation debe ser True si existe `qp_SP_PurchaseInvoice` o
    `qp_SP_PurchaseInvoiceBC` para la factura. Ante duda se espera True:
    fail-safe (no se revierte localmente lo que pudo crearse en BC).
    """
    return MODE_REQUIRES_BC if has_creation else MODE_LOCAL


def build_local_revert_fields():
    """Campos a persistir para devolver la factura a "E" (analisis).

    Solo limpia estado de ejecucion: la programacion de eventos defensiva y
    el indicador de eventos completados. No toca alertas, timeline, event
    logs ni ningun otro registro de la traza.
    """
    return {
        "nvfac_esta": STATE_REVERTED,
        "qp_is_event_completed": 0,
        "qp_event_sequence": None,
        "qp_event_pending_code": None,
        "qp_event_next_at": None,
        "qp_event_attempts": 0,
        # Tras una reversion la factura solo se aprueba o rechaza manualmente:
        # el pipeline automatico la ignora hasta que un usuario la resuelva.
        "qp_reverted_manual_only": 1,
    }


def is_manual_only(doc):
    """True si la factura fue revertida y exige accion manual.

    Los flujos automaticos (promocion a V, auto-aprobacion y auto-rechazo)
    deben ignorarla. Acepta 0/1, bool o strings por el facade de memoria.
    """
    if not hasattr(doc, "get"):
        return False
    value = doc.get("qp_reverted_manual_only")
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "none")
    return bool(value)


def build_history_message(motive):
    """Entrada de historial para la reversion local."""
    return (
        "Factura revertida manualmente de Creada en BC a Registrado. "
        "Motivo: {}"
    ).format(_clean_motive(motive))


def build_created_history_message(old_bc_number, motive, bc_notified=False):
    """Entrada de historial para la reversion con documento BC desvinculado.

    Si el notificador de BC aun no esta disponible se deja constancia de que
    el aviso quedo pendiente; la factura ya se revirtio localmente igual.
    """
    status = (
        "Aviso a BC: notificado."
        if bc_notified
        else "Aviso a BC: pendiente (servicio no disponible)."
    )
    return (
        "Factura revertida manualmente de Creada en BC a Registrado "
        "(documento BC {} desvinculado). Motivo: {}. {}"
    ).format(old_bc_number or "-", _clean_motive(motive), status)


def build_created_unlink_plan(old_bc_number, invoice_exists, pibc_names):
    """Plan de desvinculacion (sin borrar) para cuando BC revierta.

    - La PI se conserva pero se le quitan `invoice_id` y `confirmation_id`.
    - Las filas PIBC se conservan con su numero BC; se les quita el link
      `purchase_invoice`.
    - El numero BC viejo queda en el historial y en la propia PIBC.
    """
    return {
        "old_bc_number": old_bc_number or "",
        "unlink_invoice": bool(invoice_exists),
        "unlink_pibc": list(pibc_names or []),
    }


def _clean_motive(motive):
    return str(motive or "").strip()
