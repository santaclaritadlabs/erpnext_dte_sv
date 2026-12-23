"""La factura de reemplazo de una invalidación (ESP-009): su borrador, los enlaces a la orden y a la entrega de la factura
que reemplaza, su salida de inventario y el cierre de caja que se rehace para cancelarla. Las decisiones están en
reglas/invalidacion.py y reglas/caja.py."""

import contextlib
from collections import Counter

import frappe
from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_delivery_note
from frappe import _dict
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate

from erpnext_dte_sv import datos, turnos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.caja import (
	CORRIGE_VENTA,
	consolidar,
	copiar_datos_del_dte,
	copiar_lotes_y_series,
	deshacer_consolidacion,
)
from erpnext_dte_sv.registro import DESCARTADO, DT, INVALIDACION, PENDIENTE, escribir
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ERPNEXT
from erpnext_dte_sv.reglas.factura import ENTREGA_DEL_REEMPLAZO as ENTREGA_DE

SI, PI = "Sales Invoice", "POS Invoice"
# Campo de ERPNext → campo del conector que lo guarda mientras la factura reemplazada siga validada.
ENLACES = {
	"sales_order": "dte_orden_original",
	"so_detail": "dte_fila_orden_original",
	"delivery_note": "dte_entrega_original",
	"dn_detail": "dte_fila_entrega_original",
}
ENTREGA_PENDIENTE = "dte_entrega_pendiente"


# --- El borrador ---


def crear(a):
	"""Borrador nuevo copiado de la factura del DTE a, con «Reemplaza a» = A (D6). No es una corrección (amended_from): esa
	queda para reenviar un rechazo con el mismo código (ESP-007). ERPNext no la dejaría validar con los enlaces de A,
	porque facturaría dos veces la orden, ni moviendo un inventario que ya salió con A: las dos cosas pasan de A a la
	copia al cancelarse A."""
	original = frappe.get_doc(a.documento_tipo, a.documento)
	b = frappe.copy_doc(
		original, ignore_no_copy=False
	)  # sin el DTE, el estado, los números ni los enlaces de A
	b.docstatus = 0
	b.dte_reemplaza_a = a.documento
	if a.documento_tipo in DOCTYPES_DE_ERPNEXT:
		_completar_factura(original, b)
	else:  # una donación no tiene turno, plazo ni inventario
		b.posting_date = getdate(ahora_sv())
	b.flags.dte_reemplazo = True
	b.insert()
	return b.name


def _completar_factura(original, b):
	"""Lo que ERPNext no copia de una factura y su reemplazo necesita."""
	b.set_posting_time = 1
	if turnos.es_de_caja(original):
		# El cierre toma las ventas por su fecha y ERPNext exige la del turno, que puede ser de ayer.
		b.posting_date, b.posting_time = original.posting_date, original.posting_time
		b.pos_closing_entry = b.consolidated_invoice = None
	else:
		b.posting_date = getdate(ahora_sv())
	# Los mismos días de crédito desde hoy; ERPNext arma de nuevo el calendario de pagos.
	b.due_date = add_days(b.posting_date, (getdate(original.due_date) - getdate(original.posting_date)).days)
	b.payment_schedule = []
	b.return_against = original.return_against  # la de una nota de débito; ERPNext no la copia
	if original.get("is_paid"):  # una compra pagada al validarla: ERPNext copia el modo de pago, no el monto
		b.paid_amount, b.base_paid_amount = original.paid_amount, original.base_paid_amount
	if datos.es_compra(original):  # el documento del proveedor es el mismo; ERPNext no lo copia
		for campo in ("bill_no", "bill_date", "dte_documento_proveedor"):
			b.set(campo, original.get(campo))
	copiar_datos_del_dte(original, b)
	if not turnos.es_de_caja(original) and _emite_ese_tipo(original):
		b.dte_establecimiento, b.dte_punto_venta = original.dte_establecimiento, original.dte_punto_venta
	b.set(ENTREGA_PENDIENTE, int(_movio_inventario(original)))
	for fila, copia in zip(original.items, b.items, strict=True):
		for campo, guardado in ENLACES.items():
			copia.set(guardado, fila.get(campo) or fila.get(guardado))
		if original.doctype == PI:  # ERPNext pide el lote o la serie en cada venta de caja
			copiar_lotes_y_series(fila, copia)


