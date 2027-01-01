import json

import frappe
from frappe.utils.file_manager import save_file

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ERPNEXT
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	EMPRESA_2,
	PI,
	SI,
	PruebaDTE,
	configurado,
	credenciales,
	direccion,
	emisor,
	establecimiento,
	mensaje,
	punto_de_venta,
)


class TestValidacionesDeConfiguracion(PruebaDTE):
	def test_codigos_del_mh(self):
		emisor()
		self.assertError(
			"El código del MH es una letra (M, S, B o P) y tres números", establecimiento, codigo="X01"
		)
		est = establecimiento(codigo="M001")
		self.assertEqual(est.name, "_TC-M001")
		self.assertEqual(est.titulo, "M001 · Casa matriz")
		self.assertError("El código M001 ya está en uso", establecimiento, codigo="M001")
		self.assertError(
			"El código del MH para el punto de venta es P y tres números", punto_de_venta, est, "M001"
		)
		pdv = punto_de_venta(est, "P001")
		self.assertEqual(pdv.name, "_TC-M001-P001")
		self.assertError("El código P001 ya está en uso", punto_de_venta, est, "P001")

	def test_tipo_no_soportado_y_tipo_repetido(self):
		emisor()  # la factura sí se acepta
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA})
		frappe.db.delete("Emisor DTE", EMPRESA)
		self.assertError(
			"Esta versión del conector todavía no emite documentos contables de liquidación.",
			emisor,
			tipos=("09",),
		)
		self.assertError("El tipo de DTE 01 está repetido en Tipos de DTE.", emisor, tipos=("01", "01"))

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
		self.assertError(
			f"A la dirección {d.address_title} le falta el distrito.", establecimiento, direccion=d.name
		)

	def test_usuario_predeterminado_en_un_solo_punto_de_venta(self):
		_, est, _ = configurado()
		punto_de_venta(est, "P002", usuarios=[{"usuario": "test@example.com"}])
		self.assertError(
			"ya factura por defecto en P002 · Caja P002 de esta empresa.",
			punto_de_venta,
			est,
			"P003",
			usuarios=[{"usuario": "test@example.com"}],
		)
		# en otra empresa sí puede
		emisor(EMPRESA_2)
		punto_de_venta(establecimiento(EMPRESA_2), "P001", usuarios=[{"usuario": "test@example.com"}])

	def test_avisos_que_no_impiden_guardar(self):
		emisor()
		establecimiento()
		frappe.clear_messages()
		frappe.get_doc("Emisor DTE", EMPRESA).save()
		avisos = " ".join(str(m.get("message")) for m in frappe.local.message_log)
		self.assertIn("El establecimiento M001 no tiene puntos de venta.", avisos)

	def test_conversion_a_una_fila_por_tipo(self):
		from erpnext_dte_sv.patches import un_tipo_por_fila

		emisor()
		# como quedaba un emisor con «01 desde factura de venta» y «01 desde factura de punto de venta»
		frappe.get_doc(
			{
				"doctype": "Tipo DTE Emisor",
				"parent": EMPRESA,
				"parenttype": "Emisor DTE",
				"parentfield": "tipos_dte",
				"tipo_documento": "01",
				"idx": 2,
			}
		).db_insert()
		for _ in range(2):  # migrar dos veces no cambia nada
			un_tipo_por_fila.execute()
			self.assertEqual(datos.tipos(EMPRESA), ["01"])

	def test_formato_del_mh_muestra_el_documento_de_origen(self):
		from erpnext_dte_sv import impresion

		emisor()
		frappe.db.set_single_value("POS Settings", "invoice_type", PI)
		grupo = dict(dict(impresion.valores(EMPRESA))["Documento de origen"])
		self.assertEqual(grupo["01 · facturas"], "factura de venta, factura de punto de venta")
		self.assertEqual(
			grupo["Ventas de caja de este sitio (Configuración de PdV)"], "factura de punto de venta"
		)

	def test_los_documentos_de_origen_traen_la_seccion_desde_la_instalacion(self):
		# sin ningún emisor: la instalación ya la agregó, oculta mientras no aplique
		liquidada = " || doc.dte_operacion == 'Venta en consignación liquidada (no se envía al MH)'"
		for dt, ademas in ((SI, liquidada), (PI, "")):
			self.assertEqual(
				frappe.get_meta(dt).get_field("dte_seccion").depends_on,
				"eval:doc.__dte_aplica || doc.dte || doc.dte_correccion_no_aceptada || doc.dte_situacion=='Sin DTE: saldo inicial'"
				+ ademas,
				dt,
			)

	def test_las_condiciones_de_los_campos_son_una_expresion_o_un_campo(self):
		"""Frappe oculta el campo si la condición sin «eval:» no es el nombre de un campo."""
		for dt in DOCTYPES_DE_ERPNEXT:
			meta = frappe.get_meta(dt)
			for campo in meta.get("fields", {"fieldname": ["like", "dte%"]}):
				for condicion in filter(None, (campo.depends_on, campo.mandatory_depends_on)):
					with self.subTest(dt=dt, campo=campo.fieldname, condicion=condicion):
						self.assertTrue(condicion.startswith("eval:") or meta.has_field(condicion))

	def test_el_emisor_no_se_borra(self):
		em = emisor()
		self.assertError("Un Emisor DTE no se borra. Para dejar de emitir, desmarca «Activo».", em.delete)

	def test_cambio_de_razon_social_conserva_emisor_y_numeracion(self):
		from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
		from erpnext_dte_sv.tests.utils import factura

		hoy = frappe.utils.getdate()
		_, est, pdv = configurado(EMPRESA_2)
		self.assertEqual([siguiente_numero(EMPRESA_2, None, "Producción", hoy) for _ in range(2)], [1, 2])
		nuevo = f"{EMPRESA_2} S.A. de C.V."
		frappe.rename_doc("Company", EMPRESA_2, nuevo)
		try:
			self.assertTrue(datos.emisor_activo(nuevo))
			self.assertEqual(frappe.db.get_value("Establecimiento DTE", est.name, "emisor"), nuevo)
			self.assertEqual(siguiente_numero(nuevo, None, "Producción", hoy), 3)
			si = factura(nuevo, currency="USD", conversion_rate=1)
			si.insert()
			self.assertEqual((si.dte_establecimiento, si.dte_punto_venta), (est.name, pdv.name))
			si.submit()
		finally:
			frappe.rename_doc("Company", nuevo, EMPRESA_2)

	def test_no_se_fusiona_una_empresa_con_emisor(self):
		emisor()
		self.assertError(
			f"No se puede fusionar {EMPRESA_2} con {EMPRESA}: una de las dos tiene configuración DTE.",
			frappe.rename_doc,
			"Company",
			EMPRESA_2,
			EMPRESA,
			merge=True,
		)

	def test_direccion_de_otra_empresa(self):
		emisor()
		d = direccion(EMPRESA_2)
		self.assertError(
			f"La dirección {d.address_title} no es de la empresa {EMPRESA}.",
			establecimiento,
			direccion=d.name,
		)


