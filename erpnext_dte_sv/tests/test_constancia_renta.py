"""ESP-016: la constancia de retención de renta, de la compra o el anticipo al correo del proveedor."""

import io
import json
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.utils import add_days, now_datetime
from pypdf import PdfReader, PdfWriter

from erpnext_dte_sv import archivos, bitacora, entrega, representacion
from erpnext_dte_sv import constancia_renta as cr
from erpnext_dte_sv.reglas import constancia_renta as t
from erpnext_dte_sv.reglas.bitacora import CONSTANCIA_DE_RENTA
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta, otro_dia

PAGADA = {"is_paid": 1, "mode_of_payment": "Cash", "cash_bank_account": "Cash - _TC"}
PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def un_pdf(titulo):
	hoja = PdfWriter()
	hoja.add_blank_page(100, 100)
	hoja.add_metadata({"/Title": titulo})
	salida = io.BytesIO()
	hoja.write(salida)
	return salida.getvalue()


class PruebaConstancia(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		# emitir() hace commit: aquí solo escribe la bitácora, para que cada prueba se deshaga.
		commit = patch.object(frappe.db, "commit", bitacora.escribir)
		commit.start()
		self.addCleanup(commit.stop)
		self.html = []
		pdf = patch.object(
			representacion, "pdf", lambda html, tamano: self.html.append(html) or un_pdf("generada")
		)
		pdf.start()
		self.addCleanup(pdf.stop)
		if not frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}):
			frappe.get_doc(
				{
					"doctype": "Email Account",
					"email_id": "pruebas@example.com",
					"email_account_name": "Pruebas",
					"enable_outgoing": 1,
					"default_outgoing": 1,
					"smtp_server": "localhost",
				}
			).insert(ignore_mandatory=True)

	def firmar(self):
		imagen = frappe.get_doc(
			{"doctype": "File", "file_name": "firma.png", "is_private": 1, "content": PIXEL, "decode": 1}
		).insert()
		self.emisor.reload()
		self.emisor.update(
			{
				"firma_nombre": "Ana Morales",
				"firma_cargo": "Representante legal",
				"firma_imagen": imagen.file_url,
			}
		)
		self.emisor.save()

	def constancia(self, doc):
		nombre = cr._ultima(doc.doctype, doc.name)
		return nombre and frappe.get_doc(cr.DT, nombre)

	def emitida(self, doc):
		c = self.constancia(doc)
		cr.emitir(c.name)
		return c.reload()

	def lineas(self, c):
		return [(f.concepto, f.tipo_de_renta, f.base, f.tasa, f.renta, f.base_legal) for f in c.lineas]