def _emite_ese_tipo(original):
	"""Si el punto de venta de la factura original sigue activo y emite su tipo de DTE."""
	pdv = original.dte_punto_venta
	tipos = datos.tipos_del_punto_de_venta(pdv)
	return pdv in datos.puntos_de_venta_activos(original.company) and (
		not tipos or original.dte_tipo_dte in tipos
	)


def _movio_inventario(factura):
	"""La salida de una POS Invoice la hace el cierre. Una factura de reemplazo sale con su entrega."""
	return factura.doctype == SI and bool(
		factura.update_stock or factura.get(ENTREGA_PENDIENTE) or _entregas(factura.name)
	)


def _entregas(factura):
	return frappe.get_all("Delivery Note", filters={ENTREGA_DE: factura, "docstatus": 1}, pluck="name")


def _revisar_turno(original):
	"""El reemplazo de una venta de caja solo se guarda en el turno de esa venta: así entra en su mismo cierre. Una
	venta que se consolidó al corregirla todavía no está en ninguno."""
	cerrada = turnos.en_cierre(original.doctype, original.name) and not _se_consolido_al_corregir(original)
	if cerrada or not turnos.del_documento(original):
		frappe.throw(rcj.msg_turno_del_reemplazo(original.name), title="Factura de reemplazo")


def conservar_reemplaza_a(doc):
	"""«Reemplaza a» solo lo pone el conector, porque el borrador que la lleva se borra al descartar la invalidación. Lo que
	llegue por la API, por una importación o al restaurar un documento borrado se quita. Al enmendar sale del original."""
	if doc.flags.dte_reemplazo:
		return
	de = doc.get("amended_from") if doc.is_new() else doc.name
	doc.dte_reemplaza_a = de and frappe.db.get_value(doc.doctype, de, "dte_reemplaza_a")


def antes_de_guardar(doc):
	"""Los campos del reemplazo solo los pone el conector; al enmendar se conservan. ERPNext vuelve a marcar «Update Stock»
	desde el perfil de caja cada vez que completa la factura."""
	if datos.es_entrega(doc):  # no reemplaza a otra; la del reemplazo de una factura solo la crea el conector
		if doc.is_new() and not doc.flags.dte_reemplazo:
			doc.set(ENTREGA_DE, None)
		return
	conservar_reemplaza_a(doc)
	original = _reemplazada(doc)
	if original and turnos.es_de_caja(original) and not doc.get("dte_corrige_a"):
		_revisar_turno(original)
	if doc.is_new() and doc.flags.dte_correccion and doc.get("dte_corrige_a"):
		_seguir_reemplazando(doc)
	elif doc.is_new() and not (doc.flags.dte_reemplazo or doc.get("amended_from")):
		if doc.doctype == SI:
			doc.set(ENTREGA_PENDIENTE, 0)
		for fila in doc.items:
			fila.update(dict.fromkeys(ENLACES.values()))
	if doc.get(ENTREGA_PENDIENTE):
		doc.update_stock = 0


