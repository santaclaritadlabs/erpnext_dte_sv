"""ESP-010: la casilla «Agente de retención de IVA (1 %)» del cliente se reemplaza por «Gran contribuyente» y «Agente de
retención designado por el MH». Los clientes que la tenían quedan como gran contribuyente, y los administradores DTE
reciben la lista para revisar cuáles son agentes designados."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpnext_dte_sv import datos, install
from erpnext_dte_sv.reglas import clientes

ANTERIOR = "dte_agente_retencion"


def execute():
	if not frappe.db.has_column("Customer", ANTERIOR):
		return
	# Los campos se crean después de los parches (after_migrate): aquí hacen falta antes.
	create_custom_fields({"Customer": install.campos_de_erpnext()["Customer"]})
	marcados = frappe.get_all("Customer", filters={ANTERIOR: 1}, pluck="name")
	if marcados:
		frappe.db.set_value(
			"Customer", {"name": ["in", marcados]}, "dte_gran_contribuyente", 1, update_modified=False
		)
		datos.avisar(
			datos.administradores(),
			clientes.ASUNTO_REVISAR_RETENCION,
			clientes.aviso_revisar_retencion([frappe.utils.escape_html(n) for n in marcados]),
			"Customer",
		)
	frappe.delete_doc("Custom Field", f"Customer-{ANTERIOR}", ignore_missing=True, force=True)
