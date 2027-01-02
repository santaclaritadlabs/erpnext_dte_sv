"""ESP-016: la renta por línea en la factura de compra, en el anticipo y en la devolución."""

import json

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.handler import run_doc_method
from frappe.utils import add_days, add_months, get_url_to_form, getdate, today

from erpnext_dte_sv import bitacora, constancia_renta, emision, renta_compra, retencion
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.patches import renta_asumida_marcada
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	COMPRA,
	EMPRESA,
	EMPRESA_2,
	PruebaCompraConRenta,
	PruebaSujetoExcluido,
	cuenta_de_pasivo,
	emisor,
	mensaje,
	otro_dia,
)

PAGADA = {"is_paid": 1, "mode_of_payment": "Cash", "cash_bank_account": "Cash - _TC"}
IVA = {
	"category": "Total",
	"add_deduct_tax": "Add",
	"charge_type": "On Net Total",
	"account_head": "_Test Account VAT - _TC",
	"rate": 13,
	"description": "IVA 13 %",
	"cost_center": "_Test Cost Center - _TC",
}
SERVICIOS, LICENCIAS = "Renta: Servicios", "Renta: Licencias, marcas y otros intangibles"


def renta(compra):
	return sum(t.tax_amount for t in compra.taxes if t.is_tax_withholding_account)


def saldo(cuenta, **filtros):
	filas = frappe.get_all(
		"GL Entry", {"account": cuenta, "is_cancelled": 0, "company": EMPRESA, **filtros}, ["debit", "credit"]
	)
	return round(sum(f.credit - f.debit for f in filas), 2)


