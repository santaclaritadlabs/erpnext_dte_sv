"""ESP-017: desde cuándo compara la «Conciliación» de los emisores que ya existen."""

import frappe

from erpnext_dte_sv import conciliacion
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas.conciliacion import primera_activacion


def execute():
	desfase = ahora_sv() - frappe.utils.now_datetime()
	for e in frappe.get_all(
		"Emisor DTE", filters={"activo_desde": ["is", "not set"]}, fields=["name", "activo"]
	):
		desde = primera_activacion(conciliacion.historia(e.name))
		if not desde and e.activo:
			primero = frappe.db.get_value(DT, {"empresa": e.name}, "creation", order_by="creation asc")
			desde = primero + desfase if primero else ahora_sv()
		if desde:
			frappe.db.set_value("Emisor DTE", e.name, "activo_desde", desde, update_modified=False)
