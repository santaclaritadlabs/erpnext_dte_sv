"""Datos de prueba sobre los registros de prueba de ERPNext (_Test Company, _Test Customer...)."""

import json
from contextlib import contextmanager
from unittest.mock import Mock, patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, get_datetime, getdate

from erpnext_dte_sv import (
	ambiente_del_sitio,
	aprobacion,
	archivos,
	bitacora,
	cierre,
	conservacion,
	contingencia,
	emision,
	pendientes,
	recuperacion,
	registro,
	retencion,
)
from erpnext_dte_sv.reglas.agentes import ROL as ROL_DE_AGENTE
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, CONTRAPARTE, LIQUIDACION, POR_ESTABLECIMIENTO
from erpnext_dte_sv.reglas.correlativo import nombre_de_la_serie
from erpnext_dte_sv.tests.simulador_mh import mh

EMPRESA = "_Test Company"
CUENTA_DE_LA_EMPRESA = "Clientes DTE Prueba"
EMPRESA_2 = "_Test Company 1"
NIT = "0614-010190-101-1"
SI, PI = "Sales Invoice", "POS Invoice"
COMPRA = "Purchase Invoice"
DN = "Delivery Note"


IVA = "_Test Account VAT"
# Lo que se escribe en el cuadro «Invalidar DTE».
SOLICITUD = {
	"motivo": "2",
	"descripcion": "El cliente desistió de la compra antes de la entrega",
	"solicita_nombre": "María López",
	"solicita_tipo": "13",
	"solicita_numero": "012345678",
	"realiza_nombre": "Ana Pérez",
	"realiza_tipo": "13",
	"realiza_numero": "023456789",
}

CLIENTE = "_Test Customer"
NIT_CLIENTE = "0614-010190-101-3"
DATOS_DEL_CLIENTE = {
	"tax_id": NIT_CLIENTE,
	"dte_tipo_documento_identificacion": "36",
	"dte_nrc": "98765-4",
	"dte_actividad_economica": "46100",
}
ORDEN = {"de_quien": "2", "identificacion": "OC-2027-015", "descripcion": "Orden de compra de 10 sillas"}


def datos_mh(empresa=EMPRESA):
	"""Datos maestros que el DTE necesita: tipo de ítem, unidad del MH y cuenta de IVA (tributo 20)."""
	frappe.db.set_value("Item", "_Test Item", "dte_tipo_item", "1")
	frappe.db.set_value("Mode of Payment", "Cash", "dte_forma_pago", "01")
	for uom in ("_Test UOM", "Nos"):
		frappe.db.set_value("UOM", uom, "dte_unidad_medida", "59")
	abbr = frappe.get_cached_value("Company", empresa, "abbr")
	frappe.db.set_value("Account", f"{IVA} - {abbr}", "dte_tributo", "20")
	return f"{IVA} - {abbr}"


def cobrar_propina(pdv, modo, porcentaje=10):
	"""La empresa con su cuenta de propinas y el punto de venta con ese modo. Devuelve la cuenta."""
	cuenta = frappe.db.get_value(
		"Account", {"company": EMPRESA, "is_group": 0, "root_type": "Liability", "account_type": ""}
	)
	frappe.db.set_value("Account", cuenta, "account_currency", "USD")
	frappe.clear_document_cache("Account", cuenta)
	frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_propinas", cuenta)
	pdv.reload()
	pdv.update({"propina": modo, "porcentaje_propina": porcentaje}).save()
	return cuenta


def en_pantalla(si):
	"""Lo que la pantalla recibe del servidor antes de guardar."""
	return retencion.filas_propuestas(json.dumps(si.as_dict(), default=str))


def numeracion_conocida(empresa=EMPRESA, establecimiento=None):
	"""El conector ya numeró otro año: no pregunta si otro sistema usó números de control."""
	for ambiente in AMBIENTES:
		serie = {
			"empresa": empresa,
			"establecimiento": establecimiento,
			"ejercicio": 2000,
			"ambiente": ambiente,
		}
		doc = frappe.get_doc({"doctype": "Correlativo DTE", "en_uso": 1, **serie})
		if not frappe.db.exists(
			"Correlativo DTE", nombre_de_la_serie(establecimiento or empresa, 2000, ambiente)
		):
			doc.flags.ignore_validate = True
			doc.insert(ignore_permissions=True)


def emisor(empresa=EMPRESA, tipos=("01",), **kw):
	# El MH solo acepta USD (DTE-FE-02): las empresas de prueba de ERPNext llevan INR.
	frappe.db.set_value(
		"Company",
		empresa,
		{
			"tax_id": NIT,
			"dte_nrc": "123456-7",
			"dte_actividad_economica": "62020",
			"default_currency": "USD",
			"reporting_currency": "USD",
			"phone_no": "2222-0000",
			"email": "facturas@example.com",
		},
	)
	frappe.clear_document_cache("Company", empresa)
	frappe.flags.company_currency = None  # ERPNext guarda aquí la moneda que otra prueba ya leyó
	numeracion_conocida(empresa)
	return frappe.get_doc(
		{
			"doctype": "Emisor DTE",
			"empresa": empresa,
			"ambiente": "Pruebas",
			"activo": 1,
			"tipos_dte": [{"tipo_documento": t} for t in tipos],
			"acepto_riesgo": 1,
			"acepto_riesgo_copia": 1,
			**kw,
		}
	).insert()


def direccion(empresa=EMPRESA, distrito="01-14-02", **kw):
	return frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": f"Casa matriz {empresa}",
			"address_type": "Billing",
			"address_line1": "Calle 1",
			"city": "Apaneca",
			"country": "El Salvador",
			"dte_distrito": distrito,
			"links": [{"link_doctype": "Company", "link_name": empresa}],
			"is_your_company_address": 1,
			**kw,
		}
	).insert()


def proveedor(**kw):
	return frappe.get_doc(
		{
			"doctype": "Supplier",
			"supplier_name": "Juan Pérez, pintor",
			"supplier_type": "Individual",
			"supplier_group": "_Test Supplier Group",
			**kw,
		}
	)


def direccion_del_proveedor(proveedor, pais, **kw):
	return frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": f"{proveedor.name} {pais}",
			"address_type": "Billing",
			"address_line1": "Calle 1",
			"city": "San Miguel",
			"country": pais,
			"dte_distrito": "01-14-02" if pais == "El Salvador" else None,
			"links": [{"link_doctype": "Supplier", "link_name": proveedor.name}],
			**kw,
		}
	).insert()


