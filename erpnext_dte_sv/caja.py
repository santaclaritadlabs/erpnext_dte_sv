"""La caja (ESP-007 y ESP-009): la revisión de los DTE al cerrar, la protección del turno mientras se cierra y «Corregir
venta de caja cerrada». Las decisiones están en reglas/caja.py; los turnos de ERPNext, en turnos.py."""

from contextlib import contextmanager

import frappe
from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
	get_invoices,
	get_payments,
	get_session_invoices,
	get_taxes,
)
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from erpnext.stock.serial_batch_bundle import SerialBatchCreation
from frappe import _dict
from frappe.model.document import Document
from frappe.utils import flt, get_datetime, getdate, now, nowdate, strip_html

from erpnext_dte_sv import agentes, datos, lectura, turnos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, RECHAZADO, hora
from erpnext_dte_sv.reglas import asociados, factura, fex
from erpnext_dte_sv.reglas import caja as rcj

# Marca de frappe.flags: puesta solo mientras se registra «Corregir venta de caja cerrada».
CORRIGE_VENTA = "dte_corrige_venta_de_caja"

# --- Cierre de caja ---


class CierreDeCaja(Document):
	"""Extensión de POS Closing Entry (hook extend_doctype_class): un cierre y una corrección del mismo turno no se cruzan."""

	def validate(self):
		if datos.emisor_activo(self.company):
			self._bloquear_turno()
			self._dejar_fuera_las_reemplazadas()
		super().validate()

	def _dejar_fuera_las_reemplazadas(self):
		"""La lista llega sin ellas (facturas_del_turno); si una cambió desde entonces, el cierre se crea de nuevo."""
		contadas = {r.pos_invoice for r in self.pos_invoices} | {r.sales_invoice for r in self.sales_invoices}
		lista = get_session_invoices(self.period_start_date, now(), self.pos_profile, self.user)
		nombres = {v.name for v in lista}
		fuera = turnos.reemplazadas(nombres)
		de_correccion = turnos.reemplazan_una_correccion(nombres)
		self.flags.dte_fuera = fuera.keys() | de_correccion.keys()
		if contadas & de_correccion.keys():
			frappe.throw(rcj.CAJA_08, title="Cierre de caja")
		if contadas & fuera.keys():
			frappe.throw(rcj.msg_sobra_en_el_cierre(sorted(contadas & fuera.keys())), title="Cierre de caja")
		lineas = [
			rcj.msg_fuera_del_cierre(v.name, v.grand_total, fuera[v.name]) for v in lista if v.name in fuera
		]
		lineas += [
			rcj.msg_reemplazo_fuera_del_cierre(v.name, v.grand_total, de_correccion[v.name])
			for v in lista
			if v.name in de_correccion
		]
		lineas += [
			rcj.msg_correccion_fuera_del_cierre(
				d.return_against, (d.name, d.grand_total), (c.name, c.grand_total)
			)
			for c, d in turnos.correcciones_consolidadas(self)
		]
		self.dte_fuera_del_cierre = "\n".join(lineas)

	def validate_session_invoices_are_included(self):
		"""ERPNext exige todas las ventas del turno: las reemplazadas cuentan como incluidas solo en esta revisión."""
		filas = self.sales_invoices
		try:
			self.sales_invoices = [
				*filas,
				*(_dict(sales_invoice=venta) for venta in self.flags.dte_fuera or {}),
			]
			super().validate_session_invoices_are_included()
		finally:
			self.sales_invoices = filas

	def _bloquear_turno(self):
		"""DTE-CAJA-08: bloquea el turno y compara su «modified» con el que esta transacción ya veía. La corrección lo
		cambia: si es otro, la lista de ventas de este cierre se leyó antes y le faltan la devolución y la venta nueva."""
		visto = frappe.db.get_value(turnos.APERTURA, self.pos_opening_entry, "modified")
		try:
			actual = frappe.db.get_value(turnos.APERTURA, self.pos_opening_entry, "modified", for_update=True)
		except (
			frappe.QueryDeadlockError
		):  # MariaDB 11.6+ lo detecta sola: «Record has changed since last read»
			actual = None
		if actual != visto:
			frappe.throw(rcj.CAJA_08, title="Cierre de caja")


