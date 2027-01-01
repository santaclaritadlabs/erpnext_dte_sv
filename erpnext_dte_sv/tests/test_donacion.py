"""ESP-015: el comprobante de donación de punta a punta, con su asiento, su cola sin contingencia y su invalidación. El MH se
simula: ninguna prueba sale a la red."""

import json

import frappe
from frappe.utils import add_days

from erpnext_dte_sv import (
	archivos,
	conexion,
	contingencia,
	emision,
	entrega,
	eventos,
	impresion,
	invalidacion,
	invalidacion_envio,
)
from erpnext_dte_sv.dte_sv.doctype.donacion_recibida_dte import donacion_recibida_dte
from erpnext_dte_sv.reglas import cde
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas.configuracion import DONACION_RECIBIDA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	COMPUTADORA,
	EMPRESA,
	EN_EFECTIVO,
	RESOLUCION,
	SOLICITUD,
	PruebaDonacion,
	avisos,
	mensaje,
)


def json_de(dte):
	return json.loads(archivos.leer(dte, f"{dte}.json"))


def asiento_de(doc):
	"""[(cuenta, debe, haber)] del asiento de la donación."""
	return [(f.account, f.debit, f.credit) for f in frappe.get_doc("Journal Entry", doc.asiento).accounts]


class TestComprobanteDeDonacion(PruebaDonacion):
	def test_la_que_se_registra_otra_vez_se_une_a_su_dte(self):
		with mh():
			doc = self.validar(self.donacion())
			emision.emitir(doc.dte)
		self.registrar_otra_vez(doc, dias=40)

	def test_efectivo_y_bien_sellados(self):
		with mh() as simulador:
			doc = self.validar(
				self.donacion(documentos=[{"identificacion": "Acta 7", "descripcion": "Entrega del equipo"}])
			)
			emision.emitir(doc.dte)
			entrega.generar_y_entregar(doc.dte)
			enviado = simulador.recibidos[0]
		self.assertEqual((enviado["tipoDte"], enviado["version"]), ("15", 2))
		dte = frappe.get_doc("DTE", doc.dte)
		self.assertEqual(
			(dte.estado, dte.documento_tipo, dte.total_pagar), ("Procesado", DONACION_RECIBIDA, 1100)
		)
		self.assertTrue(dte.titulo.startswith("CDE · DTE-15-M001P001-"))
		doc.reload()
		self.assertEqual((doc.dte_estado, doc.efectivo, doc.base_grand_total), ("Procesado", 500, 1100))
		j = json_de(doc.dte)
		self.assertEqual(
			(j["resumen"]["valorTotal"], j["resumen"]["pagos"]),
			(1100, [{"codigo": "01", "montoPago": 500, "referencia": None}]),
		)
		self.assertEqual([l["valor"] for l in j["cuerpoDocumento"]], [500, 600])
		self.assertEqual(
			j["otrosDocumentos"],
			[
				{
					"codDocAsociado": 1,
					"descDocumento": RESOLUCION,
					"detalleDocumento": cde.DETALLE_DE_LA_RESOLUCION,
				},
				{"codDocAsociado": 2, "descDocumento": "Acta 7", "detalleDocumento": "Entrega del equipo"},
			],
		)
		self.assertEqual((j["receptor"]["codDomiciliado"], j["receptor"]["codPais"]), (1, "SV"))
		self.assertTrue(archivos.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertEqual(asiento_de(doc), [(self.cuentas["Cash"], 500, 0), (self.ingresos, 0, 500)])

	def test_donante_de_otro_pais(self):
		frappe.db.set_value("Address", self.direccion.name, {"country": "Germany", "dte_distrito": None})
		frappe.db.set_value(
			"Customer", CLIENTE, {"dte_tipo_documento_identificacion": "03", "tax_id": "C01X00T47"}
		)
		doc = self.validar(self.donacion())
		with mh():
			emision.emitir(doc.dte)
		receptor = json_de(doc.dte)["receptor"]
		self.assertEqual(
			[receptor[c] for c in ("codDomiciliado", "codPais", "tipoDocumento", "numDocumento")],
			[2, "DE", "03", "C01X00T47"],
		)

	def test_dos_formas_de_pago_dos_debitos_y_un_credito(self):
		doc = self.validar(self.donacion(pagos=(("Cash", 200), ("Cheque", 300))))
		self.assertEqual(
			asiento_de(doc),
			[(self.cuentas["Cash"], 200, 0), (self.cuentas["Cheque"], 300, 0), (self.ingresos, 0, 500)],
		)

	def test_sin_efectivo_no_hay_asiento_pero_si_comprobante(self):
		servicio = {
			"tipo_donacion": "3",
			"descripcion": "Asesoría legal",
			"cantidad": 2,
			"valor_unitario": 50,
		}
		doc = self.validar(self.donacion([COMPUTADORA, servicio], pagos=()))
		self.assertIsNone(doc.asiento)
		with mh():
			emision.emitir(doc.dte)
		r = json.loads(archivos.contenido_firmado(archivos.leer(doc.dte, f"{doc.dte}.jws").decode()))[
			"resumen"
		]
		self.assertEqual((r["valorTotal"], r["pagos"]), (700, None))

	def entrada_de_pago(self):
		pago = frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Receive",
				"company": EMPRESA,
				"party_type": "Customer",
				"party": CLIENTE,
				"mode_of_payment": "Cash",
				"paid_from": frappe.get_cached_value("Company", EMPRESA, "default_receivable_account"),
				"paid_to": self.cuentas["Cash"],
				"paid_amount": 500,
				"received_amount": 500,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				"reference_no": "1",
				"reference_date": frappe.utils.today(),
			}
		).insert()
		self.addCleanup(self._borrar_pago, pago.name)
		return pago

	def _borrar_pago(self, nombre):
		for libro in ("GL Entry", "Payment Ledger Entry"):
			frappe.db.delete(libro, {"voucher_no": nombre})
		frappe.db.delete("Payment Entry", {"name": nombre})
		frappe.db.commit()

	def test_desde_una_entrada_de_pago_no_hay_otro_asiento(self):
		pago = self.entrada_de_pago()
		doc = self.donacion(pagos=(), payment_entry=pago.name)
		with self.assertRaises(frappe.ValidationError) as cm:
			doc.insert()
		self.assertEqual(mensaje(cm), f"La entrada de pago {pago.name} no está validada. Elige otra.")
		pago.submit()
		doc = self.validar(self.donacion(pagos=(), payment_entry=pago.name))
		self.assertEqual([(p.mode_of_payment, p.monto) for p in doc.pagos], [("Cash", 500)])
		self.assertIsNone(doc.asiento)

	def test_una_entrada_de_pago_ya_aplicada_no_es_una_donacion(self):
		pago = self.entrada_de_pago()
		pago.submit()
		borrador = self.donacion(pagos=(), payment_entry=pago.name).insert()
		pago.db_set(
			"total_allocated_amount", 100
		)  # se aplicó a una factura mientras la donación era un borrador
		with self.assertRaises(frappe.ValidationError) as cm:
			borrador.submit()
		self.assertEqual(
			mensaje(cm),
			f"La entrada de pago {pago.name} ya paga una factura o un pedido, y una donación no paga nada. Elige otra.",
		)

	def test_una_entrada_de_pago_va_en_una_sola_donacion(self):
		pago = self.entrada_de_pago()
		pago.submit()
		borrador = self.donacion(pagos=(), payment_entry=pago.name).insert()  # un borrador no la ocupa
		doc = self.validar(self.donacion(pagos=(), payment_entry=pago.name))
		with self.assertRaises(frappe.ValidationError) as cm:
			borrador.submit()
		self.assertIn(
			f"DTE-CDE-07: La entrada de pago {pago.name} ya está en la donación {doc.name}", mensaje(cm)
		)
		sin_pago = donacion_recibida_dte.borrador(
			frappe.as_json(self.donacion([COMPUTADORA], pagos=()).as_dict())
		)
		self.assertEqual(sin_pago["entradas_usadas"], [pago.name])
		doc.cancel()
		borrador.reload()
		borrador.submit()
		self.assertEqual((borrador.docstatus, borrador.pagos[0].monto), (1, 500))

	def test_el_reemplazo_conserva_la_entrada_de_pago(self):
		pago = self.entrada_de_pago()
		pago.submit()
		with mh(sin_esperas=True):
			doc = self.validar(self.donacion(pagos=(), payment_entry=pago.name))
			emision.emitir(doc.dte)
			r = invalidacion.invalidar(
				doc.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			b = frappe.get_doc(DONACION_RECIBIDA, r["borrador"])
			b.submit()
		self.assertEqual((b.docstatus, b.payment_entry, b.asiento), (1, pago.name, None))

	def test_cancelar_antes_de_transmitir_cancela_el_asiento(self):
		doc = self.validar(self.donacion())
		doc.cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", doc.asiento, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Descartado")
		otra = frappe.copy_doc(doc)  # «Modificar»
		otra.docstatus, otra.amended_from, otra.asiento = 0, doc.name, None  # el formulario vacía el asiento
		otra.insert()
		self.assertEqual((otra.dte, otra.asiento, otra.dte_estado), (None, None, None))

	def test_forma_de_pago_sin_cuenta(self):
		frappe.db.delete("Mode of Payment Account", {"parent": "Cheque", "company": EMPRESA})
		texto = self.error_al_validar(self.donacion(pagos=(("Cash", 200), ("Cheque", 300))))
		self.assertIn(
			f"DTE-CDE-06: No se puede registrar el efectivo de la donación: falta la cuenta de «Cheque» en la empresa {EMPRESA}",
			texto,
		)
		self.assertTrue(avisos("DTE-CDE-06"))
		self.assertFalse(frappe.db.count("DTE"))

	def test_lo_que_falta_se_dice_al_validar(self):
		self.assertIn("DTE-CDE-03", self.error_al_validar(self.donacion(pagos=(("Cash", 499),))))
		de_mas = [{**COMPUTADORA, "depreciacion": 901}]
		self.assertIn("DTE-CDE-04", self.error_al_validar(self.donacion(de_mas, pagos=())))
		frappe.db.set_value("Customer", CLIENTE, "tax_id", None)
		self.assertIn("DTE-CDE-02", self.error_al_validar(self.donacion()))

	def test_el_emisor_necesita_su_resolucion_y_su_cuenta(self):
		for campo, codigo in (("resolucion_donatario", "DTE-CDE-01"), ("cuenta_donaciones", "DTE-CDE-05")):
			em = frappe.get_doc("Emisor DTE", EMPRESA)
			em.set(campo, None)
			with self.assertRaises(frappe.ValidationError) as cm:
				em.save()
			self.assertIn(codigo, mensaje(cm))

	def test_las_columnas_fijas_las_pone_el_conector(self):
		"""Aunque la API mande otra cantidad o depreciación en el efectivo."""
		doc = self.donacion([{**EN_EFECTIVO, "cantidad": 3, "depreciacion": 100, "unidad": "59"}])
		doc.insert()
		linea = doc.lineas[0]
		self.assertEqual((linea.cantidad, linea.unidad, linea.depreciacion, linea.valor), (1, "99", 0, 500))

	def test_lo_que_muestra_el_formulario(self):
		doc = self.donacion()
		for i, linea in enumerate(doc.lineas):
			linea.name = f"new-linea-{i}"
		b = donacion_recibida_dte.borrador(frappe.as_json(doc.as_dict()))
		self.assertEqual(
			(b["campos"]["base_grand_total"], b["campos"]["dte_punto_venta"]), (1100, self.pdv.name)
		)
		self.assertEqual([l["valor"] for l in b["lineas"].values()], [500, 600])
		self.assertEqual(eventos.empresas_que_emiten(DONACION_RECIBIDA), [EMPRESA])
		formato = dict(impresion.valores(EMPRESA))
		self.assertIn(cde.DETALLE_DE_LA_RESOLUCION, str(formato["Donación"]))

	def test_sin_el_tipo_habilitado_no_se_ofrece(self):
		menu = frappe._dict(
			user={"can_search": [DONACION_RECIBIDA], "can_create": [DONACION_RECIBIDA]}, module_sidebars={}
		)
		eventos.menu(menu)
		self.assertEqual(menu.user["can_create"], [DONACION_RECIBIDA])
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "tipo_documento": "15"})
		frappe.clear_document_cache("Emisor DTE", EMPRESA)
		eventos.menu(menu)
		self.assertEqual((menu.user["can_search"], menu.user["can_create"]), ([], []))
		self.assertEqual(eventos.empresas_que_emiten(DONACION_RECIBIDA), [])
		with self.assertRaises(frappe.ValidationError):
			self.donacion().insert()


