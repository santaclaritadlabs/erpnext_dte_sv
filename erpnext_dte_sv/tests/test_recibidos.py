"""«Documentos recibidos» (ESP-017): qué se guarda, a qué se enlaza y qué no puede cambiar nadie."""

import io
import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate

from erpnext_dte_sv import archivos, bitacora, conservacion, recibidos
from erpnext_dte_sv.reglas import recibidos as reglas
from erpnext_dte_sv.tests.utils import EMPRESA, EMPRESA_2, PruebaCompraConRenta, agente, como, emisor, s3
from erpnext_dte_sv.tests.utils_caja import usuario
from erpnext_dte_sv.tests.utils_recibidos import (
	CODIGO,
	NIT,
	NIT_2,
	NIT_PROVEEDOR,
	OTRO,
	PDF,
	SELLO,
	con_firma,
	dte,
	invalidacion,
	pdf,
)

DT, COMPRA = reglas.DOCTYPE, "Purchase Invoice"
ADMINISTRADOR = "admin.recibidos@example.com"
CUENTAS, CAJERO = "cuentas.recibidos@example.com", "cajero.recibidos@example.com"


class CasoDeRecibidos(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		self.clavo = self.proveedor("El Clavo", empresa=True)

	def subir(self, contenido, compra=None, archivo="compra.json"):
		contenido = contenido if isinstance(contenido, bytes) else con_firma(contenido)
		return recibidos.recibir(EMPRESA, archivo, contenido, compra)

	def guardado(self, contenido, **kw):
		r = self.subir(contenido, **kw)
		self.assertEqual(r["situacion"], "guardado", r)
		return frappe.get_doc(DT, r["documento"])

	def rechazado(self, codigo, contenido, **kw):
		cuantos = frappe.db.count(DT)
		r = self.subir(contenido, **kw)
		self.assertEqual((r["situacion"], r["documento"]), ("rechazado", None))
		self.assertTrue(r["texto"].startswith(codigo), r["texto"])
		self.assertEqual(frappe.db.count(DT), cuantos)

	def compra_de(self, proveedor=None, **kw):
		return self.compra(proveedor or self.clavo, ("Asesoría sin tipo", 1, 100), **kw).insert()

	def en_la_compra(self, compra):
		return frappe.db.get_value(COMPRA, compra, "dte_documento_recibido")


class TestSubir(CasoDeRecibidos):
	def test_guarda_el_dte_con_lo_que_dice_su_json(self):
		d = self.guardado(dte())
		self.assertEqual(
			(d.tipo, d.numero, d.codigo, str(d.fecha_emision), d.estado, d.sello, d.total),
			(
				"03 · Comprobante de crédito fiscal electrónico",
				"DTE-03-M001P001-000000000000123",
				CODIGO,
				"2027-01-12",
				"Con sello",
				SELLO,
				100,
			),
		)
		self.assertEqual((d.contraparte_tipo, d.contraparte), ("Supplier", self.clavo.name))
		self.assertEqual((d.empresa, d.ambiente, d.descargables), (EMPRESA, "Pruebas", "JSON"))
		self.assertEqual(archivos.entregar(d.name, f"{CODIGO}.json"), con_firma(dte()))

	def test_lo_que_no_se_guarda(self):
		self.rechazado("DTE-REC-01", b"hola")
		self.rechazado("DTE-REC-02", dte(receptor={"nit": NIT_2}))
		self.rechazado("DTE-REC-10", con_firma(dte()).replace(b"100.0", b"900.0"))
		self.rechazado("DTE-REC-11", json.dumps(dte()).encode())
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		self.rechazado("DTE-REC-05", dte())

	def test_el_de_otra_empresa_del_sitio_se_guarda_en_ella(self):
		emisor(EMPRESA_2)
		frappe.db.set_value("Company", EMPRESA_2, "tax_id", NIT_2)
		usuario(CUENTAS, ["Accounts User"])
		permiso = frappe.get_doc(
			{"doctype": "User Permission", "user": CUENTAS, "allow": "Company", "for_value": EMPRESA}
		).insert()
		with como(CUENTAS):
			self.assertEqual(recibidos.empresas(), [EMPRESA])
			self.rechazado("DTE-REC-02", dte(receptor={"nit": NIT_2}))
		permiso.delete()
		self.assertEqual(self.guardado(dte(receptor={"nit": NIT_2})).empresa, EMPRESA_2)

	def test_no_se_repite_y_el_sello_lo_completa(self):
		sin_sello = dte(selloRecibido=None)
		r = self.subir(sin_sello)
		self.assertEqual(r["texto"], reglas.SIN_SU_SELLO)
		self.assertEqual(frappe.db.get_value(DT, r["documento"], "estado"), "Sin sello")
		self.assertEqual(self.subir(sin_sello)["situacion"], "ya_estaba")
		d = self.guardado(dte())
		self.assertEqual((d.name, d.estado, d.sello), (r["documento"], "Con sello", SELLO))
		self.assertEqual({a.nombre for a in d.archivos}, {f"{CODIGO}.json", f"{CODIGO}-sin-sello-1.json"})
		repetido = self.subir(dte())
		self.assertEqual((repetido["situacion"], repetido["documento"]), ("ya_estaba", d.name))
		self.assertTrue(repetido["texto"].startswith("DTE-REC-03"))

	def test_uno_con_otros_datos_solo_reemplaza_si_la_persona_lo_confirma(self):
		d = self.guardado(dte(resumen={"totalPagar": 5}))
		r = self.subir(dte())
		self.assertEqual((r["situacion"], r["documento"]), ("otros_datos", d.name))
		self.assertEqual(frappe.db.get_value(DT, d.name, "total"), 5)
		contenido = con_firma(dte())
		self.assertEqual(
			recibidos.recibir(EMPRESA, "x.json", contenido, reemplazar=True)["situacion"], "guardado"
		)
		d.reload()
		self.assertEqual((d.total, d.estado), (100, "Con sello"))
		self.assertEqual({a.nombre for a in d.archivos}, {f"{CODIGO}.json", f"{CODIGO}-anterior-1.json"})

	def test_uno_con_sello_no_se_reemplaza_por_otro_sin_sello_ni_por_un_evento(self):
		d = self.guardado(dte())
		sin_sello = dte(resumen={"totalPagar": 5000}, selloRecibido=None)
		evento = invalidacion()
		evento["identificacion"]["codigoGeneracion"] = CODIGO
		for otro in (sin_sello, evento):
			r = recibidos.recibir(EMPRESA, "x.json", con_firma(otro), reemplazar=True)
			self.assertEqual((r["situacion"], r["texto"][:10]), ("rechazado", "DTE-REC-03"))
		d.reload()
		self.assertEqual((d.clase, d.total, d.estado), ("DTE", 100, "Con sello"))

	def test_no_dice_nada_del_que_guardo_otra_empresa(self):
		factura = dte(ident={"tipoDte": "01"}, receptor={})
		self.guardado(factura)
		emisor(EMPRESA_2)
		frappe.db.set_value("Company", EMPRESA_2, "tax_id", NIT_2)
		r = recibidos.recibir(EMPRESA_2, "x.json", con_firma(factura))
		self.assertEqual(r, {"situacion": "rechazado", "texto": reglas.EN_OTRA_EMPRESA, "documento": None})

	def test_dos_personas_suben_el_mismo_a_la_vez(self):
		d, leer, vistas = self.guardado(dte()), frappe.db.get_value, []

		def la_primera_vez_no_esta(dt, filtros=None, *args, **kw):
			if dt == DT and kw.get("for_update") and not vistas:
				vistas.append(1)
				return None
			return leer(dt, filtros, *args, **kw)

		# Sin deshacer de verdad, que borraría también los datos de la prueba.
		with (
			patch.object(frappe.db, "get_value", la_primera_vez_no_esta),
			patch.object(frappe.db, "rollback"),
		):
			r = self.subir(dte())
		self.assertEqual((r["situacion"], r["documento"], len(vistas)), ("ya_estaba", d.name, 1))
		self.assertEqual(frappe.db.count(DT, {"codigo": CODIGO}), 1)

	def test_un_nombre_con_html_no_se_ejecuta(self):
		d = self.guardado(dte(emisor={"nit": NIT_PROVEEDOR, "nombre": "<img src=x onerror=alert(1)>"}))
		self.assertNotIn("onerror", d.emisor_nombre)

	def test_el_pdf_se_une_por_su_nombre(self):
		self.assertEqual(self.subir(PDF, archivo=f"{CODIGO}.pdf")["situacion"], "falta_compra")
		d = self.guardado(dte())
		self.assertTrue(recibidos.para_el_registro(d)["agregar_pdf"])
		d = self.guardado(PDF, archivo=f"factura {CODIGO.lower()}.pdf")
		self.assertEqual(d.descargables, "JSON, PDF")
		self.assertFalse(recibidos.para_el_registro(d)["agregar_pdf"])
		self.assertEqual(self.subir(PDF, archivo=f"{CODIGO}.pdf")["situacion"], "ya_estaba")
		d = self.guardado(pdf("otra"), archivo=f"{CODIGO}.pdf")
		self.assertIn(f"{CODIGO}-anterior-1.pdf", [a.nombre for a in d.archivos])


class TestEventos(CasoDeRecibidos):
	def test_una_invalidacion_con_sello_invalida_su_dte(self):
		d = self.guardado(dte())
		e = self.guardado(invalidacion())
		self.assertEqual((e.relacionado, e.clase), (d.name, "Evento"))
		d.reload()
		self.assertEqual(d.estado, "Invalidado")
		self.assertIn("Leído del archivo que subió", recibidos.para_el_registro(d)["invalidado"])

	def test_el_evento_puede_llegar_antes_que_su_dte(self):
		e = self.guardado(invalidacion())
		self.assertEqual(self.guardado(dte()).estado, "Invalidado")
		self.assertTrue(frappe.db.get_value(DT, e.name, "relacionado"))

	def test_uno_sin_sello_no_invalida_hasta_que_lo_tenga(self):
		d = self.guardado(dte())
		self.guardado(invalidacion(selloRecibido=None))
		self.assertEqual(frappe.db.get_value(DT, d.name, "estado"), "Con sello")
		self.guardado(invalidacion())
		self.assertEqual(frappe.db.get_value(DT, d.name, "estado"), "Invalidado")

	def test_uno_de_otro_emisor_no_cuenta(self):
		self.guardado(invalidacion(nit="06140101901077"))
		self.assertEqual(self.guardado(dte()).estado, "Con sello")
		ajeno = invalidacion(nit="06140101901078")
		ajeno["identificacion"]["codigoGeneracion"] = CODIGO.replace("A", "E")
		self.rechazado("DTE-REC-07", ajeno)


class TestDesdeLaCompra(CasoDeRecibidos):
	def test_llena_lo_vacio_del_borrador_y_enlaza(self):
		inv = self.compra_de(bill_no=None)
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ("dte", "papel"))
		d = self.guardado(dte(), compra=inv.name)
		inv.reload()
		self.assertEqual(
			(inv.dte_documento_recibido, inv.bill_no, str(inv.bill_date), inv.dte_documento_proveedor),
			(d.name, CODIGO, "2027-01-12", "Comprobante de crédito fiscal"),
		)
		self.assertEqual((d.enlazados, d.enlaces[0].documento), (inv.name, inv.name))
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ("agregar_pdf",))
		inv.submit()
		self.assertEqual(self.en_la_compra(inv.name), d.name)

	def con_pdf(self, compra, json_=None, el_pdf=PDF, **kw):
		json_ = json_ or con_firma(dte())
		return recibidos.recibir_con_pdf(compra, ("dte.json", json_), ("factura.pdf", el_pdf), **kw)

	def test_se_suben_el_json_y_el_pdf_juntos(self):
		inv = self.compra_de()
		r = self.con_pdf(inv.name)
		self.assertEqual(
			r, {"situacion": "guardado", "texto": None, "documento": self.en_la_compra(inv.name)}
		)
		self.assertEqual(frappe.db.get_value(DT, r["documento"], "descargables"), "JSON, PDF")
		de_la_compra = recibidos.de_la_compra(inv.name)
		self.assertEqual((de_la_compra["botones"], de_la_compra["documento"]), ((), r["documento"]))

	def test_si_uno_de_los_dos_no_sirve_no_se_guarda_ninguno(self):
		inv, cuantos = self.compra_de(), frappe.db.count(DT)
		for json_, el_pdf, codigo in (
			(None, b"no", "DTE-REC-08"),
			(PDF, PDF, "DTE-REC-01"),
			(PDF, con_firma(dte()), "DTE-REC-08"),
		):
			r = self.con_pdf(inv.name, json_, el_pdf)
			self.assertEqual((r["situacion"], r["texto"][:10]), ("rechazado", codigo))
		self.assertEqual(frappe.db.count(DT), cuantos)

	def test_subirlos_otra_vez_no_repite_y_otro_pdf_conserva_el_anterior(self):
		inv, archivo = self.compra_de(), f"{CODIGO}.pdf"
		nombre = self.con_pdf(inv.name)["documento"]
		self.assertEqual(self.con_pdf(inv.name)["documento"], nombre)
		self.assertEqual([a.nombre for a in frappe.get_doc(DT, nombre).archivos], [f"{CODIGO}.json", archivo])
		self.con_pdf(inv.name, el_pdf=pdf("corregido"))
		bitacora.escribir()
		self.assertEqual(archivos.entregar(nombre, archivo), pdf("corregido"))
		self.assertEqual(archivos.entregar(nombre, f"{CODIGO}-anterior-1.pdf"), PDF)

	def test_el_pdf_de_otra_compra_no_cambia_si_la_persona_no_ha_contestado(self):
		inv, otra = self.compra_de(), self.compra_de()
		nombre = self.con_pdf(inv.name)["documento"]
		self.assertEqual(self.con_pdf(otra.name, el_pdf=pdf("otro"))["situacion"], "preguntar")
		bitacora.escribir()
		self.assertEqual(archivos.entregar(nombre, f"{CODIGO}.pdf"), PDF)

	def test_quien_no_puede_con_la_compra_o_con_su_empresa_no_sube_nada(self):
		emisor(EMPRESA_2)
		usuario(CUENTAS, ["Accounts User"])
		inv, cuantos = self.compra_de(), frappe.db.count(DT)
		frappe.get_doc(
			{"doctype": "User Permission", "user": CUENTAS, "allow": "Company", "for_value": EMPRESA_2}
		).insert()
		with como(CUENTAS):
			self.assertRaises(frappe.PermissionError, self.con_pdf, inv.name)
		inv.submit()
		inv.cancel()
		self.assertRaisesRegex(frappe.ValidationError, "no puede recibir", self.con_pdf, inv.name)
		self.assertEqual(frappe.db.count(DT), cuantos)

	def test_quien_administra_los_dte_agrega_el_pdf_sin_poder_cambiar_la_compra(self):
		usuario(ADMINISTRADOR, ["Administrador DTE"])
		inv = self.compra_de()
		d = self.guardado(dte(), compra=inv.name)
		with como(ADMINISTRADOR):
			r = recibidos.de_la_compra(inv.name)
		self.assertEqual((r["botones"], r["documento"]), ([], d.name))

	def test_desde_la_compra_el_pdf_es_obligatorio(self):
		inv, cuantos = self.compra_de(), frappe.db.count(DT)
		archivo = frappe._dict(filename="dte.json", stream=io.BytesIO(con_firma(dte())))
		with (
			patch.object(frappe.local, "request", frappe._dict(files={"file": archivo}), create=True),
			self.assertRaisesRegex(frappe.ValidationError, "Falta el PDF"),
		):
			recibidos.subir(EMPRESA, compra=inv.name)
		self.assertEqual(frappe.db.count(DT), cuantos)

	def test_el_pdf_espera_a_que_se_acepte_el_reemplazo(self):
		d, inv = self.guardado(dte()), self.compra_de()
		con_otro_total = con_firma(dte(resumen={"totalPagar": 131}))
		self.assertEqual(self.con_pdf(inv.name, con_otro_total)["situacion"], "otros_datos")
		self.assertEqual(frappe.db.get_value(DT, d.name, "descargables"), "JSON")
		self.assertEqual(self.con_pdf(inv.name, con_otro_total, reemplazar=True)["situacion"], "preguntar")
		self.assertEqual(frappe.db.get_value(DT, d.name, ["total", "descargables"]), (131, "JSON, PDF"))

	def test_no_pisa_lo_que_la_persona_escribio(self):
		inv = self.compra_de(bill_no="15", bill_date="2027-01-10")
		self.guardado(dte(), compra=inv.name)
		inv.reload()
		self.assertEqual((inv.bill_no, str(inv.bill_date)), ("15", "2027-01-10"))

	def test_si_no_coinciden_pregunta(self):
		inv = self.compra_de()
		r = self.subir(dte(resumen={"totalPagar": 131}), inv.name)
		self.assertEqual(r["situacion"], "preguntar")
		self.assertIn("por $131.00 y la factura de compra es de $100.00", r["texto"])
		self.assertIsNone(self.en_la_compra(inv.name))
		recibidos.enlazar(r["documento"], inv.name)
		self.assertEqual(self.en_la_compra(inv.name), r["documento"])

	def test_lo_que_llena_un_agente_espera_a_su_aprobador(self):
		inv, d = self.compra_de(), self.guardado(dte())
		with como(agente()):
			recibidos.enlazar(d.name, inv.name)
		self.assertTrue(frappe.db.get_value(COMPRA, inv.name, "bill_no"))
		self.assertTrue(frappe.db.get_value(COMPRA, inv.name, "dte_de_agente"))

	def test_no_se_enlaza_a_la_compra_de_otra_empresa_ni_un_evento(self):
		inv = self.compra_de()
		evento, ajeno = self.guardado(invalidacion()), self.guardado(dte())
		ajeno.db_set("empresa", EMPRESA_2)
		for d in (evento, ajeno):
			with self.assertRaisesRegex(frappe.ValidationError, "no se puede enlazar"):
				recibidos.enlazar(d.name, inv.name)
		self.assertIsNone(self.en_la_compra(inv.name))

	def test_insertar_y_validar_en_un_paso_tambien_enlaza(self):
		d = self.guardado(dte())
		inv = self.compra(self.clavo, ("Asesoría sin tipo", 1, 100), bill_no=CODIGO)
		inv.docstatus = 1
		inv.insert()
		self.assertEqual(self.en_la_compra(inv.name), d.name)

	def test_uno_que_ya_estaba_tambien_se_enlaza(self):
		d, inv = self.guardado(dte()), self.compra_de()
		self.assertEqual(
			self.subir(dte(), inv.name), {"situacion": "guardado", "texto": None, "documento": d.name}
		)
		self.assertEqual(self.en_la_compra(inv.name), d.name)

	def test_uno_que_ya_es_de_otra_compra_se_pregunta(self):
		una, otra = self.compra_de(), self.compra_de()
		d = self.guardado(dte(), compra=una.name)
		self.guardado(dte(), compra=una.name)  # otra vez a la misma: nada que preguntar
		r = self.subir(dte(), otra.name)
		self.assertEqual((r["situacion"], r["texto"]), ("preguntar", reglas.msg_repetido("DTE", una.name)))
		self.assertIsNone(self.en_la_compra(otra.name))
		recibidos.enlazar(d.name, otra.name)
		self.assertEqual(self.en_la_compra(otra.name), d.name)
		frappe.clear_messages()
		self.compra_de(bill_no=CODIGO, supplier=self.proveedor("El Clavo Dos").name)
		self.assertIn("DTE-REC-09", str(frappe.get_message_log()))

	def test_la_compra_de_uno_invalidado_vuelve_a_pedirlo(self):
		inv = self.compra_de()
		self.guardado(dte(), compra=inv.name)
		self.guardado(invalidacion())
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ("dte", "papel"))

	def test_el_codigo_en_la_compra_los_enlaza_solos(self):
		d = self.guardado(dte())
		inv = self.compra_de(bill_no=CODIGO.lower())
		self.assertEqual((inv.dte_documento_recibido, self.en_la_compra(inv.name)), (d.name, d.name))
		# Y al revés: el DTE llega cuando la compra ya lleva su código.
		otra = self.compra_de(bill_no=OTRO)
		d = self.guardado(dte(ident={"codigoGeneracion": OTRO}))
		self.assertEqual(self.en_la_compra(otra.name), d.name)

	def test_al_enlazar_solo_avisa_si_no_coinciden(self):
		self.guardado(dte(resumen={"totalPagar": 131}))
		frappe.clear_messages()
		inv = self.compra_de(bill_no=CODIGO)
		self.assertTrue(self.en_la_compra(inv.name))
		self.assertIn("DTE-REC-06", str(frappe.get_message_log()))

	def test_una_nota_de_remision_no_es_de_una_compra(self):
		inv = self.compra_de()
		r = self.subir(dte(ident={"tipoDte": "04"}), inv.name)
		self.assertEqual(r["situacion"], "guardado")
		self.assertIn("no es el documento de una factura de compra", r["texto"])
		self.assertIsNone(self.en_la_compra(inv.name))

	def test_a_un_sujeto_excluido_no_se_le_pide(self):
		inv = self.compra_de(self.proveedor("Juana", tax_id="01234567-9", dte_sujeto_excluido=1))
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ())

	def test_borrar_el_borrador_deja_libre_su_documento(self):
		inv = self.compra_de()
		d = self.guardado(dte(), compra=inv.name)
		inv.reload()
		inv.delete()
		d.reload()
		self.assertEqual((d.enlaces, d.enlazados), ([], None))