def establecimiento(empresa=EMPRESA, codigo="M001", **kw):
	est = frappe.get_doc(
		{
			"doctype": "Establecimiento DTE",
			"emisor": empresa,
			"nombre": "Casa matriz",
			"tipo_establecimiento": "02",
			"codigo_mh": codigo,
			"direccion": kw.pop("direccion", None) or direccion(empresa).name,
			"responsable_nombre": "Responsable de prueba",
			"responsable_tipo_documento": "13",
			"responsable_documento": "012345678",
			**kw,
		}
	).insert()
	if frappe.db.get_value("Emisor DTE", empresa, "numeracion") == POR_ESTABLECIMIENTO:
		numeracion_conocida(empresa, est.name)
	return est


def punto_de_venta(est, codigo="P001", **kw):
	return frappe.get_doc(
		{
			"doctype": "Punto de Venta DTE",
			"establecimiento": est.name,
			"nombre": f"Caja {codigo}",
			"codigo_mh": codigo,
			**kw,
		}
	).insert()


def lista(*dias, desde="2026-01-01", hasta="2026-12-31", nombre="Asuetos MH de prueba"):
	"""«Lista de asuetos del MH»."""
	return frappe.get_doc(
		{
			"doctype": "Holiday List",
			"holiday_list_name": nombre,
			"from_date": desde,
			"to_date": hasta,
			"holidays": [{"holiday_date": d, "description": "Asueto"} for d in dias],
		}
	).insert()


def configurado(empresa=EMPRESA, tipos=("01",), **kw):
	"""Emisor activo con un establecimiento y un punto de venta."""
	em = emisor(empresa, tipos, **kw)
	est = establecimiento(empresa)
	return em, est, punto_de_venta(est)


def factura(empresa=EMPRESA, **kw):
	from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice

	abbr = frappe.get_cached_value("Company", empresa, "abbr")
	cuentas = (
		{}
		if empresa == EMPRESA
		else {
			"debit_to": f"Debtors - {abbr}",
			"income_account": f"Sales - {abbr}",
			"cost_center": f"Main - {abbr}",
			"warehouse": f"Stores - {abbr}",
			"expense_account": f"Cost of Goods Sold - {abbr}",
		}
	)
	si = create_sales_invoice(
		company=empresa, do_not_save=1, **{"posting_date": bitacora.ahora_sv().date(), **cuentas, **kw}
	)
	si.due_date = frappe.utils.add_days(si.posting_date, 30)  # sin cobro: crédito a 30 días
	si.set_posting_time = 1
	if not kw.get("is_return"):
		si.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": datos_mh(empresa),
				"rate": 13,
				"included_in_print_rate": 1,
				"description": "IVA 13 %",
				"cost_center": si.items[0].cost_center,
			},
		)
	return si


def mensaje(cm):
	"""Texto del error de frappe.throw, sin HTML."""
	return frappe.utils.strip_html(str(cm.exception))


def limpiar():
	"""Borra la configuración DTE. Agregar o quitar campos de ERPNext hace un commit implícito (ALTER TABLE),
	así que los datos de una prueba pueden quedar confirmados; cada clase empieza limpia."""
	for dt in (
		"Solicitud de Aprobacion DTE",
		"Cambio Propuesto DTE",
		"Quien Aprueba DTE",
		"Responsable de Invalidacion DTE",
		"Usuario Punto de Venta DTE",
		"Almacen de Establecimiento DTE",
		"Punto de Venta DTE",
		"Establecimiento DTE",
		"Correlativo DTE",
		"Tipo DTE Emisor",
		"Emisor DTE",
	):
		frappe.db.delete(dt)
	frappe.db.delete("Singles", {"doctype": ambiente_del_sitio.SITIO})
	frappe.db.delete("__Auth", {"doctype": "Emisor DTE"})
	# Los avisos se envían una vez por causa en 24 horas: cada prueba empieza sin los de la anterior.
	frappe.db.delete("Notification Log", {"type": "Alert"})
	for dt in (
		"DTE Archivo",
		"DTE Observacion",
		"DTE",
		"Intento Contingencia DTE",
		"Prorroga Contingencia DTE",
		"Contingencia DTE",
		"DTE de Lote DTE",
		"Lote DTE",
		"Enlace de Documento Recibido",
		"Documento Recibido",
	):
		frappe.db.delete(dt)
	frappe.db.delete(
		"File", {"attached_to_doctype": ["in", ("DTE", "Contingencia DTE", "Documento Recibido")]}
	)
	# La emisión confirma la transacción al hablar con el MH: sus facturas quedan y contarían como uso.
	for dt in (SI, PI, COMPRA, DN, "Stock Entry"):
		borrar_facturas(dt, {"dte_establecimiento": ["is", "set"]})
	borrar_facturas(SI, {"dte_cle_recibido": ["is", "set"]})  # la venta liquidada no da un DTE
	for dt in ("Documento Liquidado DTE", "Liquidacion a Mandante DTE"):
		frappe.db.delete(dt)
	limpiar_donaciones()


def borrar_facturas(dt, filtros):
	"""Las borra con sus filas y sus asientos, estén como estén."""
	facturas = frappe.get_all(dt, filters=filtros, pluck="name")
	if not facturas:
		return
	for hija in (
		"Sales Invoice Item",
		"Sales Taxes and Charges",
		"Sales Invoice Payment",
		"POS Invoice Item",
		"Delivery Note Item",
		"Stock Entry Detail",
		"Purchase Invoice Item",
		"Purchase Taxes and Charges",
		"Purchase Invoice Advance",
		"Tax Withholding Entry",
		"Documento Asociado DTE",
		"Transporte DTE",
	):
		frappe.db.delete(hija, {"parent": ["in", facturas], "parenttype": dt})
	for libro in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry"):
		frappe.db.delete(libro, {"voucher_no": ["in", facturas]})
	frappe.db.delete(dt, {"name": ["in", facturas]})


def limpiar_donaciones():
	"""Las donaciones que quedaron confirmadas, con sus filas y sus asientos."""
	asientos = frappe.get_all("Donacion recibida DTE", filters={"asiento": ["is", "set"]}, pluck="asiento")
	if asientos:
		frappe.db.delete("Journal Entry Account", {"parent": ["in", asientos]})
		frappe.db.delete("GL Entry", {"voucher_no": ["in", asientos]})
		frappe.db.delete("Journal Entry", {"name": ["in", asientos]})
	for dt in (
		"Linea de donacion DTE",
		"Pago de donacion DTE",
		"Documento del donante DTE",
		"Donacion recibida DTE",
	):
		frappe.db.delete(dt)


