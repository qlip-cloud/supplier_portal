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
  numero BC). Se intenta eliminar en BC via el notificador; solo `deleted`
  (2xx) permite revertir automaticamente. `not_found` (404) o `error` omiten
  la factura salvo que un Administrator fuerce (`force`). Al revertir se
  desvincula lo derivado y la factura queda marcada como "solo accion
  manual": no participa de la aprobacion ni del rechazo automaticos.

Sin imports a Frappe: funciones puras y testables en aislamiento.
"""

from qp_supplier_front.uses_cases.documenteme.revert_common import (
    build_revert_to_analysis_fields,
    clean_motive,
)
STATE_CREATED_BC = "BCC"

MODE_LOCAL = "local"

MODE_REQUIRES_BC = "requires_bc"

MODE_REQUIRES_GP = "requires_gp"

BC_OUTCOME_DELETED = "deleted"
BC_OUTCOME_NOT_FOUND = "not_found"
BC_OUTCOME_ERROR = "error"
BC_OUTCOME_SKIPPED = "skipped"
BC_OUTCOMES_CONFIRMED = (BC_OUTCOME_DELETED, BC_OUTCOME_SKIPPED)
BC_OUTCOMES_REQUIRING_FORCE = (BC_OUTCOME_NOT_FOUND, BC_OUTCOME_ERROR)
FORCE_PERMISSION_ROLE = "Administrator"

BC_PENDING_MESSAGE = (
    "Esta factura fue creada por nosotros en BC. Al revertir se intentara "
    "eliminarla en BC; si BC no confirma la eliminacion, solo un Administrator "
    "podra forzar la reversion."
)

GP_PENDING_MESSAGE = (
    "Esta factura fue creada por nosotros en GP. Al revertir se desvinculara "
    "el documento GP localmente."
)


def backend_label(backend="BC"):
    return "GP" if str(backend or "BC").strip().upper() == "GP" else "BC"


def build_pending_message(backend="BC"):
    if backend_label(backend) == "GP":
        return GP_PENDING_MESSAGE
    return BC_PENDING_MESSAGE


def can_force_revert(user_roles):
    """Solo el rol Administrator puede forzar una reversion no confirmada."""
    return FORCE_PERMISSION_ROLE in (user_roles or [])


def reversal_outcome(result):
    """Normaliza el resultado del notificador BC a un outcome conocido.

    Acepta el contrato dict del adaptador y valores legacy (None/True/False)
    usados por la simulacion y por pruebas existentes. Un valor desconocido
    se trata como error (fail-safe).
    """
    if isinstance(result, dict):
        outcome = str(result.get("outcome") or "")
        if (
            outcome in BC_OUTCOMES_CONFIRMED
            or outcome in BC_OUTCOMES_REQUIRING_FORCE
        ):
            return outcome
        return BC_OUTCOME_ERROR
    if result is None:
        return BC_OUTCOME_SKIPPED
    return BC_OUTCOME_DELETED if result else BC_OUTCOME_ERROR


def requires_force(outcome):
    """True si el resultado BC impide revertir sin forzar."""
    return outcome in BC_OUTCOMES_REQUIRING_FORCE


def build_blocked_bc_reason(result):
    """Mensaje para el usuario cuando BC no confirma y no se fuerza."""
    no = ""
    status_code = ""
    if isinstance(result, dict):
        no = result.get("no") or ""
        status_code = result.get("status_code")
    outcome = reversal_outcome(result)
    if outcome == BC_OUTCOME_NOT_FOUND:
        base = "BC informo que la factura {} no existe (404)".format(
            no or "-"
        )
    else:
        base = (
            "BC no confirmo la eliminacion de la factura {} (status {})"
        ).format(no or "-", status_code or "-")
    return "{}. Solo Administrator puede forzar la reversion.".format(base)


def can_offer_revert(state):
    """True si la factura esta en el estado del que se puede revertir."""
    return (state or "") == STATE_CREATED_BC


def revert_skip_reason(state, backend="BC"):
    """Motivo por el que la factura no se puede revertir, o "" si si puede."""
    if (state or "") != STATE_CREATED_BC:
        return (
            "La factura no esta creada en {} (estado actual: {})".format(
                backend_label(backend), state or "-"
            )
        )
    return ""


def classify_revert(has_creation, backend="BC"):
    """Clasifica la reversion segun exista o no creacion local y el backend.

    has_creation debe ser True si existe `qp_SP_PurchaseInvoice` o
    `qp_SP_PurchaseInvoiceBC` para la factura. Ante duda se espera True:
    fail-safe (no se revierte localmente lo que pudo crearse).
    """
    if not has_creation:
        return MODE_LOCAL
    if backend_label(backend) == "GP":
        return MODE_REQUIRES_GP
    return MODE_REQUIRES_BC


def build_local_revert_fields():
    """Campos a persistir para devolver la factura a "E" (analisis).

    Solo limpia estado de ejecucion: la programacion de eventos defensiva y
    el indicador de eventos completados. No toca alertas, timeline, event
    logs ni ningun otro registro de la traza.
    """
    return build_revert_to_analysis_fields({
        # Tras una reversion la factura solo se aprueba o rechaza manualmente:
        # el pipeline automatico la ignora hasta que un usuario la resuelva.
        "qp_reverted_manual_only": 1,
    })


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


def build_history_message(motive, backend="BC"):
    """Entrada de historial para la reversion local."""
    return (
        "Factura revertida manualmente de Creada en {} al estado En Validación. "
        "Motivo: {}"
    ).format(backend_label(backend), clean_motive(motive))


def build_created_history_message(old_bc_number, motive, bc_notified=False,
                                  bc_forced=False, backend="BC"):
    """Entrada de historial para la reversion con documento desvinculado.

    - notificado: BC confirmo la eliminacion (2xx).
    - forzado: un Administrator forzo la reversion sin confirmacion de BC.
    - pendiente: no aplica aviso BC (p. ej. flujo GP) o no hubo notificador.
    """
    label = backend_label(backend)
    head = (
        "Factura revertida manualmente de Creada en {} al estado En Validación"
    ).format(label)
    if label == "GP":
        return (
            "{} (documento GP {} desvinculado). Motivo: {}."
        ).format(head, old_bc_number or "-", clean_motive(motive))
    if bc_notified:
        status = "Aviso a BC: notificado."
    elif bc_forced:
        status = (
            "Aviso a BC: forzado por Administrator "
            "(BC no confirmo la eliminacion)."
        )
    else:
        status = "Aviso a BC: pendiente (servicio no disponible)."
    return (
        "{} (documento BC {} desvinculado). Motivo: {}. {}"
    ).format(head, old_bc_number or "-", clean_motive(motive), status)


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
