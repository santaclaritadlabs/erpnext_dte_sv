"""«Corregir NRE» (ESP-013): emite otra nota de remisión desde la misma entrega e invalida la anterior con la nueva como reemplazo.
La entrega no se cancela. Las decisiones están en reglas/correccion.py."""

import frappe
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return
from frappe.contacts.doctype.address.address import get_address_display
from frappe.utils import flt

from erpnext_dte_sv import agentes, bitacora, datos, emision_validar, invalidacion, lectura
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv import invalidacion_envio as envio
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DESCARTADO, DT, encolar_emision, escribir
from erpnext_dte_sv.reglas import correccion as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas.configuracion import ENTREGA
from erpnext_dte_sv.reglas.correccion import MARCA
from erpnext_dte_sv.reglas.nre import DE_LA_ENTREGA

CAMPOS = ("transporter", "vehicle_no", "driver_name", "dte_titulo_bienes", "shipping_address_name")


def _devuelto(entrega):
	"""{fila de la entrega: cantidad} de lo que descuentan las correcciones anteriores. Lo que devolvió el cliente sí salió: no
	cambia la nota."""
	devoluciones = frappe.get_all(
		ENTREGA, filters={"return_against": entrega, "docstatus": 1, MARCA: 1}, pluck="name"
	)
	total = {}
	for it in frappe.get_all(
		"Delivery Note Item", filters={"parent": ["in", devoluciones]}, fields=["dn_detail", "qty"]
	):
		total[it.dn_detail] = total.get(it.dn_detail, 0) - flt(it.qty)
	return total


def _lineas(entrega, nuevas=None):
	"""Las líneas que ampara la nota vigente. nuevas: {fila: cantidad} de la persona; sin una fila, no cambia."""
	devuelto, nuevas = _devuelto(entrega.name), nuevas or {}
	lineas = []
	for it in entrega.items:
		antes = flt(flt(it.qty) - devuelto.get(it.name, 0), it.precision("qty"))
		if antes > 0:
			lineas.append(
				{
					"fila": it.name,
					"articulo": it.item_name,
					"unidad": it.uom,
					"entregado": flt(it.qty),
					"antes": antes,
					"ahora": flt(nuevas.get(it.name, antes), it.precision("qty")),
					"entera": bool(it.serial_and_batch_bundle or it.serial_no or it.batch_no),
				}
			)
	return lineas


@frappe.whitelist(methods=["POST"])
def datos_del_cuadro(nombre):
	"""Lo que muestra el cuadro «Corregir NRE», con el mismo control que el botón."""
	datos.error(invalidacion.por_que_no_corregir(nombre, frappe.session.user))
	a = base.leer_dte(nombre)
	entrega = frappe.get_doc(ENTREGA, a.documento)
	return {
		"numero_control": a.numero_control,
		"entrega": entrega.name,
		"cliente": entrega.customer,
		"lineas": _lineas(entrega),
		"titulos": list(DE_LA_ENTREGA),
		"valores": {campo: entrega.get(campo) for campo in CAMPOS},
		**invalidacion.personas_propuestas(a, lectura.firmado_vigente(nombre)),
	}


@frappe.whitelist(methods=["POST"])
def corregir(nombre, solicitud):
	"""Confirma el cuadro: la devolución por la diferencia, los datos de la entrega, la nota nueva y la invalidación de la anterior,
	que sale cuando la nueva tenga sello. Todo o nada. Devuelve los avisos de las facturas que cobraron de más."""
	agentes.pide_aprobacion()
	usuario = frappe.session.user
	datos.error(invalidacion.por_que_no_corregir(nombre, usuario))
	a = base.leer_dte(nombre)
	s = invalidacion.revisar_solicitud({**frappe.parse_json(solicitud), "motivo": ri.ERROR}, a.tipo_dte)
	frappe.db.get_value(DT, nombre, "name", for_update=True)  # dos personas a la vez: una sola corrección
	previa = base.en_curso(nombre, bloquear=True)
	datos.error(invalidacion.por_que_no_corregir(nombre, usuario))
	entrega = frappe.get_doc(ENTREGA, a.documento, for_update=True)
	lineas = _lineas(entrega, {l["fila"]: l["ahora"] for l in s.get("lineas") or []})
	datos.error(reglas.error_de_cantidades(lineas))
	devolucion = _devolver(entrega, lineas)
	_guardar_datos(entrega, s)
	nota = _nota(entrega.name, {l["fila"]: l["ahora"] for l in lineas})
	if not previa and _contenido(nota.flags.dte_documento_validado) == _contenido(
		frappe.db.get_value(DT, nombre, "documento_validado")
	):
		if not devolucion:
			datos.error(reglas.SIN_CAMBIOS)
		# Alguien canceló la devolución de una corrección: con esta, la entrega y su nota vuelven a decir lo mismo.
		return {"avisos": _avisos(entrega, lineas), "sin_nota": reglas.DEVOLUCION_REPUESTA}
	nueva = _emitir(nota, previa and frappe.db.get_value(DT, previa, "dte_reemplazo"))
	if previa:
		invalidacion.cambiar_solicitud(previa, s, dte_reemplazo=nueva, motivo_espera=None)
	else:
		previa = invalidacion.crear_evento(a, s, entrega.name, nueva)
	invalidacion.agregar_responsable(a.empresa, s)
	bitacora.anotar(
		"Nota de remisión corregida",
		a.empresa,
		nueva,
		detalle={
			"entrega": entrega.name,
			"anterior": nombre,
			"evento": previa,
			"devolucion": devolucion,
			"cantidades": {
				l["articulo"]: [l["antes"], l["ahora"]] for l in lineas if l["antes"] != l["ahora"]
			},
		},
	)
	frappe.db.after_commit.add(lambda: encolar_emision(nueva))
	frappe.db.after_commit.add(lambda: envio.encolar(previa))
	return {"avisos": _avisos(entrega, lineas)}