class PruebaDTE(ERPNextTestSuite):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# La hora de El Salvador, como en un sitio configurado (ESP-005).
		frappe.db.set_single_value("System Settings", "time_zone", "America/El_Salvador")
		# ERPNext fecha sus tipos de cambio de prueba con la hora de la India, donde puede ser ya el día siguiente.
		hoy = bitacora.ahora_sv().date()
		frappe.db.set_value("Currency Exchange", {"date": [">", hoy]}, "date", hoy)
		limpiar()
		frappe.db.commit()

	def assertError(self, texto, funcion, *args, **kw):
		with self.assertRaises(frappe.ValidationError) as cm:
			funcion(*args, **kw)
		self.assertIn(texto, mensaje(cm))


def cuenta_de_pasivo(empresa):
	return frappe.db.get_value(
		"Account", {"company": empresa, "is_group": 0, "root_type": "Liability", "account_type": "Tax"}
	) or frappe.db.get_value(
		"Account", {"company": empresa, "is_group": 0, "root_type": "Liability", "account_type": ""}
	)


class PruebaRenta(PruebaDTE):
	"""Una empresa que calcula la retención de renta."""

	def setUp(self):
		super().setUp()
		self.cuenta = cuenta_de_pasivo(EMPRESA)
		self.emisor = emisor(calcular_renta=1, cuenta_renta_retenida=self.cuenta)


class PruebaCompraConRenta(PruebaRenta):
	"""Compras a crédito de una empresa que calcula la renta. Los artículos nacen con su tipo de renta."""

	ARTICULOS = (
		("Licencia", "Licencias, marcas y otros intangibles"),
		("Reparación", "Servicios"),
		("Préstamo", "Intereses"),
		("Asesoría sin tipo", None),
	)

	def setUp(self):
		super().setUp()
		for cuenta in ("Creditors - _TC", "Cash - _TC", self.cuenta):
			frappe.db.set_value("Account", cuenta, "account_currency", "USD")
		for codigo, tipo in self.ARTICULOS:
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": codigo,
					"item_group": "_Test Item Group",
					"stock_uom": "_Test UOM",
					"is_stock_item": 0,
					"dte_tipo_renta": tipo,
				}
			).insert()
		frappe.clear_cache()

	def proveedor(self, nombre="Juan Pérez", pais="El Salvador", *, empresa=False, **kw):
		"""Con su dirección principal en ese país. kw: los demás campos del proveedor; estado: el de su dirección."""
		estado = kw.pop("estado", None)
		datos = (
			{"supplier_type": "Company", "dte_nrc": "1234567", "tax_id": "0614-010190-101-2"}
			if empresa
			else {}
		)
		s = proveedor(supplier_name=nombre, dte_domiciliado=1, **{"tax_id": "01234567-8", **datos}).insert()
		direccion = direccion_del_proveedor(s, pais, state=estado)
		s.reload()
		s.update({"supplier_primary_address": direccion.name, **kw}).save()
		return s

	def compra(self, proveedor, *lineas, **kw):
		"""lineas: (artículo, cantidad, precio) o el dict de la línea."""
		hoy = getdate(kw.pop("fecha", None) or bitacora.ahora_sv().date())
		filas = [
			linea if isinstance(linea, dict) else dict(zip(("item_code", "qty", "rate"), linea, strict=True))
			for linea in lineas
		]
		fijos = {
			"expense_account": "_Test Account Cost for Goods Sold - _TC",
			"cost_center": "_Test Cost Center - _TC",
			"conversion_factor": 1,
		}
		return frappe.get_doc(
			{
				"doctype": COMPRA,
				"company": EMPRESA,
				"supplier": proveedor.name,
				"currency": "USD",
				"conversion_rate": 1,
				"credit_to": "Creditors - _TC",
				"posting_date": hoy,
				"set_posting_time": 1,
				"due_date": add_days(hoy, 30),
				"disable_rounded_total": 1,
				"bill_no": "15",
				"items": [{**fijos, **fila} for fila in filas],
				**kw,
			}
		)

	def pago(self, proveedor, monto, **kw):
		hoy = bitacora.ahora_sv().date()
		return frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Pay",
				"company": EMPRESA,
				"party_type": "Supplier",
				"party": proveedor.name,
				"posting_date": hoy,
				"mode_of_payment": "Cash",
				"paid_from": "Cash - _TC",
				"paid_to": "Creditors - _TC",
				"paid_amount": monto,
				"received_amount": monto,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				**kw,
			}
		)

	def avisos_de(self, funcion):
		"""Los avisos del conector al guardar o validar, en un solo texto."""
		frappe.clear_messages()
		funcion()
		return "\n".join(m["message"] for m in frappe.get_message_log() if "DTE-" in m["message"])


def administrador_dte(correo="admin.dte@example.com"):
	"""Un usuario con solo el rol Administrador DTE, como lo pide ESP-005."""
	if not frappe.db.exists("User", correo):
		frappe.get_doc(
			{"doctype": "User", "email": correo, "first_name": "Admin DTE", "send_welcome_email": 0}
		).insert()
	usuario = frappe.get_doc("User", correo)
	usuario.set("roles", [{"role": "Administrador DTE"}])
	usuario.save()
	return correo


def credenciales(
	empresa=EMPRESA,
	ambiente="Pruebas",
	certificado=None,
	api="clave-api",
	llave=None,
	guardar=True,
	nombre=None,
):
	"""Carga el certificado sintético y las contraseñas de un ambiente, como lo hace el técnico."""
	from frappe.utils.file_manager import save_file

	from erpnext_dte_sv.tests import sintetico

	s = "" if ambiente == "Pruebas" else "_produccion"
	em = frappe.get_doc("Emisor DTE", empresa)
	archivo = save_file(
		nombre or f"Certificado_{empresa}{s}.crt",
		certificado or sintetico.certificado(),
		"Emisor DTE",
		em.name,
		is_private=1,
	)
	em.set("certificado_archivo" + s, archivo.file_url)
	em.set("contrasena_llave" + s, llave or sintetico.CONTRASENA)
	if api:
		em.set("contrasena_api" + s, api)
	if guardar:
		em.save()
	return em


DESDE = [None]


@contextmanager
def como(usuario):
	frappe.set_user(usuario)
	try:
		yield
	finally:
		frappe.set_user("Administrator")


def otro_dia(fecha):
	"""Como si hoy fuera ese día para la regla de la fecha contable futura de una compra (DTE-FECHA-03)."""
	return patch.object(cierre, "bitacora", Mock(ahora_sv=lambda: get_datetime(fecha)))


def listo(**kw):
	"""Emisor con las credenciales de pruebas cargadas."""
	emisor(**kw)
	return credenciales()


