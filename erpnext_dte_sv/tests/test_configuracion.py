import json

import frappe
from frappe.utils.file_manager import save_file

from erpnext_dte_sv.tests.utils import (
	PruebaDTE, EMPRESA, EMPRESA_2, PI, SI, configurado, direccion, emisor, establecimiento, mensaje, punto_de_venta,
)


class TestValidacionesDeConfiguracion(PruebaDTE):
	def assertError(self, texto, funcion, *args, **kw):
		with self.assertRaises(frappe.ValidationError) as cm:
			funcion(*args, **kw)
		self.assertIn(texto, mensaje(cm))

	def test_codigos_del_mh(self):
		emisor()
		self.assertError("El código del MH es una letra (M, S, B o P) y tres números", establecimiento, codigo="X01")
		est = establecimiento(codigo="M001")
		self.assertEqual(est.name, "_TC-M001")
		self.assertEqual(est.titulo, "M001 · Casa matriz")
		self.assertError("El código M001 ya está en uso", establecimiento, codigo="M001")
		self.assertError("El código del MH para el punto de venta es P y tres números", punto_de_venta, est, "M001")
		pdv = punto_de_venta(est, "P001")
		self.assertEqual(pdv.name, "_TC-M001-P001")
		self.assertError("El código P001 ya está en uso", punto_de_venta, est, "P001")

	def test_tipo_no_soportado_y_filas_repetidas(self):
		emisor(filas=(("01", SI), ("01", PI)))  # la factura sí se acepta
		frappe.delete_doc("Emisor DTE", EMPRESA, force=True)
		self.assertError(
			"Esta versión del conector todavía no emite comprobantes de crédito fiscal.", emisor, filas=(("03", SI),)
		)
		self.assertError("está repetida en Tipos de DTE", emisor, filas=(("01", SI), ("01", SI)))

	def test_una_empresa_un_emisor(self):
		emisor()
		self.assertError(
			f"La empresa {EMPRESA} ya tiene configuración DTE. Ábrela en lugar de crear otra.", emisor
		)

	def test_certificado_vacio_o_grande(self):
		em = emisor()
		for contenido in (b"", b"x" * (32 * 1024 + 1)):
			archivo = save_file("cert.crt", contenido, "Emisor DTE", em.name, is_private=1)
			em.certificado_archivo = archivo.file_url
			self.assertError("Este archivo no parece un certificado del MH.", em.save)
			em.reload()

	def test_direccion_sin_distrito(self):
		emisor()
		d = direccion(distrito=None, dte_municipio="01-14")
		self.assertError(f"A la dirección {d.address_title} le falta el distrito.", establecimiento, direccion=d.name)

	def test_usuario_predeterminado_en_un_solo_punto_de_venta(self):
		_, est, _ = configurado()
		punto_de_venta(est, "P002", usuarios=[{"usuario": "test@example.com"}])
		self.assertError("ya factura por defecto en P002 · Caja P002 de esta empresa.", punto_de_venta, est, "P003",
			usuarios=[{"usuario": "test@example.com"}])
		# en otra empresa sí puede
		emisor(EMPRESA_2)
		punto_de_venta(establecimiento(EMPRESA_2), "P001", usuarios=[{"usuario": "test@example.com"}])

	def test_avisos_que_no_impiden_guardar(self):
		emisor()
		establecimiento()
		frappe.clear_messages()
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.tipos_dte = []
		em.append("tipos_dte", {"tipo_documento": "01", "doctype_origen": PI})
		em.save()
		avisos = " ".join(str(m.get("message")) for m in frappe.local.message_log)
		self.assertIn("El establecimiento M001 no tiene puntos de venta.", avisos)
		self.assertIn(f"La empresa {EMPRESA} no emite DTE desde la factura de venta.", avisos)

	def test_documento_de_origen_recibe_la_seccion(self):
		from erpnext_dte_sv.tests.utils import limpiar

		# Quitar y volver a agregar campos cambia tablas de ERPNext: hace commit; al final se limpia.
		for nombre in frappe.get_all("Custom Field", filters={"dt": PI, "fieldname": ["like", "dte\\_%"]}, pluck="name"):
			frappe.delete_doc("Custom Field", nombre)
		self.assertFalse(frappe.get_meta(PI).has_field("dte_punto_venta"))
		try:
			emisor(filas=(("01", SI), ("01", PI)))
			self.assertTrue(frappe.get_meta(PI).has_field("dte_punto_venta"))
		finally:
			limpiar()
			frappe.db.commit()


