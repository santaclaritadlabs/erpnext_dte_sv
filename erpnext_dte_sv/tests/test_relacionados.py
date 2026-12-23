"""ESP-013: la factura relaciona las notas de remisión de sus entregas y la nota, las facturas de su entrega. El MH se simula:
ninguna prueba sale a la red."""

import datetime
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_delivery_note
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from frappe.utils import add_days, add_to_date

from erpnext_dte_sv import (
	conexion,
	conservacion,
	contingencia,
	emision,
	entrega,
	regularizacion,
	relacionados,
)
from erpnext_dte_sv.tests.simulador_mh import codigo_de, mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	DN,
	EMPRESA,
	PruebaExportacion,
	PruebaRemision,
	administrador_dte,
	avisos,
)


def dte(doc, campo="estado"):
	return frappe.db.get_value("DTE", doc.dte, campo)


class PruebaRelacionados(PruebaRemision):
	def facturar(self, *entregas, **kw):
		si = None
		for dn in entregas:
			si = make_sales_invoice(dn.name, si)
		si.update({"customer_address": self.direccion.name, "dte_tipo_dte": "03", **kw})
		si.due_date = add_days(si.posting_date, 30)
		return si

	def aviso(self, si):
		return relacionados.aviso_al_validar(frappe.as_json(si.as_dict()))


