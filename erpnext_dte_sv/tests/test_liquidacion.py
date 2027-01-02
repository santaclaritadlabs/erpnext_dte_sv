"""ESP-014: la liquidación a un mandante, de punta a punta: qué documentos trae, el comprobante de liquidación, su espera cuando el
MH no responde, su invalidación, la factura de la comisión y los avisos. El MH se simula."""

import datetime
import json
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_months

from erpnext_dte_sv import (
	archivos,
	bitacora,
	contingencia,
	emision,
	entrega,
	eventos,
	impresion,
	invalidacion,
	invalidacion_envio,
	liquidacion,
)
from erpnext_dte_sv.reglas import cle, factura
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas.configuracion import LIQUIDACION, LIQUIDACION_A_MANDANTE
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	HABITACION,
	LIBRO,
	MANDANTE,
	SI,
	SOLICITUD,
	PruebaHotel,
	PruebaMandante,
	administrador_dte,
	avisos,
)


class PruebaLiquidacion(PruebaMandante):
	def factura_sellada(self, **kw):
		"""Un libro de USD 113.00 con IVA: 100.00 más 13.00."""
		return self.emitida(self.validada(item_code=LIBRO, rate=113, **kw))

	def credito_sellado(self):
		"""Diez libros de USD 20.00 más IVA."""
		return self.emitida(self.validar(self.borrador(item_code=LIBRO)))

	def emitida(self, doc):
		emision.emitir(doc.dte)
		doc.reload()
		self.assertEqual(doc.dte_estado, "Procesado")
		return doc

	def nueva(self, **kw):
		return frappe.get_doc(
			{"doctype": LIQUIDACION_A_MANDANTE, "company": EMPRESA, "customer": MANDANTE, **kw}
		)

	def liquidar(self, **kw):
		doc = self.nueva(**kw)
		self.assertIsNone(doc.traer_documentos())
		return self.validar(doc)

	def comision(self, liquidada, customer=MANDANTE):
		"""El crédito fiscal con que se le cobra la comisión al mandante."""
		ccf = self.borrador(customer=customer)
		direccion = self.direccion_del_mandante if customer == MANDANTE else self.direccion
		ccf.update({"customer_address": direccion.name, "dte_liquidacion": liquidada.name})
		return self.validar(ccf)

	def invalidar(self, doc, motivo="2"):
		r = invalidacion.invalidar(doc.dte, json.dumps({**SOLICITUD, "motivo": motivo}))
		frappe.db.commit()
		invalidacion_envio.transmitir(r["evento"])
		self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Invalidado")
		return r

	def firmado(self, nombre):
		return json.loads(archivos.contenido_firmado(archivos.leer(nombre, f"{nombre}.jws").decode()))