class TestConfirmaciones(PruebaDTE):
	def test_produccion_y_desactivar_piden_confirmacion(self):
		emisor()
		for cambio, codigo in (({"ambiente": "Producción"}, "[DTE-EMISOR-01]"), ({"activo": 0}, "[DTE-EMISOR-02]")):
			# Por el formulario (save) y por la API (frappe.client.save): el mismo error sin confirmación.
			for guardar in (lambda d: d.save(), lambda d: frappe.client.save(d.as_dict())):
				em = frappe.get_doc("Emisor DTE", EMPRESA)
				em.update(cambio)
				with self.assertRaises(frappe.ValidationError) as cm:
					guardar(em)
				self.assertTrue(mensaje(cm).startswith(codigo), mensaje(cm))
			em = frappe.get_doc("Emisor DTE", EMPRESA)
			em.update({**cambio, "confirmar_cambio": 1})
			em.save()
			self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, "confirmar_cambio"), 0)
			for campo, valor in cambio.items():
				self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, campo), valor)
		self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, "codigo_ambiente"), "01")


class TestFormatos(PruebaDTE):
	def test_empresa(self):
		emisor()
		empresa = frappe.get_doc("Company", EMPRESA)
		for nit in ("0614-010190-101-1", "06140101901011", "01234567-8"):
			empresa.tax_id = nit
			empresa.save()
		empresa.tax_id = "0614-0101"
		self.assertRaisesRegex(frappe.ValidationError, "El NIT lleva 14 números", empresa.save)
		empresa.reload()
		for nrc in ("123456-7", "1234567"):
			empresa.dte_nrc = nrc
			empresa.save()
		empresa.dte_nrc = "12-34-56"
		self.assertRaisesRegex(frappe.ValidationError, "El NRC lleva solo números", empresa.save)

	def test_cliente(self):
		cliente = frappe.get_doc("Customer", "_Test Customer")
		cliente.dte_tipo_documento_identificacion = "13"
		cliente.tax_id = "01234567-8"
		cliente.save()
		cliente.tax_id = "0614-010190-101-1"
		self.assertRaisesRegex(frappe.ValidationError, "El DUI lleva 9 números", cliente.save)


class TestCredenciales(PruebaDTE):
	def test_no_se_leen_en_claro(self):
		em = emisor(contrasena_api="secreto-api", contrasena_llave="secreto-llave")
		archivo = save_file("mi.crt", b"<certificado>contenido</certificado>", "Emisor DTE", em.name, is_private=1)
		em.certificado_archivo = archivo.file_url
		em.save()

		self.assertFalse(frappe.db.exists("File", archivo.name))
		self.assertRegex(em.certificado_cargado, r"^Certificado cargado el .+ \(mi.*\.crt\)$")
		self.assertEqual(em.get_password("contrasena_api"), "secreto-api")
		import base64

		self.assertEqual(base64.b64decode(em.get_password("certificado")), b"<certificado>contenido</certificado>")

		por_api = frappe.client.get("Emisor DTE", EMPRESA)
		texto = json.dumps(por_api, default=str)
		for secreto in ("secreto-api", "secreto-llave", "contenido"):
			self.assertNotIn(secreto, texto)
		historial = json.dumps(frappe.get_all("Version", filters={"ref_doctype": "Emisor DTE"}, pluck="data"))
		for secreto in ("secreto-api", "secreto-llave", "contenido"):
			self.assertNotIn(secreto, historial)


class TestMultiempresa(PruebaDTE):
	def test_factura_no_acepta_datos_de_otra_empresa(self):
		from erpnext_dte_sv.tests.utils import factura

		configurado()
		_, est2, pdv2 = configurado(EMPRESA_2)
		si = factura()
		si.dte_establecimiento = est2.name
		si.dte_punto_venta = pdv2.name
		self.assertRaisesRegex(frappe.ValidationError, f"no es de la empresa {EMPRESA}", si.insert)


class TestAPI(PruebaDTE):
	def test_cliente_y_direccion_por_api(self):
		with self.assertRaises(frappe.ValidationError) as cm:
			frappe.client.insert({
				"doctype": "Customer", "customer_name": "Cliente API", "customer_type": "Individual",
				"dte_tipo_documento_identificacion": "13", "tax_id": "123",
			})
		self.assertEqual(mensaje(cm), "El DUI lleva 9 números, por ejemplo 01234567-8.")
		frappe.client.insert({
			"doctype": "Customer", "customer_name": "Cliente API", "customer_type": "Individual",
			"dte_tipo_documento_identificacion": "13", "tax_id": "01234567-8", "dte_actividad_economica": "62020",
		})
		d = frappe.client.insert({
			"doctype": "Address", "address_title": "Cliente API", "address_type": "Billing",
			"address_line1": "Calle 1", "city": "Apaneca", "country": "El Salvador", "dte_distrito": "01-14-02",
		})
		self.assertEqual(d["dte_municipio"], "01-14")