class TestConfirmaciones(PruebaDTE):
	def test_produccion_y_desactivar_piden_confirmacion(self):
		emisor()
		credenciales(ambiente="Producción")
		for cambio, codigo in (
			({"ambiente": "Producción"}, "[DTE-EMISOR-01]"),
			({"activo": 0}, "[DTE-EMISOR-02]"),
		):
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
		from erpnext_dte_sv.tests import sintetico

		emisor()
		em = credenciales(
			api="secreto-api",
			llave="secreto-llave",
			certificado=sintetico.certificado(contrasena="secreto-llave"),
		)

		self.assertFalse(frappe.db.exists("File", {"attached_to_name": em.name}))
		self.assertRegex(
			em.certificado_cargado,
			r"^Certificado cargado el .+ \(Certificado.*\.crt\) · NIT 0614-010190-101-1 · vence el 27/06/2031$",
		)
		self.assertEqual(em.get_password("contrasena_api"), "secreto-api")
		import base64

		self.assertEqual(
			base64.b64decode(em.get_password("certificado")),
			sintetico.certificado(contrasena="secreto-llave"),
		)

		por_api = frappe.client.get("Emisor DTE", EMPRESA)
		texto = json.dumps(por_api, default=str)
		for secreto in ("secreto-api", "secreto-llave", "PRIVATE"):
			self.assertNotIn(secreto, texto)
		historial = json.dumps(frappe.get_all("Version", filters={"ref_doctype": "Emisor DTE"}, pluck="data"))
		for secreto in ("secreto-api", "secreto-llave", "PRIVATE"):
			self.assertNotIn(secreto, historial)

	def test_el_certificado_subido_dos_veces_no_queda_en_disco(self):
		import os

		from erpnext_dte_sv.tests import sintetico

		em = emisor()
		# el primer guardado falla por otra validación y la persona vuelve a adjuntarlo
		primero = save_file("otro.crt", sintetico.certificado(), "Emisor DTE", em.name, is_private=1)
		segundo = save_file("otro.crt", sintetico.certificado(), "Emisor DTE", em.name, is_private=1)
		self.assertEqual(primero.file_url, segundo.file_url)
		ruta = primero.get_full_path()
		em.certificado_archivo = segundo.file_url
		em.contrasena_llave = sintetico.CONTRASENA
		em.save()
		self.assertFalse(frappe.db.exists("File", {"file_url": primero.file_url}))
		frappe.db.after_commit.run()  # Frappe borra del disco al confirmar la transacción
		self.assertFalse(os.path.exists(ruta))

	def test_el_certificado_publico_se_rechaza(self):
		em = emisor()
		archivo = save_file(
			"publico.crt", b"<certificado>publico</certificado>", "Emisor DTE", em.name, is_private=0
		)
		em.certificado_archivo = archivo.file_url
		with self.assertRaises(frappe.ValidationError) as cm:
			em.save()
		self.assertEqual(mensaje(cm), "Sube el certificado como archivo privado.")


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
			frappe.client.insert(
				{
					"doctype": "Customer",
					"customer_name": "Cliente API",
					"customer_type": "Individual",
					"dte_tipo_documento_identificacion": "13",
					"tax_id": "123",
				}
			)
		self.assertEqual(mensaje(cm), "El DUI lleva 9 números, por ejemplo 01234567-8.")
		frappe.client.insert(
			{
				"doctype": "Customer",
				"customer_name": "Cliente API",
				"customer_type": "Individual",
				"dte_tipo_documento_identificacion": "13",
				"tax_id": "01234567-8",
				"dte_actividad_economica": "62020",
			}
		)
		# sin tipo de documento: se propone igual que en el formulario
		empresa = frappe.client.insert(
			{"doctype": "Customer", "customer_name": "Empresa API", "customer_type": "Company"}
		)
		self.assertEqual(empresa["dte_tipo_documento_identificacion"], "36")
		d = frappe.client.insert(
			{
				"doctype": "Address",
				"address_title": "Cliente API",
				"address_type": "Billing",
				"address_line1": "Calle 1",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
			}
		)
		self.assertEqual(d["dte_municipio"], "01-14")
		self.assertEqual((d["dte_departamento"], d["state"]), ("01", "Ahuachapán"))

	def test_el_distrito_es_solo_de_el_salvador(self):
		d = direccion()
		d.update({"country": "Guatemala", "state": "Jutiapa"}).save()
		self.assertEqual(
			(d.dte_distrito, d.dte_municipio, d.dte_departamento, d.state), (None, None, None, "Jutiapa")
		)
		otra = direccion()
		otra.update({"country": "Guatemala"}).save()
		self.assertFalse(otra.state)

	def test_distrito_en_la_creacion_rapida(self):
		"""ERPNext crea la dirección con el cliente o el proveedor; el distrito viaja en el mismo cuadro."""
		cuadro = {
			"address_line1": "Calle 1",
			"city": "Apaneca",
			"country": "El Salvador",
			"dte_distrito": "01-14-02",
		}
		for tipo in ("Customer", "Supplier"):
			quien = tipo.lower()
			frappe.client.save(
				{"doctype": tipo, f"{quien}_name": "Rápido", f"{quien}_type": "Company", **cuadro}
			)
			principal = frappe.db.get_value(tipo, {f"{quien}_name": "Rápido"}, f"{quien}_primary_address")
			self.assertEqual(frappe.db.get_value("Address", principal, "dte_distrito"), "01-14-02", tipo)
