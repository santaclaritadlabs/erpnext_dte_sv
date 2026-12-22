"""Turnos de caja de ERPNext (POS Opening Entry): cuáles están abiertos, si una venta ya entró en un cierre y el aviso a
los cajeros cuando el MH no acepta una venta de una caja cerrada."""

import frappe
from frappe.utils import cint, get_datetime, nowdate

from erpnext_dte_sv import datos
from erpnext_dte_sv.registro import DT, INVALIDACION
from erpnext_dte_sv.reglas import caja as rcj

APERTURA, CIERRE = "POS Opening Entry", "POS Closing Entry"
CONSOLIDACION = "POS Invoice Merge Log"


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


def consolidacion_propia(venta):
	"""La consolidación de una POS Invoice que se hizo sin un cierre, o None."""
	nombre = frappe.db.get_value(
		"POS Invoice Reference", {"pos_invoice": venta, "parenttype": CONSOLIDACION, "docstatus": 1}, "parent"
	)
	return None if not nombre or frappe.db.get_value(CONSOLIDACION, nombre, "pos_closing_entry") else nombre


def devolucion_consolidada_con(venta):
	"""Si la POS Invoice se consolidó al corregir otra, o al reemplazar a la corregida, la devolución de esa corrección; si
	no, None. Una persona también puede consolidar ventas sin un cierre: esas no cuentan."""
	if not consolidacion_propia(venta):
		return None
	campos = ["dte_reemplaza_a", "dte_corrige_a"]
	reemplazada, corregida = frappe.db.get_value("POS Invoice", venta, campos)
	while reemplazada and not corregida:
		reemplazada, corregida = frappe.db.get_value("POS Invoice", reemplazada, campos)
	return corregida and frappe.db.get_value(
		"POS Invoice",
		{"return_against": corregida, "docstatus": 1, "dte_correccion_no_aceptada": 1},
		["name", "grand_total", "return_against"],
		as_dict=True,
	)


def correcciones_consolidadas(cierre):
	"""[(venta corregida, su devolución)] del turno de un cierre que se consolidaron al corregir: el cierre no las toma."""
	ventas = frappe.get_all(
		"POS Invoice",
		filters={
			"pos_profile": cierre.pos_profile,
			"owner": cierre.user,
			"docstatus": 1,
			"is_return": 0,
			"consolidated_invoice": ["is", "set"],
			"creation": [">=", cierre.period_start_date],
		},
		fields=["name", "grand_total"],
		order_by="creation",
	)
	con_devolucion = [(v, devolucion_consolidada_con(v.name)) for v in ventas]
	return [(v, d) for v, d in con_devolucion if d]


def reemplazan_una_correccion(ventas):
	"""{venta: la que reemplaza}, de las que reemplazan a una venta corregida que se consolidó al corregirla. El cierre
	tampoco las toma: se consolidan al cancelarse la que reemplazan."""
	reemplazos = frappe.get_all(
		"POS Invoice",
		filters={"name": ["in", list(ventas)], "dte_reemplaza_a": ["is", "set"]},
		fields=["name", "dte_reemplaza_a"],
	)
	return {r.name: r.dte_reemplaza_a for r in reemplazos if devolucion_consolidada_con(r.dte_reemplaza_a)}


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
	"""Si la venta del DTE es de una caja ya cerrada, avisa a los encargados de su establecimiento y a los cajeros con
	turno abierto en la empresa. codigo: el del aviso DTE- que recibieron los administradores."""
	dte = frappe.db.get_value(
		DT, nombre, ["empresa", "establecimiento", "documento_tipo", "documento"], as_dict=True
	)
	if not en_cierre(dte.documento_tipo, dte.documento):
		return
	asunto = f"[{codigo}] Venta {dte.documento} sin corregir"
	texto = rcj.msg_no_aceptada(dte.documento, rechazada=rechazada)
	cajeros = [t.user for t in abiertos(dte.empresa)]
	# Primero los encargados: a quien también tiene un turno abierto no le llega otra vez el mismo aviso.
	for usuarios, mensaje in (
		(datos.encargados(dte.establecimiento), rcj.msg_al_encargado(dte.documento, rechazada=rechazada)),
		(cajeros, texto),
	):
		if usuarios:
			datos.avisar(usuarios, asunto, mensaje, dte.documento_tipo, dte.documento)
	for cajero in cajeros:
		frappe.publish_realtime("dte_venta_no_aceptada", {"texto": texto}, user=cajero, after_commit=True)
