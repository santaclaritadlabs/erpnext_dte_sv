"""ESP-010: «Valor ajustado (MH)» de las facturas que ya tenían DTE antes de que existiera el campo."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpnext_dte_sv import install, registro
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ERPNEXT, VENTAS


def execute():
	# Los campos se crean después de los parches (after_migrate): aquí hacen falta antes.
	for dt in DOCTYPES_DE_ERPNEXT:
		create_custom_fields(install.campos_de_documento(dt))
	for nombre in frappe.get_all(registro.DT, filters={"tipo_dte": ["in", VENTAS]}, pluck="name"):
		registro.guardar_valor_ajustado(nombre)
