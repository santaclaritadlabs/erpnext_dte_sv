"""ESP-017: los archivos que la lista de DTE ofrece, en los DTE que ya existen."""

import frappe

from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import archivo


def execute():
	por_dte = {}
	for f in frappe.get_all("DTE Archivo", {"parenttype": DT}, ["parent", "nombre"]):
		por_dte.setdefault(f.parent, []).append(f.nombre)
	for nombre, archivos in por_dte.items():
		frappe.db.set_value(
			DT, nombre, "descargables", archivo.descargables(nombre, archivos), update_modified=False
		)