def _seguir_reemplazando(corregida):
	"""El reemplazo que el MH rechazó con su caja ya cerrada se corrige en otro turno: la venta corregida sigue como
	reemplazo de la misma factura."""
	venta = frappe.get_doc(corregida.doctype, corregida.dte_corrige_a)
	if venta.doctype == SI:
		corregida.set(ENTREGA_PENDIENTE, venta.get(ENTREGA_PENDIENTE))
	for fila, copia in zip(venta.items, corregida.items, strict=True):
		copia.update({campo: fila.get(campo) for campo in ENLACES.values()})
	# Con un DTE nuevo, la invalidación que esperaba el anterior se descarta y se pide de nuevo.
	if venta.dte_reemplaza_a and corregida.flags.dte_correccion.conserva:
		corregida.dte_reemplaza_a = venta.dte_reemplaza_a
		venta.db_set("dte_reemplaza_a", None, update_modified=False)
		en_espera = {"clase": INVALIDACION, "estado": PENDIENTE, "factura_reemplazo": venta.name}
		for evento in frappe.get_all(DT, filters=en_espera, pluck="name"):  # sigue a este DTE, no a la venta
			escribir(evento, dte_reemplazo=corregida.flags.dte_correccion.dte)


def al_validar(doc):
	"""El cierre solo toma las ventas que creó el cajero: el reemplazo y la venta rectificada quedan a su nombre, aunque
	los haga otra persona."""
	original = _reemplazada(doc)
	if original and turnos.es_de_caja(original) and not doc.get("dte_corrige_a"):
		doc.db_set("owner", original.owner, update_modified=False)
	elif doc.get("amended_from") and turnos.es_de_caja(doc):
		cajero = frappe.db.get_value(doc.doctype, doc.amended_from, "owner")
		doc.db_set("owner", cajero, update_modified=False)


def _reemplazada(doc):
	"""La factura validada que doc reemplaza, o None."""
	nombre = doc.get("dte_reemplaza_a")
	if not nombre or frappe.db.get_value(doc.doctype, nombre, "docstatus") != 1:
		return None
	return frappe.get_doc(doc.doctype, nombre)


def _se_consolido_al_corregir(venta):
	return venta.doctype == PI and bool(turnos.devolucion_consolidada_con(venta.name))


def _reserva(original):
	"""Si las unidades de una POS Invoice son para su reemplazo: hasta que el cierre la consolida o, si se consolidó al
	corregirla, hasta que se cancela."""
	return not original.consolidated_invoice or _se_consolido_al_corregir(original)


class FacturaDePuntoDeVenta(Document):
	"""Extensión de POS Invoice (hook extend_doctype_class): el reemplazo toma las unidades que A tiene reservadas."""

	def validate_stock_availablility(self):
		original = _reemplazada(self) if self.get("dte_reemplaza_a") else None
		if not original or not _reserva(original):
			return super().validate_stock_availablility()
		reservado = {}
		for fila in original.items:
			clave = (fila.item_code, fila.warehouse)
			reservado[clave] = reservado.get(clave, 0) + flt(fila.stock_qty)
		filas = self.items
		try:
			self.items = []
			for fila in filas:  # ERPNext revisa solo lo que pasa de lo reservado
				clave = (fila.item_code, fila.warehouse)
				cubierto = min(reservado.get(clave, 0), flt(fila.stock_qty))
				reservado[clave] = reservado.get(clave, 0) - cubierto
				if flt(fila.stock_qty) > cubierto:
					self.items.append(_dict(fila.as_dict(), stock_qty=flt(fila.stock_qty) - cubierto))
			return super().validate_stock_availablility()
		finally:
			self.items = filas


class PaqueteDeLotesYSeries(Document):
	"""Extensión de Serial and Batch Bundle (hook extend_doctype_class): lo mismo que arriba, para los lotes y las series, y
	«Corregir venta de caja cerrada» los guarda sin pedir un rol de inventario."""

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		if frappe.flags.get(CORRIGE_VENTA):
			self.flags.ignore_permissions = True

	def validate_serial_nos_inventory(self):
		return None if self._los_reserva_la_reemplazada() else super().validate_serial_nos_inventory()

	def validate_batch_quantity(self):
		return None if self._los_reserva_la_reemplazada() else super().validate_batch_quantity()

	def _los_reserva_la_reemplazada(self):
		if self.voucher_type != PI or not self.voucher_no:
			return False
		original = _reemplazada(frappe.get_doc(PI, self.voucher_no))
		if not original or not _reserva(original):
			return False
		reservados = Counter()
		for e in frappe.get_all(
			"Serial and Batch Entry",
			filters={
				"parent": ["in", [f.serial_and_batch_bundle for f in original.items]],
				"warehouse": self.warehouse,
			},
			fields=["serial_no", "batch_no", "qty"],
		):
			reservados[(e.serial_no, e.batch_no)] += abs(flt(e.qty))
		pedidos = Counter()
		for e in self.entries:
			pedidos[(e.serial_no, e.batch_no)] += abs(flt(e.qty))
		return pedidos <= reservados