class TestLiquidacion(PruebaLiquidacion):
	def test_la_que_se_registra_otra_vez_se_une_a_su_dte(self):
		with mh():
			self.factura_sellada()
			doc = self.emitida(self.liquidar())
		self.registrar_otra_vez(doc)

	def test_de_punta_a_punta(self):
		"""Una factura, un crédito fiscal y su nota por cinco libros; la venta propia no entra."""
		with mh() as falso:
			fe, ccf = self.factura_sellada(), self.credito_sellado()
			self.emitida(self.validada())
			nota = make_sales_return(ccf.name)
			nota.items[0].qty = -5
			nota = self.emitida(self.validar(nota))
			doc = self.nueva(observaciones="Ventas del mes")
			self.assertIsNone(doc.traer_documentos())
			self.assertEqual([f.dte for f in doc.documentos], [fe.dte, ccf.dte, nota.dte])
			doc = self.validar(doc)
			self.emitida(doc)
			entrega.generar_y_entregar(doc.dte)
		self.assertEqual(
			[(f.tipo, f.gravadas, f.iva, f.tributos, f.invalidado) for f in doc.documentos],
			[
				("Factura", 100, 13, "20", 0),
				("Comprobante de crédito fiscal", 200, 26, "20", 0),
				("Nota de crédito", -100, -13, "20", 0),
			],
		)
		self.assertEqual((doc.total_gravadas, doc.total_iva, doc.total), (200, 26, 226))
		enviado = self.firmado(doc.dte)
		self.assertEqual(
			(enviado["identificacion"]["tipoDte"], enviado["identificacion"]["version"]), ("08", 2)
		)
		self.assertEqual(
			(enviado["receptor"]["numDocumento"], enviado["receptor"]["nombre"]), ("06140101901015", MANDANTE)
		)
		self.assertEqual([i["ventaGravada"] for i in enviado["cuerpoDocumento"]], [100, 200, -100])
		self.assertEqual(
			(enviado["resumen"]["total"], enviado["resumen"]["observaciones"]), (226, "Ventas del mes")
		)
		dte = frappe.get_doc("DTE", doc.dte)
		self.assertEqual((dte.estado, dte.tipo_dte, dte.documento), ("Procesado", LIQUIDACION, doc.name))
		self.assertEqual(dte.total_pagar, 226)
		self.assertTrue(archivos.leer(doc.dte, f"{doc.dte}.pdf").startswith(b"%PDF"))
		self.assertIn(doc.dte, falso.sellados)

	def test_cada_documento_se_liquida_una_vez(self):
		with mh():
			self.factura_sellada()
			self.liquidar()
			self.validada(item_code=LIBRO)  # todavía sin sello
			vieja = self.factura_sellada()
			frappe.db.set_value("DTE", vieja.dte, "fecha_emision", add_months(vieja.posting_date, -1))
			doc = self.nueva()
			self.assertEqual(doc.traer_documentos(), cle.NADA_POR_LIQUIDAR)
			self.assertEqual(doc.documentos, [])
			with self.assertRaises(frappe.ValidationError) as cm:
				doc.insert().submit()
			self.assertIn(cle.SIN_DOCUMENTOS, str(cm.exception))

	def test_dos_borradores_con_el_mismo_documento(self):
		"""El segundo no se valida, y lo que se escriba por la API en una fila no cuenta."""
		with mh():
			fe = self.factura_sellada()
			primera, segunda = (
				self.nueva(documentos=[{"dte": fe.dte, "gravadas": 9999, "tipo": "Otro"}]).insert()
				for _ in range(2)
			)
			self.assertEqual((primera.documentos[0].gravadas, primera.documentos[0].tipo), (100, "Factura"))
			primera.submit()
			with self.assertRaises(frappe.ValidationError) as cm:
				segunda.submit()
			self.assertIn(
				f"DTE-CLE-01: El documento {fe.dte} ya está en la liquidación {primera.name}",
				str(cm.exception),
			)

	def test_una_venta_propia_no_se_liquida(self):
		with mh():
			propia = self.emitida(self.validada())
			with self.assertRaises(frappe.ValidationError) as cm:
				self.nueva(documentos=[{"dte": propia.dte}]).insert()
			self.assertIn("DTE-CLE-01", str(cm.exception))

	def test_mas_documentos_que_el_maximo(self):
		with mh(), patch.object(cle, "MAXIMO", 1):
			fe, otra = self.factura_sellada(), self.factura_sellada()
			doc = self.nueva()
			self.assertIn("DTE-CLE-02: Hay 2 renglones por liquidar", doc.traer_documentos())
			self.assertEqual([f.dte for f in doc.documentos], [fe.dte])
			self.validar(doc)
			siguiente = self.nueva()
			self.assertIsNone(siguiente.traer_documentos())
			self.assertEqual([f.dte for f in siguiente.documentos], [otra.dte])

	def test_lo_invalidado_despues_de_liquidar_resta_en_la_siguiente(self):
		with mh(sin_esperas=True):
			fe = self.factura_sellada()
			self.emitida(self.liquidar())
			self.invalidar(fe)
			doc = self.nueva()
			self.assertIsNone(doc.traer_documentos())
			self.assertEqual([(f.dte, f.gravadas, f.invalidado) for f in doc.documentos], [(fe.dte, -100, 1)])
			administrador_dte()
			doc.insert()
			with self.assertRaises(frappe.ValidationError) as cm:
				doc.submit()
			self.assertIn(
				f"DTE-CLE-05: La liquidación de {MANDANTE} quedaría en USD -113.00", str(cm.exception)
			)
			frappe.db.rollback()
			self.assertTrue(avisos("DTE-CLE-05"))
			ccf = self.credito_sellado()
			doc = self.emitida(self.liquidar())
			self.assertEqual([f.dte for f in doc.documentos], [fe.dte, ccf.dte])
			self.assertEqual(
				self.firmado(doc.dte)["cuerpoDocumento"][0]["observaciones"], "DOCUMENTO INVALIDADO"
			)
			entrega.generar_y_entregar(doc.dte)
			self.assertEqual(self.nueva().traer_documentos(), cle.NADA_POR_LIQUIDAR)

	def test_lo_invalidado_antes_de_liquidar_va_en_dos_renglones(self):
		"""En el mismo mes: activo y con el signo contrario, que suman cero. El evento de otro mes no lo trae."""
		with mh(sin_esperas=True):
			fe = self.factura_sellada()
			evento = self.invalidar(fe)["evento"]
			con_uno = self.nueva(documentos=[{"dte": fe.dte}])
			with self.assertRaises(frappe.ValidationError) as cm:
				con_uno.insert()
			self.assertIn("va en dos renglones", str(cm.exception))
			doc = self.emitida(self.liquidar())
			self.assertEqual(
				[(f.dte, f.gravadas, f.iva, f.invalidado) for f in doc.documentos],
				[(fe.dte, 100, 13, 0), (fe.dte, -100, -13, 1)],
			)
			self.assertEqual((doc.total, doc.total_iva), (0, 0))
			self.assertEqual(
				[i["observaciones"] for i in self.firmado(doc.dte)["cuerpoDocumento"]],
				[None, "DOCUMENTO INVALIDADO"],
			)
			self.assertEqual(self.nueva().traer_documentos(), cle.NADA_POR_LIQUIDAR)
			self.invalidar(doc)
			self.assertIsNone(self.nueva().traer_documentos())
			for nombre in (fe.dte, evento):
				frappe.db.set_value("DTE", nombre, "fecha_emision", add_months(fe.posting_date, -1))
			self.assertEqual(self.nueva().traer_documentos(), cle.NADA_POR_LIQUIDAR)

	def test_si_el_mh_no_responde_espera_en_la_cola(self):
		"""El comprobante no admite contingencia: ni la abre ni entra en ella."""
		with mh(sin_esperas=True) as falso:
			self.factura_sellada()
			doc = self.liquidar()
			self.caer(falso, doc)
			dte = frappe.get_doc("DTE", doc.dte)
			self.assertEqual(dte.estado, "Transmitiendo")
			self.assertIn(rc.SIN_CONTINGENCIA, dte.situacion)
			self.assertFalse(frappe.db.count("Contingencia DTE"))
			contingencia.reintentar(doc.dte)
			self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Transmitiendo")
			falso.caido = False
			contingencia.reintentar(doc.dte)
		self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Procesado")

	def test_lo_que_se_revisa_al_validar(self):
		with mh():
			self.factura_sellada()
			doc = self.nueva()
			doc.traer_documentos()
			doc.insert()
			frappe.db.set_value("Customer", MANDANTE, "dte_nrc", None)
			with self.assertRaises(frappe.ValidationError) as cm:
				doc.submit()
			self.assertIn("DTE-TER-02: Esta liquidación es por cuenta de", str(cm.exception))
			with self.assertRaises(frappe.ValidationError) as cm:
				self.nueva(customer=CLIENTE).insert()
			self.assertIn(CLIENTE, str(cm.exception))
			frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "tipo_documento": LIQUIDACION})
			with self.assertRaises(frappe.ValidationError):
				self.nueva().insert()

	def test_no_se_cancela_con_sello(self):
		with mh():
			self.factura_sellada()
			doc = self.emitida(self.liquidar())
			with self.assertRaises(frappe.ValidationError) as cm:
				doc.cancel()
		self.assertIn("DTE-ORIGEN-02: Esta liquidación tiene un DTE con sello del MH", str(cm.exception))

	def test_solo_aparece_si_alguna_empresa_emite_el_comprobante(self):
		def en_el_menu():
			boot = frappe._dict(
				user=frappe._dict(can_read=[LIQUIDACION_A_MANDANTE, SI], name="x"), module_sidebars={}
			)
			eventos.menu(boot)
			return boot.user.can_read

		self.assertEqual(en_el_menu(), [LIQUIDACION_A_MANDANTE, SI])
		self.assertEqual(eventos.empresas_que_emiten(LIQUIDACION_A_MANDANTE), [EMPRESA])
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "tipo_documento": LIQUIDACION})
		self.assertEqual(en_el_menu(), [SI])
		self.assertEqual(eventos.empresas_que_emiten(LIQUIDACION_A_MANDANTE), [])

	def test_formato_del_mh(self):
		filas = {grupo: dict(items) for grupo, items in impresion.valores(EMPRESA)}
		self.assertIn("hasta 500", filas["Liquidación a mandantes"]["Documentos por comprobante"])
		self.assertEqual(
			filas["Documento de origen"]["08 · comprobantes de liquidación"], "liquidación a mandante"
		)