def _devolver(entrega, lineas):
	"""La devolución de entrega por lo que no salió, con los permisos de la persona: los bienes vuelven al almacén y la orden queda con
	ellos por entregar."""
	faltan = {l["fila"]: l["antes"] - l["ahora"] for l in lineas if l["ahora"] < l["antes"]}
	if not faltan:
		return None
	devolucion = make_sales_return(entrega.name)
	for it in list(devolucion.items):
		if it.dn_detail not in faltan:
			devolucion.remove(it)
			continue
		it.qty = -faltan[it.dn_detail]
		it.stock_qty = it.qty * flt(it.conversion_factor)
	devolucion.issue_credit_note = 0  # la factura se ajusta aparte
	devolucion.flags.dte_correccion_de_nota = True
	devolucion.insert()
	devolucion.submit()
	return devolucion.name


def _guardar_datos(entrega, s):
	"""ERPNext no deja editar estos campos en una entrega validada: cambian solo aquí, junto con la nota."""
	valores = {campo: s.get(campo) or None for campo in CAMPOS if campo in s}
	cambios = {campo: v for campo, v in valores.items() if v != (entrega.get(campo) or None)}
	if "dte_titulo_bienes" in cambios and cambios["dte_titulo_bienes"] not in DE_LA_ENTREGA:
		datos.error(reglas.TITULO_AJENO)
	if "shipping_address_name" in cambios:
		direccion = cambios["shipping_address_name"]
		del_cliente = {
			"parenttype": "Address",
			"parent": direccion,
			"link_doctype": "Customer",
			"link_name": entrega.customer,
		}
		if not direccion or not frappe.db.exists("Dynamic Link", del_cliente):
			datos.error(reglas.DIRECCION_AJENA)
		cambios["shipping_address"] = get_address_display(direccion)
	if "transporter" in cambios:
		cambios["transporter_name"] = (
			cambios["transporter"] and frappe.get_doc("Supplier", cambios["transporter"]).supplier_name
		)
	if "driver_name" in cambios:
		cambios["driver"] = None  # el nombre ya no es el de esa ficha
	if cambios:
		frappe.db.set_value(ENTREGA, entrega.name, cambios)


def _nota(entrega, cantidades):
	"""La entrega con las cantidades que ampara la nota nueva y la fecha de hoy, ya revisada como al validarla. No se guarda."""
	nota = frappe.get_doc(ENTREGA, entrega)
	antes = sum(flt(it.qty) * flt(it.rate) for it in nota.items)
	for it in list(nota.items):
		if cantidades.get(it.name):
			it.qty = cantidades[it.name]
			it.stock_qty = it.qty * flt(it.conversion_factor)
		else:
			nota.remove(it)
	if antes and not nota.additional_discount_percentage:  # un descuento de monto fijo baja con los bienes
		nota.discount_amount = (
			flt(nota.discount_amount) * sum(flt(it.qty) * flt(it.rate) for it in nota.items) / antes
		)
	nota.posting_date = ahora_sv().date()
	nota.calculate_taxes_and_totals()
	emision_validar.antes_de_validar(nota)
	return nota


def _contenido(copia):
	documento = rd.leer(copia)
	del documento["identificacion"]
	return documento


def _emitir(nota, rechazada):
	"""El código del DTE de la nota nueva. rechazada: el de una corrección que el MH no aceptó; se usa su mismo código si se puede."""
	ahora = ahora_sv()
	if rechazada and emision_validar.conserva_codigo(rechazada, nota, ahora):
		emision_validar.reutilizar(
			rechazada,
			nota,
			None,
			fecha_emision=nota.posting_date,
			hora_emision=ahora.strftime("%H:%M:%S"),
		)
		return rechazada
	nueva = emision_validar.crear(nota, ahora, principal=False)
	if rechazada:
		escribir(rechazada, estado=DESCARTADO, situacion="Descartada: se emitió otra nota.", dte_nuevo=nueva)
	return nueva


def _avisos(entrega, lineas):
	"""Una línea por cada factura que cobró más de lo que dice la nota corregida."""
	filas = {it.name: it for it in entrega.items}
	con_cobro = [
		{**l, "cobrado": _cobrado(entrega.name, filas[l["fila"]])} for l in lineas if l["ahora"] < l["antes"]
	]
	return [
		{"factura": aviso[0], "texto": reglas.msg_cobrado_de_mas(*aviso)}
		for aviso in reglas.cobrado_de_mas(con_cobro)
	]


def _cobrado(entrega, fila):
	"""{factura: cantidad} de esa línea de la entrega, en facturas validadas que no son devoluciones."""
	enlaces = [["dn_detail", "=", fila.name], ["dte_fila_entrega_original", "=", fila.name]]
	if fila.si_detail:
		enlaces.append(["name", "=", fila.si_detail])
	total = {}
	for it in frappe.get_all(
		"Sales Invoice Item",
		filters={"docstatus": 1, "qty": [">", 0]},
		or_filters=enlaces,
		fields=["parent", "qty"],
	):
		total[it.parent] = total.get(it.parent, 0) + flt(it.qty)
	return total


def al_guardar(entrega):
	"""La marca de la devolución de una corrección la pone solo «Corregir NRE»."""
	entrega.set(
		MARCA,
		1
		if entrega.flags.dte_correccion_de_nota
		else (not entrega.is_new() and frappe.db.get_value(ENTREGA, entrega.name, MARCA)) or 0,
	)


def al_cancelar(entrega):
	if entrega.get(MARCA):
		datos.aviso(reglas.msg_devolucion_cancelada(entrega.return_against))
