"""La propina, los cargos sin impuesto y el turismo en las notas, los retornos y la invalidación (ESP-020)."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from erpnext.controllers.sales_and_purchase_return import make_return_doc

from erpnext_dte_sv import archivos, emision, invalidacion, invalidacion_envio, notas
from erpnext_dte_sv.datos import D
from erpnext_dte_sv.dte_sv.report.resumen_del_periodo import resumen_del_periodo
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.reglas import montos
from erpnext_dte_sv.reglas.cargos import PROPINA
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	PI,
	SI,
	SOLICITUD,
	PruebaHotel,
	cobrar_propina,
	como,
	en_pantalla,
)
from erpnext_dte_sv.tests.utils_caja import CAJERO, PruebaCaja


def tributos(d):
	return [(t["codigo"], t["valor"]) for t in d["resumen"]["tributos"] or []]


def filas_de_propina(si):
	return [(t.account_head, t.tax_amount) for t in si.taxes if t.description == PROPINA]


class TestDevolverCargos(PruebaHotel):
	def setUp(self):
		super().setUp()
		self.habilitar("05", "06", "18")
		self.cuenta_propinas = cobrar_propina(self.pdv, "Manual")

	def vendida(self, tipo="03", **kw):
		"""La estadía del ejemplo, con USD 3.00 de propina y sellada."""
		si = self.estadia(tipo)
		si.update({"dte_punto_venta": self.pdv.name, "dte_propina": 3, **kw})
		return self.emitida(si)

	def emitida(self, si):
		si = self.validar(si)
		emision.emitir(si.dte)
		si.reload()
		self.assertEqual(si.dte_estado, "Procesado")
		return si

	def json(self, si):
		return json.loads(archivos.contenido_firmado(archivos.leer(si.dte, f"{si.dte}.jws").decode()))

	def test_devolver_una_noche_y_despues_lo_demas(self):
		for tipo, de_la_nota in (("03", "05"), ("01", "18")):
			with self.subTest(tipo), mh():
				si = self.vendida(tipo)
				una = make_sales_return(si.name)
				una.items = una.items[:1]
				una.items[0].qty = -1
				una = self.emitida(una)
				self.assertEqual((una.dte_tipo_dte, una.dte_propina, una.grand_total), (de_la_nota, 0, -118))
				self.assertEqual(tributos(self.json(una))[-1], ("59", 5))
				resto = make_sales_return(si.name)
				self.assertEqual(resto.items[0].qty, -1)
				resto.update({"dte_propina": 3, "dte_propina_escrita": 1})
				resto = self.emitida(resto)
				d = self.json(resto)
				self.assertEqual((tributos(d)[-1], d["resumen"]["totalNoGravado"]), (("59", 5), 3))
				self.assertEqual((d["resumen"]["totalPagar"], resto.grand_total), (154.9, -154.9))
				self.assertEqual(filas_de_propina(resto), [(self.cuenta_propinas, -3)])
				self.assertEqual(notas.cargos_por_devolver(resto), ({PROPINA: 0}, True))
				self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)

	def test_el_resumen_del_periodo_muestra_el_turismo_y_la_propina(self):
		with mh():
			si = self.vendida()
			una = make_sales_return(si.name)
			una.items = una.items[:1]
			una.items[0].qty = -1
			self.emitida(una)
		dia = frappe.db.get_value("DTE", si.dte, "fecha_emision")
		columnas, filas, *_, cifras = resumen_del_periodo.execute(
			{"empresa": EMPRESA, "desde": dia, "hasta": dia}
		)
		self.assertEqual((filas[-1]["monto_turismo"], filas[-1]["monto_cargos"]), (5, 3))
		self.assertEqual((cifras[-1]["label"], cifras[-1]["value"]), ("Turismo", 5))
		self.assertEqual(
			[c["label"] for c in columnas if c["fieldname"] in montos.APARTE and not c["hidden"]],
			["Turismo", "Propina y otros cargos"],
		)

	def test_el_iva_de_una_venta_liquidada_no_cuenta_el_turismo_ni_los_cargos(self):
		with mh():
			si = self.vendida()
		es_cargo = ("Account", self.cuenta_propinas, "dte_cargo_sin_impuesto")
		frappe.db.set_value(*es_cargo, 1)
		self.addCleanup(frappe.db.set_value, *es_cargo, 0)
		frappe.db.set_value(SI, si.name, {"dte_operacion": LIQUIDADA, "posting_date": "2027-03-01"})
		periodo = {"empresa": EMPRESA, "desde": "2027-03-01", "hasta": "2027-03-31"}
		(_, linea) = resumen_del_periodo.execute(periodo)[1]
		self.assertEqual(
			(linea["documento"], linea["valor"], linea["monto_iva"]), (montos.SIN_CLE, 230, D("29.9"))
		)

	def test_devolver_noches_de_medio_centavo(self):
		"""92.50 sin IVA: ERPNext cobra 109.14 por una noche y 218.30 por dos."""
		for tipo in ("03", "01"):
			with self.subTest(tipo), mh():
				si = self.estadia(tipo)
				si.items = si.items[:1]
				si.items[0].rate = 92.5
				si = self.emitida(si)
				noches = []
				for _ in range(2):
					noche = make_sales_return(si.name)
					noche.items[0].qty = -1
					noches.append(self.json(self.emitida(noche)))
				self.assertEqual(sum(tributos(d)[-1][1] for d in noches), 9.25)
				self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)

	def test_devolver_por_partes_con_un_porcentaje_sobre_el_total(self):
		"""ERPNext rebaja el 10 % también de la propina: 27.29. Las devoluciones, que no la llevan, no pasan de lo que se cobró."""
		descuento = {"apply_discount_on": "Grand Total", "additional_discount_percentage": 10}
		for tipo in ("03", "01"):
			with self.subTest(tipo), mh():
				si = self.vendida(tipo, **descuento)
				self.assertEqual((si.discount_amount, si.grand_total), (27.29, 245.61))
				una = make_sales_return(si.name)
				una.items[0].qty = -1
				una.items = una.items[:1]
				en_la_pantalla = en_pantalla(una)
				una = self.emitida(una)
				self.assertEqual((una.discount_amount, una.grand_total), (-11.93, -106.07))
				self.assertAlmostEqual(
					en_la_pantalla["porcentaje_de_descuento"], una.additional_discount_percentage, 6
				)
				resto = make_sales_return(si.name)
				resto.update({"dte_propina": 3, "dte_propina_escrita": 1})
				resto = self.emitida(resto)
				self.assertEqual((resto.discount_amount, resto.grand_total), (-15.36, -139.54))
				self.assertAlmostEqual(
					frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0, delta=0.0101
				)
				otra = self.vendida(tipo, **descuento)
				toda = make_sales_return(otra.name)
				self.assertEqual(en_pantalla(toda)["propina"], 3)
				toda = self.emitida(toda)
				self.assertEqual((toda.additional_discount_percentage, toda.grand_total), (10, -245.61))
				self.assertEqual(self.json(toda)["resumen"]["totalNoGravado"], 3)

	def test_la_propina_que_propone_una_devolucion(self):
		with mh():
			si = self.vendida()
			toda = make_sales_return(si.name)
			self.assertTrue(
				valores_propuestos(
					SI,
					toda.company,
					customer=toda.customer,
					is_return=1,
					return_against=si.name,
					punto_de_venta=self.pdv.name,
				)["con_propina"]
			)
			self.assertEqual(en_pantalla(toda)["propina"], 3)
			toda.dte_propina = 3
			toda.items[0].qty = -1
			self.assertEqual(en_pantalla(toda)["propina"], 0)  # vuelve una parte
			toda.update({"dte_propina": 2, "dte_propina_escrita": 1})
			self.assertEqual(en_pantalla(toda)["propina"], 2)  # la escribió una persona
			por_la_api = make_sales_return(si.name).insert()
			self.assertEqual((por_la_api.dte_propina, por_la_api.grand_total), (3, -272.9))
			por_la_api.dte_propina = 0
			por_la_api.save()
			self.assertEqual((por_la_api.dte_propina, por_la_api.grand_total), (0, -269.9))
			por_la_api.save()
			self.assertEqual(por_la_api.dte_propina, 0)
			por_la_api.dte_propina = 5
			por_la_api.save()
			self.assertError("DTE-CARGO-02: La propina que devuelves (USD 5.00)", por_la_api.submit)

	def test_solo_la_propina(self):
		with mh():
			si = self.vendida()
			nota = make_sales_return(si.name)
			for it in nota.items:
				it.update({"rate": 0, "price_list_rate": 0})
			nota.update({"dte_propina": 3, "dte_propina_escrita": 1})
			nota.insert()
			self.assertError("Usa «Invalidar DTE» en la factura original", nota.submit)
			frappe.db.set_value("DTE", si.dte, "invalidar_hasta", "2026-01-05 23:59:59")
			nota.reload()
			self.assertError("el plazo para invalidar la factura venció el 05/01/2026", nota.submit)

	def test_otro_cargo_baja_a_lo_que_queda(self):
		cuenta = "_Test Account Discount - _TC"
		frappe.db.set_value("Account", cuenta, {"dte_cargo_sin_impuesto": 1, "account_currency": "USD"})
		frappe.clear_document_cache("Account", cuenta)
		self.addCleanup(frappe.db.set_value, "Account", cuenta, "dte_cargo_sin_impuesto", 0)

		def cargo(doc):
			return [t for t in doc.taxes if t.account_head == cuenta]

		with mh():
			si = self.estadia()
			si.append(
				"taxes",
				{
					"charge_type": "Actual",
					"account_head": cuenta,
					"tax_amount": 20,
					"description": "Lámpara",
					"cost_center": si.items[0].cost_center,
				},
			)
			si = self.emitida(si)
			una = make_sales_return(si.name)
			una.items = una.items[1:]
			cargo(una)[0].tax_amount = -8
			una = self.emitida(una)
			self.assertEqual(self.json(una)["resumen"]["totalNoGravado"], 8)
			resto = make_sales_return(si.name)
			resto.items = [it for it in resto.items if it.qty]
			resto = self.emitida(resto)
			self.assertEqual([t.tax_amount for t in cargo(resto)], [-12])
			self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)
			debito = notas.nota_de_debito(si.name)
			self.assertEqual(cargo(debito), [])
			debito.append("taxes", cargo(si)[0].as_dict(no_default_fields=True))
			self.assertError("DTE-CARGO-06: Una nota de débito no lleva cargos", debito.insert)

	def test_la_nota_de_debito_cobra_turismo_y_no_la_propina(self):
		with mh():
			si = self.vendida()
			debito = notas.nota_de_debito(si.name)
			self.assertEqual((filas_de_propina(debito), debito.dte_propina), ([], None))
			debito.items = debito.items[:1]
			debito.items[0].update({"qty": 1, "rate": 50, "price_list_rate": 50})
			debito = self.emitida(debito)
		self.assertEqual((debito.grand_total, tributos(self.json(debito))), (59, [("20", 6.5), ("59", 2.5)]))

	def test_la_invalidacion_revierte_todo(self):
		with mh():
			si = self.vendida("01")
			r = invalidacion.invalidar(si.dte, json.dumps(SOLICITUD))
			invalidacion_envio.transmitir(r["evento"])
		saldos = {}
		for g in frappe.get_all("GL Entry", {"voucher_no": si.name}, ["account", "debit", "credit"]):
			saldos[g.account] = saldos.get(g.account, 0) + g.debit - g.credit
		self.assertLessEqual({self.turismo.name, self.cuenta_propinas}, set(saldos))
		self.assertEqual({round(saldo, 2) for saldo in saldos.values()}, {0})


class TestDevolverPropinaEnCaja(PruebaCaja):
	def setUp(self):
		super().setUp()
		self.habilitar("18")
		self.cuenta_propinas = cobrar_propina(self.pdv, "Manual")

	def con_propina(self):
		return {"dte_propina": 2, "payments": [{"mode_of_payment": "Cash", "amount": 22}]}

	def test_devolver_la_venta_con_su_propina(self):
		with mh():
			venta = self.vender(**self.con_propina())
			emision.emitir(venta.dte)
			with como(CAJERO):
				devolucion = make_return_doc(venta.doctype, venta.name)
				devolucion.insert()
				devolucion.submit()
			frappe.db.commit()
			emision.emitir(devolucion.reload().dte)
		devolucion.reload()
		self.assertEqual((devolucion.dte_tipo_dte, devolucion.dte_estado), ("18", "Procesado"))
		self.assertEqual((devolucion.grand_total, devolucion.paid_amount), (-22, -22))
		self.assertEqual(filas_de_propina(devolucion), [(self.cuenta_propinas, -2)])
		self.assertEqual(self.efectivo(self.cerrar(self.turno)), 0)

	def test_corregir_una_venta_de_caja_cerrada_conserva_la_propina(self):
		venta = self.rechazada_y_cerrada(**self.con_propina())
		nueva = self.corregir(venta, correo="nuevo@example.com")
		self.assertEqual((nueva.grand_total, nueva.dte_propina), (22, 2))
		devolucion = self.devolucion_de(venta)
		self.assertEqual((devolucion.grand_total, filas_de_propina(devolucion)[0][1]), (-22, -2))


class TestDevolverPropinaEnCajaConFacturaPdV(TestDevolverPropinaEnCaja):
	modo = PI