class TestRentaPorLinea(PruebaCompraConRenta):
	def test_licencia_y_teclado(self):
		"""La renta sale solo de la licencia y sin IVA: 1,500.00 + 195.00 menos 50.00."""
		codice = self.proveedor("Códice Digital", empresa=True)
		pi = self.compra(codice, ("Licencia", 1, 1000), ("_Test Item", 1, 500), taxes=[dict(IVA)]).insert()
		self.assertEqual((renta(pi), pi.grand_total), (50, 1645))
		self.assertEqual(
			[it.dte_motivo_renta for it in pi.items], ["5 %: empresa del país, art. 156-A b)", None]
		)
		pi.submit()
		self.assertEqual(saldo(self.cuenta, voucher_no=pi.name), 50)
		pi.cancel()
		self.assertEqual(saldo(self.cuenta, voucher_no=pi.name), 0)

	def test_el_grupo_y_el_motivo_del_no_domiciliado(self):
		for nombre, pais, kw, esperado in (
			("Oficina de California", "United States", {"estado": "California"}, (20, "20 %: no domiciliado; California no está en la lista del MH para 2027")),
			("De Delaware", "United States", {"estado": "DE"}, (25, "25 %: dirección en Delaware, lista del MH para 2027")),
			("Constituida", "United States", {"estado": "California", "dte_paraiso_fiscal": 1, "dte_motivo_paraiso": "Constituida en Delaware"}, (25, "25 %: paraíso fiscal, constituida en Delaware")),
			("Tica", "Costa Rica", {}, (20, "20 %: domiciliada en Costa Rica, país con convenio")),
			("Española", "Spain", {}, (20, "20 %: domiciliada en España, sin certificado vigente")),
		):  # fmt: skip
			with self.subTest(nombre=nombre):
				s = self.proveedor(nombre, pais, empresa=True, dte_nrc=None, **kw)
				pi = self.compra(s, ("Reparación", 1, 100), fecha="2027-01-15").insert()
				self.assertEqual((renta(pi), pi.items[0].dte_motivo_renta), esperado)

	def _con_certificado(self):
		return self.proveedor(
			"Consultora de Madrid",
			"Spain",
			empresa=True,
			dte_nrc=None,
			dte_aplica_convenio=1,
			dte_certificado_residencia="/private/files/certificado.pdf",
			dte_certificado_emision="2027-03-14",
		)

	def test_convenio_con_certificado(self):
		s = self._con_certificado()
		pi = self.compra(s, ("Licencia", 1, 1000), fecha="2027-04-01").insert()
		self.assertEqual(renta(pi), 100)
		self.assertEqual(
			pi.items[0].dte_motivo_renta,
			"10 %: convenio con España, art. 12, certificado válido hasta el 14/03/2028",
		)
		for fecha, monto in (
			("2027-03-14", 100),
			("2028-03-14", 100),
			("2027-03-13", 200),
			("2028-03-15", 200),
		):
			with self.subTest(fecha=fecha):
				self.assertEqual(renta(self.compra(s, ("Licencia", 1, 1000), fecha=fecha).insert()), monto)

	def test_servicio_prestado_desde_el_exterior(self):
		s = self._con_certificado()
		pi = self.compra(s, ("Reparación", 1, 1000), ("Licencia", 1, 100), fecha="2027-04-01").insert()
		self.assertEqual([it.dte_lugar_servicio for it in pi.items], ["En El Salvador", None])
		self.assertEqual(renta(pi), 110)
		pi.items[0].dte_lugar_servicio = "Desde el exterior"
		avisos = self.avisos_de(pi.save)
		self.assertIn("DTE-RENTA-07", avisos)
		self.assertNotIn("DTE-RENTA-03", avisos)
		self.assertEqual(renta(pi), 10)
		self.assertTrue(pi.items[0].dte_motivo_renta.startswith("0 %: convenio con España"))
		bitacora.escribir()
		detalle = frappe.get_last_doc("Bitacora DTE", {"tipo": "Renta cambiada"}).detalle
		self.assertIn("Desde el exterior", detalle)
		with otro_dia("2027-04-01"):
			pi.submit()
		self.assertEqual(pi.items[0].dte_lugar_servicio, "Desde el exterior")

	def test_sin_certificado_no_se_pregunta_el_lugar(self):
		s = self.proveedor("Española", "Spain", empresa=True)
		linea = {"item_code": "Reparación", "qty": 1, "rate": 100, "dte_lugar_servicio": "Desde el exterior"}
		pi = self.compra(s, linea).insert()
		self.assertEqual((renta(pi), pi.items[0].dte_lugar_servicio), (20, None))

	def test_cambio_a_mano(self):
		"""La persona quita la retención, o cambia el tipo: se queda, con el aviso, aunque se guarde otra vez."""
		s = self.proveedor()
		pi = self.compra(s, ("Reparación", 1, 300), ("Licencia", 1, 200)).insert()
		self.assertEqual(renta(pi), 50)
		pi.items[0].apply_tds = 0
		avisos = self.avisos_de(pi.save)
		self.assertIn(
			"DTE-RENTA-03: La renta de esta compra es de $20.00 y la tabla de tasas pide $50.00", avisos
		)
		self.assertIn("línea 1 (Reparación)", avisos)
		self.assertEqual(pi.items[0].dte_motivo_renta, "Sin retención: se quitó en esta compra")
		pi.save()
		self.assertEqual(renta(pi), 20)
		pi.submit()
		self.assertEqual(saldo(self.cuenta, voucher_no=pi.name), 20)

	def test_quitar_la_retencion_de_toda_la_compra(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 300)).insert()
		pi.apply_tds = 0
		pi.save()
		self.assertEqual((renta(pi), pi.items[0].apply_tds), (0, 0))

	def test_cambiar_de_proveedor_o_de_articulo_vuelve_a_proponer(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 300)).insert()
		pi.supplier = self.proveedor("Códice Digital", empresa=True).name
		pi.update({"apply_tds": 0, "supplier_address": None})  # como hace el formulario de ERPNext
		pi.save()
		self.assertEqual(renta(pi), 0)
		pi.items[0].item_code = "Licencia"
		pi.save()
		self.assertEqual((renta(pi), pi.items[0].tax_withholding_category), (15, LICENCIAS))
		pi.items[0].item_code = "_Test Item"
		pi.save()
		self.assertEqual((renta(pi), pi.items[0].tax_withholding_category), (0, None))

	def test_avisos_de_la_linea(self):
		avisos = self.avisos_de(self.compra(self.proveedor(), ("Asesoría sin tipo", 1, 10)).insert)
		self.assertIn("DTE-RENTA-02: Sin inventario y sin «Tipo de renta»: Asesoría sin tipo.", avisos)
		empresa = self.proveedor("Financiera", empresa=True)
		self.assertIn("DTE-RENTA-06", self.avisos_de(self.compra(empresa, ("Préstamo", 1, 10)).insert))
		sin_nrc = self.proveedor("Sin NRC", empresa=True, dte_nrc=None)
		self.assertIn("DTE-RENTA-17", self.avisos_de(self.compra(sin_nrc, ("Reparación", 1, 10)).insert))
		irlandesa = self.proveedor("Irlandesa", "Ireland", empresa=True)
		de_2029 = self.compra(irlandesa, ("Reparación", 1, 10), fecha="2029-01-10")
		self.assertIn("DTE-RENTA-08", self.avisos_de(de_2029.insert))

	def test_bien_que_ya_estaba_en_el_pais(self):
		s = self.proveedor("Feria", empresa=True)
		s.dte_domiciliado = 0
		s.save()
		pi = self.compra(s, ("_Test Item", 1, 100))
		self.assertIn("DTE-RENTA-14", self.avisos_de(pi.insert))
		pi.items[0].tax_withholding_category = "Renta: Bien que ya estaba en el país"
		self.assertEqual(self.avisos_de(pi.save), "")
		self.assertEqual(renta(pi), 20)

	def test_faltan_datos_para_la_constancia(self):
		s = self.proveedor(tax_id=None)
		pi = self.compra(s, ("Reparación", 1, 100)).insert()
		self.assertError("DTE-RENTA-01", pi.submit)
		self.compra(s, ("_Test Item", 1, 100)).insert().submit()

	def test_la_constancia_pide_el_distrito_solo_en_el_salvador(self):
		s = self.proveedor()
		direccion = s.supplier_primary_address
		frappe.db.set_value("Address", direccion, "dte_distrito", None)
		pi = self.compra(s, ("Reparación", 1, 100)).insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			pi.submit()
		self.assertIn("falta el distrito de su dirección. Llénalo en la dirección", mensaje(cm))
		self.assertIn(f'href="{get_url_to_form("Address", direccion)}"', str(cm.exception))
		# La misma dirección se puede guardar sin él, por otro motivo.
		frappe.get_doc("Address", direccion).update({"phone": "2222-0000"}).save()
		frappe.get_doc("Address", direccion).update({"dte_distrito": "01-14-02"}).save()
		pi.reload()
		pi.submit()
		self.compra(self.proveedor("Irlandesa", "Ireland"), ("Reparación", 1, 100)).insert().submit()

	def test_numero_del_documento_del_proveedor(self):
		"""Se pide al validar, con renta o sin ella y también a un proveedor del exterior; nunca al guardar el borrador."""
		articulo = ("_Test Item", 1, 100)
		juan, irlandesa = self.proveedor(), self.proveedor("Irlandesa", "Ireland", empresa=True)
		for s in (juan, irlandesa):
			pi = self.compra(s, articulo, bill_no=" ").insert()
			self.assertError("DTE-COMPRA-01", pi.submit)
			self.assertTrue(self.pide_numero(pi))
		hecha = self.compra(juan, articulo).insert().submit()
		devolucion = make_debit_note(hecha.name)
		devolucion.bill_no = None
		excluido = self.proveedor("Vendedor de café", dte_sujeto_excluido=1)
		sucursal = self.proveedor("Sucursal")
		frappe.db.set_value(
			"Supplier", sucursal.name, {"is_internal_supplier": 1, "represents_company": EMPRESA}
		)
		frappe.clear_document_cache("Supplier", sucursal.name)
		saldo = self.compra(
			juan,
			{"item_name": "Saldo", "qty": 1, "rate": 5, "uom": "Nos"},
			bill_no=None,
			is_opening="Yes",
		)
		for pi in (saldo, self.compra(sucursal, articulo, bill_no=None)):
			self.assertFalse(self.pide_numero(pi))
		for pi in (devolucion, self.compra(excluido, articulo, bill_no=None)):
			self.assertFalse(self.pide_numero(pi))
			pi.insert().submit()
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo", 0)
		pi = self.compra(juan, articulo, bill_no=None)
		self.assertFalse(self.pide_numero(pi))
		pi.insert().submit()

	def test_la_compra_automatica_queda_en_borrador_hasta_tener_su_numero(self):
		juan, hoy = self.proveedor(), frappe.utils.today()
		frappe.db.set_value("Supplier", juan.name, "default_currency", "USD")
		plan = frappe.get_doc(
			{
				"doctype": "Subscription Plan",
				"plan_name": "Mantenimiento",
				"item": "Reparación",
				"currency": "USD",
				"price_determination": "Fixed Rate",
				"cost": 100,
				"billing_interval": "Month",
				"billing_interval_count": 1,
			}
		).insert()
		suscripcion = frappe.get_doc(
			{
				"doctype": "Subscription",
				"company": EMPRESA,
				"party_type": "Supplier",
				"party": juan.name,
				"start_date": hoy,
				"generate_invoice_at": "Beginning of the current subscription period",
				"submit_invoice": 1,
				"plans": [{"plan": plan.name, "qty": 1}],
			}
		).insert()
		suscripcion.process(hoy)
		repetida = self.compra(juan, ("Reparación", 1, 100), bill_no="15").insert().submit()
		repeticion = frappe.get_doc(
			{
				"doctype": "Auto Repeat",
				"reference_doctype": COMPRA,
				"reference_document": repetida.name,
				"frequency": "Monthly",
				"start_date": hoy,
				"submit_on_creation": 1,
			}
		)
		frappe.make_property_setter(
			{"doctype": COMPRA, "doctype_or_field": "DocType", "property": "allow_auto_repeat", "value": 1}
		)
		repeticion.insert()
		creadas = (
			frappe.get_last_doc(COMPRA, {"subscription": suscripcion.name}),
			repeticion.make_new_document(),
		)
		for pi in creadas:
			self.assertEqual((pi.docstatus, pi.bill_no), (0, None))
			with otro_dia(pi.posting_date):
				self.assertError(
					"DTE-COMPRA-01", frappe.get_doc(COMPRA, pi.name).submit
				)  # la valida una persona
			pi = frappe.get_doc(COMPRA, pi.name)
			pi.bill_no = "16"
			with otro_dia(pi.posting_date):
				self.assertEqual(pi.submit().docstatus, 1)

	def test_se_valida_por_la_api(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100)).insert()
		run_doc_method("submit", docs=pi.as_json())
		self.assertEqual(pi.reload().docstatus, 1)

	def pide_numero(self, pi):
		campos = ("company", "supplier", "is_return", "return_against", "is_opening")
		return valores_propuestos(
			COMPRA, documento=json.dumps(pi.as_dict(), default=str), **{c: pi.get(c) for c in campos}
		)["pide_numero"]

	def test_empresa_que_no_calcula(self):
		"""El artículo y el proveedor son de todas las empresas: en la otra, la compra se guarda sin renta."""
		s = self.proveedor()
		emisor(EMPRESA_2)
		pi = self.compra(s, ("Reparación", 1, 100)).insert()
		cuentas = {
			"income_account": None,
			"expense_account": "Cost of Goods Sold - _TC1",
			"cost_center": "Main - _TC1",
		}
		otra = self.compra(
			s, ("Reparación", 1, 100), company=EMPRESA_2, credit_to="Creditors - _TC1", currency="USD"
		)
		otra.items[0].update({**cuentas, "tax_withholding_category": pi.items[0].tax_withholding_category})
		otra.update({"tax_withholding_group": pi.tax_withholding_group, "apply_tds": 1})
		renta_compra.proponer(otra)
		self.assertEqual((otra.items[0].tax_withholding_category, otra.tax_withholding_group), (None, None))
		otra.items[0].tax_withholding_category = "Una propia"
		renta_compra.proponer(otra)
		self.assertEqual(otra.items[0].tax_withholding_category, "Una propia")

	def test_en_otra_moneda(self):
		por_pagar = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Acreedores EUR",
				"company": EMPRESA,
				"parent_account": frappe.db.get_value("Account", "Creditors - _TC", "parent_account"),
				"account_type": "Payable",
				"account_currency": "EUR",
			}
		).insert()
		berlin = self.proveedor("Berlin GmbH", "Germany", empresa=True, dte_nrc=None)
		pi = self.compra(
			berlin, ("Reparación", 1, 100), currency="EUR", conversion_rate=1.2, credit_to=por_pagar.name
		)
		self.assertNotIn("DTE-RENTA-03", self.avisos_de(pi.insert))
		pi.submit()
		self.assertEqual((renta(pi), pi.grand_total, saldo(self.cuenta, voucher_no=pi.name)), (20, 80, 24))
		c = frappe.db.get_value(constancia_renta.DT, {"documento": pi.name}, ["base", "renta"])
		self.assertEqual(c, (120, 24))

	def test_total_que_dice_la_factura_del_proveedor(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100), taxes=[dict(IVA)]).insert()
		self.assertEqual((pi.grand_total, renta_compra.total_del_proveedor(pi)), (103, 113))


