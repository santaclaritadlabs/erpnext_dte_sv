"""ESP-007: una factura de venta validada llega a DTE Procesado, con sus archivos, su representación gráfica, su correo y
una bitácora que pasa la verificación. El MH se simula: ninguna prueba sale a la red."""

import json
from contextlib import contextmanager
from unittest.mock import patch

import frappe

from erpnext_dte_sv import bitacora, conservacion, emision, entrega, impresion
from erpnext_dte_sv.reglas import fe
from erpnext_dte_sv.tests.test_firma_y_autenticacion import MH, Prueba, listo
from erpnext_dte_sv.tests.utils import EMPRESA, datos_mh, establecimiento, factura, mensaje, punto_de_venta
from erpnext_dte_sv.tests.utils import limpiar as limpiar_configuracion

SELLO = "2026AB12CD34EF56AB78CD90EF12AB34CD56EF78"


def limpiar():
	for dt in ("Bitacora DTE", "Cabeza Bitacora DTE"):
		frappe.db.delete(dt)
	limpiar_configuracion()


class Recepcion:
	"""Simula /fesv/recepciondte con la respuesta programada y guarda lo que recibe."""

	def __init__(self, estado="PROCESADO", codigo="001", descripcion="RECIBIDO", observaciones=()):
		self.estado, self.codigo, self.descripcion, self.observaciones = estado, codigo, descripcion, list(observaciones)
		self.recibidos = []

	def __call__(self, url, cuerpo, token, espera):
		self.recibidos.append(cuerpo)
		return 200, {"version": 2, "ambiente": "00", "versionApp": 2, "estado": self.estado,
			"codigoGeneracion": cuerpo["codigoGeneracion"],
			"selloRecibido": SELLO if self.estado == "PROCESADO" else None,
			"fhProcesamiento": bitacora.ahora_sv().strftime("%d/%m/%Y %H:%M:%S"), "clasificaMsg": "10",
			"codigoMsg": self.codigo, "descripcionMsg": self.descripcion, "observaciones": self.observaciones}


@contextmanager
def mh(recepcion=None):
	from erpnext_dte_sv import conexion

	recepcion = recepcion or Recepcion()
	with patch.object(conexion, "_pedir", MH()), patch.object(emision, "_post", recepcion):
		yield recepcion


class PruebaFactura(Prueba):
	def setUp(self):
		limpiar()
		super().setUp()
		listo()
		self.est = establecimiento()
		self.pdv = punto_de_venta(self.est)
		datos_mh()
		if not frappe.db.exists("Email Account", "Facturas DTE Prueba"):
			frappe.get_doc({"doctype": "Email Account", "email_account_name": "Facturas DTE Prueba",
				"email_id": "facturas@example.com", "enable_outgoing": 1, "default_outgoing": 1, "smtp_server": "localhost",
				"no_smtp_authentication": 1, "awaiting_password": 0}).insert(ignore_permissions=True)
		frappe.db.set_value("Email Account", "Facturas DTE Prueba", {"enable_outgoing": 1, "default_outgoing": 1})

	def tearDown(self):
		limpiar()
		super().tearDown()

	def validada(self, **kw):
		si = factura(**kw)
		si.contact_email = kw.pop("correo", "cliente@example.com")
		si.insert()
		si.submit()
		frappe.db.commit()
		si.reload()
		return si


