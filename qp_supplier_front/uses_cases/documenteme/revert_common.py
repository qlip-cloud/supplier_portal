# -*- coding: utf-8 -*-
"""
revert_common.py (documenteme)
==============================
Piezas puras compartidas por las acciones de reversion del portal.

Hay dos reversiones distintas que comparten la "vuelta a analisis":

- Revertir un rechazo no notificado ("R" -> "E"): `revert_reject`.
- Revertir una creacion en BC ("BCC" -> "E"): `revert_creation`.

Ambas devuelven la factura a "E" y limpian de forma defensiva la programacion
de eventos. Cada una agrega despues sus campos propios (por ejemplo, el
rechazo limpia `qp_reject_*`; la creacion marca `qp_reverted_manual_only`).

Sin imports a Frappe: funciones puras y testables en aislamiento.
"""

STATE_REVERTED = "E"


def build_revert_to_analysis_fields(extra=None):
    """Campos comunes para devolver una factura a "E" (analisis).

    Limpia la programacion de eventos de forma defensiva para que no quede un
    job pendiente. `extra` permite agregar los campos propios de cada accion.
    """
    fields = {
        "nvfac_esta": STATE_REVERTED,
        "qp_is_event_completed": 0,
        "qp_event_sequence": None,
        "qp_event_pending_code": None,
        "qp_event_next_at": None,
        "qp_event_attempts": 0,
    }
    if extra:
        fields.update(extra)
    return fields


def clean_motive(motive):
    """Normaliza el motivo obligatorio de una reversion."""
    return str(motive or "").strip()