class TestRentaAsumida(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		self.gasto = "_Test Account Cost for Goods Sold - _TC"
		self.nube = self.proveedor("Nube", "Canada", empresa=True, dte_asume_renta=1)

	def _con_cuenta(self):
		self.emisor.reload()
		self.emisor.cuenta_renta_asumida = self.gasto
		self.emisor.save()

	def test_el_proveedor_cobra_completo(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 1, 100), **PAGADA).insert()
		self.assertEqual((renta(pi), pi.grand_total, pi.paid_amount), (20, 100, 100))
		pi.items[0].rate = 200
		pi.paid_amount = 0
		pi.save()
		self.assertEqual((renta(pi), pi.grand_total, pi.paid_amount), (40, 200, 200))
		pi.submit()
		self.assertEqual(saldo(self.cuenta, voucher_no=pi.name), 40)
		self.assertEqual(saldo(self.gasto, voucher_no=pi.name), -240)
		self.assertEqual(pi.outstanding_amount, 0)

	def test_editar_la_descripcion_o_el_monto_no_duplica_el_gasto(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 1, 100)).insert()
		for cambio in ({"description": "Renta que pagamos por Nube"}, {"tax_amount": 5}):
			with self.subTest(cambio=cambio):
				next(t for t in pi.taxes if t.account_head == self.gasto).update(cambio)
				pi.save()
				pi.save()
				self.assertEqual((renta(pi), pi.grand_total, len(pi.taxes)), (20, 100, 2))

	def _otro_gasto(self, monto=7):
		return {
			"charge_type": "Actual",
			"category": "Total",
			"add_deduct_tax": "Add",
			"account_head": self.gasto,
			"description": "Multa",
			"tax_amount": monto,
			"cost_center": "_Test Cost Center - _TC",
		}

	def test_otro_gasto_en_la_misma_cuenta_no_se_pierde(self):
		self._con_cuenta()
		for asume, filas, total in ((1, 3, 107), (0, 2, 87)):
			with self.subTest(asume=asume):
				pi = self.compra(self.nube, ("Reparación", 1, 100), taxes=[self._otro_gasto()]).insert()
				pi.dte_asume_renta = asume
				pi.save()
				pi.save()
				self.assertEqual((len(pi.taxes), renta(pi), pi.grand_total), (filas, 20, total))
				self.assertEqual([t.tax_amount for t in pi.taxes if t.description == "Multa"], [7])

	def test_otro_gasto_igual_a_la_renta_no_la_reemplaza(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 1, 100), taxes=[self._otro_gasto(20)]).insert()
		self.assertEqual((len(pi.taxes), renta(pi), pi.grand_total), (3, 20, 120))
		nota = make_debit_note(pi.submit().name).insert()
		self.assertEqual((len(nota.taxes), renta(nota), nota.grand_total), (3, -20, -120))

	def test_las_filas_anteriores_a_la_marca(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 1, 100)).insert()
		fila = next(t for t in pi.taxes if t.account_head == self.gasto)
		fila.db_set({"dte_renta_asumida": 0, "description": "Renta que pagamos por Nube"})
		renta_asumida_marcada.execute()
		pi.reload()
		pi.save()
		self.assertEqual((len(pi.taxes), pi.grand_total), (2, 100))

	def test_devolver_la_mitad(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 2, 100)).insert().submit()
		nota = make_debit_note(pi.name)
		nota.items[0].qty = -1
		nota.insert().submit()
		self.assertEqual((renta(nota), nota.grand_total), (-20, -100))
		self.assertEqual(saldo(self.cuenta, voucher_no=["in", [pi.name, nota.name]]), 20)

	def test_quitarla_en_la_compra(self):
		self._con_cuenta()
		pi = self.compra(self.nube, ("Reparación", 1, 100)).insert()
		pi.dte_asume_renta = 0
		pi.save()
		self.assertEqual((pi.grand_total, pi.dte_asume_renta), (80, 0))
		propuesta = valores_propuestos(COMPRA, EMPRESA, supplier=self.nube.name)["renta"]
		self.assertEqual(propuesta, {"calcula": True, "constancia_entregada": False, "asume": 1})

	def test_sin_la_cuenta(self):
		self.assertError(
			"DTE-RENTA-05: Falta «Cuenta de renta asumida»",
			self.compra(self.nube, ("Reparación", 1, 100)).insert,
		)


