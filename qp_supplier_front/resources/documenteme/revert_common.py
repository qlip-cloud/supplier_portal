# -*- coding: utf-8 -*-
"""
revert_common.py (documenteme) - recursos
=========================================
Reglas de infraestructura compartidas por las acciones de reversion del
portal (revertir rechazo y revertir creacion en BC).

Solo viven aqui las reglas que deben ser identicas en ambas acciones; cada
reversion conserva su propio estado origen, validacion y efectos externos.
"""

from qp_supplier_front.services.documenteme_access import (
    can_see_all_documenteme,
)


def has_revert_permission(user_roles):
    """Permiso comun de reversion: vision total de documenteme."""
    return can_see_all_documenteme(user_roles)