# --- Al cancelarse la factura reemplazada ---


def antes_de_cancelar(doc):
	"""La entrega interna de un reemplazo se cancela con él, con los permisos de quien lo cancela."""
	if doc.doctype == SI:
		for entrega in _entregas(doc.name):
			frappe.get_doc("Delivery Note", entrega).cancel()


def al_cancelar(a):
	"""En la misma transacción de la cancelación de A, su reemplazo recibe los enlaces a la orden y a la entrega, y la
	salida de inventario. Si algo falla, A tampoco se cancela."""
	if datos.es_entrega(a):
		return
	nombre = frappe.db.get_value(a.doctype, {"dte_reemplaza_a": a.name, "docstatus": 1}, "name")
	if not nombre:
		return
	b = frappe.get_doc(a.doctype, nombre)
	if _poner_enlaces(b):
		_recalcular(b)
	if b.get(ENTREGA_PENDIENTE):
		_entregar(a, b)


def _poner_enlaces(b):
	"""Una línea que cambió de artículo ya no es la de la orden ni la de la entrega: queda sin enlace."""
	puestos = False
	for fila in b.items:
		for tipo, padre, hija in (
			("Sales Order Item", "sales_order", "so_detail"),
			("Delivery Note Item", "delivery_note", "dn_detail"),
		):
			guardada = fila.get(ENLACES[hija])
			if guardada and frappe.db.get_value(tipo, guardada, "item_code") == fila.item_code:
				fila.db_set(
					{padre: fila.get(ENLACES[padre]), hija: guardada},
					update_modified=False,
				)
				puestos = True
	return puestos


def _recalcular(b):
	"""Lo facturado y entregado de la orden y de la entrega, con las funciones de ERPNext al validar una factura. Una
	POS Invoice no los toca: lo hace la factura que la consolida, si el cierre ya pasó."""
	if b.doctype == PI:
		if not b.consolidated_invoice:
			return
		for fila in b.items:
			frappe.db.set_value(
				f"{SI} Item",
				{"parent": b.consolidated_invoice, "pos_invoice_item": fila.name},
				{campo: fila.get(campo) for campo in ENLACES},
				update_modified=False,
			)
		b = frappe.get_doc(SI, b.consolidated_invoice)
	b.update_status_updater_args()
	b.update_prevdoc_status()
	b.update_billing_status_in_dn()


def _entregar(a, b):
	"""La salida de inventario de b, con las bodegas, lotes y series de a, que acaba de regresar los suyos. La crea el
	conector sin pedir permisos: solo repite una salida que ya ocurrió."""
	entrega = frappe.new_doc("Delivery Note")
	entrega.flags.ignore_permissions = True
	entrega = make_delivery_note(b.name, entrega)
	entrega.set(ENTREGA_DE, b.name)
	entrega.flags.dte_reemplazo = True
	entrega.ignore_pricing_rule = 1
	# Si a también era un reemplazo, sus lotes y series están en su propia entrega.
	propia = frappe.db.get_value("Delivery Note", {ENTREGA_DE: a.name}, "name", order_by="creation desc")
	de_a = list((frappe.get_doc("Delivery Note", propia) if propia else a).items)
	for fila in entrega.items:
		original = next(
			(i for i in de_a if (i.item_code, i.warehouse) == (fila.item_code, fila.warehouse)), None
		)
		if original:
			de_a.remove(original)
			copiar_lotes_y_series(original, fila)
	entrega.insert()
	entrega.submit()
	b.db_set(ENTREGA_PENDIENTE, 0, update_modified=False)