class TestDevolucion(PruebaCompraConRenta):
	def devolver(self, pi, cantidad, **kw):
		nota = make_debit_note(pi.name)
		nota.items[0].qty = -cantidad
		nota.apply_tds = 0  # así la abre el formulario de ERPNext
		return nota.update(kw)

	def test_dos_devoluciones_parciales_de_una_compra_pagada(self):
		juan = self.proveedor()
		pi = self.compra(juan, ("Reparación", 10, 30), **PAGADA).insert().submit()
		self.assertEqual((renta(pi), pi.paid_amount, pi.outstanding_amount), (30, 270, 0))
		for cantidad, total, queda in ((4, -108, 18), (3, -81, 9), (3, -81, 0)):
			nota = self.devolver(pi, cantidad)
			self.assertNotIn("DTE-RENTA", self.avisos_de(nota.insert))
			nota.submit()
			self.assertEqual((nota.grand_total, nota.paid_amount, nota.outstanding_amount), (total, total, 0))
			self.assertEqual(saldo(self.cuenta, party=["is", "not set"]), queda)
		self.assertEqual(saldo("Creditors - _TC", party=juan.name), 0)
		siguiente = self.compra(juan, ("Reparación", 1, 200)).insert().submit()
		self.assertEqual(renta(siguiente), 20)

	def test_devolucion_parcial_con_iva(self):
		"""De 1,500.00 + IVA con 50.00 de renta se devuelven 4 de 10 licencias: 400.00 + 52.00 menos 20.00."""
		codice = self.proveedor("Códice Digital", empresa=True)
		for pagada in ({}, PAGADA):
			with self.subTest(pagada=bool(pagada)):
				pi = self.compra(
					codice, ("Licencia", 10, 100), ("_Test Item", 1, 500), taxes=[dict(IVA)], **pagada
				)
				pi.insert().submit()
				nota = self.devolver(pi, 4)
				nota.items = nota.items[:1]
				self.assertNotIn("DTE-RENTA-03", self.avisos_de(nota.insert))
				nota.submit()
				self.assertEqual((renta(nota), nota.grand_total), (-20, -432))
				if pagada:
					self.assertEqual((nota.paid_amount, nota.outstanding_amount), (-432, 0))

	def test_revierte_lo_que_llevo_la_compra(self):
		"""Aunque el proveedor cambie de grupo o el artículo de tipo."""
		juan = self.proveedor()
		pi = self.compra(juan, ("Reparación", 2, 100)).insert().submit()
		juan.reload()
		juan.update({"supplier_type": "Company", "dte_nrc": "1234567"}).save()
		frappe.db.set_value("Item", "Reparación", "dte_tipo_renta", None)
		frappe.clear_document_cache("Item", "Reparación")
		self.assertEqual(renta(self.devolver(pi, 1).insert()), -10)

	def test_devolver_en_otro_mes(self):
		hoy = getdate(today())
		antes = add_months(hoy, -1)
		pi = self.compra(self.proveedor(), ("Reparación", 2, 100), fecha=antes).insert().submit()
		avisos = self.avisos_de(self.devolver(pi, 1, posting_date=hoy, set_posting_time=1).insert)
		self.assertIn("DTE-RENTA-10: La renta de $10.00 se retuvo", avisos)
		self.assertNotIn(
			"DTE-RENTA-10",
			self.avisos_de(self.devolver(pi, 1, posting_date=antes, set_posting_time=1).insert),
		)
		self.assertIn("DTE-RENTA-10: La renta de $20.00 se retuvo", self.avisos_de(pi.cancel))

	def test_no_revierte_mas_de_lo_retenido(self):
		"""Con el precio subido, de una vez o entre dos devoluciones, la cuenta de renta quedaría en negativo."""
		pi = self.compra(self.proveedor(), ("Reparación", 2, 100)).insert().submit()
		cara = self.devolver(pi, 1)
		cara.items[0].rate = 500
		self.assertError(
			"DTE-RENTA-19: Esta devolución revierte $50.00 de renta por «Servicios» y de la compra quedan $20.00",
			cara.insert,
		)
		primera = self.devolver(pi, 1)
		primera.items[0].rate = 150
		primera.insert().submit()
		self.assertError("quedan $5.00 por revertir", self.devolver(pi, 1).insert)
		ultima = self.devolver(pi, 1)
		ultima.items[0].rate = 50
		ultima.insert().submit()
		self.assertEqual(saldo(self.cuenta), 0)

	def test_sin_decir_de_que_compra_es(self):
		juan = self.proveedor()
		nota = self.compra(juan, ("Reparación", -1, 100), is_return=1)
		self.assertNotIn("DTE-RENTA", self.avisos_de(nota.insert))
		nota.submit()
		self.assertEqual((renta(nota), nota.grand_total, saldo(self.cuenta)), (0, -100, 0))
		self.assertEqual(renta(self.compra(juan, ("Reparación", 1, 200)).insert()), 20)

	def test_cancelar_una_devolucion_de_una_compra_pagada(self):
		juan = self.proveedor()
		pi = self.compra(juan, ("Reparación", 10, 30), **PAGADA).insert().submit()
		nota = self.devolver(pi, 4).insert().submit()
		self.assertEqual(saldo(self.cuenta), 18)
		nota.cancel()
		self.assertEqual((saldo(self.cuenta), saldo("Creditors - _TC", party=juan.name)), (30, 0))
		otra = make_debit_note(pi.name).insert().submit()
		self.assertEqual((saldo(self.cuenta), otra.grand_total, otra.paid_amount), (0, -270, -270))

	def test_enmendar_conserva_el_cambio_de_la_persona(self):
		pi = self.compra(self.proveedor(), ("Reparación", 1, 100), ("Licencia", 1, 100)).insert()
		pi.items[0].apply_tds = 0
		pi.save()
		pi.submit()
		pi.cancel()
		nueva = frappe.copy_doc(pi)
		nueva.update({"docstatus": 0, "amended_from": pi.name, "tax_withholding_entries": []})
		self.assertEqual(renta(nueva.insert()), 10)


