"""ESP-012: la factura de sujeto excluido de punta a punta desde la factura de compra, con su renta, su contingencia y su
invalidación. El MH se simula: ninguna prueba sale a la red."""

import json

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.utils import add_months, get_datetime, getdate

from erpnext_dte_sv import conexion, conservacion, emision, entrega, invalidacion, invalidacion_envio, notas
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.reglas import fse
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	COMPRA,
	EMPRESA,
	SOLICITUD,
	PruebaSujetoExcluido,
	avisos,
	datos_mh,
	mensaje,
)

PAGADA = {"is_paid": 1, "mode_of_payment": "Cash", "cash_bank_account": "Cash - _TC"}
CREDITO = {
	"is_paid": 0,
	"paid_amount": 0,
	"base_paid_amount": 0,
	"mode_of_payment": None,
	"cash_bank_account": None,
}


class TestSujetoExcluido(PruebaSujetoExcluido):
	def propuesta(self, **kw):
		return valores_propuestos(COMPRA, EMPRESA, **{"supplier": self.proveedor.name, **kw})

	def test_compra_sellada_y_entregada(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			emision.emitir(pi.dte)
			enviado = simulador.recibidos[0]
			entrega.generar_y_entregar(pi.dte)
		self.assertEqual((enviado["tipoDte"], enviado["version"]), ("14", 2))
		dte = frappe.get_doc("DTE", pi.dte)
		self.assertEqual((dte.estado, dte.receptor, dte.total_pagar), ("Procesado", "Juan Pérez", 300))
		self.assertTrue(dte.titulo.startswith(f"FSEE · {dte.numero_control}"))
		json_ = json.loads(conservacion.leer(dte.name, f"{dte.name}.json"))
		self.assertEqual(json_["receptor"]["numDocumento"], "012345678")
		self.assertEqual(json_["receptor"]["direccion"]["distrito"], "02")
		self.assertEqual(json_["cuerpoDocumento"][0]["compra"], 300)
		self.assertEqual([p["montoPago"] for p in json_["resumen"]["pagos"]], [300])
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertIn(
			dte.numero_control,
			frappe.db.get_value("Email Queue", dte.correo_cola, "message").replace("=\n", ""),
		)

	def test_una_compra_pagada_sin_monto_sale_al_contado(self):
		"""«Está pagado» sin «Monto pagado»: ERPNext lo llena con el total al guardar."""
		pi = self.compra(paid_amount=0, base_paid_amount=0).insert()
		self.assertEqual((pi.dte_condicion_operacion, pi.paid_amount, pi.outstanding_amount), ("1", 300, 0))
		pi.submit()
		self.assertEqual(pi.outstanding_amount, 0)

	def test_una_compra_pagada_validada_en_un_solo_paso(self):
		"""Como la crea una integración: la condición ya viene puesta y no pasa por un borrador."""
		pi = self.compra(paid_amount=0, base_paid_amount=0, dte_condicion_operacion="1")
		pi.submit()
		self.assertEqual((pi.paid_amount, pi.outstanding_amount), (300, 0))
		with self.assertRaises(frappe.ValidationError) as cm:
			self.compra(paid_amount=0, base_paid_amount=0, dte_condicion_operacion="2").submit()
		self.assertIn("DTE-FE-05", mensaje(cm))

	def test_solo_se_ofrece_a_un_sujeto_excluido_domiciliado(self):
		v = self.propuesta()
		self.assertEqual((v["aplica"], v["tipo_fijo"], v["habilitados"]), (True, False, ["14"]))
		self.assertEqual(v["dte_tipo_dte"], "14")
		self.assertFalse(self.propuesta(supplier=None)["aplica"])
		for casilla in ("dte_sujeto_excluido", "dte_domiciliado"):
			self.proveedor.db_set(casilla, 0)
			frappe.clear_document_cache("Supplier", self.proveedor.name)
			self.assertFalse(self.propuesta()["aplica"])
			self.assertIsNone(self.validar(self.compra(bill_no="15")).dte)
			self.proveedor.db_set(casilla, 1)
			frappe.clear_document_cache("Supplier", self.proveedor.name)

	def test_datos_que_faltan(self):
		self.direccion.db_set("dte_distrito", None)
		self.assertIn(
			"DTE-FSE-01: Para emitir la factura de sujeto excluido a Juan Pérez falta el distrito de su dirección. Llénalo en la "
			"dirección del proveedor.",
			self.error_al_validar(self.compra()),
		)

	def test_no_lleva_iva(self):
		iva = {
			"category": "Total",
			"add_deduct_tax": "Add",
			"charge_type": "On Net Total",
			"account_head": datos_mh(),
			"rate": 13,
			"description": "IVA 13 %",
			"cost_center": "_Test Cost Center - _TC",
		}
		self.assertIn("DTE-FSE-02", self.error_al_validar(self.compra(taxes=[iva], **CREDITO)))

	def test_contingencia(self):
		with mh(sin_esperas=True) as simulador:
			conexion.obtener_token(EMPRESA)
			pi = self.validar(self.compra())
			self.caer(simulador, pi)
			self.assertEqual(frappe.db.get_value("DTE", pi.dte, "estado"), "Contingencia")
			with self.assertRaises(frappe.ValidationError) as cm:
				pi.cancel()
			self.assertIn("se emitió en contingencia y ya se entregó", mensaje(cm))

	def test_se_invalida_con_reemplazo(self):
		with mh(sin_esperas=True) as simulador:
			pi = self.validar(self.compra())
			emision.emitir(pi.dte)
			cuadro = invalidacion.datos_del_cuadro(pi.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2", "3"])
			self.assertEqual((cuadro["con_reemplazo"], cuadro["contraparte"]), (["1", "3"], "proveedor"))
			r = invalidacion.invalidar(
				pi.dte, json.dumps({**SOLICITUD, "motivo": "3", "reemplazo_modo": "crear"})
			)
			nueva = frappe.get_doc(COMPRA, r["borrador"])
			self.assertEqual((nueva.dte_reemplaza_a, nueva.dte_tipo_dte), (pi.name, "14"))
			nueva.items[0].rate = 2
			nueva.paid_amount = nueva.base_paid_amount = 200
			nueva.save()
			nueva.submit()
			frappe.db.commit()
			nueva.reload()
			emision.emitir(nueva.dte)
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(evento["documento"]["tipoDte"], "14")
		self.assertEqual(evento["documento"]["codigoGeneracionR"], nueva.dte)
		self.assertEqual(frappe.db.get_value("DTE", pi.dte, "estado"), "Invalidado")
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 2)


class PruebaRetornoDeCompra(PruebaSujetoExcluido):
	def setUp(self):
		super().setUp()
		self.habilitar("18")

	def devolucion(self, pi, cantidad):
		nota = make_debit_note(pi.name)
		nota.items[0].qty = nota.items[0].received_qty = -cantidad
		return nota

	def propuesta_de_devolucion(self, pi):
		return valores_propuestos(
			COMPRA, EMPRESA, supplier=self.proveedor.name, is_return=1, return_against=pi.name
		)


class TestRetornoDeUnaCompra(PruebaRetornoDeCompra):
	def test_devolver_parte_de_la_compra(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			emision.emitir(pi.dte)
			self.assertEqual(notas.de_la_factura(COMPRA, pi.name)["se_ofrecen"], ["18"])
			v = self.propuesta_de_devolucion(pi)
			self.assertEqual((v["tipo_fijo"], v["habilitados"], v["dte_tipo_dte"]), (True, ["18"], "18"))
			nota = self.validar(self.devolucion(pi, 40))
			emision.emitir(nota.dte)
			entrega.generar_y_entregar(nota.dte)
			firmado = json.loads(conservacion.contenido_firmado(simulador.recibidos[1]["documento"]))
		self.assertEqual((nota.dte_tipo_dte, nota.grand_total), ("18", -120))
		self.assertEqual(firmado["documentoRelacionado"][0]["tipoDocumento"], "14")
		self.assertEqual(firmado["documento"]["numDocumento"], "012345678")
		self.assertEqual(firmado["cuerpoDocumento"][0]["compra"], 120)
		resumen = firmado["resumen"]
		self.assertEqual((resumen["totalCompraExcluidos"], resumen["totalPagar"]), (120, 120))
		dte = frappe.get_doc("DTE", nota.dte)
		self.assertEqual((dte.clase, dte.estado, dte.total_pagar), ("Evento de Retorno", "Procesado", 120))
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		v = notas.de_la_factura(COMPRA, pi.name)
		self.assertEqual((v["filas"][0]["monto"], v["se_ofrecen"]), (120, ["18"]))
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "dte_valor_ajustado"), 180)

	def test_retornar_hasta(self):
		"""Tres meses desde la emisión, que es de hoy."""
		with mh():
			pi = self.validar(self.compra())
			emision.emitir(pi.dte)
		hasta = get_datetime(f"{add_months(getdate(pi.posting_date), 3)} 23:59:59")
		self.assertEqual(frappe.db.get_value("DTE", pi.dte, "retornar_hasta"), hasta)

	def test_la_devolucion_de_una_compra_sin_dte_no_es_del_conector(self):
		self.proveedor.db_set("dte_sujeto_excluido", 0)
		frappe.clear_document_cache("Supplier", self.proveedor.name)
		pi = self.validar(self.compra(bill_no="15"))
		self.assertIsNone(pi.dte)
		self.assertFalse(self.propuesta_de_devolucion(pi)["aplica"])
		self.assertIsNone(self.validar(self.devolucion(pi, 40)).dte)


