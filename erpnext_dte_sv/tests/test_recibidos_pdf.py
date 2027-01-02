"""A qué DTE recibido se une cada PDF, lo que la persona revisa antes y cómo se corrige después (ESP-017)."""

from unittest.mock import patch

import frappe

from erpnext_dte_sv import archivos, bitacora, lectura_pdf, recibidos, recibidos_pdf
from erpnext_dte_sv.reglas import recibidos as reglas
from erpnext_dte_sv.reglas import union_pdf
from erpnext_dte_sv.tests.utils import EMPRESA, como
from erpnext_dte_sv.tests.utils_caja import usuario
from erpnext_dte_sv.tests.utils_recibidos import (
	CODIGO,
	OTRO,
	PDF,
	CasoDeRecibidos,
	con_firma,
	dte,
	invalidacion,
	pdf,
	pdf_del_dte,
)

DT = reglas.DOCTYPE
NUMERO, NUMERO_2 = "DTE-03-M001P001-000000000000123", "DTE-03-M001P001-000000000000124"
CAJERA = "recibidos-pdf@example.com"


def segundo(**kw):
	return dte({"codigoGeneracion": OTRO, "numeroControl": NUMERO_2}, **kw)


class TestUnirPdf(CasoDeRecibidos):
	def pedido(self, metodo, archivo, contenido, **kw):
		with patch.object(recibidos, "del_pedido", lambda campo="file": (archivo, contenido)):
			return metodo(**kw)

	def leer(self, archivo, contenido):
		r = self.pedido(recibidos_pdf.leer, archivo, contenido, empresa=EMPRESA)
		dato = r.get("pdf") or r.get("dte")
		return dato | {"archivo": archivo} if dato else r

	def proponer(self, pdfs, dtes=()):
		return recibidos_pdf.proponer(EMPRESA, frappe.as_json(pdfs), frappe.as_json(dtes))

	def agregar(self, d, contenido, archivo="factura.pdf", **kw):
		return self.pedido(recibidos.agregar_pdf, archivo, contenido, documento=d.name, **kw)

	def dos(self):
		return self.guardado(dte()), self.guardado(segundo())

	def vigente(self, d):
		bitacora.escribir()
		return archivos.entregar(d.name, f"{d.codigo}.pdf")

	def test_revisar_no_guarda_nada_y_une_por_lo_que_dice_el_pdf(self):
		cuantos = frappe.db.count(DT)
		dtes = [self.leer("a.json", con_firma(dte())), self.leer("b.json", con_firma(segundo()))]
		pdfs = [self.leer("factura 1.pdf", pdf_del_dte(OTRO, NUMERO_2)), self.leer("escaneada.pdf", PDF)]
		r = self.proponer(pdfs, dtes)
		self.assertEqual(
			r["pdfs"],
			[
				{"codigo": OTRO, "motivo": "El PDF trae su código"},
				{"codigo": None, "motivo": "No se encontró su código"},
			],
		)
		self.assertEqual(
			r["dtes"][0],
			{
				"codigo": CODIGO,
				"rotulo": f"Ferretería El Clavo · 12/01/2027 · $100.00 · {NUMERO}",
				"documento": None,
				"con_pdf": False,
			},
		)
		self.assertEqual(frappe.db.count(DT), cuantos)

	def test_lo_que_no_sirve_se_dice_antes_de_guardar(self):
		for archivo, contenido, codigo in (
			("roto.pdf", b"%PDF-1.4 roto", "DTE-REC-08"),
			("nota.txt", b"hola", "DTE-REC-01"),
		):
			self.assertEqual(self.leer(archivo, contenido)["error"][:10], codigo)

	def test_un_pdf_enorme_no_ocupa_al_servidor(self):
		self.assertEqual(lectura_pdf.leer(pdf(renglones=[OTRO])).codigos, (OTRO,))
		with patch.object(union_pdf, "MAX_CONTENIDO", 50):
			self.assertEqual(lectura_pdf.leer(pdf(renglones=[OTRO])).codigos, ())
		with patch.object(union_pdf, "MAX_SEGUNDOS", -1):
			self.assertEqual(lectura_pdf.leer(pdf(renglones=[OTRO])).codigos, ())

	def test_propone_un_dte_que_ya_estaba_guardado(self):
		d = self.guardado(dte())
		self.agregar(d, PDF)
		r = self.proponer([self.leer("factura 1.pdf", pdf_del_dte(CODIGO, NUMERO))])
		self.assertEqual(r["pdfs"][0]["codigo"], CODIGO)
		self.assertEqual((r["dtes"][0]["documento"], r["dtes"][0]["con_pdf"]), (d.name, True))

	def test_sin_acceso_a_la_empresa_no_lee_ni_propone(self):
		usuario(CAJERA, ["Sales User"])
		d, otro = self.dos()
		self.agregar(d, PDF)
		with como(CAJERA):
			self.assertRaises(frappe.PermissionError, self.leer, "a.pdf", PDF)
			self.assertRaises(frappe.PermissionError, self.proponer, [])
			self.assertRaises(frappe.PermissionError, recibidos_pdf.pasar, d.name, otro.name)

	def test_el_pdf_de_otro_dte_pregunta_antes_de_guardar(self):
		d, inv = self.guardado(dte()), self.compra_de()
		ajeno, cuantos = pdf_del_dte(OTRO, NUMERO_2), frappe.db.count(DT)
		texto = (
			f"DTE-REC-12: factura.pdf dice ser del DTE {OTRO}, no del {CODIGO}. ¿Guardarlo de todos modos?"
		)
		r = self.agregar(d, ajeno)
		self.assertEqual((r["situacion"], r["texto"]), ("otro_dte", texto))
		r = recibidos.recibir(EMPRESA, f"{CODIGO}.pdf", ajeno)
		self.assertEqual((r["situacion"], r["documento"]), ("falta_compra", None))
		self.assertEqual(frappe.db.get_value(DT, d.name, "descargables"), "JSON")
		nuevo = con_firma(segundo())
		propio = pdf_del_dte(CODIGO, NUMERO)
		r = recibidos.recibir_con_pdf(inv.name, ("b.json", nuevo), ("factura.pdf", propio))
		self.assertEqual((r["situacion"], frappe.db.count(DT)), ("otro_dte", cuantos))
		r = recibidos.recibir_con_pdf(inv.name, ("b.json", nuevo), ("factura.pdf", propio), confirmado=True)
		self.assertEqual(r["situacion"], "guardado")
		self.assertEqual(self.agregar(d, ajeno, confirmado=1)["situacion"], "guardado")
		self.assertEqual(self.vigente(d), ajeno)

	def test_guarda_el_nombre_que_traia_cada_archivo(self):
		d = self.guardado(dte(), archivo="Compra <b>enero.json")
		self.agregar(d, PDF, "Factura 15.pdf")
		self.agregar(d, pdf("corregido"), "Factura 15 bis.pdf")
		self.assertEqual(
			{a.nombre: a.nombre_original for a in d.reload().archivos},
			{
				f"{CODIGO}.json": "Compra benero.json",
				f"{CODIGO}-anterior-1.pdf": "Factura 15.pdf",
				f"{CODIGO}.pdf": "Factura 15 bis.pdf",
			},
		)
		papel = recibidos.recibir_pdf(self.compra_de().name, "recibo 8.pdf", pdf("papel"))["documento"]
		self.assertEqual(frappe.get_doc(DT, papel).archivos[0].nombre_original, "recibo 8.pdf")

	def test_pasa_el_pdf_al_dte_correcto(self):
		d, otro = self.dos()
		suyo = pdf_del_dte(OTRO, NUMERO_2)
		self.agregar(d, suyo, "Factura 15.pdf", confirmado=1)
		bitacora.escribir()
		r = recibidos_pdf.pasar(d.name, otro.name)
		self.assertEqual((r["situacion"], r["documento"]), ("guardado", otro.name))
		self.assertEqual(self.vigente(otro), suyo)
		self.assertEqual(otro.reload().archivos[-1].nombre_original, "Factura 15.pdf")
		d.reload()
		self.assertEqual(d.descargables, "JSON")
		self.assertEqual(archivos.entregar(d.name, f"{CODIGO}-de-otro-dte-1.pdf"), suyo)

	def test_intercambia_los_pdf_solo_si_la_persona_lo_confirma(self):
		d, otro = self.dos()
		self.agregar(d, pdf("del otro"), "2.pdf")
		self.agregar(otro, PDF, "1.pdf")
		bitacora.escribir()
		r = recibidos_pdf.pasar(d.name, otro.name)
		self.assertEqual(
			(r["situacion"], r["texto"]),
			("preguntar", f"El DTE {NUMERO_2} ya tiene un PDF. ¿Intercambiar los PDF de los dos DTE?"),
		)
		self.assertEqual(self.vigente(d), pdf("del otro"))
		recibidos_pdf.pasar(d.name, otro.name, confirmado=1)
		self.assertEqual((self.vigente(d), self.vigente(otro)), (PDF, pdf("del otro")))
		nombres = {a.nombre: a.nombre_original for a in d.reload().archivos}
		self.assertEqual(nombres[f"{CODIGO}.pdf"], "1.pdf")
		self.assertEqual(nombres[f"{CODIGO}-de-otro-dte-1.pdf"], "2.pdf")

	def test_no_pasa_lo_que_no_corresponde(self):
		d, otro = self.dos()
		papel = recibidos.recibir_pdf(self.compra_de().name, "recibo.pdf", PDF)["documento"]
		for de, a in ((d.name, otro.name), (d.name, d.name), (papel, d.name), (d.name, papel)):
			self.assertRaisesRegex(frappe.ValidationError, "no se puede pasar", recibidos_pdf.pasar, de, a)

	def test_el_registro_ofrece_pasarlo_solo_si_lo_tiene(self):
		for d in (self.guardado(dte()), self.guardado(invalidacion())):
			botones = recibidos.para_el_registro(d.reload())
			self.assertEqual((botones["pasar_pdf"], botones["agregar_pdf"]), (False, True))
			self.agregar(d, PDF)
			botones = recibidos.para_el_registro(d.reload())
			self.assertEqual((botones["pasar_pdf"], botones["agregar_pdf"]), (True, False))