@frappe.whitelist()
def facturas_del_turno(start, end, pos_profile, user):
	"""La lista con que ERPNext arma un cierre de caja, sin las ventas cuyo reemplazo ya está en el mismo turno."""
	datos_del_turno = get_invoices(start, end, pos_profile, user)
	ventas = datos_del_turno["invoices"]
	nombres = {v.name for v in ventas}
	fuera = turnos.reemplazadas(nombres).keys() | turnos.reemplazan_una_correccion(nombres).keys()
	if not fuera:
		return datos_del_turno
	ventas = [v for v in ventas if v.name not in fuera]
	return {
		"invoices": ventas,
		"payments": get_payments(ventas),
		"taxes": get_taxes(ventas),
	}


def revisar_cierre(doc, method=None):
	"""DTE-CAJA-05: al validar el cierre, ninguna venta con el DTE rechazado o fuera de fecha; aviso si alguna espera."""
	if not datos.emisor_activo(doc.company):
		return
	ventas = [
		("POS Invoice", r.pos_invoice, r.grand_total) for r in doc.get("pos_invoices") or [] if r.pos_invoice
	]
	ventas += [
		("Sales Invoice", r.sales_invoice, r.grand_total)
		for r in doc.get("sales_invoices") or []
		if r.sales_invoice
	]
	bloquean, esperan, total = [], [], 0
	for tipo, venta, monto in ventas:
		dte = frappe.db.get_value(
			DT,
			{"documento_tipo": tipo, "documento": venta},
			["estado", "motivo_espera", "descripcion_msg"],
			as_dict=True,
			order_by="creation desc",
		)
		if not dte:
			continue
		enlace = f'<a href="/app/{frappe.scrub(tipo).replace("_", "-")}/{venta}">{venta}</a>'
		efecto = factura.en_el_cierre_de_caja(dte.estado, dte.motivo_espera)
		if efecto == factura.BLOQUEA_EL_CIERRE and dte.estado == RECHAZADO:
			bloquean.append(
				f"{enlace} (Rechazado: {frappe.utils.escape_html(dte.descripcion_msg or 'ver el DTE')})"
			)
		elif efecto == factura.BLOQUEA_EL_CIERRE:
			bloquean.append(f"{enlace} (Pendiente, fuera de fecha)")
		elif efecto == factura.ESPERA_AL_MH:
			esperan.append(enlace)
			total += monto or 0
	if bloquean:
		frappe.throw(factura.msg_caja_05(bloquean), title="Cierre de caja")
	if esperan:
		datos.aviso(rcj.msg_esperan(len(esperan), total, ", ".join(esperan)))


# --- «Corregir venta de caja cerrada» ---


def _leer_dte(nombre, *, bloquear=False):
	return frappe.db.get_value(
		DT,
		nombre,
		[
			"name",
			"estado",
			"motivo_espera",
			"situacion",
			"tipo_dte",
			"establecimiento",
			"punto_de_venta",
			"corregir_hasta",
			"fecha_emision",
			"hora_emision",
			"codigo_msg",
			"descripcion_msg",
		],
		as_dict=True,
		for_update=bloquear,
	)


def _condiciones(venta, dte, abiertos):
	"""Lo que reglas/caja.py necesita para el botón. venta: doctype, name y docstatus. abiertos: los turnos en que se puede
	corregir."""
	return {
		"estado": dte and dte.estado,
		"motivo_espera": dte and dte.motivo_espera,
		"en_cierre": turnos.en_cierre(venta.doctype, venta.name),
		"devuelta": frappe.db.exists(venta.doctype, {"return_against": venta.name, "docstatus": 1}),
		"es_encargado": frappe.has_permission(venta.doctype, "cancel", venta.name)
		and frappe.has_permission(turnos.APERTURA, "create"),
		"turnos": abiertos,
		"mismo_modo": datos.doc_ventas_caja() == venta.doctype,
	}


def _se_puede_corregir(venta, dte, abiertos):
	return rcj.puede_corregir(_condiciones(venta, dte, abiertos))