class TestSinContingencia(PruebaDonacion):
	def sin_servicio(self, falso):
		conexion.obtener_token(EMPRESA)
		doc = self.validar(self.donacion())
		self.caer(falso, doc)
		return doc

	def test_espera_en_la_cola_y_se_reanuda(self):
		with mh(sin_esperas=True) as falso:
			doc = self.sin_servicio(falso)
			dte = frappe.get_doc("DTE", doc.dte)
			self.assertEqual(dte.estado, "Transmitiendo")
			self.assertIn(rc.SIN_CONTINGENCIA, dte.situacion)
			self.assertFalse(frappe.db.count("Contingencia DTE"))
			with self.assertRaises(frappe.ValidationError):  # el MH puede tenerlo
				frappe.get_doc(DONACION_RECIBIDA, doc.name).cancel()
			firmado = archivos.leer(doc.dte, f"{doc.dte}.jws")
			# Tres días después: ya se firmó, así que su fecha no se vuelve a revisar.
			frappe.db.set_value("DTE", doc.dte, "fecha_emision", add_days(dte.fecha_emision, -3))
			falso.caido = False
			contingencia.reintentar(doc.dte)
			self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Procesado")
			self.assertEqual(falso.recibidos[-1]["documento"], firmado.decode())

	def test_el_mh_lo_tenia(self):
		"""El MH lo recibió y su respuesta se perdió: la consulta trae el sello sin reenviarlo."""
		with mh(sin_esperas=True) as falso:
			doc = self.sin_servicio(falso)
			falso.sellados[doc.dte] = falso._sello()
			falso.caido = False
			antes = len(falso.recibidos)
			contingencia.reintentar(doc.dte)
			self.assertEqual(
				(frappe.db.get_value("DTE", doc.dte, "estado"), len(falso.recibidos)), ("Procesado", antes)
			)

	def test_sin_autenticacion_espera_sin_contingencia(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			doc = self.validar(self.donacion())
			emision.emitir(doc.dte)
			dte = frappe.get_doc("DTE", doc.dte)
			self.assertEqual(dte.estado, "Pendiente")
			self.assertIn(rc.SIN_CONTINGENCIA, dte.situacion)
			self.assertFalse(frappe.db.count("Contingencia DTE"))
			falso.caido = False
			emision.emitir(doc.dte)
			self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Procesado")

	def test_con_la_contingencia_de_las_facturas_activa(self):
		"""La contingencia es de las facturas: la donación se transmite igual, con operación normal."""
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			self.contingencia_automatica(falso)
			doc = self.validar(self.donacion())
			falso.caido = False
			emision.emitir(doc.dte)
			self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Procesado")


class TestInvalidarUnaDonacion(PruebaDonacion):
	def emitida(self):
		doc = self.validar(self.donacion())
		emision.emitir(doc.dte)
		entrega.generar_y_entregar(doc.dte)
		return doc

	def test_motivo_2_cancela_la_donacion_y_su_asiento(self):
		with mh(sin_esperas=True):
			doc = self.emitida()
			cuadro = invalidacion.datos_del_cuadro(doc.dte)
			r = invalidacion.invalidar(doc.dte, json.dumps({**SOLICITUD, "motivo": "2"}))
			invalidacion_envio.transmitir(r["evento"])
		self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2"])
		self.assertEqual(frappe.db.get_value("DTE", doc.dte, "estado"), "Invalidado")
		self.assertEqual(frappe.db.get_value(DONACION_RECIBIDA, doc.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Journal Entry", doc.asiento, "docstatus"), 2)

	def test_al_descartar_se_borra_la_donacion_de_reemplazo(self):
		with mh(sin_esperas=True):
			doc = self.emitida()
			solicitud = {**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"}
			r = invalidacion.invalidar(doc.dte, json.dumps(solicitud))
			invalidacion.descartar(r["evento"])
			ajena = self.donacion()
			ajena.dte_reemplaza_a = doc.name
			ajena.insert()
		self.assertFalse(frappe.db.exists(DONACION_RECIBIDA, r["borrador"]))
		self.assertFalse(ajena.dte_reemplaza_a)

	def test_motivo_1_con_la_donacion_corregida(self):
		with mh(sin_esperas=True) as simulador:
			doc = self.emitida()
			r = invalidacion.invalidar(
				doc.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			frappe.db.commit()
			b = frappe.get_doc(DONACION_RECIBIDA, r["borrador"])
			self.assertEqual((b.dte_reemplaza_a, b.asiento, b.base_grand_total), (doc.name, None, 1100))
			b.lineas[1].depreciacion = 400
			b.submit()
			frappe.db.commit()
			b.reload()
			emision.emitir(b.dte)
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(archivos.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		documento = evento["documento"]
		self.assertEqual((documento["tipoDte"], documento["codigoGeneracionR"]), ("15", b.dte))
		self.assertEqual(frappe.db.get_value(DONACION_RECIBIDA, doc.name, "docstatus"), 2)
		self.assertEqual(
			[frappe.db.get_value("Journal Entry", d.asiento, "docstatus") for d in (doc, b)], [2, 1]
		)
