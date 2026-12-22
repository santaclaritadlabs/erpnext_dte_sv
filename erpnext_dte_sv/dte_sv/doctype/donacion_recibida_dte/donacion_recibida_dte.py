"""«Donación recibida DTE» (ESP-015): el documento de origen del Comprobante de Donación. Completa lo que ERPNext ya sabe,
revisa la donación, crea el asiento del efectivo y emite el DTE como una factura."""

import frappe
from frappe.contacts.doctype.address.address import get_default_address
from frappe.model.document import Document
from frappe.utils import flt

from erpnext_dte_sv import datos, emision, emision_validar, eventos, lectura
from erpnext_dte_sv.reglas import cde, formatos
from erpnext_dte_sv.reglas.configuracion import DONACION, DONACION_RECIBIDA, error_empresa_no_emite
from erpnext_dte_sv.reglas.estados import INVALIDADO

# Los escribe el conector. «Modificar» (amend) copia hasta los campos que no se copian: aquí se vacían.
DEL_CONECTOR = (
	"dte",
	"dte_estado",
	"dte_situacion",
	"dte_numero_control",
	"dte_codigo_generacion",
	"asiento",
)
# Lo que el servidor calcula y el formulario muestra antes de guardar.
CALCULADOS = (
	"dte_establecimiento",
	"dte_punto_venta",
	"customer_name",
	"customer_address",
	"contact_mobile",
	"contact_email",
	"efectivo",
	"base_grand_total",
)
CALCULADOS_DE_LINEA = ("descripcion", "cantidad", "unidad", "depreciacion", "valor")


class DonacionrecibidaDTE(Document):
	def validate(self):
		if self.is_new():
			for campo in DEL_CONECTOR:
				self.set(campo, None)
		self.dte_tipo_dte = DONACION
		habilitados = datos.habilitados(self) if datos.emisor_activo(self.company) else []
		datos.error(error_empresa_no_emite(self.company, DONACION, habilitados))
		completar(self)
		eventos.revisar_lugar(self, habilitados, len(self.lineas))
		if self.has_value_changed("customer"):
			datos.aviso(
				formatos.aviso_tipo_de_documento(
					datos.persona(frappe.get_cached_doc("Customer", self.customer))
				)
			)

	def before_submit(self):
		lineas = lectura.lineas_de_donacion(self)
		datos.error(cde.error_lineas(lineas))
		datos.error(cde.error_pagos(cde.efectivo(lineas), [lectura.D(p.monto) for p in self.pagos]))
		datos.error(cde.error_donante(self.customer_name, lectura.receptor(self)[0]))
		datos.error(cde.error_documentos([d.as_dict() for d in self.documentos]))
		if not self.payment_entry:
			self.flags.cuentas = _cuentas_del_efectivo(self)
		emision_validar.antes_de_validar(self)

	def on_submit(self):
		if self.pagos and not self.payment_entry:
			self.db_set("asiento", _crear_asiento(self))
		emision_validar.al_validar(self)

	def before_cancel(self):
		emision.antes_de_cancelar(self)

	def on_cancel(self):
		if self.asiento:
			asiento = frappe.get_doc("Journal Entry", self.asiento)
			if asiento.docstatus == 1:
				asiento.flags.ignore_permissions = True  # quien cancela la donación cancela su asiento
				asiento.cancel()
		emision.al_cancelar(self)


def completar(doc):
	"""Llena lo que ERPNext ya sabe (el lugar, el donante, el artículo y la entrada de pago) y calcula las líneas."""
	propuestos = eventos.propuestos_del_emisor(
		[DONACION], doc.company, None, None, (doc.posting_date, None), doc.dte_punto_venta
	)
	for campo in ("dte_punto_venta", "dte_establecimiento"):
		doc.set(campo, doc.get(campo) or propuestos[campo])
	_completar_donante(doc)
	for linea in doc.lineas:
		_completar_bien(linea)
	lineas = lectura.lineas_de_donacion(doc)
	for linea, calculada in zip(doc.lineas, lineas, strict=True):
		linea.update({campo: flt(calculada[campo]) for campo in ("cantidad", "depreciacion", "valor")})
		linea.unidad = str(calculada["unidad"]) if calculada["unidad"] else None
	doc.efectivo, doc.base_grand_total = flt(cde.efectivo(lineas)), flt(cde.total(lineas))
	if doc.payment_entry:
		_llenar_pagos(doc)


def _completar_donante(doc):
	if not doc.customer:
		return
	c = frappe.db.get_value(
		"Customer",
		doc.customer,
		["customer_name", "customer_primary_address", "mobile_no", "email_id"],
		as_dict=True,
	)
	doc.customer_name = c.customer_name
	doc.customer_address = c.customer_primary_address or get_default_address("Customer", doc.customer)
	doc.contact_mobile = c.mobile_no
	if doc.is_new() or doc.has_value_changed("customer"):
		doc.contact_email = doc.contact_email or c.email_id


