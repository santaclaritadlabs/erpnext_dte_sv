"""Turnos de caja de ERPNext (POS Opening Entry): cuáles están abiertos, si una venta ya entró en un cierre y el aviso a
los cajeros cuando el MH no acepta una venta de una caja cerrada."""

import frappe
from frappe.utils import cint, get_datetime, nowdate

from erpnext_dte_sv import datos
from erpnext_dte_sv.registro import DT, INVALIDACION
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
	return bool(cierre_de(doctype, venta))


def cierre_de(doctype, venta):
	"""El cierre validado que tomó la venta, o None."""
	tabla, campo = (
		("POS Invoice Reference", "pos_invoice")
		if doctype == "POS Invoice"
		else ("Sales Invoice Reference", "sales_invoice")
	)
	return frappe.db.get_value(tabla, {campo: venta, "parenttype": CIERRE, "docstatus": 1}, "parent")


def es_de_caja(factura):
	return factura.doctype == "POS Invoice" or bool(
		factura.get("is_pos") and factura.is_created_using_pos
	)  # una compra no tiene esos campos


def del_documento(factura):
	"""El turno abierto en que se hizo la venta de caja, o None si ya cerró."""
	turno = frappe.db.get_value(
		APERTURA,
		{
			"pos_profile": factura.pos_profile,
			"user": factura.owner,
			"docstatus": 1,
			"status": "Open",
			"period_start_date": ["<=", get_datetime(f"{factura.posting_date} {factura.posting_time}")],
		},
		"name",
	)
	return None if not turno or con_cierre_validado(turno) else turno


def reemplazadas(ventas):
	"""{venta que el cierre deja fuera: su reemplazo}. ventas: los nombres de todas las del turno."""
	eventos = frappe.get_all(
		DT,
		filters={"clase": INVALIDACION, "factura_reemplazo": ["in", list(ventas)]},
		fields=["estado", "motivo_invalidacion", "reemplazo_tipo", "factura_reemplazo", "dte_invalidado"],
	)
	fuera = {}
	for e in eventos:
		original, tipo_dte = frappe.db.get_value(DT, e.dte_invalidado, ["documento", "tipo_dte"])
		b = frappe.db.get_value(e.reemplazo_tipo, e.factura_reemplazo, ["docstatus", "dte"], as_dict=True)
		if (
			b
			and original in ventas
			and rcj.fuera_del_cierre(
				{
					"evento": e.estado,
					"tipo_dte": tipo_dte,
					"motivo": cint(e.motivo_invalidacion),
					"reemplazo_validado": b.docstatus == 1,
					"estado_reemplazo": b.dte and frappe.db.get_value(DT, b.dte, "estado"),
				}
			)
		):
			fuera[original] = e.factura_reemplazo
	return fuera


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
