# -*- coding: utf-8 -*-
"""seed_regions_and_sedes.py

Crea las regiones (qp_SP_Region) y vincula las sedes (qp_md_headquarter.region)
con la tabla entregada por el negocio.

Idempotente: crea/actualiza las regiones, asigna region a las sedes existentes
y crea la sede faltante (147 DAVITA REPUESTOS CHAPINERO). No administra el
listado de gerentes de cada region (queda vacio/configurable).
"""

import unicodedata

import frappe

REGION_DOCTYPE = "qp_SP_Region"
REGION_USER_DOCTYPE = "qp_SP_RegionUser"
HEADQUARTER_DOCTYPE = "qp_md_headquarter"
REGION_APP = "qp_supplier_front"
HEADQUARTER_APP = "qp_middleware"

REGIONS = (
    ("ORION", "Orión"),
    ("KAIROS", "Kairos"),
    ("KAIZEN", "Kaizen"),
    ("DIMEX", "Dimex"),
    ("PIVOT", "Pivot"),
)

HEADQUARTER_REGIONS = (
    ("101", "DAVITA BOGOTA AUTOPISTA NORTE", "Orión"),
    ("102", "DAVITA BARRANQUILLA", "Kairos"),
    ("103", "DAVITA MEDELLIN BOSTON", "Kaizen"),
    ("104", "DAVITA BUCARAMANGA", "Pivot"),
    ("105", "DAVITA CALI SUR", "Dimex"),
    ("106", "DAVITA CALI CKD COLSEGUROS", "Dimex"),
    ("107", "DAVITA CALI NORTE", "Dimex"),
    ("108", "DAVITA CALI PD", "Dimex"),
    ("109", "DAVITA CALI RIO CAUCA", "Dimex"),
    ("110", "DAVITA CARTAGENA", "Kairos"),
    ("111", "DAVITA BOGOTA CHAPINERO", "Pivot"),
    ("112", "DAVITA CORDIALIDAD", "Kairos"),
    ("113", "DAVITA CUCUTA", "Pivot"),
    ("114", "DAVITA DOSQUEBRADAS", "Dimex"),
    ("115", "DAVITA ESPINAL", "Orión"),
    ("116", "DAVITA FLORENCIA", "Orión"),
    ("117", "DAVITA GUACARI", "Kaizen"),
    ("119", "DAVITA MEDELLIN LA MARIA", "kaizen"),
    ("120", "DAVITA MAGANGUE", "Kairos"),
    ("121", "DAVITA MANIZALES CRUZ ROJA", "Dimex"),
    ("122", "DAVITA MEDELLIN ALMACENTRO", "Kaizen"),
    ("123", "DAVITA MEDELLIN PD SAN DIEGO", "Kaizen"),
    ("124", "DAVITA MEDELLIN CKD SAN DIEGO", "Kaizen"),
    ("125", "DAVITA MONTELIBANO", "Kaizen"),
    ("126", "DAVITA MONTERIA", "Kaizen"),
    ("127", "DAVITA NEIVA", "Dimex"),
    ("128", "DAVITA POPAYAN SANTA CLARA", "Dimex"),
    ("129", "DAVITA RIOHACHA", "Pivot"),
    ("130", "DAVITA BOGOTA SAN CARLOS", "Orion"),
    ("131", "DAVITA BOGOTA SANTA MARIA DEL LAGO", "Orion"),
    ("132", "DAVITA SANTA MARTA", "Kairos"),
    ("133", "DAVITA SINCELEJO", "Kaizen"),
    ("134", "DAVITA SINU", "Kaizen"),
    ("135", "DAVITA SOLEDAD", "Kairos"),
    ("136", "DAVITA VILLAVICENCIO", "Orión"),
    ("137", "DAVITA ZIPAQUIRA", "Orión"),
    ("138", "DAVITA TURBACO", "Kairos"),
    ("139", "DAVITA BOGOTA SUBA", "Orion"),
    ("140", "DAVITA CAUCASIA", "Kaizen"),
    ("141", "DAVITA CIENAGA", "Kairos"),
    ("142", "DAVITA FACATATIVA", "Orión"),
    ("143", "DAVITA GRANADA", "Orion"),
    ("144", "DAVITA SABANALARGA", "Kairos"),
    ("145", "DAVITA SAN MARCOS", "Kaizen"),
    ("146", "DAVITA COATI", "Orión"),
    ("147", "DAVITA REPUESTOS CHAPINERO", "Pivot"),
)


def _strip_accents(value):
    text = str(value or "")
    normalized = unicodedata.normalize("NFKD", text)
    return normalized.encode("ascii", "ignore").decode("ascii")


def region_code(label):
    return " ".join(_strip_accents(label).upper().split())


def _ensure_doctypes():
    if not frappe.db.table_exists(REGION_DOCTYPE):
        frappe.reload_doc(
            REGION_APP, "doctype", REGION_DOCTYPE, force=True
        )
    if not frappe.db.table_exists(REGION_USER_DOCTYPE):
        frappe.reload_doc(
            REGION_APP, "doctype", REGION_USER_DOCTYPE, force=True
        )
    if not frappe.db.has_column(HEADQUARTER_DOCTYPE, "region"):
        frappe.reload_doc(
            HEADQUARTER_APP, "doctype", HEADQUARTER_DOCTYPE, force=True
        )


def _ensure_regions():
    for code, region_name in REGIONS:
        if frappe.db.exists(REGION_DOCTYPE, code):
            frappe.db.set_value(
                REGION_DOCTYPE, code, "region_name", region_name,
                update_modified=False,
            )
            continue
        frappe.get_doc({
            "doctype": REGION_DOCTYPE,
            "code": code,
            "region_name": region_name,
        }).insert(ignore_permissions=True)


def _link_sedes():
    for code, title, region_label in HEADQUARTER_REGIONS:
        code = str(code).strip()
        region = region_code(region_label)
        name = (
            code if frappe.db.exists(HEADQUARTER_DOCTYPE, code)
            else frappe.db.get_value(
                HEADQUARTER_DOCTYPE, {"code": code}, "name"
            )
        )
        if name:
            frappe.db.set_value(
                HEADQUARTER_DOCTYPE, name, "region", region,
                update_modified=False,
            )
            continue
        frappe.get_doc({
            "doctype": HEADQUARTER_DOCTYPE,
            "code": code,
            "title": title,
            "region": region,
        }).insert(ignore_permissions=True)


def execute():
    _ensure_doctypes()
    _ensure_regions()
    _link_sedes()
    frappe.db.commit()
