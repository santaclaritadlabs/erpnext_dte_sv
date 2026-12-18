"""Datos de prueba sobre los registros de prueba de ERPNext (_Test Company, _Test Customer...)."""

import frappe
from erpnext.tests.utils import ERPNextTestSuite


EMPRESA = "_Test Company"
EMPRESA_2 = "_Test Company 1"
NIT = "0614-010190-101-1"
SI, PI = "Sales Invoice", "POS Invoice"


def emisor(empresa=EMPRESA, filas=(("01", SI),), **kw):
	frappe.db.set_value("Company", empresa, {"tax_id": NIT, "dte_nrc": "123456-7", "dte_actividad_economica": "62020"})
	return frappe.get_doc({
		"doctype": "Emisor DTE",
		"empresa": empresa,
		"tipos_dte": [{"tipo_documento": t, "doctype_origen": d} for t, d in filas],
		"acepto_riesgo": 1,
		**kw,
	}).insert()


def direccion(empresa=EMPRESA, distrito="01-14-02", **kw):
	return frappe.get_doc({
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
	}).insert()


def establecimiento(empresa=EMPRESA, codigo="M001", **kw):
	return frappe.get_doc({
		"doctype": "Establecimiento DTE",
		"emisor": empresa,
		"nombre": "Casa matriz",
		"tipo_establecimiento": "02",
		"codigo_mh": codigo,
		"direccion": kw.pop("direccion", None) or direccion(empresa).name,
		**kw,
	}).insert()


def punto_de_venta(est, codigo="P001", **kw):
	return frappe.get_doc({
		"doctype": "Punto de Venta DTE",
		"establecimiento": est.name,
		"nombre": f"Caja {codigo}",
		"codigo_mh": codigo,
		**kw,
	}).insert()


def configurado(empresa=EMPRESA, filas=(("01", SI),), **kw):
	"""Emisor activo con un establecimiento y un punto de venta."""
	em = emisor(empresa, filas, **kw)
	est = establecimiento(empresa)
	return em, est, punto_de_venta(est)


def factura(empresa=EMPRESA, **kw):
	from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice

	abbr = frappe.get_cached_value("Company", empresa, "abbr")
	cuentas = {} if empresa == EMPRESA else {
		"debit_to": f"Debtors - {abbr}", "income_account": f"Sales - {abbr}",
		"cost_center": f"Main - {abbr}", "warehouse": f"Stores - {abbr}", "expense_account": f"Cost of Goods Sold - {abbr}",
	}
	return create_sales_invoice(company=empresa, do_not_save=1, **{**cuentas, **kw})


def mensaje(cm):
	"""Texto del error de frappe.throw, sin HTML."""
	return frappe.utils.strip_html(str(cm.exception))


def limpiar():
	"""Borra la configuración DTE. Agregar o quitar campos de ERPNext hace un commit implícito (ALTER TABLE),
	así que los datos de una prueba pueden quedar confirmados; cada clase empieza limpia."""
	for dt in ("Usuario Punto de Venta DTE", "Punto de Venta DTE", "Establecimiento DTE", "Correlativo DTE",
		"Tipo DTE Emisor", "Emisor DTE"):
		frappe.db.delete(dt)
	frappe.db.delete("__Auth", {"doctype": "Emisor DTE"})


class PruebaDTE(ERPNextTestSuite):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		limpiar()
		frappe.db.commit()


def administrador_dte(correo="admin.dte@example.com"):
	"""Un usuario con solo el rol Administrador DTE, como lo pide ESP-005."""
	if not frappe.db.exists("User", correo):
		frappe.get_doc({"doctype": "User", "email": correo, "first_name": "Admin DTE", "send_welcome_email": 0}).insert()
	usuario = frappe.get_doc("User", correo)
	usuario.set("roles", [{"role": "Administrador DTE"}])
	usuario.save()
	return correo


def credenciales(empresa=EMPRESA, ambiente="Pruebas", certificado=None, api="clave-api", llave=None, guardar=True,
	nombre=None):
	"""Carga el certificado sintético y las contraseñas de un ambiente, como lo hace el técnico."""
	from frappe.utils.file_manager import save_file

	from erpnext_dte_sv.tests import sintetico

	s = "" if ambiente == "Pruebas" else "_produccion"
	em = frappe.get_doc("Emisor DTE", empresa)
	archivo = save_file(nombre or f"Certificado_{empresa}{s}.crt", certificado or sintetico.certificado(), "Emisor DTE", em.name,
		is_private=1)
	em.set("certificado_archivo" + s, archivo.file_url)
	em.set("contrasena_llave" + s, llave or sintetico.CONTRASENA)
	if api:
		em.set("contrasena_api" + s, api)
	if guardar:
		em.save()
	return em
