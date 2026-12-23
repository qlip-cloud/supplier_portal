# -*- coding: utf-8 -*-
"""
super_approval.py (documenteme)
===============================
Nucleo puro de la autorizacion por superaprobador.

Una factura a credito con orden de compra y recepciones puede tener una
diferencia entre su subtotal (nvfac_stot) y la suma de las recepciones que la
respaldan. Cuando esa diferencia alcanza el umbral configurado, el usuario
normal no puede aprobarla: queda en estado PSA ("Por Autorizacion") para que
la apruebe un superaprobador.

Cada fila de configuracion define:

- tipo: "Administrador" (usuario especifico, ve todas las PSA) o "Region"
  (region; aplica a los gerentes de la region, ve solo las PSA de su region).
- threshold_amount / threshold_percentage: desde que diferencia este
  superaprobador entra en juego. 0 = criterio deshabilitado.
- limit_amount / limit_percentage: maximo que puede autorizar. 0/vacio = sin
  limite.

Los criterios de monto y porcentaje son independientes (OR): una factura es
elegible para un superaprobador si cumple el rango de monto O el de
porcentaje. El primer umbral configurado (el menor) es el que restringe al
usuario normal.

No importa Frappe: entradas/salidas son dicts/listas planas.
"""

from qp_supplier_front.uses_cases.documenteme.receipt_bank import (
    receipt_amount,
)

STATE_SUPER_APPROVAL = "PSA"

STATE_LABEL = "Por Autorización"

TYPE_ADMINISTRADOR = "Administrador"
TYPE_REGION = "Region"


def _to_float(value):
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _clean(value):
    return str(value or "").strip()


def _is_enabled(row):
    value = row.get("enabled")
    if value is None:
        return True
    return str(value).strip().lower() not in ("0", "false", "")


def normalize_tipo(value):
    """Tipo de superaprobador normalizado (default Administrador)."""
    text = _clean(value).lower()
    if text in ("region", "región"):
        return TYPE_REGION
    return TYPE_ADMINISTRADOR


def expand_super_approver_rows(rows, region_managers=None):
    """Expande filas tipo Region a una fila por gerente de la region.

    `region_managers` es un dict {region: [usuarios]}. Las filas tipo
    Administrador se conservan tal cual (una por usuario). Las filas Region
    ignoran `user` y toman los gerentes de la region configurada.
    """
    managers_map = region_managers or {}
    expanded = []
    for row in (rows or []):
        if not _is_enabled(row):
            continue
        tipo = normalize_tipo(row.get("tipo"))
        base = dict(row)
        if tipo == TYPE_REGION:
            region = _clean(row.get("region"))
            if not region:
                continue
            for user in (managers_map.get(region) or []):
                user = _clean(user)
                if not user:
                    continue
                item = dict(base)
                item["tipo"] = tipo
                item["region"] = region
                item["user"] = user
                expanded.append(item)
            continue
        item = dict(base)
        item["tipo"] = tipo
        item["region"] = ""
        expanded.append(item)
    return expanded


def _user_key(user):
    """Clave de comparacion de usuario: el login B2C puede cambiar el casing.

    El correo del claim de Azure puede venir con mayusculas
    (p. ej. Juan.Rojas1@davita.com) mientras la configuracion y el User
    local estan en minusculas. Los correos se comparan sin distinguir
    mayusculas/minusculas.
    """
    return (user or "").strip().lower()


def normalize_rows(rows, region_managers=None):
    """Normaliza las filas de configuracion a dicts con numeros.

    Acepta filas ya expandidas (tipo Region + usuario gerente) o filas
    raw junto con `region_managers` para expandirlas en el momento.
    """
    normalized = []
    for row in (rows or []):
        if not _is_enabled(row):
            continue
        tipo = normalize_tipo(row.get("tipo"))
        base = {
            "tipo": tipo,
            "threshold_amount": max(_to_float(row.get("threshold_amount")), 0.0),
            "limit_amount": max(_to_float(row.get("limit_amount")), 0.0),
            "threshold_percentage": max(
                _to_float(row.get("threshold_percentage")), 0.0
            ),
            "limit_percentage": max(
                _to_float(row.get("limit_percentage")), 0.0
            ),
        }
        if tipo == TYPE_REGION:
            region = _clean(row.get("region"))
            if not region:
                continue
            if region_managers is not None:
                users = list(region_managers.get(region) or [])
            else:
                users = [_clean(row.get("user"))]
            for user in users:
                user = _clean(user)
                if not user:
                    continue
                item = dict(base)
                item["user"] = user
                item["region"] = region
                normalized.append(item)
            continue
        user = _clean(row.get("user"))
        if not user:
            continue
        item = dict(base)
        item["user"] = user
        item["region"] = ""
        normalized.append(item)
    return normalized