def avisos(texto):
	"""Destinatarios de los avisos de esta prueba que contienen el texto."""
	return frappe.get_all(
		"Notification Log",
		filters={"subject": ["like", f"%{texto}%"], "creation": [">=", DESDE[0]]},
		pluck="for_user",
	)


# Lo que la persona escribe en el cuadro «Invalidar DTE».
SOLICITUD = {
	"motivo": "2",
	"descripcion": "El cliente desistió de la compra antes de la entrega",
	"solicita_nombre": "María López",
	"solicita_tipo": "13",
	"solicita_numero": "012345678",
	"realiza_nombre": "Ana Pérez",
	"realiza_tipo": "13",
	"realiza_numero": "023456789",
}


class Prueba(PruebaDTE):
	"""El conector confirma la transacción al hablar con el MH: cada prueba empieza y termina limpia."""

	def setUp(self):
		super().setUp()
		limpiar()
		self.administrador = administrador_dte()
		DESDE[0] = frappe.utils.add_to_date(frappe.utils.now_datetime(), seconds=-1)

	def tearDown(self):
		super().tearDown()
		limpiar()
		frappe.db.commit()


def error_dte(prueba, codigo, funcion, *args, **kw):
	with prueba.assertRaises(frappe.ValidationError) as cm:
		funcion(*args, **kw)
	prueba.assertTrue(mensaje(cm).startswith(f"[{codigo}]"), mensaje(cm))
	return mensaje(cm)


def limpiar_con_bitacora():
	for dt in ("Bitacora DTE", "Cabeza Bitacora DTE"):
		frappe.db.delete(dt)
	limpiar()


def _cuenta_de_correo(nombre, correo, **mas):
	frappe.get_doc(
		{
			"doctype": "Email Account",
			"email_account_name": nombre,
			"email_id": correo,
			"enable_outgoing": 1,
			"smtp_server": "localhost",
			"no_smtp_authentication": 1,
			"awaiting_password": 0,
			**mas,
		}
	).insert(ignore_permissions=True)


def cuenta_de_la_empresa():
	"""Una cuenta de correo solo de la empresa, junto a la predeterminada del sitio. La borra el setUp de PruebaFactura."""
	_cuenta_de_correo(CUENTA_DE_LA_EMPRESA, "clientes@example.com", company=EMPRESA)


class PruebaFactura(Prueba):
	def setUp(self):
		limpiar_con_bitacora()
		super().setUp()
		listo()
		self.est = establecimiento()
		self.pdv = punto_de_venta(self.est)
		datos_mh()
		if not frappe.db.exists("Email Account", "Facturas DTE Prueba"):
			_cuenta_de_correo("Facturas DTE Prueba", "facturas@example.com", default_outgoing=1)
		frappe.db.set_value(
			"Email Account", "Facturas DTE Prueba", {"enable_outgoing": 1, "default_outgoing": 1}
		)
		frappe.db.delete("Email Account", {"name": CUENTA_DE_LA_EMPRESA})

	def tearDown(self):
		limpiar_con_bitacora()
		super().tearDown()

	def habilitar(self, *tipos):
		"""Los tipos de DTE, además de la factura, con la lista de asuetos que piden sus plazos."""
		hoy, nombre = bitacora.ahora_sv().date(), "Asuetos MH de noventa días"
		if not frappe.db.exists("Holiday List", nombre):
			lista(desde=str(hoy), hasta=str(add_days(hoy, 90)), nombre=nombre)
			self.addCleanup(self._borrar_lista, nombre)
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.lista_asuetos = nombre
		for tipo in tipos:
			em.append("tipos_dte", {"tipo_documento": tipo})
		em.save()

	def _borrar_lista(self, nombre):
		frappe.delete_doc("Holiday List", nombre, force=True)
		frappe.db.commit()

	def validada(self, **kw):
		si = factura(**kw)
		si.contact_email = kw.pop("correo", "cliente@example.com")
		return self.validar(si)

	def validar(self, si):
		si.insert()
		si.submit()
		frappe.db.commit()
		si.reload()
		return si

	def perder(self, doc, dias=0):
		"""Deja el documento como si un respaldo restaurado no lo tuviera: cancelado y sin sus DTE, que siguen sellados con esa fecha."""
		codigos = [d.name for d in registro.de_documento(doc.doctype, doc.name)]
		for codigo in codigos:
			fecha = add_days(frappe.db.get_value("DTE", codigo, "fecha_emision"), -dias)
			registro.escribir(codigo, documento_tipo=None, documento=None, fecha_emision=fecha, recuperado=1)
		frappe.db.set_value(doc.doctype, doc.name, {"dte": None, "dte_codigo_generacion": None})
		doc.reload()
		doc.cancel()
		frappe.db.commit()
		return codigos

	def copia_recuperada(self, doc, codigo, dias=0, **kw):
		"""El mismo documento, registrado otra vez con la fecha original y su «DTE recuperado»."""
		nuevo = frappe.copy_doc(doc)
		for d in (nuevo, *nuevo.get_all_children()):
			d.docstatus = 0  # en una prueba, copy_doc lo conserva
		nuevo.update({"dte_recuperado": codigo, "posting_date": add_days(doc.posting_date, -dias)})
		nuevo.update({"set_posting_time": 1, "asiento": None, **kw})
		return nuevo

	def registrar_otra_vez(self, doc, dias=0):
		"""Pierde el documento y lo registra de nuevo: queda unido a sus DTE, sin otro registro ni otro envío al MH."""
		codigos = self.perder(doc, dias)
		self._se_registra_desde_por_atender(doc, codigos)
		cuantos = frappe.db.count("DTE")
		with mh() as falso:
			nuevo = self.validar(self.copia_recuperada(doc, codigos[0], dias))
			self.assertEqual(falso.recibidos, [])
		self.assertEqual(frappe.db.count("DTE"), cuantos)
		self.assertEqual((nuevo.dte, nuevo.dte_estado), (codigos[0], "Procesado"))
		self.assertEqual([d.name for d in registro.de_documento(nuevo.doctype, nuevo.name)], codigos)
		return nuevo

	def _se_registra_desde_por_atender(self, doc, codigos):
		"""«Por atender» pide el documento una sola vez, y su botón lo abre con la fecha y la persona del DTE."""
		(asunto,) = [a for a in pendientes.asuntos(doc.company) if a.registrar]
		self.assertEqual(asunto.nombre, codigos[0])
		nuevo = recuperacion.registrar(asunto.nombre)
		campo = CONTRAPARTE[doc.doctype]
		self.assertEqual(
			(nuevo.doctype, nuevo.company, nuevo.dte_recuperado), (doc.doctype, doc.company, codigos[0])
		)
		self.assertEqual(nuevo.posting_date, frappe.db.get_value("DTE", codigos[0], "fecha_emision"))
		self.assertEqual(nuevo.get("return_against"), doc.get("return_against"))
		if doc.doctype != "Stock Entry":
			self.assertEqual(nuevo.get(campo), doc.get(campo))

	def error_al_validar(self, nota):
		with self.assertRaises(frappe.ValidationError) as cm:
			nota.insert()
			nota.submit()
		texto = mensaje(cm)
		frappe.db.rollback()
		return texto