# --- Cancelar un reemplazo que ya entró en un cierre ---


def cancelar(factura):
	"""Cancela la factura. Si es el reemplazo de una invalidación que se descartó, su cierre tomó el reemplazo y no la
	original: en la misma transacción se cancela el cierre, se cancela el reemplazo y se rehace con la original."""
	if not original_sin_cierre(factura.doctype, factura.name):
		reemplazo = deshacer_consolidacion(factura)
		factura.cancel()
		if reemplazo:
			consolidar(frappe.get_doc(factura.doctype, reemplazo))
		return
	cierre = turnos.cierre_de(factura.doctype, factura.name)
	anterior = frappe.get_doc(turnos.CIERRE, cierre)
	datos.error(rcj.error_cierre_grande(cierre, len(anterior.pos_invoices)), "Cierre de caja")
	with _sin_confirmar():
		anterior.cancel()
		factura.reload()
		factura.cancel()
		_rehacer(anterior)


def original_sin_cierre(doctype, reemplazo):
	"""La factura validada cuya invalidación se descartó con este reemplazo ya dentro del cierre, que no la tomó; o None."""
	if not turnos.cierre_de(doctype, reemplazo) or frappe.db.get_value(doctype, reemplazo, "dte_corrige_a"):
		return None  # el de una venta corregida es de otro turno, donde la original no entra
	dte = frappe.db.get_value(
		DT,
		{
			"clase": INVALIDACION,
			"estado": DESCARTADO,
			"reemplazo_tipo": doctype,
			"factura_reemplazo": reemplazo,
		},
		"dte_invalidado",
		order_by="creation desc",
	)
	a = dte and frappe.db.get_value(DT, dte, "documento")
	if not a or frappe.db.get_value(doctype, a, "docstatus") != 1:
		return None
	return None if turnos.en_cierre(doctype, a) else a


@contextlib.contextmanager
def _sin_confirmar():
	"""Al consolidar y al deshacerlo, ERPNext confirma la transacción por su cuenta; aquí el cierre, la cancelación y el
	cierre nuevo pasan juntos o no pasa ninguno, y el ensayo se tiene que poder deshacer."""
	# Es lo que hace Frappe mientras corre los hooks de un documento; no hay una función pública.
	frappe.db._disable_transaction_control += 1  # noqa: SLF001
	try:
		yield
	finally:
		frappe.db._disable_transaction_control -= 1  # noqa: SLF001


def _rehacer(anterior):
	"""El cierre nuevo lleva la fecha, el fondo y lo contado del anterior."""
	# Si otra venta del turno está a medio reemplazar, el cierre no se rehace y la invalidación espera a que esa
	# termine.
	nuevo = make_closing_entry_from_opening(frappe.get_doc(turnos.APERTURA, anterior.pos_opening_entry))
	for campo in ("period_end_date", "posting_date", "posting_time"):
		nuevo.set(campo, anterior.get(campo))
	contado = {p.mode_of_payment: p for p in anterior.payment_reconciliation}
	for modo in contado.keys() - {p.mode_of_payment for p in nuevo.payment_reconciliation}:
		nuevo.append("payment_reconciliation", {"mode_of_payment": modo, "expected_amount": 0})
	for pago in nuevo.payment_reconciliation:
		antes = contado.get(pago.mode_of_payment) or _dict()
		pago.opening_amount = flt(antes.opening_amount)
		pago.expected_amount = flt(pago.expected_amount) + pago.opening_amount
		pago.closing_amount = flt(antes.closing_amount)
		pago.difference = pago.closing_amount - pago.expected_amount
	nuevo.insert()
	nuevo.submit()