class TestRentaRetenida(PruebaRetornoDeCompra):
	"""USD 300.00 de servicios con el 10 % de renta que calcula ERPNext (Tax Withholding)."""

	def setUp(self):
		super().setUp()
		self.cuenta = frappe.db.get_value(
			"Account", {"company": EMPRESA, "is_group": 0, "root_type": "Liability", "account_type": ""}
		)
		frappe.db.set_value("Account", self.cuenta, "account_currency", "USD")
		hoy = frappe.utils.getdate()
		frappe.get_doc({"doctype": "Tax Withholding Group", "group_name": "Renta 10 %"}).insert(
			ignore_if_duplicate=True
		)
		self.categoria = frappe.get_doc(
			{
				"doctype": "Tax Withholding Category",
				"__newname": "Renta de servicios",
				"name": "Renta de servicios",
				"category_name": "Renta de servicios",
				"tax_on_excess_amount": 0,
				"disable_cumulative_threshold": 1,
				"disable_transaction_threshold": 1,
				"rates": [
					{
						"from_date": f"{hoy.year}-01-01",
						"to_date": f"{hoy.year}-12-31",
						"tax_withholding_group": "Renta 10 %",
						"tax_withholding_rate": 10,
					}
				],
				"accounts": [{"company": EMPRESA, "account": self.cuenta}],
			}
		).insert()
		self.proveedor.reload()
		self.proveedor.tax_withholding_category = self.categoria.name
		self.proveedor.tax_withholding_group = "Renta 10 %"
		self.proveedor.save()
		self.addCleanup(self._borrar_categoria)
		frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_renta_retenida", self.cuenta)

	def _borrar_categoria(self):
		frappe.delete_doc("Tax Withholding Category", self.categoria.name, force=True)
		frappe.delete_doc("Tax Withholding Group", "Renta 10 %", force=True)
		frappe.db.commit()

	def servicio(self, **kw):
		return self.compra("2", apply_tds=1, **{**CREDITO, **kw})

	def anticipo(self):
		"""USD 100.00 pagados antes de la compra, con 10.00 de renta retenidos."""
		frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Pay",
				"company": EMPRESA,
				"party_type": "Supplier",
				"party": self.proveedor.name,
				"posting_date": frappe.utils.getdate(),
				"mode_of_payment": "Cash",
				"paid_from": "Cash - _TC",
				"paid_to": "Creditors - _TC",
				"paid_amount": 100,
				"received_amount": 100,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				"apply_tds": 1,
				"tax_withholding_category": self.categoria.name,
				"tax_withholding_group": "Renta 10 %",
			}
		).insert().submit()

	def json(self, pi):
		return json.loads(frappe.db.get_value("DTE", pi.dte, "documento_validado"))["resumen"]

	def test_sin_anticipo(self):
		resumen = self.json(self.validar(self.servicio()))
		self.assertEqual((resumen["reteRenta"], resumen["totalPagar"]), (30, 270))
		self.assertEqual((resumen["condicionOperacion"], resumen["pagos"][0]["periodo"]), (2, 30))

	def test_pagada_con_renta(self):
		"""ERPNext llena la cantidad pagada con USD 300.00 antes de restar la renta de 30.00: se pagan 270.00."""
		for pagado, queda, condicion in ((0, 270, 1), (300, 270, 1), (270, 270, 1), (100, 100, 3)):
			with self.subTest(pagado=pagado):
				pi = self.validar(self.servicio(**PAGADA, paid_amount=pagado, base_paid_amount=pagado))
				self.assertEqual(
					(pi.paid_amount, pi.base_paid_amount, pi.outstanding_amount), (queda, queda, 270 - queda)
				)
				resumen = self.json(pi)
				self.assertEqual((resumen["totalPagar"], resumen["condicionOperacion"]), (270, condicion))
				self.assertEqual(resumen["pagos"][0]["montoPago"], queda)

	def test_pagada_con_renta_en_un_solo_paso(self):
		pi = self.servicio(**PAGADA, dte_condicion_operacion="1")
		pi.submit()
		self.assertEqual((pi.paid_amount, pi.outstanding_amount), (270, 0))
		del_efectivo = {"voucher_no": pi.name, "account": "Cash - _TC", "is_cancelled": 0}
		self.assertEqual(frappe.db.get_value("GL Entry", del_efectivo, "credit"), 270)

	def test_pagada_con_renta_y_total_redondeado(self):
		"""ERPNext redondea los dólares al centavo, también con «Total redondeado» activo."""
		pi = self.validar(self.servicio(**PAGADA, paid_amount=0, disable_rounded_total=0))
		self.assertEqual((pi.rounded_total, pi.paid_amount, pi.outstanding_amount), (270, 270, 0))

	def test_pagada_con_renta_sin_dte_de_la_empresa(self):
		"""El DTE lo emite el proveedor: la renta se resta igual del pago."""
		self.proveedor.db_set("dte_sujeto_excluido", 0)
		frappe.clear_document_cache("Supplier", self.proveedor.name)
		pi = self.validar(self.servicio(**PAGADA, bill_no="15"))
		self.assertEqual((pi.dte, pi.paid_amount, pi.outstanding_amount), (None, 270, 0))

	def test_alquiler_pagado_con_renta_e_iva_retenido(self):
		"""De USD 500.00 se retienen 50.00 de renta y 65.00 de IVA: se pagan 385.00."""
		self.habilitar("07")
		self.proveedor.reload()
		self.proveedor.update({"dte_actividad_economica": "46900"}).save()
		otra = {"root_type": "Liability", "account_type": "", "name": ["!=", self.cuenta]}
		cuenta = frappe.db.get_value("Account", {"company": EMPRESA, "is_group": 0, **otra})
		frappe.db.set_value("Account", cuenta, "account_currency", "USD")
		frappe.db.set_value(
			"Emisor DTE",
			EMPRESA,
			{"mediano_contribuyente": 1, "cuenta_iva_retenido_no_inscritos": cuenta},
		)
		frappe.db.set_value("Item", "_Test Item", "dte_retencion_no_inscritos", 1)
		frappe.clear_document_cache("Item", "_Test Item")
		self.addCleanup(frappe.clear_document_cache, "Item", "_Test Item")
		self.addCleanup(frappe.db.set_value, "Item", "_Test Item", "dte_retencion_no_inscritos", 0)
		for un_paso in (False, True):
			with self.subTest(un_paso=un_paso):
				pi = self.servicio(**PAGADA, dte_condicion_operacion="1")
				pi.items[0].rate = 5
				if un_paso:
					pi.submit()
				else:
					pi = self.validar(pi)
				self.assertEqual(sorted(t.tax_amount for t in pi.taxes), [50, 65])
				self.assertEqual((pi.grand_total, pi.paid_amount, pi.outstanding_amount), (385, 385, 0))

	def test_con_anticipo(self):
		"""De 300.00, un anticipo de 100.00 que ya retuvo 10.00: la renta de la operación es 30.00 y el pago, de 90.00."""
		self.anticipo()
		resumen = self.json(self.validar(self.servicio(allocate_advances_automatically=1)))
		self.assertEqual((resumen["reteRenta"], resumen["totalPagar"]), (30, 270))
		self.assertEqual([p["montoPago"] for p in resumen["pagos"]], [90, 180])
		self.assertEqual(resumen["condicionOperacion"], 3)

	def test_reemplazo_con_renta(self):
		"""El reemplazo se copia mientras la compra original sigue validada y con el anticipo: calcula su propia renta y sale a
		crédito."""
		self.anticipo()
		with mh(sin_esperas=True):
			pi = self.validar(self.servicio(allocate_advances_automatically=1))
			emision.emitir(pi.dte)
			r = invalidacion.invalidar(
				pi.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			nueva = frappe.get_doc(COMPRA, r["borrador"])
			nueva.submit()
			nueva.reload()
		self.assertEqual([p["montoPago"] for p in self.json(pi)["pagos"]], [90, 180])
		resumen = self.json(nueva)
		self.assertEqual((resumen["reteRenta"], resumen["totalPagar"]), (30, 270))
		self.assertEqual((resumen["condicionOperacion"], resumen["pagos"][0]["montoPago"]), (2, 0))

	def test_retorno_con_renta(self):
		"""De 100 unidades se devuelven 40, USD 120.00 con 12.00 de renta. ERPNext la devuelve o no según la categoría."""
		for sin_umbral, del_retorno in ((1, -120), (0, -108)):
			with self.subTest(sin_umbral=sin_umbral), mh():
				self.categoria.disable_cumulative_threshold = sin_umbral
				self.categoria.disable_transaction_threshold = sin_umbral
				self.categoria.save()
				pi = self.validar(self.servicio())
				emision.emitir(pi.dte)
				frappe.clear_messages()
				nota = self.validar(self.devolucion(pi, 40))
				avisos_ = json.dumps(frappe.get_message_log(), ensure_ascii=False, default=str)
				self.assertNotIn("una retención de renta de", avisos_)
				self.assertEqual(nota.grand_total, del_retorno)
				resumen = self.json(nota)
				self.assertEqual((resumen["reteRenta"], resumen["totalPagar"]), (12, 108))
				self.assertEqual(frappe.db.get_value("DTE", nota.dte, "total_pagar"), 108)

	def test_sin_la_cuenta_no_se_valida(self):
		frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_renta_retenida", None)
		with self.assertRaises(frappe.ValidationError) as cm:
			self.servicio().insert().submit()
		self.assertEqual(mensaje(cm), fse.SIN_CUENTA_DE_RENTA)
		frappe.db.rollback()
		self.assertTrue(avisos("DTE-FSE-03"))

	def test_aviso_si_no_es_el_diez_por_ciento(self):
		frappe.clear_messages()
		self.compra("2", apply_tds=0, **CREDITO).insert()
		texto = json.dumps(frappe.get_message_log(), ensure_ascii=False, default=str)
		self.assertIn("tiene servicios por $300.00 y una retención de renta de $0.00", texto)
		frappe.clear_messages()
		self.servicio().insert()
		self.assertNotIn(
			"retención de renta", json.dumps(frappe.get_message_log(), ensure_ascii=False, default=str)
		)