class PruebaContingencia(PruebaFactura):
	def caer(self, falso, si):
		"""El MH recibe la venta sin responder: tres envíos y la contingencia automática."""
		falso.caido = True
		falso.llamadas.clear()
		emision.emitir(si.dte)  # el token ya estaba: falla la recepción, no la autenticación
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Transmitiendo")
		contingencia.reintentar(si.dte)

	def contingencia_automatica(self, falso):
		si = self.validada()
		self.caer(falso, si)
		return si

	def cuenta(self, campo, tipo):
		cuenta = frappe.db.get_value(
			"Account", {"company": EMPRESA, "is_group": 0, "root_type": tipo, "account_type": ""}
		)
		frappe.db.set_value("Emisor DTE", EMPRESA, campo, cuenta)
		return cuenta


class PruebaCreditoFiscal(PruebaContingencia):
	def setUp(self):
		super().setUp()
		self.habilitar("03")
		campos = [*DATOS_DEL_CLIENTE, "dte_gran_contribuyente", "dte_agente_designado"]
		antes = frappe.db.get_value("Customer", CLIENTE, campos, as_dict=True)
		frappe.db.set_value("Customer", CLIENTE, DATOS_DEL_CLIENTE)
		self.direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Distribuidora El Sol",
				"address_type": "Billing",
				"address_line1": "Bulevar Los Próceres 1200",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
				"links": [{"link_doctype": "Customer", "link_name": CLIENTE}],
			}
		).insert()
		self.addCleanup(self._limpiar, self.direccion.name, antes)

	def _limpiar(self, direccion, cliente):
		frappe.db.set_value("Customer", CLIENTE, cliente)
		frappe.delete_doc("Address", direccion, force=True)
		frappe.db.commit()

	def borrador(self, asociados=(), **kw):
		"""Diez sillas de USD 20.00 más IVA."""
		si = factura(rate=20, qty=10, **kw)
		si.taxes[0].included_in_print_rate = 0
		si.dte_tipo_dte = "03"
		si.disable_rounded_total = 1  # una devolución parcial tiene centavos
		si.customer_address = self.direccion.name
		si.contact_email = "compras@example.com"
		for fila in asociados:
			si.append("dte_documentos_asociados", fila)
		return si


class PruebaRemision(PruebaCreditoFiscal):
	"""Una ferretería que emite además notas de remisión."""

	def setUp(self):
		super().setUp()
		self.habilitar("04")
		cuentas = frappe.get_all("Account", {"company": EMPRESA, "account_currency": "INR"}, pluck="name")
		self._moneda_de_las_cuentas(cuentas, "USD")
		self.addCleanup(self._moneda_de_las_cuentas, cuentas, "INR")
		make_stock_entry(item_code="_Test Item", target="_Test Warehouse - _TC", qty=100, basic_rate=5)

	def _moneda_de_las_cuentas(self, cuentas, moneda):
		"""ERPNext no guarda una entrega si las cuentas llevan otra moneda, y las de prueba llevan INR."""
		frappe.db.set_value("Account", {"name": ["in", cuentas]}, "account_currency", moneda)
		frappe.clear_cache(doctype="Account")
		frappe.db.commit()

	def sellada(self, **kw):
		dn = self.validar(self.entrega(**kw))
		emision.emitir(dn.dte)
		dn.reload()
		self.assertEqual(dn.dte_estado, "Procesado")
		return dn

	def json_de(self, doc):
		firmado = archivos.leer(doc.dte, f"{doc.dte}.jws")
		return json.loads(archivos.contenido_firmado(firmado.decode()))

	def entrega(self, **kw):
		"""Cuarenta bolsas de cemento de USD 9.00 más IVA, sin guardar."""
		from erpnext.stock.doctype.delivery_note.test_delivery_note import create_delivery_note

		dn = create_delivery_note(
			**{"qty": 40, "rate": 9, "currency": "USD", "posting_date": bitacora.ahora_sv().date(), **kw},
			do_not_save=1,
		)
		dn.shipping_address_name = self.direccion.name
		dn.contact_email = "compras@example.com"
		dn.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": datos_mh(),
				"rate": 13,
				"description": "IVA 13 %",
				"cost_center": dn.items[0].cost_center,
			},
		)
		return dn


HABITACION, CENA = "Habitación doble", "Cena"
PLANTILLA = "Alojamiento - _TC"


class PruebaHotel(PruebaCreditoFiscal):
	"""Un hotel: una habitación con su plantilla de IVA 13 % y turismo 5 %, y una cena."""

	def setUp(self):
		super().setUp()
		self.turismo = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Turismo por pagar",
				"parent_account": "Duties and Taxes - _TC",
				"company": EMPRESA,
				"account_type": "Tax",
				"account_currency": "USD",
				"dte_tributo": "59",
			}
		).insert()
		self.plantilla = self.plantilla_de_turismo("Alojamiento", 5)
		for codigo in (HABITACION, CENA):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": codigo,
					"item_group": "_Test Item Group",
					"stock_uom": "Nos",
					"is_stock_item": 0,
					"dte_tipo_item": "2",
					"taxes": [{"item_tax_template": self.plantilla}] if codigo == HABITACION else [],
				}
			).insert()
		self.addCleanup(self._cerrar_hotel)
		frappe.db.commit()

	def plantilla_de_turismo(self, titulo, tasa):
		return (
			frappe.get_doc(
				{
					"doctype": "Item Tax Template",
					"title": titulo,
					"company": EMPRESA,
					"taxes": [
						{"tax_type": datos_mh(), "tax_rate": 13},
						{"tax_type": self.turismo.name, "tax_rate": tasa},
					],
				}
			)
			.insert()
			.name
		)

	def _cerrar_hotel(self):
		for codigo in (HABITACION, CENA):
			frappe.delete_doc("Item", codigo, force=True)
		for plantilla in frappe.get_all(
			"Item Tax Template Detail", {"tax_type": self.turismo.name}, pluck="parent"
		):
			frappe.delete_doc("Item Tax Template", plantilla, force=True)
		frappe.delete_doc("Account", self.turismo.name, force=True)
		frappe.db.commit()

	def estadia(self, tipo="03", **kw):
		"""Dos noches de USD 100.00 y una cena de USD 30.00, sin IVA, como llegan por la API: sin la fila de turismo."""
		si = self.borrador(**kw)
		si.dte_tipo_dte = tipo
		fijos = {"uom": "Nos", "conversion_factor": 1, "income_account": si.items[0].income_account}
		fijos["cost_center"] = si.items[0].cost_center
		si.items = []
		si.append("items", {**fijos, "item_code": HABITACION, "qty": 2, "rate": 100})
		si.append("items", {**fijos, "item_code": CENA, "qty": 1, "rate": 30})
		return si