def _conserva_dte(dte, ahora):
	emision = get_datetime(f"{getdate(dte.fecha_emision)} {hora(dte.hora_emision)}")
	corregir_hasta = dte.corregir_hasta and get_datetime(dte.corregir_hasta)
	return rcj.conserva_dte(
		{**dte, "ano": emision.year, "corregir_hasta": corregir_hasta},
		emision,
		ahora,
	)


def devolucion_sin_dte(doc):
	"""Si la devolución solo deshace en ERPNext una venta de caja cerrada que el MH no aceptó. Lo decide el conector cada vez
	que se guarda, no la persona."""
	dte = doc.is_return and frappe.db.get_value(doc.doctype, doc.return_against, "dte")
	if not dte:
		return False
	venta = frappe.get_doc(doc.doctype, doc.return_against)
	return rcj.devolucion_sin_dte(_condiciones(venta, _leer_dte(dte), []))


@frappe.whitelist()
def de_la_venta(doctype, name):
	"""Lo que la sección «Facturación electrónica (MH)» de una venta de caja muestra: si «Corregir venta de caja cerrada»
	aplica y, si ya se corrigió, la venta que la corrige."""
	frappe.has_permission(doctype, "read", name, throw=True)
	venta = frappe.get_doc(doctype, name)
	condiciones = _condiciones(venta, venta.dte and _leer_dte(venta.dte), turnos.abiertos(venta.company))
	return {
		"boton": rcj.BOTON if rcj.puede_corregir(condiciones) else None,
		"por_que_no": rcj.por_que_no(condiciones),
		"en_cierre": condiciones["en_cierre"],
		"corregida_por": frappe.db.get_value(
			doctype, {"dte_corrige_a": name, "docstatus": ["<", 2]}, "name", order_by="creation desc"
		),
	}


@frappe.whitelist()
def datos_del_cuadro(doctype, name):
	"""Lo que muestra el cuadro de la corrección, con el mismo control que el botón."""
	frappe.has_permission(doctype, "read", name, throw=True)
	venta = frappe.get_doc(doctype, name)
	dte = venta.dte and _leer_dte(venta.dte)
	abiertos = turnos.abiertos(venta.company)
	if not _se_puede_corregir(venta, dte, abiertos):
		frappe.throw(rcj.NO_SE_PUEDE_CORREGIR, title=rcj.BOTON)
	observaciones = frappe.get_all(
		"DTE Observacion", filters={"parent": dte.name}, fields=["texto", "explicacion"], order_by="idx"
	)
	return {
		"titulo": rcj.BOTON,
		"motivo": [f"{o.texto.rstrip('.')}. {o.explicacion or ''}".strip() for o in observaciones]
		or [dte.situacion],
		"conserva": _conserva_dte(dte, ahora_sv()),
		"turnos": [{"value": t.name, "label": f"{t.pos_profile} · {t.user}"} for t in abiertos],
		"cliente": venta.customer,
		"direccion": venta.customer_address,
		"correo": venta.contact_email,
		"telefono": venta.contact_mobile,
		"total": venta.rounded_total or venta.grand_total,
		"lineas": [
			{"fila": i.name, "articulo": i.item_code, "descripcion": strip_html(i.description or "")}
			for i in venta.items
		],
	}


@frappe.whitelist(methods=["POST"])
def corregir(doctype, name, turno, cambios):
	"""Deshace lo pendiente en la transacción y registra juntas, en el turno abierto, la devolución de la venta y la venta
	corregida con su DTE: las dos o ninguna. cambios: cliente, direccion, correo, telefono y lineas ({fila,
	descripcion}). Devuelve el nombre de la venta corregida."""
	agentes.solo_personas()
	cambios = frappe.parse_json(cambios)
	caja = _tomar_turno(turno)
	frappe.db.get_value(
		doctype, name, "name", for_update=True
	)  # dos encargados a la vez: una sola corrección
	venta = frappe.get_doc(doctype, name)
	dte = venta.dte and _leer_dte(venta.dte, bloquear=True)
	if caja.company != venta.company or not _se_puede_corregir(venta, dte, [caja]):
		frappe.throw(rcj.NO_SE_PUEDE_CORREGIR, title=rcj.BOTON)
	with _lotes_y_series_sin_permiso():
		return _devolver_y_registrar(venta, dte, caja, cambios)