def difference(invoice_total, receipts, selected_names=None):
    """Diferencia absoluta factura vs recepciones y su porcentaje.

    selected_names: si se indica, solo se suman esas recepciones (seleccion
    manual aplicada). Sin seleccion se suman todas las recepciones recibidas.
    El porcentaje se calcula sobre nvfac_stot (0 si la factura es 0).
    """
    total = _to_float(invoice_total)
    available = [row for row in (receipts or []) if isinstance(row, dict)]

    if selected_names is None:
        selected = available
    else:
        names = set(selected_names or [])
        selected = [row for row in available if row.get("name") in names]

    receipt_total = sum(
        receipt_amount(row, total) for row in selected
    )
    amount = abs(total - receipt_total)
    percentage = (amount / total * 100.0) if total > 0 else 0.0
    return amount, percentage


def trigger_limits(rows):
    """Menor umbral de monto y de porcentaje configurados (None si no hay)."""
    amounts = [
        row["threshold_amount"] for row in (rows or [])
        if row["threshold_amount"] > 0
    ]
    percentages = [
        row["threshold_percentage"] for row in (rows or [])
        if row["threshold_percentage"] > 0
    ]
    return (
        min(amounts) if amounts else None,
        min(percentages) if percentages else None,
    )


def requires_super_approval(rows, diff_amount, diff_percent):
    """True si la diferencia alcanza el primer umbral configurado."""
    if not rows:
        return False
    amount_trigger, percentage_trigger = trigger_limits(rows)
    by_amount = (
        amount_trigger is not None and diff_amount >= amount_trigger
    )
    by_percentage = (
        percentage_trigger is not None and diff_percent >= percentage_trigger
    )
    return by_amount or by_percentage


def _matches_amount(row, diff_amount):
    if row["threshold_amount"] <= 0 or diff_amount < row["threshold_amount"]:
        return False
    return row["limit_amount"] <= 0 or diff_amount <= row["limit_amount"]


def _matches_percentage(row, diff_percent):
    threshold = row["threshold_percentage"]
    if threshold <= 0 or diff_percent < threshold:
        return False
    limit = row["limit_percentage"]
    return limit <= 0 or diff_percent <= limit


def _row_region_matches(row, invoice_regions):
    """True si la fila aplica a las regiones de la factura.

    Las filas de tipo Administrador (sin region) aplican a todas. Las
    regionales aplican solo si alguna region de la factura coincide.
    """
    region = _clean(row.get("region"))
    if not region:
        return True
    allowed = set(
        _clean(item) for item in (invoice_regions or []) if _clean(item)
    )
    return region in allowed


def eligible_supervisors(rows, diff_amount, diff_percent, invoice_regions=None):
    """Usuarios cuyos rangos y region cubren la diferencia.

    El rango se cumple por monto O porcentaje. Los administradores aplican a
    cualquier factura; los gerentes regionales solo a facturas cuya OC
    pertenezca a su region (con multi-OC, a cualquiera de las involucradas).
    """
    users = []
    seen = set()
    for row in (rows or []):
        if not _row_region_matches(row, invoice_regions):
            continue
        if _matches_amount(row, diff_amount) or _matches_percentage(
            row, diff_percent
        ):
            key = _user_key(row["user"])
            if key not in seen:
                seen.add(key)
                users.append(row["user"])
    return users


def is_super_approver(rows, user):
    """True si el usuario esta configurado como superaprobador activo."""
    key = _user_key(user)
    if not key:
        return False
    return any(_user_key(row["user"]) == key for row in (rows or []))


def is_admin_supervisor(rows, user):
    """True si el usuario es superaprobador de tipo Administrador."""
    key = _user_key(user)
    if not key:
        return False
    return any(
        _user_key(row.get("user")) == key
        and not _clean(row.get("region"))
        for row in (rows or [])
    )


def supervisor_regions(rows, user):
    """Regiones en las que el usuario es gerente superaprobador."""
    key = _user_key(user)
    if not key:
        return []
    regions = []
    for row in (rows or []):
        region = _clean(row.get("region"))
        if _user_key(row.get("user")) != key or not region:
            continue
        if region not in regions:
            regions.append(region)
    return regions


def classify(rows, invoice_total, receipts, selected_names=None, user=None,
             invoice_regions=None):
    """Clasifica una factura frente a la configuracion de superaprobadores.

    Retorna un dict con la diferencia calculada, si requiere autorizacion,
    los superaprobadores elegibles, si el usuario actual esta autorizado y si
    la factura queda bloqueada (requiere autorizacion pero nadie la cubre).
    """
    diff_amount, diff_percent = difference(
        invoice_total, receipts, selected_names
    )
    required = requires_super_approval(rows, diff_amount, diff_percent)
    supervisors = (
        eligible_supervisors(
            rows, diff_amount, diff_percent,
            invoice_regions=invoice_regions,
        )
        if required else []
    )
    user_key = _user_key(user)
    authorized = bool(
        user_key
        and any(_user_key(supervisor) == user_key for supervisor in supervisors)
    )
    return {
        "difference_amount": diff_amount,
        "difference_percentage": diff_percent,
        "requires_super_approval": required,
        "supervisors": supervisors,
        "authorized": authorized,
        "blocked": required and not supervisors,
        "invoice_regions": list(invoice_regions or []),
    }