MANDANTE, LIBRO = "Editorial Cuscatlán", "Libro DTE"


class PruebaMandante(PruebaCreditoFiscal):
	"""Una librería que vende por cuenta de una editorial, y uno de sus libros."""

	def setUp(self):
		super().setUp()
		self.habilitar("05", "18", LIQUIDACION)
		frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": MANDANTE,
				"customer_group": "_Test Customer Group",
				"territory": "_Test Territory",
				**DATOS_DEL_CLIENTE,
				"tax_id": "0614-010190-101-5",
				"dte_nrc": "45678-9",
				"dte_es_mandante": 1,
			}
		).insert()
		self.direccion_del_mandante = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": MANDANTE,
				"address_type": "Billing",
				"address_line1": "Calle Arce 120",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
				"links": [{"link_doctype": "Customer", "link_name": MANDANTE}],
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": LIBRO,
				"item_group": "_Test Item Group",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"dte_tipo_item": "1",
				"dte_mandante": MANDANTE,
			}
		).insert()
		self.addCleanup(self._borrar_mandante)
		frappe.db.commit()

	def _borrar_mandante(self):
		for doctype, nombre in (
			("Item", LIBRO),
			("Address", self.direccion_del_mandante.name),
			("Customer", MANDANTE),
		):
			frappe.delete_doc(doctype, nombre, force=True)
		frappe.db.commit()


CAMION = {
	"modo": "1",
	"identificacion": "Placa C 123BCD",
	"conductor_documento": "02345678-9",
	"conductor_nombre": "José Antonio Martínez",
}
CERTIFICADO = {
	"de_quien": "1",
	"identificacion": "Certificado de origen",
	"descripcion": "N.º CEX-2027-00145",
}


class PruebaExportacion(PruebaContingencia):
	"""Una empresa que exporta: un cliente de Estados Unidos, las cuentas de seguro y flete, y un servicio."""

	def setUp(self):
		super().setUp()
		self.habilitar("11")
		abbr = frappe.get_cached_value("Company", EMPRESA, "abbr")
		self.cuenta_iva = f"{IVA} - {abbr}"
		self.cargos = {
			"Seguro": f"_Test Account Insurance Charges - {abbr}",
			"Flete": f"_Test Account Shipping Charges - {abbr}",
		}
		for concepto, cuenta in self.cargos.items():
			frappe.db.set_value("Account", cuenta, "dte_concepto_exportacion", concepto)
			frappe.clear_document_cache("Account", cuenta)
		datos = {
			"tax_id": "84-1234567",
			"dte_tipo_documento_identificacion": "37",
			"dte_actividad_texto": "Importación y tostado de café",
			"dte_tipo_dte_habitual": "11",
			"customer_type": "Company",
		}
		antes = frappe.db.get_value("Customer", CLIENTE, list(datos), as_dict=True)
		frappe.db.set_value("Customer", CLIENTE, datos)
		self.direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Green Coffee Imports",
				"address_type": "Billing",
				"address_line1": "500 Market St",
				"address_line2": "Suite 12",
				"city": "Oakland",
				"state": "CA",
				"pincode": "94607",
				"country": "United States",
				"links": [{"link_doctype": "Customer", "link_name": CLIENTE}],
			}
		).insert()
		if not frappe.db.exists("Item", "Instalación DTE"):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": "Instalación DTE",
					"item_group": "_Test Item Group",
					"stock_uom": "Nos",
					"is_stock_item": 0,
				}
			).insert()
		self.addCleanup(self._limpiar_exportacion, antes)
		frappe.db.commit()

	def _limpiar_exportacion(self, cliente):
		frappe.db.set_value("Customer", CLIENTE, cliente)
		for cuenta in self.cargos.values():
			frappe.db.set_value("Account", cuenta, "dte_concepto_exportacion", None)
			frappe.clear_document_cache("Account", cuenta)
		frappe.delete_doc("Address", self.direccion.name, force=True)
		frappe.db.commit()

	def exportacion(self, seguro=80, flete=350, **kw):
		"""Doscientos quintales de café de USD 250.00, con el tipo de DTE que propone el cliente."""
		si = factura(**{"rate": 250, "qty": 200, **kw})
		si.taxes = []
		for cuenta, monto in ((self.cargos["Seguro"], seguro), (self.cargos["Flete"], flete)):
			if monto:
				si.append(
					"taxes",
					{
						"charge_type": "Actual",
						"account_head": cuenta,
						"tax_amount": monto,
						"description": cuenta,
						"cost_center": si.items[0].cost_center,
					},
				)
		si.customer_address = self.direccion.name
		si.contact_email = "compras@example.com"
		si.disable_rounded_total = 1
		return si

	def de_bienes(self, **kw):
		si = self.exportacion(**kw)
		si.update({"dte_recinto_fiscal": "02", "dte_regimen": "1000.000", "incoterm": "FOB"})
		si.append("dte_documentos_asociados", CERTIFICADO)
		si.append("dte_transportes", CAMION)
		return si

	def de_servicios(self, **kw):
		return self.exportacion(
			seguro=0, flete=0, item_code="Instalación DTE", **{"qty": 1, "rate": 2000, **kw}
		)


