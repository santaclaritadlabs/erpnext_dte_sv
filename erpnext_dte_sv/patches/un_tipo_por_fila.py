"""ESP-005 v1.1: un tipo de DTE tenía una fila por documento de origen («01 desde factura de venta» y «01 desde
factura de punto de venta»); ahora el conector fija el documento y el emisor tiene una fila por tipo."""

import frappe


def execute():
	vistos = set()
	for fila in frappe.get_all(
		"Tipo DTE Emisor",
		filters={"parenttype": "Emisor DTE"},
		fields=["name", "parent", "tipo_documento"],
		order_by="parent, idx",
	):
		if (fila.parent, fila.tipo_documento) in vistos:
			frappe.db.delete("Tipo DTE Emisor", fila.name)
		vistos.add((fila.parent, fila.tipo_documento))
