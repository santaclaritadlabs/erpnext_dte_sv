"""Lo común de las pruebas de la constancia de renta (ESP-016 y ESP-022)."""

import io
from unittest.mock import patch

import frappe
from pypdf import PdfWriter

from erpnext_dte_sv import bitacora, representacion
from erpnext_dte_sv import constancia_renta as cr
from erpnext_dte_sv.tests.utils import PruebaCompraConRenta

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