@contextmanager
def _lotes_y_series_sin_permiso():
	"""ERPNext pide un rol de inventario para guardar los lotes y las series de una venta, y el encargado no lo tiene. Quien
	puede corregir la venta puede repetir los que ella llevaba: solo dentro de la corrección, PaqueteDeLotesYSeries no pide
	ese permiso."""
	frappe.flags[CORRIGE_VENTA] = True
	try:
		yield
	finally:
		frappe.flags[CORRIGE_VENTA] = False


def _devolver_y_registrar(venta, dte, caja, cambios):
	devolucion = make_return_doc(venta.doctype, venta.name)
	devolucion.dte_correccion_no_aceptada = 1
	conserva = _conserva_dte(dte, ahora_sv())
	devolucion.flags.dte_correccion = _dict(dte=dte.name, conserva=conserva)
	_registrar(devolucion, caja)
	consolidar(devolucion)
	corregida = _venta_corregida(venta, cambios)
	corregida.flags.dte_correccion = devolucion.flags.dte_correccion
	if conserva:  # el número de control lleva dentro el establecimiento y el punto de venta
		corregida.dte_establecimiento, corregida.dte_punto_venta = dte.establecimiento, dte.punto_de_venta
	_registrar(corregida, caja)
	datos.error(rcj.error_total(lectura.total_factura(venta), lectura.total_factura(corregida)), rcj.BOTON)
	consolidar(corregida)
	return corregida.name


def _tomar_turno(turno):
	"""Deshace la transacción, para que el bloqueo del turno sea su primera lectura: así se ve si un cierre se validó
	mientras esperaba. Cambiar «modified» le dice a un cierre a medias que su lista de ventas quedó vieja (DTE-CAJA-08)."""
	frappe.db.rollback()
	caja = frappe.db.get_value(
		turnos.APERTURA,
		turno,
		["name", "company", "pos_profile", "user"],
		as_dict=True,
		for_update=True,
	)
	if not caja or turno not in {t.name for t in turnos.abiertos(caja.company)}:
		frappe.throw(rcj.TURNO_CERRADO, title=rcj.BOTON)
	frappe.db.set_value(turnos.APERTURA, turno, "modified", now(), update_modified=False)
	return caja


def _registrar(doc, caja):
	"""Valida el documento con la fecha y hora de ahora, en la caja del turno y a nombre de su cajero: el cierre solo toma
	las ventas que creó el cajero."""
	doc.pos_profile = caja.pos_profile
	doc.set_posting_time = 0
	doc.posting_date = doc.due_date = nowdate()
	doc.insert()
	doc.db_set("owner", caja.user, update_modified=False)
	doc.submit()


def consolidar(doc):
	"""Una POS Invoice mueve el inventario al consolidarse, que ERPNext hace al cerrar la caja: aquí se hace enseguida, para
	que la venta corregida pueda llevar el lote o la serie que regresó la devolución. El cierre no toma ninguna de las
	dos, que suman cero."""
	if doc.doctype != "POS Invoice":
		return
	consolidacion = frappe.new_doc(turnos.CONSOLIDACION)
	consolidacion.update(
		{
			"company": doc.company,
			"customer": doc.customer,
			"posting_date": doc.posting_date,
			"posting_time": doc.posting_time,
			"pos_invoices": [{"pos_invoice": doc.name}],
		}
	)
	consolidacion.flags.ignore_permissions = True  # como hace ERPNext al consolidar
	consolidacion.insert()
	consolidacion.submit()
	doc.reload()