class TestFacturaDeEntregas(PruebaRelacionados):
	def test_relaciona_las_notas_y_espera_su_sello(self):
		with mh(sin_esperas=True) as simulador:
			una, otra = self.sellada(qty=10), self.validar(self.entrega(qty=5))
			si = self.facturar(una, otra)
			self.assertIsNone(self.aviso(si))
			si = self.validar(si)
			emision.emitir(si.dte)
			si.reload()
			self.assertEqual(
				(si.dte_estado, si.dte_situacion),
				("Pendiente", "Esperando el sello de la nota de remisión. Saldrá sola."),
			)
			simulador.cola.clear()
			emision.emitir(otra.dte)
			self.assertIn(si.dte, str(simulador.cola))  # el sello de la nota la pone en la cola
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
		self.assertEqual(dte(si), "Procesado")
		d = self.json_de(si)
		self.assertEqual([x["numeroDocumento"] for x in d["cuerpoDocumento"]], [una.dte, otra.dte])
		self.assertEqual(
			[(x["tipoDocumento"], x["numeroDocumento"]) for x in d["documentoRelacionado"]],
			[("04", una.dte), ("04", otra.dte)],
		)
		self.assertTrue(conservacion.leer(si.dte, f"{si.dte}.pdf").startswith(b"%PDF"))
		self.assertFalse(self.comentarios(si))

	def comentarios(self, si):
		return " ".join(
			frappe.get_all(
				"Comment",
				{"reference_doctype": si.doctype, "reference_name": si.name, "comment_type": "Comment"},
				pluck="content",
			)
		)

	def test_una_entrega_sin_nota_solo_advierte(self):
		"""Una entrega de antes de instalar el conector."""
		with mh():
			dn = self.sellada()
			dn.db_set("dte", None)
			si = self.facturar(dn)
			texto = "Esta entrega no tiene una nota de remisión vigente. La factura saldrá sin relacionar ninguna."
			self.assertEqual(self.aviso(si), texto)
			si = self.validar(si)
			emision.emitir(si.dte)
		self.assertIsNone(self.json_de(si)["documentoRelacionado"])
		self.assertIn(texto, self.comentarios(si))

	def test_fuera_de_plazo_advierte_y_relaciona(self):
		with mh():
			dn = self.sellada()
			frappe.db.set_value("DTE", dn.dte, "fecha_emision", add_days(dn.posting_date, -70))
			si = self.facturar(dn)
			self.assertIn(f"DTE-NRE-03: Venció el plazo para facturar {dn.name} (hasta el ", self.aviso(si))
			si = self.validar(si)
			emision.emitir(si.dte)
		self.assertEqual(self.json_de(si)["documentoRelacionado"][0]["numeroDocumento"], dn.dte)
		self.assertIn("DTE-NRE-03", self.comentarios(si))

	def test_el_mh_rechaza_la_nota(self):
		with mh() as simulador:
			dn = self.validar(self.entrega())
			si = self.validar(self.facturar(dn))
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			emision.emitir(dn.dte)
			emision.emitir(si.dte)
			self.assertEqual((dte(si), dte(si, "motivo_espera")), ("Pendiente", "DTE-NRE-08"))
			self.assertTrue(avisos("DTE-NRE-08"))
			si.reload()
			si.cancel()
			frappe.db.commit()
			self.assertEqual(dte(si), "Descartado")
			self.assertIn(
				f"DTE-NRE-08: El DTE de la entrega {dn.name} quedó Rechazado",
				self.error_al_validar(self.facturar(dn)),
			)

	def test_en_contingencia_va_en_un_lote_posterior_al_de_su_nota(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			dn = self.validar(self.entrega())
			self.caer(falso, dn)
			si = self.validar(self.facturar(dn))
			emision.emitir(si.dte)
			self.assertEqual(dte(si), "Contingencia")
			nombre = dte(dn, "contingencia")
			falso.caido = False
			contingencia.revisar()
			lotes = []
			for _ in range(3):
				regularizacion.regularizar(nombre)
				lotes.append({codigo_de(d) for d in falso.ultimo_lote["documentos"]})
				frappe.db.set_value(
					"Lote DTE", {"contingencia": nombre}, "proxima_consulta", add_to_date(None, minutes=-1)
				)
				frappe.db.commit()
			regularizacion.regularizar(nombre)
		self.assertEqual((lotes[0], lotes[-1]), ({dn.dte}, {si.dte}))
		self.assertEqual((dte(dn), dte(si)), ("Procesado", "Procesado"))

	def test_aviso_de_entregas_sin_factura(self):
		administrador_dte()
		with mh():
			dn, facturada = self.sellada(qty=2), self.sellada(qty=3)
			muestra = self.entrega(qty=1)
			muestra.dte_titulo_bienes = "05"
			muestra = self.validar(muestra)
			emision.emitir(muestra.dte)
			self.validar(self.facturar(facturada))
		mes = datetime.date(2027, 3, 31)
		for d in (dn, facturada, muestra):
			d.db_set("posting_date", "2027-03-05")
		for dia, avisa in ((mes, False), (datetime.date(2027, 4, 1), True)):
			with patch.object(
				relacionados, "ahora_sv", return_value=datetime.datetime.combine(dia, datetime.time(6))
			):
				relacionados.avisar_sin_factura()
			self.assertEqual("admin.dte@example.com" in avisos("DTE-NRE-06"), avisa)
		texto = frappe.get_all(
			"Notification Log", {"subject": ["like", "%DTE-NRE-06%"]}, pluck="email_content"
		)[0]
		self.assertIn(f"facturadas por completo: {dn.name}. Factúralas a más tardar el 05/04/2027.", texto)


class TestEntregaDeUnaFactura(PruebaRelacionados):
	def entregar(self, *facturas):
		dn = None
		for si in facturas:
			dn = make_delivery_note(si.name, dn)
		dn.shipping_address_name = self.direccion.name
		return dn

	def test_relaciona_la_factura_y_espera_su_sello(self):
		with mh(sin_esperas=True):
			si = self.validar(self.borrador(currency="USD"))
			dn = self.validar(self.entregar(si))
			emision.emitir(dn.dte)
			dn.reload()
			self.assertEqual(dn.dte_situacion, "Esperando el sello de la factura. Saldrá sola.")
			emision.emitir(si.dte)
			emision.emitir(dn.dte)
		d = self.json_de(dn)
		self.assertEqual(
			[(x["tipoDocumento"], x["numeroDocumento"]) for x in d["documentoRelacionado"]], [("03", si.dte)]
		)
		self.assertEqual(d["cuerpoDocumento"][0]["numeroDocumento"], si.dte)

	def test_facturas_de_tipos_distintos(self):
		ccf = self.validar(self.borrador(currency="USD"))
		fe = self.borrador(currency="USD")
		fe.dte_tipo_dte = "01"
		fe = self.validar(fe)
		self.assertIn(
			"DTE-NRE-04: Esta entrega junta líneas de facturas de tipos distintos",
			self.error_al_validar(self.entregar(ccf, fe)),
		)


class TestExportacionDeEntregas(PruebaExportacion, PruebaRelacionados):
	def test_la_exportacion_relaciona_sus_notas(self):
		datos = {"dte_actividad_economica": "10005", "customer_primary_address": self.direccion.name}
		frappe.db.set_value("Customer", CLIENTE, datos)
		self.addCleanup(frappe.db.set_value, "Customer", CLIENTE, "customer_primary_address", None)
		with mh():
			entregas = []
			for _ in range(2):
				dn = self.entrega()
				dn.taxes = []  # una exportación no lleva IVA
				dn = self.validar(dn)
				emision.emitir(dn.dte)
				entregas.append(dn)
			si = self.facturar(
				*entregas,
				dte_tipo_dte="11",
				dte_recinto_fiscal="02",
				dte_regimen="1000.000",
				incoterm="FOB",
			)
			si = self.validar(si)
			emision.emitir(si.dte)
		self.assertEqual((dte(entregas[0]), dte(si)), ("Procesado", "Procesado"))
		d = self.json_de(si)
		self.assertEqual({x["numeroDocumento"] for x in d["documentoRelacionado"]}, {e.dte for e in entregas})
		self.assertEqual(frappe.db.get_value(DN, entregas[0].name, "grand_total"), 360)
