"""La propina y los cargos sin impuesto en la factura, el crédito fiscal y la caja (ESP-020)."""

import json

import frappe

from erpnext_dte_sv import archivos, emision, eventos, retencion
from erpnext_dte_sv.reglas.cargos import MANUAL, PROPINA, SIN_PROPINA, SUGERIDA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	PI,
	SI,
	PruebaCreditoFiscal,
	administrador_dte,
	cobrar_propina,
	como,
	en_pantalla,
	factura,
)
from erpnext_dte_sv.tests.utils_caja import PruebaCaja

DANOS = "_Test Account Discount - _TC"


def filas(doc):
	return [(t["description"], t["tax_amount"]) for t in doc["filas"]]


def filas_de_propina(si):
	return [(t.account_head, t.tax_amount) for t in si.taxes if t.description == PROPINA]


class TestPropina(PruebaCreditoFiscal):
	def cargo(self, si, monto, descripcion="Indemnización", **kw):
		frappe.db.set_value("Account", DANOS, {"dte_cargo_sin_impuesto": 1, "account_currency": "USD"})
		frappe.clear_document_cache("Account", DANOS)
		self.addCleanup(frappe.db.set_value, "Account", DANOS, "dte_cargo_sin_impuesto", 0)
		fila = {
			"charge_type": "Actual",
			"account_head": DANOS,
			"tax_amount": monto,
			"description": descripcion,
		}
		si.append("taxes", {**fila, "cost_center": si.items[0].cost_center, **kw})
		return si

	def json_de(self, si):
		firmado = archivos.leer(si.dte, f"{si.dte}.jws")
		return json.loads(archivos.contenido_firmado(firmado.decode()))

	def test_el_credito_fiscal_lleva_la_propina_y_otro_cargo(self):
		cuenta = cobrar_propina(self.pdv, MANUAL)
		si = self.cargo(self.borrador(), 20)
		si.dte_propina = 5
		with mh():
			si = self.validar(si)
			emision.emitir(si.dte)
		self.assertEqual(filas_de_propina(si), [(cuenta, 5)])
		self.assertEqual(si.grand_total, 251)
		d = self.json_de(si)
		self.assertEqual(
			[(c["descripcion"], c["noGravado"]) for c in d["cuerpoDocumento"][1:]],
			[("Indemnización", 20), (PROPINA, 5)],
		)
		r = d["resumen"]
		self.assertEqual((r["montoTotalOperacion"], r["totalNoGravado"], r["totalPagar"]), (226, 25, 251))
		self.assertEqual(
			frappe.db.get_value("GL Entry", {"voucher_no": si.name, "account": cuenta}, "credit"), 5
		)

	def test_la_retencion_no_cuenta_la_propina(self):
		cobrar_propina(self.pdv, MANUAL)
		frappe.db.set_value("Customer", CLIENTE, "dte_agente_designado", 1)
		self.cuenta("cuenta_iva_retenido", "Asset")
		si = self.borrador()
		si.dte_propina = 5
		si.insert()
		self.assertEqual(
			[(t.description, t.tax_amount) for t in si.taxes[1:]], [(retencion.RETENCION, -2), (PROPINA, 5)]
		)
		self.assertEqual(si.grand_total, 229)

	def test_el_descuento_sobre_el_total_no_rebaja_la_propina(self):
		cobrar_propina(self.pdv, MANUAL)
		si = self.borrador()
		si.update({"dte_propina": 5, "apply_discount_on": "Grand Total", "discount_amount": 22.6})
		with mh():
			si = self.validar(si)
		self.assertEqual(si.grand_total, 208.4)

	def test_la_pantalla_sugiere_hasta_que_la_persona_la_cambia(self):
		cobrar_propina(self.pdv, SUGERIDA)
		si = self.borrador()
		si.dte_punto_venta = self.pdv.name
		propuesta = en_pantalla(si)
		self.assertEqual((propuesta["propina"], filas(propuesta)), (20, [(PROPINA, 20)]))
		si.update({"dte_propina": 20})
		si.insert()
		self.assertFalse(si.dte_propina_escrita)
		si.items[0].qty = 5
		self.assertEqual(en_pantalla(si)["propina"], 10)
		si.update({"dte_propina": 0, "dte_propina_escrita": 1})
		self.assertEqual(filas(en_pantalla(si)), [])
		si.save()
		self.assertEqual((si.dte_propina_escrita, filas_de_propina(si)), (1, []))

	def test_por_la_api_no_se_cobra_una_propina_que_nadie_acepto(self):
		cobrar_propina(self.pdv, SUGERIDA)
		si = self.borrador().insert()
		self.assertEqual((si.dte_propina, filas_de_propina(si)), (0, []))
		self.assertEqual(en_pantalla(si)["propina"], 0)  # tampoco cuando alguien abre el borrador

	def test_por_la_api_basta_la_fila(self):
		cuenta = cobrar_propina(self.pdv, MANUAL)
		si = self.borrador()
		fila = {"charge_type": "Actual", "account_head": cuenta, "tax_amount": 4, "description": PROPINA}
		si.append("taxes", {**fila, "cost_center": si.items[0].cost_center})
		si.insert()
		self.assertEqual((si.dte_propina, filas_de_propina(si)), (4, [(cuenta, 4)]))

	def test_un_punto_de_venta_que_no_cobra_propina(self):
		cobrar_propina(self.pdv, SIN_PROPINA)
		si = self.borrador()
		si.update({"dte_propina": 5, "dte_punto_venta": self.pdv.name})
		self.assertEqual(en_pantalla(si)["propina"], 0)
		self.assertFalse(self.ofrecida())
		self.assertError(f"DTE-CARGO-05: El punto de venta {self.pdv.nombre} no cobra propina.", si.insert)
		self.pdv.update({"propina": MANUAL}).save()
		self.assertTrue(self.ofrecida())

	def test_un_borrador_no_se_salta_el_punto_de_venta(self):
		"""Al validar ya no se ponen las filas: se revisa lo que llega."""
		cuenta = cobrar_propina(self.pdv, MANUAL)
		con_propina = self.borrador()
		con_propina.update({"dte_propina": 5, "dte_punto_venta": self.pdv.name})
		con_propina.insert()
		self.assertIn(
			"dice USD 5.00 y su fila de impuestos USD 55.00", self.error_con_otra_fila(con_propina, cuenta)
		)
		self.assertIn("«Servicio» usa la cuenta", self.error_con_otra_fila(con_propina, cuenta, "Servicio"))
		self.pdv.update({"propina": SIN_PROPINA}).save()
		self.assertError("DTE-CARGO-05", con_propina.reload().submit)
		sin_propina = self.borrador()
		sin_propina.dte_punto_venta = self.pdv.name
		sin_propina.insert()
		for descripcion in (PROPINA, "Servicio"):
			self.assertIn("DTE-CARGO-05", self.error_con_otra_fila(sin_propina, cuenta, descripcion))

	def error_con_otra_fila(self, si, cuenta, descripcion=PROPINA):
		"""Como un programa que valida el borrador con una fila que no estaba."""
		cambiado = frappe.get_doc(si.as_dict())
		fila = {"charge_type": "Actual", "account_head": cuenta, "tax_amount": 50, "description": descripcion}
		cambiado.append("taxes", {**fila, "cost_center": si.items[0].cost_center})
		with self.assertRaises(frappe.ValidationError) as e:
			cambiado.submit()
		return str(e.exception)

	def test_un_descuento_mayor_que_lo_vendido(self):
		cobrar_propina(self.pdv, MANUAL)
		si = factura(rate=0.35)
		si.update({"dte_propina": 1.37, "additional_discount_percentage": 42.9})
		si.apply_discount_on = "Grand Total"
		self.assertIn("DTE-CARGO-08", self.error_al_validar(si))

	def ofrecida(self):
		return eventos.valores_propuestos(SI, EMPRESA, customer=CLIENTE)["con_propina"]

	def test_solo_cargos(self):
		cobrar_propina(self.pdv, MANUAL)
		si = factura(rate=0)
		si.dte_propina = 5
		self.assertIn("DTE-CARGO-01", self.error_al_validar(si))

	def test_un_cargo_negativo_o_en_porcentaje(self):
		texto = "DTE-CARGO-03: El cargo «Indemnización» tiene que ser un monto fijo mayor que cero."
		self.assertError(texto, self.cargo(self.borrador(), -5).insert)
		self.assertError(texto, self.cargo(self.borrador(), 0, charge_type="On Net Total", rate=5).insert)

	def test_la_configuracion(self):
		self.assertError(
			"elige antes la «Cuenta de propinas por pagar»", self.pdv.update({"propina": MANUAL}).save
		)
		with como(administrador_dte()):  # no es un campo solo del técnico
			cobrar_propina(self.pdv, SUGERIDA)
			em = frappe.get_doc("Emisor DTE", EMPRESA)
			em.save()
			em.cuenta_propinas = None
			self.assertError(f"El punto de venta {self.pdv.titulo} cobra propina", em.save)
			em.reload().cuenta_propinas = DANOS
			self.assertError("tiene que ser de pasivo", em.save)
		cuenta = frappe.get_doc("Account", {"account_type": "Tax", "company": EMPRESA, "is_group": 0})
		cuenta.update({"dte_tributo": "20", "dte_cargo_sin_impuesto": 1})
		self.assertError("no puede ser también «Cargo sin impuesto»", cuenta.save)
		self.assertError("va de 0.01 a 100", self.pdv.update({"porcentaje_propina": 0}).save)


class TestPropinaEnCaja(PruebaCaja):
	def test_el_cajero_cobra_la_propina(self):
		cuenta = cobrar_propina(self.pdv, MANUAL)
		with mh():
			venta = self.vender(dte_propina=2, payments=[{"mode_of_payment": "Cash", "amount": 22}])
			emision.emitir(venta.dte)
		venta.reload()
		self.assertEqual((venta.grand_total, venta.outstanding_amount), (22, 0))
		self.assertEqual((venta.dte_estado, filas_de_propina(venta)), ("Procesado", [(cuenta, 2)]))
		self.assertEqual(self.cerrar().docstatus, 1)

	def cerrar(self):
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
			make_closing_entry_from_opening,
		)

		cierre = make_closing_entry_from_opening(self.turno)
		cierre.submit()
		return cierre


class TestPropinaEnCajaConFacturaPdV(TestPropinaEnCaja):
	modo = PI