class TestSinDte(CasoDeRecibidos):
	def setUp(self):
		super().setUp()
		self.lumen = self.proveedor("Lumen Software", "Germany", dte_domiciliado=0, tax_id=None)

	def adjuntar(self, inv, contenido=PDF, archivo="factura.pdf", **kw):
		return recibidos.recibir_pdf(inv.name, archivo, contenido, **kw)

	def test_factura_del_exterior(self):
		inv = self.compra_de(self.lumen, bill_no="2027-0154", bill_date="2027-01-12")
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ("exterior",))
		d = frappe.get_doc(DT, self.adjuntar(inv)["documento"])
		self.assertEqual(
			(d.tipo, d.numero, str(d.fecha_emision), d.total, d.estado, d.contraparte, d.moneda),
			("Factura del exterior", "2027-0154", "2027-01-12", 100, "Con PDF", self.lumen.name, "USD"),
		)
		self.assertEqual((d.codigo, d.sello, d.ambiente, d.descargables), (None, None, "", "PDF"))
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ())
		self.assertEqual(self.adjuntar(inv)["situacion"], "rechazado")

	def test_los_datos_siguen_al_borrador_y_quedan_al_validar(self):
		inv = self.compra_de(self.lumen, bill_no=None)
		nombre = self.adjuntar(inv)["documento"]
		self.assertEqual(
			frappe.db.get_value(DT, nombre, ["numero", "fecha_emision"]),
			("Sin número", getdate(inv.posting_date)),
		)
		inv.reload()
		inv.bill_no, inv.bill_date = "77", add_days(inv.posting_date, -40)
		inv.items[0].rate = 200
		inv.save()
		inv.submit()
		self.assertEqual(
			frappe.db.get_value(DT, nombre, ["numero", "fecha_emision", "total"]),
			("77", getdate(inv.bill_date), 200),
		)

	def test_cancelada_corregida_y_devuelta(self):
		inv = self.compra_de(self.lumen, bill_no="77")
		nombre = self.adjuntar(inv)["documento"]
		inv.reload()
		inv.submit()
		inv.cancel()
		self.assertEqual(frappe.db.get_value(DT, nombre, "estado"), "Compra cancelada")
		nueva = frappe.copy_doc(inv)
		nueva.amended_from, nueva.docstatus, nueva.bill_no = inv.name, 0, "78"
		nueva.insert()
		self.assertEqual(
			frappe.db.get_value(DT, nombre, ["estado", "numero", "enlazados"]), ("Con PDF", "78", nueva.name)
		)
		self.assertEqual((self.en_la_compra(nueva.name), self.en_la_compra(inv.name)), (nombre, None))
		nueva.delete()
		self.assertEqual(
			frappe.db.get_value(DT, nombre, ["estado", "enlazados"]), ("Compra cancelada", inv.name)
		)

	def test_solo_un_pdf_y_el_repetido_se_pregunta(self):
		inv, otra = self.compra_de(self.lumen), self.compra_de(self.lumen)
		for otro in (b"PK\x03\x04", b"%PDF-1.7 cortado"):
			r = self.adjuntar(inv, otro)
			self.assertEqual((r["situacion"], r["texto"]), ("rechazado", reglas.msg_no_es_pdf("factura.pdf")))
		self.adjuntar(inv)
		r = self.adjuntar(otra)
		self.assertEqual((r["situacion"], r["texto"]), ("preguntar", reglas.msg_repetido("PDF", inv.name)))
		self.assertEqual(self.adjuntar(otra, confirmado=True)["situacion"], "guardado")
		self.assertTrue(self.en_la_compra(otra.name))

	def test_despues_del_papel_llega_el_dte(self):
		inv = self.compra_de()
		papel = self.adjuntar(inv)["documento"]
		self.assertEqual(frappe.db.get_value(DT, papel, "tipo"), "Documento en papel")
		self.assertEqual(recibidos.de_la_compra(inv.name)["botones"], ("dte",))
		d = self.guardado(dte(), compra=inv.name)
		self.assertEqual(self.en_la_compra(inv.name), d.name)
		self.assertEqual(frappe.db.get_value(DT, papel, "enlazados"), inv.name)

	def test_el_pdf_que_la_compra_ya_tiene(self):
		inv, otra = self.compra_de(self.lumen), self.compra_de(self.lumen)
		f = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "lumen.pdf",
				"attached_to_doctype": COMPRA,
				"attached_to_name": inv.name,
				"is_private": 1,
				"content": PDF,
			}
		).insert()
		self.assertEqual([p.name for p in recibidos.de_la_compra(inv.name)["pdf"]], [f.name])
		self.assertRaises(frappe.PermissionError, recibidos.subir_pdf, otra.name, f.name)
		self.assertEqual(recibidos.subir_pdf(inv.name, f.name)["situacion"], "guardado")