class TestConstancia(PruebaConstancia):
	def test_de_la_compra_al_correo(self):
		self.firmar()
		juan = self.proveedor()
		pi = self.compra(
			juan,
			("Reparación", 1, 300),
			("Licencia", 1, 200),
			("_Test Item", 1, 50),
			contact_email="juan@example.com",
		)
		pi.update({"bill_no": "7b1c2f0a-4d55-4e0b-9c61-3a8e5d2f9b10", "bill_date": pi.posting_date})
		pi.insert().submit()
		c = self.constancia(pi)
		self.assertRegex(c.name, r"^RENTA-\d{4}-\d{5}$")
		self.assertEqual((c.estado, c.base, c.renta, c.ambiente), (t.POR_GENERAR, 500, 50, "Pruebas"))
		self.assertEqual(
			self.lineas(c),
			[
				("Reparación", "Servicios", 300, 10, 30, "CT, art. 156"),
				("Licencia", "Licencias, marcas y otros intangibles", 200, 10, 20, "CT, art. 156-A a)"),
			],
		)
		cr.emitir(c.name)
		c.reload()
		self.assertEqual((c.estado, c.correo), (t.ENVIANDO, "juan@example.com"))
		html = self.html[-1]
		for texto in (
			c.name,
			"Juan Pérez",
			"01234567-8",
			"Persona natural domiciliada",
			"Cincuenta 00/100 dólares",
			"7B1C2F0A-4D55-4E0B-9C61-3A8E5D2F9B10",
			"Anticipo del Impuesto sobre la Renta",
			"DOCUMENTO DE PRUEBA",
			"Ana Morales",
			"Representante legal",
			"data:image/png;base64",
		):
			self.assertIn(texto, html)
		cola = frappe.get_doc("Email Queue", c.correo_cola)
		self.assertIn(f"{c.name}.pdf", cola.message)
		cola.db_set("status", "Sent")
		cr.revisar()
		self.assertEqual(c.reload().estado, t.ENVIADA)
		self.assertTrue(archivos.hash_en_bitacora(c.name, f"{c.name}.pdf"))
		# Una sola vez, aunque el trabajo se repita
		cr.emitir(c.name)
		self.assertEqual(len(self.html), 1)

	def test_sin_firma_se_adjunta_escaneada(self):
		pi = (
			self.compra(self.proveedor(), ("Reparación", 1, 100), contact_email="juan@example.com")
			.insert()
			.submit()
		)
		c = self.emitida(pi)
		self.assertEqual(c.estado, t.FALTA_FIRMA)
		self.assertNotIn("data:image/png;base64", self.html[-1].split("<body>")[1])
		with self.assertRaisesRegex(frappe.ValidationError, "no admite esta acción"):
			cr.reenviar(c.name, "juan@example.com")

		def subir(contenido, nombre="escaneada.pdf"):
			return frappe.get_doc(
				{"doctype": "File", "file_name": nombre, "is_private": 1, "content": contenido}
			).insert()

		with self.assertRaisesRegex(frappe.ValidationError, "PDF, JPG o PNG"):
			cr.adjuntar_firmada(c.name, subir(b"<html>", "escaneada.txt").file_url)
		ajeno = subir(un_pdf("ajena"))
		ajeno.db_set("owner", "Guest")
		with self.assertRaisesRegex(frappe.ValidationError, "PDF, JPG o PNG"):
			cr.adjuntar_firmada(c.name, ajeno.file_url)
		cr.adjuntar_firmada(c.name, subir(un_pdf("firmada")).file_url)
		self.assertEqual(c.reload().estado, t.ENVIANDO)
		self.assertEqual([a.nombre for a in c.archivos], [f"{c.name}.pdf", f"{c.name}-firmada.pdf"])
		self.assertEqual(c.archivo_vigente, f"{c.name}-firmada.pdf")
		cr.imprimir(c.name)
		self.assertEqual(frappe.local.response.filecontent, un_pdf("firmada"))

	def test_sin_correo_se_imprime(self):
		self.firmar()
		c = self.emitida(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		self.assertEqual(c.estado, t.POR_ENTREGAR)
		cr.imprimir(c.name)
		c.reload()
		self.assertEqual((c.estado, c.fecha_entrega), (t.POR_ENTREGAR, None))  # abrir el PDF no la entrega
		cr.marcar_entregada(c.name)
		c.reload()
		self.assertEqual(c.estado, t.ENTREGADA)
		self.assertTrue(c.fecha_entrega)
		with self.assertRaisesRegex(frappe.ValidationError, "no admite esta acción"):
			cr.marcar_entregada(c.name)
		cr.reenviar(c.name, "juan@example.com")
		self.assertEqual((c.reload().estado, c.correo), (t.ENVIANDO, "juan@example.com"))
		frappe.db.set_value("Email Queue", c.correo_cola, {"status": "Error", "error": "x\nBuzón lleno"})
		cr.revisar()
		self.assertEqual((c.reload().estado, c.error_de_entrega), (t.ERROR_AL_ENVIAR, "Buzón lleno"))

	def test_pdf_que_no_se_puede_generar(self):
		c = self.constancia(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		with (
			patch.object(representacion, "pdf", side_effect=RuntimeError("sin Chrome")),
			patch.object(frappe.db, "rollback"),
		):
			cr.emitir(c.name)
		self.assertEqual((c.reload().estado, c.error_de_entrega), (t.POR_GENERAR, "sin Chrome"))
		self.assertEqual(cr.de_la_constancia(c.name)["acciones"], ["generar"])
		with patch.object(cr, "_encolar") as encolar:
			cr.generar(c.name)
		encolar.assert_called_once_with(c.name)
		resumen = cr.de_la_constancia(c.name)
		self.assertEqual((resumen["acciones"], resumen["color"]), ([], "blue"))
		with patch.object(frappe, "publish_realtime") as avisar:
			cr.emitir(c.name)
		self.assertEqual(c.reload().estado, t.FALTA_FIRMA)
		# La compra y la constancia abiertas se enteran sin recargar la página.
		avisados = {a.kwargs["doctype"] for a in avisar.call_args_list if a.args[0] == "dte_constancia"}
		self.assertEqual(avisados, {"Purchase Invoice", c.doctype})

	def test_sin_cuenta_de_correo_dice_la_causa(self):
		self.firmar()
		c = self.emitida(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		self.assertEqual(cr.de_la_constancia(c.name)["rotulo_del_envio"], "Enviar por correo")
		with patch.object(entrega, "tiene_cuenta_de_correo", return_value=False):
			self.assertFalse(cr.reenviar(c.name, "juan@example.com"))
			resumen = cr.de_la_constancia(c.name)
		self.assertIn("Agregar la cuenta", resumen["linea"])
		self.assertEqual((resumen["estado"], resumen["color"]), (t.ERROR_AL_ENVIAR, "red"))
		self.assertEqual(resumen["rotulo_del_envio"], "Enviar por correo")
		self.assertTrue(cr.reenviar(c.name, "juan@example.com"))
		self.assertEqual(cr.de_la_constancia(c.name)["rotulo_del_envio"], "Reenviar por correo")

	def test_archivo_alterado_no_se_entrega(self):
		c = self.emitida(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		archivo = frappe.get_doc("File", {"file_url": c.archivos[0].archivo})
		with open(archivo.get_full_path(), "wb") as f:
			f.write(un_pdf("otra"))
		with self.assertRaisesRegex(frappe.ValidationError, "DTE-ARCH-03: .* de la constancia RENTA-"):
			cr.imprimir(c.name)
		with self.assertRaises(frappe.PermissionError):
			archivo.delete()

	def test_nadie_la_edita_ni_la_borra(self):
		c = self.constancia(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		c.renta = 1
		with self.assertRaises(frappe.PermissionError):
			c.save()
		with self.assertRaises(frappe.PermissionError):
			c.reload().delete()

	def test_no_domiciliado_y_renta_asumida(self):
		self.emisor.reload()
		self.emisor.cuenta_renta_asumida = "_Test Account Cost for Goods Sold - _TC"
		self.emisor.save()
		maple = self.proveedor("Maple", "Canada", empresa=True, dte_asume_renta=1)
		pi = self.compra(maple, ("Reparación", 1, 100), bill_no="MM-4471", **PAGADA).insert().submit()
		c = self.emitida(pi)
		self.assertEqual((c.renta, c.lineas[0].tasa, c.lineas[0].base_legal), (20, 20, "CT, art. 158"))
		for texto in (
			"Persona jurídica no domiciliada",
			"(del país de residencia)",
			"Régimen fiscal preferente",
			"No: Canadá no está en la lista",
			"Factura del exterior",
			"MM-4471",
			"Pago definitivo",
			"la asumió el agente de retención",
		):
			self.assertIn(texto, self.html[-1])

	def test_convenio(self):
		s = self.proveedor(
			"Estudio Azahar",
			"Spain",
			empresa=True,
			dte_nrc=None,
			dte_aplica_convenio=1,
			dte_certificado_residencia="/private/files/certificado.pdf",
			dte_certificado_emision="2027-03-14",
		)
		with otro_dia("2027-04-01"):
			c = self.emitida(self.compra(s, ("Licencia", 1, 1000), fecha="2027-04-01").insert().submit())
		self.assertTrue(c.name.startswith("RENTA-2027-"))
		self.assertEqual(
			(c.renta, c.lineas[0].base_legal), (100, "CT, art. 158; convenio con España, art. 12")
		)
		self.assertIn("Certificado de residencia válido hasta el 14/03/2028", self.html[-1])

	def test_compra_sin_renta(self):
		self.assertIsNone(
			self.constancia(self.compra(self.proveedor(), ("_Test Item", 1, 100)).insert().submit())
		)

	def test_pdf_de_una_hoja(self):
		"""Con el Chrome del sitio: el mayor contenido posible cabe en una hoja."""
		self.firmar()
		c = self.constancia(
			self.compra(self.proveedor(), ("Reparación", 1, 300), ("Licencia", 1, 200)).insert().submit()
		)
		linea = c.lineas[0].as_dict() | {"concepto": "Reparación de techo, " * 8}
		c.set("lineas", [linea] * 11)
		patch.stopall()
		hojas = PdfReader(io.BytesIO(cr._pdf(c, None))).pages
		self.assertEqual(len(hojas), 1)
		texto = " ".join(hojas[0].extract_text().split())
		self.assertIn(c.name, texto)
		self.assertIn("Página 1 de 1", texto)


class TestReemplazo(PruebaConstancia):
	def devolver(self, pi, cantidad):
		nota = make_debit_note(pi.name)
		nota.items[0].qty = -cantidad
		return nota.insert().submit()

	def test_dos_devoluciones_parciales_y_la_ultima(self):
		self.firmar()
		pi = (
			self.compra(self.proveedor(), ("Reparación", 10, 30), contact_email="juan@example.com", **PAGADA)
			.insert()
			.submit()
		)
		primera = self.emitida(pi)
		self.devolver(pi, 4)
		segunda = self.emitida(pi)
		self.assertEqual((segunda.base, segunda.renta, segunda.reemplaza), (180, 18, primera.name))
		self.assertEqual((primera.reload().estado, primera.reemplazada_por), (t.REEMPLAZADA, segunda.name))
		self.assertIn(f"Reemplaza a la constancia {primera.name}, del ", self.html[-1])
		self.devolver(pi, 3)
		tercera = self.constancia(pi)
		self.assertEqual((tercera.renta, tercera.reemplaza), (9, segunda.name))
		cr.emitir(tercera.name)
		antes = frappe.db.count("Email Queue")
		ultima = self.devolver(pi, 3)
		self.assertEqual(tercera.reload().estado, t.ANULADA)
		cr.avisar_anulacion(tercera.name)
		self.assertEqual(frappe.db.count("Email Queue"), antes + 1)
		# Cancelar una devolución vuelve a dar lo que quedó retenido
		ultima.reload().cancel()
		cuarta = self.constancia(pi)
		self.assertEqual((cuarta.renta, cuarta.reemplaza), (9, tercera.name))
		self.assertIn("por la cancelación de una devolución", cuarta.sustituye)
		self.assertEqual(tercera.reload().estado, t.ANULADA)

	def test_devolver_un_bien_no_la_cambia(self):
		codice = self.proveedor("Códice", empresa=True)
		pi = self.compra(codice, ("Licencia", 1, 1000), ("_Test Item", 1, 500)).insert().submit()
		antes = self.constancia(pi).name
		nota = make_debit_note(pi.name)
		nota.items = nota.items[1:]
		nota.insert().submit()
		self.assertEqual(self.constancia(pi).name, antes)

	def test_cancelar_la_compra_la_anula(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit()
		c = self.constancia(pi)
		pi.cancel()
		self.assertEqual(c.reload().estado, t.ANULADA)
		cr.emitir(c.name)
		self.assertEqual((c.reload().estado, len(c.archivos)), (t.ANULADA, 0))

	def test_deshacer_el_registro_de_la_compra_no_la_cambia(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit()
		c = self.constancia(pi)
		antes = c.estado
		pi.flags.dte_se_deshace = True
		pi.cancel()
		self.assertEqual(c.reload().estado, antes)

	def test_al_anular_la_entregada_en_papel_se_pide_avisar(self):
		self.firmar()
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit()
		c = self.emitida(pi)
		self.assertFalse(c.correo)
		cr.marcar_entregada(c.name)
		self.assertIn("DTE-RENTA-20", self.avisos_de(pi.reload().cancel))
		otra = self.compra(self.proveedor("Ana"), ("Reparación", 1, 100)).insert().submit()
		self.assertNotIn("DTE-RENTA-20", self.avisos_de(otra.reload().cancel))  # no la había recibido

	def test_anticipo(self):
		juan = self.proveedor()
		pago = self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		del_pago = self.emitida(pago)
		self.assertEqual(
			self.lineas(del_pago),
			[("Anticipo por servicios", "Servicios", 100, 10, 10, "CT, art. 156, inciso 2")],
		)
		self.assertIn("Número del pago", self.html[-1])
		pi = self.compra(juan, ("Reparación", 3, 100), allocate_advances_automatically=1).insert().submit()
		self.assertEqual((self.constancia(pi).base, self.constancia(pi).renta), (200, 20))
		self.devolver(pi, 1)
		self.assertEqual((self.constancia(pi).renta, self.constancia(pago).name), (10, del_pago.name))
		ultima = self.devolver(pi, 2)
		self.assertEqual((self.constancia(pi).estado, self.constancia(pago).estado), (t.ANULADA, t.ANULADA))
		ultima.reload().cancel()
		self.assertEqual((self.constancia(pi).renta, self.constancia(pago).renta), (10, 10))

	def test_cancelar_el_anticipo(self):
		pago = self.pago(self.proveedor(), 100, dte_tipo_renta="Servicios").insert().submit()
		pago.cancel()
		self.assertEqual(self.constancia(pago).estado, t.ANULADA)


class TestEsperaDelSello(PruebaConstancia):
	def setUp(self):
		super().setUp()
		excluido = self.proveedor(dte_sujeto_excluido=1)
		self.pi = self.compra(excluido, ("Reparación", 2, 100), bill_no=None).insert().submit()
		self.c = self.constancia(self.pi)
		self.c.db_set("estado", t.ESPERA_SELLO)

	def _con_dte(self, estado):
		codigo = "7B1C2F0A-4D55-4E0B-9C61-3A8E5D2F9B10"
		frappe.db.set_value("Purchase Invoice", self.pi.name, "dte", codigo)
		de_verdad = frappe.db.get_value

		def get_value(doctype, *args, **kw):
			if (doctype, *args[:1]) == ("DTE", codigo):
				return estado, self.pi.posting_date
			return de_verdad(doctype, *args, **kw)

		return patch.object(frappe.db, "get_value", get_value)

	def test_cita_la_factura_de_sujeto_excluido(self):
		for estado in ("Procesado", "Contingencia"):
			with self.subTest(estado=estado), self._con_dte(estado):
				self.c.db_set("estado", t.ESPERA_SELLO)
				cr.revisar()
				self.assertEqual(self.c.reload().estado, t.POR_GENERAR)
				self.assertIn(
					["Código de generación", "7B1C2F0A-4D55-4E0B-9C61-3A8E5D2F9B10", 2],
					json.loads(self.c.datos)["respaldo"],
				)

	def test_rechazada_sale_al_terminar_el_dia(self):
		with self._con_dte("Rechazado"):
			cr.revisar()
			self.assertEqual(self.c.reload().estado, t.ESPERA_SELLO)
			self.c.db_set("creation", add_days(now_datetime(), -1))
			cr.revisar()
		self.assertEqual(self.c.reload().estado, t.POR_GENERAR)
		self.assertIn(["Número", self.pi.name, 2], json.loads(self.c.datos)["respaldo"])

	def test_devolucion_antes_del_sello_corrige_la_misma(self):
		nota = make_debit_note(self.pi.name)
		nota.items[0].qty = -1
		nota.insert().submit()
		self.assertEqual((self.constancia(self.pi).name, self.constancia(self.pi).renta), (self.c.name, 10))


class TestPermisos(PruebaConstancia):
	def test_quien_no_puede_leer_la_compra(self):
		self.firmar()
		c = self.emitida(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		for llamar in (
			lambda: cr.imprimir(c.name),
			lambda: cr.reenviar(c.name, "otro@example.com"),
			lambda: cr.del_documento(c.documento_tipo, c.documento),
			lambda: cr.de_la_constancia(c.name),
		):
			with self.assertRaises(frappe.PermissionError):
				llamar()

	def test_quien_solo_lee_la_compra(self):
		c = self.emitida(self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit())
		self.assertEqual(c.estado, t.FALTA_FIRMA)
		lector = frappe.get_doc(
			{
				"doctype": "User",
				"email": "lector.compras@example.com",
				"first_name": "Lector",
				"send_welcome_email": 0,
				"roles": [{"role": "Purchase User"}],
			}
		).insert()
		frappe.set_user(lector.name)
		self.addCleanup(frappe.set_user, "Administrator")
		self.assertTrue(frappe.has_permission(c.documento_tipo, "read", c.documento))
		escaneada = frappe.get_doc(
			{"doctype": "File", "file_name": "f.pdf", "is_private": 1, "content": un_pdf("falsa")}
		).insert()
		for llamar in (
			lambda: cr.adjuntar_firmada(c.name, escaneada.file_url),
			lambda: cr.reenviar(c.name, "otro@example.com"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "no admite esta acción"):
				llamar()

	def test_firma_publica(self):
		self.emisor.reload()
		self.emisor.firma_imagen = "/files/firma.png"
		with self.assertRaisesRegex(frappe.ValidationError, "archivo público"):
			self.emisor.save()

	def test_bitacora(self):
		self.compra(self.proveedor(), ("Reparación", 1, 100)).insert().submit()
		bitacora.escribir()
		linea = frappe.get_last_doc("Bitacora DTE", {"tipo": CONSTANCIA_DE_RENTA, "empresa": EMPRESA})
		self.assertEqual(json.loads(linea.detalle)["accion"], "Creada")
