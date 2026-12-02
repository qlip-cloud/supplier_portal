# -*- coding: utf-8 -*-
"""
revert_reject.py (documenteme)
==============================
Nucleo puro para revertir un rechazo que NO viajo a documenteme.

Un rechazo puede terminar en "R" por dos caminos:

- Viaja a documenteme: se inicializa la secuencia 030/032/031 y al cerrar la
  factura queda con `qp_event_sequence`, `nvfac_ueve` final ("031") y filas en
  `qp_SP_EventLog`. NO es reversible: documenteme ya conoce el rechazo.
- No viaja: rechazo manual con el check "Es un error de factura?" desmarcado,
  o rechazo de contado (`nvfac_conv="1"`). Queda en "R" directo, con
  `qp_is_event_completed=1` pero sin secuencia, sin ueve final y sin logs de
  evento. Solo estos se pueden devolver a "E" para reprocesarlos.

Sin imports a Frappe: funciones puras y testables en aislamiento.
"""

from qp_supplier_front.uses_cases.documenteme.notification_state import (
    is_final,
    normalize,
)

STATE_REJECTED = "R"
STATE_REVERTED = "E"


def _has_event_sequence(value):
    """True si existe una secuencia de eventos en curso o ya enviada."""
    return bool(normalize(value))


def revert_skip_reason(state, ueve, event_sequence, is_event_completed,
                       has_event_logs=False):
    """Motivo por el que un rechazo NO puede revertirse, o "" si si puede.

    Se usa tanto para la validacion como para informar al usuario que
    facturas de la seleccion quedaron fuera de una accion por lote.
    """
    if (state or "") != STATE_REJECTED:
        return "La factura no esta rechazada"
    if not is_event_completed:
        return "El rechazo esta en proceso"
    if _has_event_sequence(event_sequence):
        return "El rechazo ya fue notificado a documenteme"
    if is_final(ueve):
        return "El rechazo ya fue notificado a documenteme"
    if has_event_logs:
        return "El rechazo ya fue notificado a documenteme"
    return ""


def can_revert_rejection(state, ueve, event_sequence, is_event_completed,
                         has_event_logs=False):
    """True si el rechazo no viajo a documenteme y puede volver a "E".

    state:              `nvfac_esta` actual (debe ser "R").
    ueve:               `nvfac_ueve` (no debe ser final 031/033).
    event_sequence:     `qp_event_sequence` (vacio si nunca se notifico).
    is_event_completed: `qp_is_event_completed` (1 en el rechazo directo).
    has_event_logs:     True si hay filas en `qp_SP_EventLog` (defensa extra
                        para datos legados que no dejaron secuencia).
    """
    return not revert_skip_reason(
        state, ueve, event_sequence, is_event_completed, has_event_logs
    )


def build_revert_fields():
    """Campos a persistir para devolver la factura a "E" (analisis).

    Limpia el rastro de la programacion de eventos de forma defensiva (solo
    se permite revertir cuando no hay secuencia, pero un dato legado no debe
    dejar un job pendiente). El motivo del rechazo (`qp_motive`) se conserva
    como auditoria; el motivo del revert va al historial.
    """
    return {
        "nvfac_esta": STATE_REVERTED,
        "qp_is_event_completed": 0,
        "qp_reject_orig_state": None,
        "qp_reject_is_invoice_error": 0,
        "qp_event_sequence": None,
        "qp_event_pending_code": None,
        "qp_event_next_at": None,
        "qp_event_attempts": 0,
    }