def deshacer_consolidacion(venta):
	"""Para cancelar una venta corregida, deshace la consolidación que se hizo al corregirla. Si nada la reemplaza y su turno
	sigue abierto, también la de su devolución: el cierre la toma y cuenta el reembolso. Lo hace el conector sin pedir
	permisos, porque ERPNext no los da para esto a quien invalida. Devuelve la venta que la reemplaza, que hay que
	consolidar en su lugar, o None."""
	devolucion = venta.doctype == "POS Invoice" and turnos.devolucion_consolidada_con(venta.name)
	if not devolucion:
		return None
	por_deshacer = [turnos.consolidacion_propia(venta.name)]
	reemplazo = frappe.db.get_value(venta.doctype, {"dte_reemplaza_a": venta.name, "docstatus": 1}, "name")
	if not reemplazo and turnos.del_documento(venta):
		por_deshacer.append(turnos.consolidacion_propia(devolucion.name))
	for nombre in por_deshacer:  # primero la venta: la devolución se lleva lo que ella regresa
		consolidacion = frappe.get_doc(turnos.CONSOLIDACION, nombre)
		consolidacion.flags.ignore_permissions = True
		consolidacion.cancel()
	venta.reload()
	return reemplazo


def _venta_corregida(venta, cambios):
	"""Copia de la venta con los datos corregidos y sus mismos precios, bodegas, lotes, series y pagos."""
	b = frappe.copy_doc(venta, ignore_no_copy=False)
	b.docstatus = 0
	b.pos_closing_entry = b.consolidated_invoice = None
	b.payment_schedule = []
	b.ignore_pricing_rule = 1
	b.pricing_rules = []
	b.dte_corrige_a = venta.name
	b.dte_condicion_operacion = venta.dte_condicion_operacion
	copiar_datos_del_dte(venta, b)
	if cambios.get("cliente") and cambios["cliente"] != b.customer:
		b.customer = cambios["cliente"]
		b.contact_person = b.contact_display = None
	# El nombre pudo corregirse en el cliente: la copia trae el de la venta original.
	b.customer_name = frappe.db.get_value("Customer", b.customer, "customer_name")
	b.customer_address = cambios.get("direccion")
	b.address_display = None
	b.contact_email, b.contact_mobile = cambios.get("correo"), cambios.get("telefono")
	descripciones = {f["fila"]: f["descripcion"] for f in cambios.get("lineas") or []}
	for original, linea in zip(venta.items, b.items, strict=True):
		linea.pricing_rules = None
		if original.name in descripciones:
			linea.description = descripciones[original.name]
		copiar_lotes_y_series(original, linea)
	return b


def copiar_datos_del_dte(original, copia):
	"""Lo que la persona eligió para el DTE y ERPNext no copia: el tipo, los datos aduaneros, la liquidación que cobra y las tablas."""
	for campo in ("dte_tipo_dte", "dte_recinto_fiscal", "dte_regimen", "dte_liquidacion"):
		copia.set(campo, original.get(campo))
	for campo, columnas in (
		("dte_documentos_asociados", asociados.CAMPOS),
		("dte_transportes", fex.CAMPOS_DEL_TRANSPORTE),
	):
		for fila in lectura.tabla(original, campo, columnas):
			copia.append(campo, fila)


def copiar_lotes_y_series(original, linea):
	"""La línea nueva sale con los mismos lotes y series que la original. ERPNext los guarda en un paquete (Serial and
	Batch Bundle) que es de un solo documento: se duplica. Si lleva menos unidades, se quitan las que sobran; si lleva más,
	los elige ERPNext."""
	falta = flt(linea.qty) * flt(linea.conversion_factor or 1)
	if not original.serial_and_batch_bundle or falta > flt(original.qty) * flt(
		original.conversion_factor or 1
	):
		return
	paquete = SerialBatchCreation(
		{
			"item_code": original.item_code,
			"warehouse": original.warehouse,
			"type_of_transaction": "Outward",
			"serial_and_batch_bundle": original.serial_and_batch_bundle,
		}
	)
	paquete.duplicate_package()
	copia = frappe.get_doc("Serial and Batch Bundle", paquete.serial_and_batch_bundle)
	if abs(flt(copia.total_qty)) > falta:
		salen = []
		for entrada in copia.entries:
			entrada.qty = -min(abs(flt(entrada.qty)), falta)
			falta += entrada.qty
			if entrada.qty:
				salen.append(entrada)
		copia.entries = salen
		copia.save()
	linea.serial_and_batch_bundle = copia.name
	linea.use_serial_batch_fields = 0
	linea.serial_no = linea.batch_no = None