class TestPuntaAPunta(PruebaFactura):
	def test_factura_sellada_con_archivos_pdf_correo_y_bitacora(self):
		si = self.validada()
		self.assertEqual(si.dte_estado, "Pendiente")
		with mh() as recepcion:
			emision.emitir(si.dte)
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		self.assertEqual(dte.sello, SELLO)
		self.assertTrue(dte.numero_control.startswith("DTE-01-M001P001-"))
		enviado = recepcion.recibidos[0]
		self.assertEqual((enviado["ambiente"], enviado["tipoDte"], enviado["codigoGeneracion"]), ("00", "01", dte.name))

		entrega.generar_y_entregar(dte.name)
		archivos = {a.nombre for a in frappe.get_doc("DTE", dte.name).archivos}
		self.assertEqual(archivos, {f"{dte.name}.jws", f"{dte.name}-respuesta.json", f"{dte.name}.json", f"{dte.name}.pdf"})
		# El Archivo DTE lleva la firma y el sello (NCT Anexo I 4.1).
		archivo_dte = json.loads(conservacion.leer(dte.name, f"{dte.name}.json"))
		self.assertEqual(archivo_dte["selloRecibido"], SELLO)
		self.assertTrue(archivo_dte["firmaElectronica"].count(".") == 2)
		pdf = conservacion.leer(dte.name, f"{dte.name}.pdf")
		self.assertTrue(pdf.startswith(b"%PDF"))
		self.assertLess(len(pdf), 60 * 1024)

		# Correo en cola con los dos archivos; la constancia llega cuando sale.
		dte.reload()
		self.assertEqual(dte.estado_entrega, "Pendiente de envío")
		cola = frappe.get_doc("Email Queue", dte.correo_cola)
		for adjunto in (f"{dte.name}.json", f"{dte.name}.pdf"):
			self.assertIn(f'filename="{adjunto}"', cola.message)
		frappe.db.set_value("Email Queue", cola.name, "status", "Sent")
		entrega.revisar_constancias()
		self.assertEqual(frappe.db.get_value("DTE", dte.name, "estado_entrega"), "Enviado")

		tipos = frappe.get_all("Bitacora DTE", filters={"dte": dte.name}, pluck="tipo", order_by="numero asc")
		self.assertEqual(tipos, ["Generación", "Firma", "Transmisión", "Respuesta del MH", "Representación gráfica",
			"Entrega"])
		self.assertEqual(bitacora.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})
		si.reload()
		self.assertEqual((si.dte_estado, si.dte_numero_control), ("Procesado", dte.numero_control))

	def test_el_dte_se_firma_con_la_copia_tomada_al_validar(self):
		si = self.validada()
		copia = fe.leer(frappe.db.get_value("DTE", si.dte, "documento_validado"))
		# Cambios en la empresa, el cliente y el artículo después de validar no llegan al DTE.
		nombre = frappe.db.get_value("Company", EMPRESA, "company_name")
		tipo = frappe.db.get_value("Item", si.items[0].item_code, "dte_tipo_item")
		frappe.db.set_value("Company", EMPRESA, "company_name", "Otra Razón Social")
		frappe.db.set_value("Customer", si.customer, "customer_name", "Otro Cliente")
		frappe.db.set_value("Item", si.items[0].item_code, "dte_tipo_item", None)
		try:
			with mh():
				emision.emitir(si.dte)
		finally:
			frappe.db.set_value("Company", EMPRESA, "company_name", nombre)
			frappe.db.set_value("Customer", si.customer, "customer_name", si.customer_name)
			frappe.db.set_value("Item", si.items[0].item_code, "dte_tipo_item", tipo)
			frappe.db.commit()
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		firmado = json.loads(conservacion.leer(dte.name, f"{dte.name}.json"))
		for parte in ("emisor", "receptor", "cuerpoDocumento", "resumen"):
			self.assertEqual(fe.compacto(firmado[parte]), fe.compacto(copia[parte]))
		self.assertEqual(firmado["identificacion"]["numeroControl"], dte.numero_control)
		self.assertTrue(frappe.get_all("Bitacora DTE", filters={"dte": dte.name, "tipo": "Generación",
			"detalle": ["like", "%copia_sha256%"]}))

	def test_rechazo_y_correccion_con_el_mismo_codigo(self):
		si = self.validada()
		rechazo = Recepcion("RECHAZADO", "020", "[resumen.totalPagar] CALCULO INCORRECTO")
		with mh(rechazo):
			emision.emitir(si.dte)
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Rechazado")
		self.assertTrue(dte.corregir_hasta)
		si.reload()
		si.cancel()
		corregida = frappe.copy_doc(si)
		corregida.docstatus = 0
		corregida.amended_from = si.name
		corregida.contact_email = "cliente@example.com"
		corregida.insert()
		corregida.submit()
		frappe.db.commit()
		corregida.reload()
		self.assertEqual(corregida.dte, dte.name)  # mismo código de generación
		with mh() as recepcion:
			emision.emitir(dte.name)
		dte.reload()
		self.assertEqual(dte.estado, "Procesado")
		self.assertEqual(recepcion.recibidos[0]["codigoGeneracion"], dte.name)
		nombres = {a.nombre for a in dte.archivos}
		self.assertIn(f"{dte.name}-rechazado-1.jws", nombres)

	def test_no_se_cancela_un_dte_procesado(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		si.reload()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.cancel()
		self.assertIn("DTE-ORIGEN-02", mensaje(cm))

	def test_archivo_alterado_no_se_entrega(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		entrega.generar_y_entregar(si.dte)
		fila = frappe.db.get_value("DTE Archivo", {"parent": si.dte, "nombre": f"{si.dte}.pdf"}, "archivo")
		ruta = frappe.get_doc("File", {"file_url": fila}).get_full_path()
		with open(ruta, "ab") as f:
			f.write(b"x")
		with self.assertRaises(frappe.ValidationError) as cm:
			conservacion.entregar(si.dte, f"{si.dte}.pdf")
		self.assertIn("DTE-ARCH-03", mensaje(cm))

	def test_bitacora_alterada_se_detecta(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		linea = frappe.get_all("Bitacora DTE", filters={"dte": si.dte, "tipo": "Firma"}, fields=["name", "numero"])[0]
		frappe.db.set_value("Bitacora DTE", linea.name, "resultado", "Error", update_modified=False)
		self.assertEqual(bitacora.verificar(EMPRESA), linea.numero)


	def test_sin_cuenta_de_correo_saliente(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		frappe.db.set_value("Email Account", "Facturas DTE Prueba", {"enable_outgoing": 0, "default_outgoing": 0})
		entrega.generar_y_entregar(si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, ["estado", "estado_entrega"]), ("Procesado", "Error al enviar"))


	def test_nit_fijo_cuando_la_empresa_ya_emitio(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		# Sin certificado cargado, para que no responda antes DTE-EMISOR-04.
		frappe.db.set_value("Emisor DTE", EMPRESA, {"certificado_cargado": None, "certificado_cargado_produccion": None})
		empresa = frappe.get_doc("Company", EMPRESA)
		empresa.tax_id = "0614-010190-101-2"
		with self.assertRaises(frappe.ValidationError) as cm:
			empresa.save()
		self.assertIn("DTE-EMISOR-06", mensaje(cm))

	def test_ficha_tecnica_del_conector(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		html = frappe.get_print("Emisor DTE", EMPRESA, "Ficha técnica del conector")
		for texto in ("Ficha técnica del conector", "Configuración del emisor", "Sin copia externa", "tipoModelo",
				"Bitácora: última línea de cada día", "Impresa el"):
			self.assertIn(texto, html)


	def test_formato_sin_leyenda_se_avisa(self):
		nombre = "Factura beta de prueba DTE"
		if not frappe.db.exists("Print Format", nombre):
			frappe.get_doc({"doctype": "Print Format", "name": nombre, "doc_type": "Sales Invoice", "module": "DTE SV",
				"standard": "No", "custom_format": 1, "print_format_type": "Jinja", "html": "<p>x</p>",
				"pdf_generator": "WeasyPrint"}).db_insert()  # un formato antiguo: v16 ya no deja crearlo así
		try:
			self.assertIn(f"Formato «{nombre}»", impresion.formato_mh_html(EMPRESA))
		finally:
			frappe.delete_doc("Print Format", nombre, ignore_permissions=True, force=True)


	def test_rol_asignado_y_retirado_queda_en_la_cadena_del_sitio(self):
		from erpnext_dte_sv.tests.utils import administrador_dte

		usuario = frappe.get_doc("User", administrador_dte())
		usuario.set("roles", [])
		usuario.save()
		frappe.db.commit()  # la bitácora se escribe al confirmar la transacción
		usuario.append("roles", {"role": "Administrador DTE"})
		usuario.save()
		frappe.db.commit()
		lineas = frappe.get_all("Bitacora DTE", filters={"cadena": bitacora.SITIO, "tipo": ["in", ["Rol asignado",
			"Rol retirado"]]}, fields=["tipo", "detalle"], order_by="numero desc", limit=2)
		self.assertEqual([x.tipo for x in lineas], ["Rol asignado", "Rol retirado"])
		self.assertEqual(json.loads(lineas[0].detalle)["rol"], "Administrador DTE")


class TestAlValidar(PruebaFactura):
	def test_fecha_distinta_de_hoy(self):
		si = factura(posting_date=frappe.utils.add_days(bitacora.ahora_sv().date(), -1))
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-FECHA-01", mensaje(cm))

	def test_vence_hoy_con_saldo(self):
		si = factura()
		si.due_date = si.posting_date
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-FE-04", mensaje(cm))

	def test_retencion_del_uno_por_ciento(self):
		cuenta = frappe.get_all("Account", filters={"company": EMPRESA, "is_group": 0, "root_type": "Asset"}, pluck="name",
			limit=1)[0]
		frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_iva_retenido", cuenta)
		frappe.db.set_value("Customer", "_Test Customer", {"dte_agente_retencion": 1, "tax_id": "06140101901011",
			"dte_tipo_documento_identificacion": "36"})
		try:
			si = factura(rate=113, qty=1)
			si.insert()
			fila = [t for t in si.taxes if t.description == emision.ROTULO_RETENCION]
			self.assertEqual(len(fila), 1)
			self.assertEqual(fe.r(fe.Decimal(str(fila[0].tax_amount))), fe.Decimal("-1.00"))
			self.assertEqual(si.grand_total, 112)
		finally:
			frappe.db.set_value("Customer", "_Test Customer", "dte_agente_retencion", 0)

	def test_formato_del_mh_muestra_los_valores_fijos(self):
		html = impresion.formato_mh_html(EMPRESA)
		for campo in fe.FIJOS:
			self.assertIn(campo, html)
		self.assertIn("fe-f-v2.json", html)
		self.assertIn("Chrome que genera los PDF", html)

	def test_version_de_chrome_admitida_o_no(self):
		self.assertIn("admitida", impresion.texto_chrome("158.0.8127.88"))
		self.assertIn("NO admitida", impresion.texto_chrome("140.0.1.2"))
		self.assertIn("No se encontró", impresion.texto_chrome(None))
		self.assertRegex(impresion.version_chrome() or "", r"^\d+\.\d+\.\d+\.\d+$")
