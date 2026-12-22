"""Turnos de caja de ERPNext (POS Opening Entry): cuáles están abiertos, si una venta ya entró en un cierre y el aviso a
los cajeros cuando el MH no acepta una venta de una caja cerrada."""

import frappe
from frappe.utils import nowdate

from erpnext_dte_sv import datos
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import caja as rcj

APERTURA, CIERRE = "POS Opening Entry", "POS Closing Entry"


def abiertos(empresa):
	"""Los turnos en que ERPNext deja vender: abiertos hoy (uno de otro día ya no acepta ventas) y sin cierre validado."""
	turnos = frappe.get_all(
		APERTURA,
		filters={
			"company": empresa,
			"docstatus": 1,
			"status": "Open",
			"period_start_date": [">=", nowdate()],
		},
		fields=["name", "pos_profile", "user"],
		order_by="period_start_date",
	)
	return [t for t in turnos if not con_cierre_validado(t.name)]


def con_cierre_validado(turno):
	"""Con 10 facturas o más, ERPNext consolida en segundo plano: el turno sigue «Open» con el cierre ya validado."""
	return bool(frappe.db.exists(CIERRE, {"pos_opening_entry": turno, "docstatus": 1}))


def en_cierre(doctype, venta):
	"""La venta está en un cierre validado. Una POS Invoice cuenta desde que ERPNext la consolida: antes no se puede
	devolver en otro turno."""
	if doctype == "POS Invoice":
		return bool(frappe.db.get_value(doctype, venta, "consolidated_invoice"))
	cierre = frappe.db.get_value(doctype, venta, "pos_closing_entry")
	return bool(cierre) and frappe.db.get_value(CIERRE, cierre, "docstatus") == 1


def avisar_no_aceptada(nombre, codigo, *, rechazada):
	"""Si la venta del DTE es de una caja ya cerrada, avisa a los cajeros con turno abierto en la empresa. codigo: el del
	aviso DTE- que recibieron los administradores."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "documento_tipo", "documento"], as_dict=True)
	if not en_cierre(dte.documento_tipo, dte.documento):
		return
	texto = rcj.msg_no_aceptada(dte.documento, rechazada=rechazada)
	cajeros = [t.user for t in abiertos(dte.empresa)]
	if not cajeros:
		return
	datos.avisar(
		cajeros, f"[{codigo}] Venta {dte.documento} sin corregir", texto, dte.documento_tipo, dte.documento
	)
	for cajero in cajeros:
		frappe.publish_realtime("dte_venta_no_aceptada", {"texto": texto}, user=cajero, after_commit=True)