class PruebaSujetoExcluido(PruebaContingencia):
	"""Compras a Juan Pérez, persona natural sin inscripción en IVA, con dirección en Apaneca."""

	def setUp(self):
		super().setUp()
		self.habilitar("14")
		# Las cuentas de la empresa de prueba llevan INR, como la empresa antes de emisor().
		for cuenta in ("Creditors - _TC", "Cash - _TC"):
			frappe.db.set_value("Account", cuenta, "account_currency", "USD")
		frappe.clear_cache()
		self.proveedor = frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": "Juan Pérez",
				"supplier_type": "Individual",
				"supplier_group": "_Test Supplier Group",
				"tax_id": "01234567-8",
				"dte_tipo_documento_identificacion": "13",
				"dte_domiciliado": 1,
				"dte_sujeto_excluido": 1,
			}
		).insert()
		self.direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Juan Pérez",
				"address_type": "Billing",
				"address_line1": "Cantón El Rosario",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
				"links": [{"link_doctype": "Supplier", "link_name": self.proveedor.name}],
			}
		).insert()
		self.proveedor.db_set("supplier_primary_address", self.direccion.name)
		self.addCleanup(self._borrar_proveedor)
		self.addCleanup(frappe.db.set_value, "Item", "_Test Item", "dte_tipo_item", "1")

	def _borrar_proveedor(self):
		borrar_facturas(COMPRA, {"supplier": self.proveedor.name})
		frappe.db.delete("Constancia de retencion de renta", {"proveedor": self.proveedor.name})
		for dt in ("Payment Ledger Entry", "GL Entry", "Payment Entry"):
			frappe.db.delete(dt, {"party": self.proveedor.name})
		for dt, nombre in (("Supplier", self.proveedor.name), ("Address", self.direccion.name)):
			frappe.delete_doc(dt, nombre, force=True)
		frappe.db.commit()

	def compra(self, tipo_de_item="1", **kw):
		"""Cien libras de café a USD 3.00, pagadas en efectivo al validar."""
		frappe.db.set_value("Item", "_Test Item", "dte_tipo_item", tipo_de_item)
		hoy = bitacora.ahora_sv().date()
		cuentas = frappe.get_cached_value(
			"Company", EMPRESA, ["default_payable_account", "cost_center"], as_dict=True
		)
		return frappe.get_doc(
			{
				"doctype": COMPRA,
				"company": EMPRESA,
				"supplier": self.proveedor.name,
				"currency": "USD",
				"conversion_rate": 1,
				"credit_to": cuentas.default_payable_account,
				"posting_date": hoy,
				"set_posting_time": 1,
				"due_date": add_days(hoy, 30),
				"disable_rounded_total": 1,
				"contact_email": "juan@example.com",
				"is_paid": 1,
				"paid_amount": 300,
				"base_paid_amount": 300,
				"mode_of_payment": "Cash",
				"cash_bank_account": "Cash - _TC",
				"items": [
					{
						"item_code": "_Test Item",
						"qty": 100,
						"rate": 3,
						"uom": "Nos",
						"conversion_factor": 1,
						"expense_account": "_Test Account Cost for Goods Sold - _TC",
						"cost_center": cuentas.cost_center,
						"warehouse": "_Test Warehouse - _TC",
					}
				],
				**kw,
			}
		)


class PruebaRetencion(PruebaSujetoExcluido):
	"""Compras de una empresa gran contribuyente a La Pluma, que no lo es: USD 1,000.00 más IVA, a 30 días."""

	def setUp(self):
		super().setUp()
		self.habilitar("07")
		self.proveedor.update(
			{
				"supplier_name": "La Pluma",
				"supplier_type": "Company",
				"tax_id": "0614-010190-101-3",
				"dte_tipo_documento_identificacion": "36",
				"dte_nrc": "123456-7",
				"dte_actividad_economica": "46900",
				"dte_sujeto_excluido": 0,
			}
		).save()
		self.cuenta_iva = datos_mh()
		self.cuenta_retenido = self.cuenta("cuenta_iva_retenido_proveedores", "Liability")
		frappe.db.set_value("Account", self.cuenta_retenido, "account_currency", "USD")
		self.empresa(gran_contribuyente=1)

	def empresa(self, **casillas):
		frappe.db.set_value("Emisor DTE", EMPRESA, casillas)

	def impuesto(self, cuenta, **kw):
		return {
			"category": "Total",
			"add_deduct_tax": "Add",
			"charge_type": "Actual",
			"account_head": cuenta,
			"description": cuenta,
			"cost_center": "_Test Cost Center - _TC",
			**kw,
		}

	def compra(self, tipo_de_item="1", **kw):
		hoy = bitacora.ahora_sv().date()
		pi = super().compra(
			tipo_de_item,
			**{
				"is_paid": 0,
				"paid_amount": 0,
				"base_paid_amount": 0,
				"mode_of_payment": None,
				"cash_bank_account": None,
				"dte_documento_proveedor": "Comprobante de crédito fiscal",
				"bill_no": "15",
				"bill_date": hoy,
				"taxes": [self.impuesto(self.cuenta_iva, charge_type="On Net Total", rate=13)],
				**kw,
			},
		)
		pi.items[0].rate = 10
		return pi


class PruebaNoInscritos(PruebaSujetoExcluido):
	"""Una empresa mediana le paga a Juan Pérez USD 500.00 de alquiler y le retiene USD 65.00 de IVA."""

	def setUp(self):
		super().setUp()
		self.habilitar("07")
		self.proveedor.update({"dte_actividad_economica": "46900"}).save()
		self.cuenta_del_trece = self.cuenta("cuenta_iva_retenido_no_inscritos", "Liability")
		frappe.db.set_value("Account", self.cuenta_del_trece, "account_currency", "USD")
		frappe.db.set_value("Emisor DTE", EMPRESA, "mediano_contribuyente", 1)
		self.marcar(1)
		self.addCleanup(self.marcar, 0)

	def marcar(self, valor):
		frappe.db.set_value("Item", "_Test Item", "dte_retencion_no_inscritos", valor)
		frappe.clear_document_cache("Item", "_Test Item")

	def compra(self, precio=5, pagado=None, **kw):
		"""A crédito, salvo que se diga cuánto se paga al validar."""
		pago = (
			{"paid_amount": pagado, "base_paid_amount": pagado}
			if pagado
			else {
				"is_paid": 0,
				"paid_amount": 0,
				"base_paid_amount": 0,
				"mode_of_payment": None,
				"cash_bank_account": None,
			}
		)
		pi = super().compra(**{**pago, **kw})
		pi.items[0].rate = precio
		return pi

	def dtes(self, pi):
		return registro.de_documento(COMPRA, pi.name)

	def emitir(self, pi):
		"""Los dos DTE, en su orden. Devuelve sus códigos."""
		principal, segundo = [d.name for d in self.dtes(pi)]
		emision.emitir(principal)
		emision.emitir(segundo)
		return principal, segundo

	def estados(self, pi):
		return [(d.tipo_dte, d.estado) for d in self.dtes(pi)]

	def json(self, codigo):
		return json.loads(archivos.leer(codigo, f"{codigo}.json"))


RESOLUCION = "Res. 12-2027 del 04/01/2027"