def _completar_bien(linea):
	"""La descripción y la unidad del artículo, si la línea es un bien y todavía no las tiene."""
	if not linea.tipo_donacion or int(linea.tipo_donacion) != cde.BIEN:
		linea.item_code = linea.registrado_tipo = linea.registrado_en = None
		return
	if not linea.item_code:
		return
	item = frappe.db.get_value("Item", linea.item_code, ["item_name", "stock_uom"], as_dict=True)
	linea.descripcion = linea.descripcion or item.item_name
	linea.unidad = linea.unidad or frappe.db.get_value("UOM", item.stock_uom, "dte_unidad_medida")


def _llenar_pagos(doc):
	pago = frappe.db.get_value(
		"Payment Entry",
		doc.payment_entry,
		[
			"name",
			"docstatus",
			"company",
			"payment_type",
			"party_type",
			"party",
			"mode_of_payment",
			"base_received_amount",
		],
		as_dict=True,
		for_update=doc.docstatus == 1,  # dos donaciones que se validan a la vez no usan la misma
	)
	datos.error(cde.error_entrada_de_pago(pago, doc.company, doc.customer))
	datos.error(cde.error_entrada_repetida(pago.name, _entradas_usadas(doc).get(pago.name)))
	doc.set("pagos", [{"mode_of_payment": pago.mode_of_payment, "monto": pago.base_received_amount}])


def _entradas_usadas(doc):
	"""{entrada de pago: la donación validada del mismo donante que ya la usa}. No cuentan las invalidadas ni la que esta
	reemplaza, que se cancela cuando el MH sella su invalidación."""
	return {
		d.payment_entry: d.name
		for d in frappe.get_all(
			DONACION_RECIBIDA,
			filters={
				"docstatus": 1,
				"customer": doc.customer,
				"payment_entry": ["is", "set"],
				"name": ["not in", [doc.name or "", doc.dte_reemplaza_a or ""]],
			},
			fields=["name", "payment_entry", "dte_estado"],
		)
		if d.dte_estado != INVALIDADO
	}


def _cuentas_del_efectivo(doc):
	"""{forma de pago: su cuenta en la empresa}. Sin cuenta en alguna, DTE-CDE-06, con copia a los técnicos."""
	cuentas = {
		p.mode_of_payment: frappe.db.get_value(
			"Mode of Payment Account",
			{"parent": p.mode_of_payment, "company": doc.company},
			"default_account",
		)
		for p in doc.pagos
	}
	error = cde.error_cuentas(
		doc.company, [modo for modo, cuenta in cuentas.items() if not cuenta], datos.tecnicos()
	)
	if error:
		datos.avisar_al_deshacer(f"[DTE-CDE-06] Donación sin registrar en {doc.company}", error, doc.company)
	datos.error(error)
	return cuentas


def _crear_asiento(doc):
	"""El asiento del efectivo, validado en la misma transacción que la donación. Su nombre."""
	filas = cde.filas_del_asiento(
		[(p.mode_of_payment, lectura.D(p.monto)) for p in doc.pagos],
		doc.flags.cuentas,
		frappe.db.get_value("Emisor DTE", doc.company, "cuenta_donaciones"),
	)
	centro = frappe.get_cached_value("Company", doc.company, "cost_center")
	asiento = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": doc.company,
			"posting_date": doc.posting_date,
			"user_remark": f"Donación {doc.name} de {doc.customer_name}",
			"accounts": [
				{
					"account": cuenta,
					"debit_in_account_currency": flt(debe),
					"credit_in_account_currency": flt(haber),
					"cost_center": centro,
				}
				for cuenta, debe, haber in filas
			],
		}
	)
	asiento.flags.ignore_permissions = True  # quien valida la donación registra su efectivo
	asiento.insert()
	asiento.submit()
	return asiento.name


@frappe.whitelist()
def borrador(doc):
	"""Para el formulario: los campos que el servidor llenará al guardar, para verlos antes."""
	doc = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(DONACION_RECIBIDA, "create", throw=True)
	if doc.customer:
		frappe.has_permission("Customer", "read", doc.customer, throw=True)
	if not doc.company:
		return {}
	if doc.payment_entry:
		frappe.has_permission("Payment Entry", "read", doc.payment_entry, throw=True)
	completar(doc)
	return {
		"campos": {campo: doc.get(campo) for campo in CALCULADOS},
		"lineas": {l.name: {campo: l.get(campo) for campo in CALCULADOS_DE_LINEA} for l in doc.lineas},
		"pagos": [{"mode_of_payment": p.mode_of_payment, "monto": p.monto} for p in doc.pagos]
		if doc.payment_entry
		else None,
		"entradas_usadas": list(_entradas_usadas(doc)),
	}


@frappe.whitelist()
def empresas():
	"""Las empresas que ofrece el formulario: las que emiten comprobantes de donación."""
	frappe.has_permission(DONACION_RECIBIDA, "create", throw=True)
	return datos.empresas_con_tipo(DONACION)


def quitar_del_menu(bootinfo):
	"""Sin ninguna empresa que emita comprobantes de donación, la búsqueda y «Nuevo» no ofrecen «Donación recibida DTE»."""
	if datos.empresas_con_tipo(DONACION):
		return
	for lista in ("can_search", "can_create"):
		if DONACION_RECIBIDA in bootinfo.user[lista]:
			bootinfo.user[lista].remove(DONACION_RECIBIDA)