class TestAnticipo(PruebaCompraConRenta):
	def test_techo(self):
		"""Anticipo de 100.00 y factura de 300.00: 10.00 y 20.00."""
		juan = self.proveedor()
		pago = self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		self.assertEqual(
			(pago.total_taxes_and_charges, pago.dte_motivo_renta),
			(-10, "10 %: persona natural del país, art. 156"),
		)
		self.assertEqual(saldo("Cash - _TC", voucher_no=pago.name), 90)
		sin_asignar = self.compra(juan, ("Reparación", 1, 300)).insert()
		self.assertEqual(renta(sin_asignar), 30)
		aviso = retencion.aviso_al_validar(frappe.as_json(sin_asignar))
		self.assertIn(
			f"DTE-RENTA-04: Hay anticipos a este proveedor que ya retuvieron renta y no están asignados a esta compra: {pago.name} ($10.00)",
			aviso,
		)
		pi = self.compra(juan, ("Reparación", 1, 300), allocate_advances_automatically=1)
		self.assertNotIn("DTE-RENTA-03", self.avisos_de(pi.insert))
		self.assertEqual(renta(pi), 20)
		self.assertIsNone(retencion.aviso_al_validar(frappe.as_json(pi)))
		pi.submit()
		self.assertEqual(saldo(self.cuenta), 30)

	def test_cancelar_el_ya_asignado(self):
		"""Se cancela primero la compra: sin el anticipo, 100.00 de los 300.00 quedarían sin retener."""
		juan = self.proveedor()
		pago = self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		pi = self.compra(juan, ("Reparación", 1, 300), allocate_advances_automatically=1).insert().submit()
		self.assertError(
			f"DTE-RENTA-18: La renta de este anticipo ya se descontó en: {pi.name}", pago.reload().cancel
		)
		self.assertEqual(saldo(self.cuenta), 30)
		pi.reload().cancel()
		pago.reload().cancel()
		self.assertEqual(saldo(self.cuenta), 0)

	def test_devolver_toda_la_compra(self):
		"""Se devuelven también los 10.00 que retuvo el anticipo: el proveedor debe los 90.00 que recibió."""
		juan = self.proveedor()
		self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		pi = self.compra(juan, ("Reparación", 1, 300), allocate_advances_automatically=1).insert().submit()
		make_debit_note(pi.name).insert().submit()
		self.assertEqual((saldo(self.cuenta), saldo("Creditors - _TC", party=juan.name)), (0, -90))

	def test_asignado_en_parte(self):
		juan = self.proveedor()
		self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		pi = self.compra(juan, ("Reparación", 1, 300), allocate_advances_automatically=1).insert()
		pi.update({"allocate_advances_automatically": 0})
		pi.advances[0].allocated_amount = 50
		avisos = self.avisos_de(pi.save)
		self.assertEqual(renta(pi), 24.44)
		self.assertIn(
			"DTE-RENTA-03: La renta de esta compra es de $29.44 y la tabla de tasas pide $30.00", avisos
		)
		self.assertIn("anticipo que se asignó solo en parte", avisos)

	def test_de_otro_tipo(self):
		juan = self.proveedor()
		self.pago(juan, 100, dte_tipo_renta="Servicios").insert().submit()
		pi = self.compra(juan, ("Licencia", 1, 300), allocate_advances_automatically=1).insert()
		self.assertIn(
			"El anticipo asignado es de $100.00 por «Servicios»",
			retencion.aviso_al_validar(frappe.as_json(pi)),
		)

	def test_el_tipo_es_obligatorio(self):
		juan = self.proveedor()
		self.assertError("Elija el «Tipo de renta» de este anticipo", self.pago(juan, 100).insert)
		pago = self.pago(juan, 100, dte_tipo_renta="Ninguno: es un bien").insert()
		self.assertEqual((pago.total_taxes_and_charges, pago.apply_tds), (0, 0))
		pi = self.compra(juan, ("Reparación", 1, 100)).insert().submit()
		factura = {"reference_doctype": COMPRA, "reference_name": pi.name, "allocated_amount": 90}
		pago = self.pago(juan, 90, references=[factura]).insert().submit()
		self.assertEqual((pago.total_taxes_and_charges, pago.dte_tipo_renta), (0, None))

	def test_de_una_orden_de_compra(self):
		juan = self.proveedor()
		orden = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"company": EMPRESA,
				"supplier": juan.name,
				"currency": "USD",
				"conversion_rate": 1,
				"transaction_date": today(),
				"schedule_date": add_days(today(), 5),
				"items": [
					{"item_code": "Reparación", "qty": 1, "rate": 300, "schedule_date": add_days(today(), 5)}
				],
			}
		).insert()
		orden.submit()
		de_la_orden = {
			"reference_doctype": "Purchase Order",
			"reference_name": orden.name,
			"allocated_amount": 100,
		}
		pago = self.pago(juan, 100, references=[de_la_orden])
		self.assertEqual(renta_compra.del_pago(frappe.as_json(pago))["tipo"], "Servicios")
		pago.insert()
		self.assertEqual((pago.dte_tipo_renta, pago.total_taxes_and_charges), ("Servicios", -10))

	def test_el_formulario_del_pago(self):
		juan = self.proveedor()
		self.assertEqual(
			renta_compra.del_pago(frappe.as_json(self.pago(juan, 100))),
			{"calcula": True, "constancia_entregada": False, "tipo": None, "pregunta_lugar": False},
		)
		cobro = self.pago(juan, 100, payment_type="Receive")
		self.assertEqual(renta_compra.del_pago(json.dumps(cobro.as_dict(), default=str)), {"calcula": False})

	def test_anticipo_sin_datos_del_proveedor(self):
		pago = self.pago(self.proveedor(tax_id=None), 100, dte_tipo_renta="Servicios").insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			pago.submit()
		self.assertIn("DTE-RENTA-01", mensaje(cm))


