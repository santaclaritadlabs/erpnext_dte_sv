"""El reparto del PDF carta en hojas (ESP-007): nada se recorta, y un PDF incompleto no se guarda ni se envía."""

import copy
import io
import json
from unittest.mock import patch

import frappe
from pypdf import PdfReader

from erpnext_dte_sv import conservacion, emision, entrega, representacion
from erpnext_dte_sv.reglas import representacion as rg
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import PruebaFactura


class TestHojasDeLaCarta(PruebaFactura):
	def setUp(self):
		super().setUp()
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		self.dte = si.dte
		self.archivo = json.loads(conservacion.leer(si.dte, f"{si.dte}.json"))

	def paginas(self, descripciones, relacionados=0, pagos=0, asociados=0):
		"""Las hojas de la factura con esas descripciones y esas cantidades de lo demás."""
		archivo = copy.deepcopy(self.archivo)
		item = archivo["cuerpoDocumento"][0]
		archivo["cuerpoDocumento"] = [
			{**item, "numItem": n, "descripcion": d} for n, d in enumerate(descripciones, 1)
		]
		archivo["documentoRelacionado"] = [
			{
				"tipoDocumento": "04",
				"tipoGeneracion": 2,
				"numeroDocumento": f"962F46A9-4D6E-4834-85C0-{n:012d}",
				"fechaEmision": "2026-12-01",
			}
			for n in range(relacionados)
		] or None
		if pagos:
			pago = {"codigo": "01", "montoPago": 1, "plazo": None, "periodo": None}
			archivo["resumen"]["pagos"] = [{**pago, "referencia": f"REF-{n:04d}"} for n in range(pagos)]
		if asociados:
			medico = {
				"nombre": "Doctora " * 12,
				"nit": "06140101901011",
				"docIdentificacion": None,
				"tipoServicio": 1,
			}
			archivo["otrosDocumentos"] = [
				{"codDocAsociado": 3, "descDocumento": None, "detalleDocumento": None, "medico": medico}
				if n % 2
				else {
					"codDocAsociado": 1,
					"descDocumento": f"ORDEN-{n:04d} " + "x" * 80,
					"detalleDocumento": "pormenor " * 32,
					"medico": None,
				}
				for n in range(asociados)
			]
		with patch.object(conservacion, "entregar", return_value=json.dumps(archivo).encode()):
			return PdfReader(io.BytesIO(representacion.generar(self.dte))).pages

	def hojas(self, *args, **kw):
		return [h.extract_text() for h in self.paginas(*args, **kw)]

	def test_descripcion_que_no_cabe_en_una_hoja(self):
		self.assertEqual(" ".join(self.hojas(["Ñ" * 1500])).count("Ñ"), 1500)  # sin un solo espacio
		for descripciones in (["palabra " * 187], ["corta", "palabra " * 187, "la que sigue"]):
			hojas = self.hojas(descripciones)
			texto = " ".join(hojas)
			self.assertEqual(texto.count("palabra"), 187)
			self.assertIn("(continuación del ítem", texto)
			self.assertEqual("la que sigue" in texto, len(descripciones) == 3)
			self.assertIn("Total a pagar", hojas[-1])

	def test_descripcion_larga_en_una_tabla_de_documentos(self):
		"""La celda del comprobante de retención, que no separa el código de la descripción."""
		c = rg.modelo(self.archivo, representacion.nombres) | rg.TABLA_DE_RETENCION
		c |= {"leyenda": None, "columnas": ["N.º", "Tipo", "Número", "Fecha", "Descripción", "Monto", "IVA"]}
		c["items"] = [{"n": 1, "celdas": [1, "CCF", "7", "01/12/2026", "palabra " * 1000, "100.00", "1.00"]}]
		html = representacion.html(
			c, representacion.POR_OMISION, frappe.db.get_value("DTE", self.dte, "empresa")
		)
		paginas = PdfReader(io.BytesIO(representacion.pdf(html, "Carta"))).pages
		hojas = [h.extract_text() for h in paginas]
		self.assertEqual(" ".join(hojas).count("palabra"), 1000)
		self.assertGreater(" ".join(hojas).count("(continuación del ítem 1)"), 1)
		self.assertTrue(rg.carta_completa(hojas[-1], len(hojas)))

	def test_cincuenta_documentos_relacionados(self):
		texto = " ".join(self.hojas(["Cemento"], relacionados=50))
		self.assertEqual([n for n in range(50) if f"85C0-{n:012d}" not in texto], [])
		self.assertIn("Total a pagar", texto)

	def test_sesenta_formas_de_pago(self):
		hojas = self.hojas(["Cemento"], pagos=60)
		texto = " ".join(hojas)
		self.assertEqual([n for n in range(60) if f"REF-{n:04d}" not in texto], [])
		self.assertEqual(texto.count("Valor en letras"), 1)
		self.assertIn("Total a pagar", hojas[-1])

	def test_diez_documentos_asociados(self):
		"""El máximo del esquema, en dos tablas de una misma sección, después de 50 documentos relacionados."""
		texto = " ".join(self.hojas(["Cemento"], relacionados=50, asociados=10))
		self.assertEqual(
			(texto.count("ORDEN-"), texto.count("pormenor"), texto.count("Doctora")), (5, 160, 60)
		)
		self.assertIn("Total a pagar", texto)

	def test_palabra_mas_ancha_que_su_columna(self):
		"""Una dirección web o una serie sin espacios no empuja los montos fuera de la hoja."""
		monto = rg.monto(self.archivo["cuerpoDocumento"][0]["ventaGravada"])
		(normal,), (ancha,) = self.hojas(["corta"]), self.hojas(["https://" + "x" * 120])
		self.assertEqual(
			ancha.count(monto), normal.count(monto)
		)  # Chromium no escribe lo que queda fuera de la hoja

	def test_un_pdf_incompleto_no_se_guarda_ni_se_envia(self):
		completo = representacion.html
		with patch.object(
			representacion,
			"html",
			lambda *a, **kw: completo(*a, **kw).replace("const pie=", "throw 1;const pie="),
		):
			entrega.generar_y_entregar(self.dte)
		dte = frappe.get_doc("DTE", self.dte)
		self.assertEqual(dte.estado_entrega, "Sin representación gráfica")
		self.assertNotIn(f"{self.dte}.pdf", {a.nombre for a in dte.archivos})
		self.assertFalse(dte.correo_cola)
		self.assertTrue(
			frappe.db.exists("Notification Log", {"email_content": ["like", f"%{self.dte}%{rg.INCOMPLETA}%"]})
		)