class TestPermisosYConservacion(CasoDeRecibidos):
	def test_una_persona_solo_cambia_los_enlaces(self):
		usuario(CUENTAS, ["Accounts User"])
		inv = self.compra_de()
		nombre = self.guardado(dte()).name
		with como(CUENTAS):
			d = frappe.get_doc(DT, nombre)
			d.update({"total": 1, "sello": None, "estado": "Con PDF", "archivos": []})
			d.append("enlaces", {"documento_tipo": COMPRA, "documento": inv.name})
			d.save()
			self.assertRaises(frappe.PermissionError, frappe.delete_doc, DT, nombre)
			self.assertRaises(
				frappe.PermissionError, frappe.get_doc({"doctype": DT, "empresa": EMPRESA}).insert
			)
		d = frappe.get_doc(DT, nombre)
		self.assertEqual((d.total, d.sello, d.estado, len(d.archivos)), (100, SELLO, "Con sello", 1))
		self.assertEqual(self.en_la_compra(inv.name), nombre)
		d.enlaces = []
		d.save()
		self.assertIsNone(self.en_la_compra(inv.name))
		self.assertRaises(frappe.PermissionError, frappe.delete_doc, DT, nombre)

	def test_solo_se_enlaza_a_lo_que_le_toca(self):
		d = self.guardado(dte())
		d.append("enlaces", {"documento_tipo": "Sales Invoice", "documento": "X"})
		self.assertRaises(frappe.ValidationError, d.save)
		d.reload()
		inv = self.compra_de()
		frappe.db.set_value(COMPRA, inv.name, "company", EMPRESA_2)
		d.append("enlaces", {"documento_tipo": COMPRA, "documento": inv.name})
		self.assertRaises(frappe.ValidationError, d.save)

	def test_un_cajero_no_entra(self):
		usuario(CAJERO, ["Sales User"])
		inv, d = self.compra_de(), self.guardado(dte())
		with como(CAJERO):
			self.assertEqual(recibidos.empresas(), [])
			for prohibido in (
				lambda: self.subir(dte()),
				lambda: recibidos.recibir_pdf(inv.name, "x.pdf", PDF),
				lambda: recibidos.enlazar(d.name, inv.name),
				lambda: recibidos.agregar_pdf(d.name),
				lambda: recibidos.de_la_compra(inv.name)["botones"][0],
				lambda: frappe.get_list(DT),
				lambda: archivos.descargar(d.name, f"{CODIGO}.json"),
			):
				self.assertRaises((frappe.PermissionError, IndexError), prohibido)

	def test_nadie_borra_ni_baja_por_fuera_el_archivo(self):
		d = self.guardado(dte())
		f = frappe.get_doc("File", {"attached_to_name": d.name})
		self.assertRaises(frappe.PermissionError, f.delete)
		with patch.object(frappe.local, "request", frappe._dict(path=f.file_url), create=True):
			self.assertRaises(frappe.PermissionError, archivos.bloquear_descarga_directa)

	def test_la_copia_externa_va_en_su_carpeta_y_el_hash_en_la_bitacora(self):
		d = self.guardado(dte())
		inv = self.compra_de(bill_date="2026-02-03")
		papel = recibidos.recibir_pdf(inv.name, "recibo.pdf", PDF)["documento"]
		for nombre, archivo, clave in (
			(d.name, f"{CODIGO}.json", f"{NIT}/00/recibidos/2027/01/{CODIGO}.json"),
			(papel, f"{papel}.pdf", f"{NIT}/recibidos-sin-dte/2026/02/{papel}.pdf"),
		):
			self.assertEqual(conservacion.clave_de(NIT, nombre, archivo), clave)
		bitacora.escribir()
		self.assertEqual(archivos.hash_en_bitacora(papel, f"{papel}.pdf"), archivos.sha256(PDF))

	def test_un_numero_que_se_repite_tras_restaurar_no_pisa_el_pdf_anterior(self):
		with s3() as cliente:
			inv = self.compra_de(bill_date="2026-02-03")
			papel = recibidos.recibir_pdf(inv.name, "recibo.pdf", PDF)["documento"]
			clave = conservacion.clave_de(NIT, papel, f"{papel}.pdf")
			cliente.put_object(Bucket="dte-prueba", Key=clave, Body=b"el de antes del dano")
			with patch.object(frappe.db, "commit"):  # lo que esta clase crea se deshace al final
				conservacion.copiar(papel)
			filtro = {"parent": papel, "nombre": f"{papel}.pdf"}
			self.assertEqual(
				frappe.db.get_value("DTE Archivo", filtro, ["copia", "clave"]),
				("Copiado", clave.replace(".pdf", "-2.pdf")),
			)
			anterior = cliente.get_object(Bucket="dte-prueba", Key=clave)["Body"].read()
			self.assertEqual(anterior, b"el de antes del dano")