class PruebaDonacion(PruebaContingencia):
	"""Una entidad donataria: su resolución, su cuenta de ingresos, dos formas de pago con cuenta y un donante."""

	def setUp(self):
		super().setUp()
		self.ingresos = f"Sales - {frappe.get_cached_value('Company', EMPRESA, 'abbr')}"
		frappe.db.set_value(
			"Emisor DTE", EMPRESA, {"resolucion_donatario": RESOLUCION, "cuenta_donaciones": self.ingresos}
		)
		self.habilitar("15")
		campos = [*DATOS_DEL_CLIENTE, "customer_primary_address"]
		antes = frappe.db.get_value("Customer", CLIENTE, campos, as_dict=True)
		self.direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Donante",
				"address_type": "Billing",
				"address_line1": "Bulevar Los Próceres 1200",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
				"links": [{"link_doctype": "Customer", "link_name": CLIENTE}],
			}
		).insert()
		frappe.db.set_value(
			"Customer", CLIENTE, {**DATOS_DEL_CLIENTE, "customer_primary_address": self.direccion.name}
		)
		self.addCleanup(self._limpiar, antes)
		self.cuentas = {"Cash": f"Cash - {self.ingresos[8:]}", "Cheque": f"_Test Bank - {self.ingresos[8:]}"}
		for modo, cuenta in self.cuentas.items():
			frappe.db.set_value("Account", cuenta, "account_currency", "USD")
			doc = frappe.get_doc("Mode of Payment", modo)
			doc.dte_forma_pago = {"Cash": "01", "Cheque": "04"}[modo]
			doc.accounts = [f for f in doc.accounts if f.company != EMPRESA]
			doc.append("accounts", {"company": EMPRESA, "default_account": cuenta})
			doc.save()
		frappe.db.set_value("Account", self.ingresos, "account_currency", "USD")
		frappe.clear_cache(doctype="Account")
		# ERPNext recuerda por proceso la moneda de cada empresa, y la de prueba empieza en INR.
		frappe.flags.company_currency = None
		frappe.db.commit()

	def _limpiar(self, cliente):
		frappe.db.set_value("Customer", CLIENTE, cliente)
		frappe.db.set_value(
			"Account", {"name": ["in", [self.ingresos, *self.cuentas.values()]]}, "account_currency", "INR"
		)
		frappe.delete_doc("Address", self.direccion.name, force=True)
		frappe.clear_cache(doctype="Account")
		frappe.db.commit()

	def donacion(self, lineas=None, pagos=(("Cash", 500),), **kw):
		"""USD 500.00 en efectivo y una computadora de USD 900.00 con USD 300.00 de depreciación: USD 1,100.00."""
		return frappe.get_doc(
			{
				"doctype": "Donacion recibida DTE",
				"company": EMPRESA,
				"posting_date": bitacora.ahora_sv().date(),
				"customer": CLIENTE,
				"contact_email": "donante@example.com",
				"lineas": lineas or [EN_EFECTIVO, COMPUTADORA],
				"pagos": [{"mode_of_payment": modo, "monto": monto} for modo, monto in pagos],
				**kw,
			}
		)


EN_EFECTIVO = {"tipo_donacion": "1", "descripcion": "Donación en efectivo", "valor_unitario": 500}
COMPUTADORA = {
	"tipo_donacion": "2",
	"descripcion": "Computadora portátil usada",
	"cantidad": 1,
	"unidad": "59",
	"valor_unitario": 900,
	"depreciacion": 300,
}


@contextmanager
def s3():
	"""La copia externa de la empresa, en un S3 simulado."""
	import boto3
	from moto import mock_aws

	with mock_aws():
		cliente = boto3.client("s3", region_name="us-east-1")
		cliente.create_bucket(Bucket="dte-prueba")
		frappe.db.set_value(
			"Emisor DTE",
			EMPRESA,
			{
				"copia_nube": 1,
				"s3_bucket": "dte-prueba",
				"bitacora_externa": None,
			},
		)
		with patch.object(conservacion, "cliente", lambda empresa, typed=None: (cliente, "dte-prueba")):
			yield cliente


# --- Agentes de IA ---

AGENTE = "agente.dte@example.com"
DE_TRABAJO = ("Sales User", "Purchase User", "Stock User", "Accounts User")


def usuario_con_roles(correo, *roles):
	doc = frappe.get_doc("User", administrador_dte(correo))
	doc.set("roles", [{"role": r} for r in roles])
	doc.save()
	return correo


def agente(*roles):
	return usuario_con_roles(AGENTE, ROL_DE_AGENTE, *(roles or DE_TRABAJO))


class ComoAgente:
	def setUp(self):
		super().setUp()
		agente()
		self.addCleanup(frappe.set_user, "Administrator")

	def detenido(self, texto, funcion, *args, **kw):
		"""Con el usuario del agente, la llamada termina con ese mensaje y no deja nada escrito."""
		frappe.db.savepoint("agente")
		with como(AGENTE):
			self.assertError(texto, funcion, *args, **kw)
		frappe.db.rollback(save_point="agente")

	def borrador(self, doc):
		with como(AGENTE):
			return doc.insert()


VENTAS, CONTADOR, GERENTE = "ventas.dte@example.com", "contador.dte@example.com", "gerente.dte@example.com"


class PruebaAprobacion(ComoAgente):
	def setUp(self):
		super().setUp()
		usuario_con_roles(VENTAS, "Accounts User", "Sales User")
		usuario_con_roles(GERENTE, "Accounts User", "Accounts Manager", "Stock User", "Stock Manager")
		usuario_con_roles(CONTADOR, "Accounts Manager", "Administrador DTE", "Stock Manager")
		self.aprueban(
			(aprobacion.reglas.TODO, GERENTE),
			("Factura", VENTAS),
			(aprobacion.reglas.INVALIDACIONES, CONTADOR),
		)

	def aprueban(self, *filas):
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.set(
			"quien_aprueba",
			[{"que": f[0], "quien": f[1], "tipo_de_quien": f[2] if len(f) > 2 else "User"} for f in filas],
		)
		em.save()
		frappe.db.commit()

	def pedir(self, doc, **kw):
		with como(AGENTE):
			salida = aprobacion.pedir(doc.doctype, doc.name, **kw)
		frappe.db.commit()
		return frappe.get_doc(aprobacion.SOLICITUD, salida["solicitud"])

	def pedida(self, **kw):
		si = self.borrador(factura(**kw))
		return si, self.pedir(si)

	def como_falla(self, usuario, texto, funcion, *args, **kw):
		"""La petición de esa persona termina con ese mensaje y se deshace, como en la web."""
		with como(usuario):
			self.assertError(texto, funcion, *args, **kw)
			frappe.db.rollback()

	def estado(self, s):
		return frappe.db.get_value(aprobacion.SOLICITUD, s.name, "estado")