class TestInvalidarUnaLiquidacion(PruebaLiquidacion):
	def test_libera_los_documentos_y_deja_una_copia(self):
		with mh(sin_esperas=True):
			fe = self.factura_sellada()
			doc = self.emitida(self.liquidar(observaciones="Con un error"))
			comision = self.emitida(self.comision(doc))
			cuadro = invalidacion.datos_del_cuadro(doc.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2"])
			self.assertIsNone(cuadro["advertencia"])
			r = self.invalidar(doc, motivo="1")
			copia = frappe.get_doc(LIQUIDACION_A_MANDANTE, r["borrador"])
			self.assertIn(f"Se creó el borrador {copia.name}", r["aviso"])
			self.assertEqual(
				(copia.docstatus, copia.observaciones, copia.documentos, copia.dte),
				(0, "Con un error", [], None),
			)
			doc.reload()
			self.assertEqual((doc.docstatus, doc.dte_estado), (2, "Invalidado"))
			comision.reload()
			self.assertEqual((comision.docstatus, comision.dte_estado), (1, "Procesado"))
			self.assertIsNone(copia.traer_documentos())
			self.assertEqual([f.dte for f in copia.documentos], [fe.dte])
			copia.submit()
			frappe.db.commit()
			copia.reload()
			self.emitida(copia)

	def test_al_descartar_se_borra_la_copia(self):
		with mh(sin_esperas=True):
			self.factura_sellada()
			doc = self.emitida(self.liquidar())
			r = invalidacion.invalidar(doc.dte, json.dumps({**SOLICITUD, "motivo": "1"}))
			frappe.db.commit()
			self.assertIn(r["borrador"], invalidacion.confirmar_descarte(r["evento"]))
			invalidacion.descartar(r["evento"])
		self.assertFalse(frappe.db.exists(LIQUIDACION_A_MANDANTE, r["borrador"]))
		doc.reload()
		self.assertEqual((doc.docstatus, doc.dte_estado), (1, "Procesado"))

	def test_primero_se_invalida_la_que_resta(self):
		"""Si no, al mandante le quedaría solo el renglón que resta."""
		with mh(sin_esperas=True):
			fe = self.factura_sellada()
			primera = self.emitida(self.liquidar())
			self.invalidar(fe)
			self.credito_sellado()
			segunda = self.emitida(self.liquidar())
			error = invalidacion.por_que_no(primera.dte, "Administrator")
			self.assertIn(f"La liquidación {segunda.name} ya informa como invalidado", error)
			self.assertIsNone(invalidacion.por_que_no(segunda.dte, "Administrator"))
			self.invalidar(segunda)
			invalidacion.invalidar(primera.dte, json.dumps(SOLICITUD))  # en curso: todavía sin sello
			with self.assertRaises(frappe.ValidationError) as cm:
				self.nueva(documentos=[{"dte": fe.dte}]).insert()
			self.assertIn("que tiene una invalidación en curso", str(cm.exception))

	def test_aviso_al_invalidar_un_documento_de_un_mes_cerrado(self):
		administrador_dte()
		with mh(sin_esperas=True):
			ccf = self.credito_sellado()
			self.emitida(self.liquidar())
			self.assertIsNone(invalidacion.datos_del_cuadro(ccf.dte)["advertencia"])
			frappe.db.set_value("DTE", ccf.dte, "fecha_emision", add_months(ccf.posting_date, -1))
			self.assertIn("DTE-CLE-06", invalidacion.datos_del_cuadro(ccf.dte)["advertencia"])
			invalidacion.invalidar(ccf.dte, json.dumps(SOLICITUD))
		self.assertTrue(avisos("DTE-CLE-06"))


class TestFinDeMes(PruebaLiquidacion):
	"""El mes pasado se puede liquidar: la fecha del plazo la decide reglas/cle, que tiene sus pruebas."""

	def setUp(self):
		super().setUp()
		self.fin = bitacora.ahora_sv().date().replace(day=1) - datetime.timedelta(days=1)
		self.enterContext(patch.object(cle, "fecha_atrasada", return_value=self.fin))

	def del_mes_pasado(self):
		fe = self.factura_sellada()
		frappe.db.set_value("DTE", fe.dte, "fecha_emision", self.fin)
		return fe

	def test_lo_que_se_sello_despues_de_fin_de_mes(self):
		with mh() as falso:
			self.assertFalse(liquidacion.ofrece_el_mes_anterior(EMPRESA, MANDANTE))
			fe = self.del_mes_pasado()
			self.assertTrue(liquidacion.ofrece_el_mes_anterior(EMPRESA, MANDANTE))
			self.assertEqual(self.nueva().traer_documentos(), cle.NADA_POR_LIQUIDAR)
			doc = self.liquidar(mes_anterior=1)
			self.assertEqual((doc.posting_date, [f.dte for f in doc.documentos]), (self.fin, [fe.dte]))
			emision.revisar_pendientes()
			self.assertNotEqual(
				frappe.db.get_value("DTE", doc.dte, "motivo_espera"), factura.FUERA_DE_TOLERANCIA
			)
			self.emitida(doc)
			self.assertFalse(liquidacion.ofrece_el_mes_anterior(EMPRESA, MANDANTE))
		self.assertEqual(self.firmado(doc.dte)["identificacion"]["fecEmi"], str(self.fin))
		self.assertIn(doc.dte, falso.sellados)

	def test_el_mh_rechaza_esa_fecha(self):
		administrador_dte()
		with mh() as falso:
			self.del_mes_pasado()
			doc = self.liquidar(mes_anterior=1)
			falso.rechazar_recepcion("018", "FECHA NO VÁLIDA")
			emision.emitir(doc.dte)
		self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Rechazado")
		self.assertTrue(avisos("DTE-CLE-06"))

	def test_invalidada_despues_de_su_mes(self):
		"""Si el mes todavía se puede liquidar, la copia lleva su fecha; si no, no hay copia y el cuadro lo advierte."""
		with mh(sin_esperas=True):
			fe = self.del_mes_pasado()
			doc = self.emitida(self.liquidar(mes_anterior=1))
			self.assertIsNone(invalidacion.datos_del_cuadro(doc.dte)["advertencia"])
			with patch.object(cle, "fecha_atrasada", return_value=None):
				self.assertIn("DTE-CLE-06", invalidacion.datos_del_cuadro(doc.dte)["advertencia"])
				self.assertIsNone(liquidacion.copia_para_corregir(doc.name))
			copia = frappe.get_doc(LIQUIDACION_A_MANDANTE, self.invalidar(doc, motivo="1")["borrador"])
			self.assertEqual((copia.mes_anterior, copia.posting_date), (1, self.fin))
			self.assertIsNone(copia.traer_documentos())
			self.assertEqual([f.dte for f in copia.documentos], [fe.dte])

	def test_despues_del_plazo(self):
		administrador_dte()
		with mh():
			self.del_mes_pasado()
			doc = self.nueva(mes_anterior=1)
			with patch.object(cle, "fecha_atrasada", return_value=None):
				self.assertFalse(liquidacion.ofrece_el_mes_anterior(EMPRESA, MANDANTE))
				with self.assertRaises(frappe.ValidationError) as cm:
					doc.insert()
				self.assertIn("DTE-CLE-03: Ya no se puede liquidar", str(cm.exception))
			with patch.object(cle, "mes_que_vencio", return_value=self.fin):
				liquidacion.avisar_lo_que_falta()
		self.assertTrue(avisos(f"[DTE-CLE-06] Falta liquidar a {MANDANTE}"))


class TestFacturaDeLaComision(PruebaLiquidacion):
	def test_relaciona_la_liquidacion(self):
		with mh():
			self.factura_sellada()
			doc = self.emitida(self.liquidar())
			ccf = self.emitida(self.comision(doc))
			entrega.generar_y_entregar(ccf.dte)
		enviado = self.firmado(ccf.dte)
		self.assertEqual(
			enviado["documentoRelacionado"],
			[
				{
					"tipoDocumento": "08",
					"tipoGeneracion": 2,
					"numeroDocumento": doc.dte,
					"fechaEmision": str(doc.posting_date),
				}
			],
		)
		self.assertEqual({i["numeroDocumento"] for i in enviado["cuerpoDocumento"]}, {doc.dte})

	def test_solo_una_con_sello_y_del_mismo_cliente(self):
		with mh():
			self.factura_sellada()
			doc = self.liquidar()
			texto = f"La liquidación {doc.name} no se puede relacionar con esta factura"
			with self.assertRaises(frappe.ValidationError) as cm:
				self.comision(doc)
			self.assertIn(texto, str(cm.exception))
			frappe.db.rollback()
			self.emitida(doc)
			with self.assertRaises(frappe.ValidationError) as cm:
				self.comision(doc, customer=CLIENTE)
			self.assertIn(texto, str(cm.exception))


class TestAvisoDeLoQueFalta(PruebaLiquidacion):
	def test_un_aviso_por_mandante(self):
		administrador_dte()
		with mh():
			self.factura_sellada()
			self.credito_sellado()
			with patch.object(cle, "toca_avisar", return_value=False):
				liquidacion.avisar_lo_que_falta()
			self.assertFalse(avisos("DTE-CLE-04"))
			with patch.object(cle, "toca_avisar", return_value=True):
				liquidacion.avisar_lo_que_falta()
			self.assertTrue(avisos(f"Falta liquidar a {MANDANTE}"))
			frappe.db.delete("Notification Log", {"type": "Alert"})
			self.liquidar()
			with patch.object(cle, "toca_avisar", return_value=True):
				liquidacion.avisar_lo_que_falta()
			self.assertFalse(avisos("DTE-CLE-04"))


class TestAgenciaQueVendeAlojamiento(PruebaHotel, PruebaLiquidacion):
	def test_el_turismo_se_liquida_al_hotel(self):
		"""Una noche de USD 100.00 en una factura y otra en un crédito fiscal, que después se devuelve."""
		frappe.db.set_value("Item", HABITACION, "dte_mandante", MANDANTE)
		with mh():
			ventas = []
			for tipo in ("01", "03"):
				si = self.estadia(tipo)
				si.items = si.items[:1]
				si.items[0].qty = 1
				ventas.append(self.emitida(self.validar(si)))
			nota = self.emitida(self.validar(make_sales_return(ventas[1].name)))
			doc = self.liquidar()
			self.emitida(doc)
		self.assertEqual(
			[(f.dte, f.gravadas, f.iva, f.turismo, f.tributos) for f in doc.documentos],
			[
				(ventas[0].dte, 100, 13, 5, "20, 59"),
				(ventas[1].dte, 100, 13, 5, "20, 59"),
				(nota.dte, -100, -13, -5, "20, 59"),
			],
		)
		self.assertEqual((doc.total_iva, doc.total_turismo, doc.total), (13, 5, 118))
		resumen = self.firmado(doc.dte)["resumen"]
		self.assertEqual([(t["codigo"], t["valor"]) for t in resumen["tributos"]], [("20", 13), ("59", 5)])
		self.assertEqual(resumen["total"], 118)
