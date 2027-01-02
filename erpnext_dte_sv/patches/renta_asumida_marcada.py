"""ESP-016: marca la fila de la renta asumida en las compras que ya existen. Hasta ahora la cuenta era solo para ese gasto."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpnext_dte_sv import campos
from erpnext_dte_sv.reglas.renta_compra import ASUMIDA

FILA = "Purchase Taxes and Charges"


def execute():
	if not frappe.db.has_column("Purchase Invoice", "dte_asume_renta"):
		return  # viene de una versión sin la retención de renta
	# Los campos se crean después de los parches (after_migrate): aquí hacen falta antes.
	create_custom_fields({FILA: campos.campos_de_la_renta()[FILA]})
	for compra in frappe.get_all("Purchase Invoice", {"dte_asume_renta": 1}, ["name", "company"]):
		cuenta = frappe.db.get_value("Emisor DTE", compra.company, "cuenta_renta_asumida")
		for fila in frappe.get_all(
			FILA,
			{"parenttype": "Purchase Invoice", "parent": compra.name, "charge_type": "Actual"},
			["name", "description", "account_head"],
		):
			if fila.description == ASUMIDA or (cuenta and fila.account_head == cuenta):
				frappe.db.set_value(FILA, fila.name, "dte_renta_asumida", 1, update_modified=False)