class TestConFacturaDeSujetoExcluido(PruebaSujetoExcluido):
	def test_renta_de_un_servicio(self):
		"""reteRenta lleva los $30.00 que calculó el conector; la empresa no puede asumirla porque el FSEE la resta."""
		cuenta = cuenta_de_pasivo(EMPRESA)
		frappe.db.set_value("Account", cuenta, "account_currency", "USD")
		configuracion = frappe.get_doc("Emisor DTE", EMPRESA)
		configuracion.update({"calcular_renta": 1, "cuenta_renta_retenida": cuenta}).save()
		self.addCleanup(
			frappe.db.set_value, "Emisor DTE", EMPRESA, {"calcular_renta": 0, "cuenta_renta_retenida": None}
		)
		self.addCleanup(frappe.db.set_value, "Item", "_Test Item", "dte_tipo_renta", None)
		frappe.db.set_value("Item", "_Test Item", "dte_tipo_renta", "Servicios")
		frappe.clear_cache()
		self.proveedor.reload()
		self.proveedor.dte_asume_renta = 1
		self.proveedor.save()
		pi = self.compra("2", paid_amount=0, base_paid_amount=0)
		frappe.clear_messages()
		pi.insert()
		avisos = " ".join(m["message"] for m in frappe.get_message_log())
		self.assertIn("La empresa no puede asumir la renta", avisos)
		self.assertNotIn("una retención de renta de", avisos)
		self.assertEqual((renta(pi), pi.grand_total, pi.dte_asume_renta), (30, 270, 0))
		pi.submit()
		frappe.db.commit()
		pi.reload()
		resumen = json.loads(frappe.db.get_value("DTE", pi.dte, "documento_validado"))["resumen"]
		self.assertEqual((resumen["reteRenta"], resumen["totalPagar"]), (30, 270))
		constancia = constancia_renta.del_documento("Purchase Invoice", pi.name)
		self.assertEqual((constancia["estado"], constancia["acciones"]), ("Espera el sello", []))
		with mh():
			emision.emitir(pi.dte)
		constancia_renta.revisar()
		constancia_renta.emitir(constancia["nombre"])
		constancia = frappe.get_doc(constancia_renta.DT, constancia["nombre"])
		self.assertEqual((constancia.estado, constancia.renta), ("Falta firma", 30))
		self.assertIn(["Código de generación", pi.dte, 2], json.loads(constancia.datos)["respaldo"])
