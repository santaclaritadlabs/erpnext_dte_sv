"""Las facturas de saldo inicial («Es una entrada de apertura») no emiten DTE, y una operación nueva no pasa por una."""

import frappe
from frappe.utils import add_days

from erpnext_dte_sv import bitacora, eventos
from erpnext_dte_sv.reglas import factura as reglas
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	COMPRA,
	EMPRESA,
	SI,
	PruebaFactura,
	PruebaRetencion,
	PruebaSujetoExcluido,
	como,
	datos_mh,
	factura,
)
from erpnext_dte_sv.tests.utils_caja import usuario

VENDEDOR = "vendedor.saldos.dte@example.com"


def _temporal():
	cuenta = {"company": EMPRESA, "account_type": "Temporary", "is_group": 0}
	nombre = frappe.db.get_value("Account", cuenta)
	if not nombre:
		padre = {"account_name": "Temporary Opening", "parent_account": "Application of Funds (Assets) - _TC"}
		nombre = frappe.get_doc({"doctype": "Account", **padre, **cuenta}).insert().name
	frappe.db.set_value("Account", nombre, "account_currency", "USD")
	return nombre


def _hace_dos_meses():
	return add_days(bitacora.ahora_sv().date(), -60)


class CasosDeSaldoInicial:
	"""Los mismos casos en una venta y en una compra."""

	def sin_dte(self, doc):
		doc.reload()
		self.assertEqual((doc.docstatus, doc.dte, doc.dte_estado), (1, None, None))
		self.assertEqual(doc.dte_situacion, reglas.SALDO_INICIAL)
		self.assertFalse(doc.dte_tipo_dte or doc.dte_punto_venta or frappe.db.count("DTE"))

	def test_a_mano_con_su_fecha_o_con_la_de_hoy(self):
		with mh() as servidor:
			for fecha in (_hace_dos_meses(), bitacora.ahora_sv().date()):
				self.sin_dte(self.validar(self.saldo(posting_date=fecha)))
		self.assertFalse(servidor.recibidos)

	def test_con_la_herramienta_de_erpnext(self):
		frappe.db.commit()  # si una factura falla, la herramienta deshace todo
		persona = self.saldo().get("customer") or self.proveedor.name
		herramienta = frappe.new_doc("Opening Invoice Creation Tool")
		herramienta.update({"company": EMPRESA, "invoice_type": "Sales" if self.tipo == SI else "Purchase"})
		for fecha in (_hace_dos_meses(), bitacora.ahora_sv().date()):
			fila = {"party": persona, "posting_date": fecha, "due_date": fecha, "outstanding_amount": 113}
			herramienta.append("invoices", {**fila, "temporary_opening_account": _temporal()})
		nombres = herramienta.make_invoices()
		self.assertEqual(len(nombres), 2)
		for nombre in nombres:
			doc = frappe.get_doc(self.tipo, nombre)
			self.sin_dte(doc)
			self.assertEqual(doc.outstanding_amount, 113)

	def test_una_operacion_nueva_no_pasa_por_saldo_inicial(self):
		frappe.db.commit()  # cada error deshace lo anterior
		for cambio, texto in (
			({"cuenta": self.cuenta_normal}, "La línea 1 no usa la cuenta temporal"),
			({"update_stock": 1}, "no puede mover inventario"),
			({"taxes": [self.fila_de_iva()]}, "no lleva impuestos"),
		):
			self.assertIn(texto, self.error_al_validar(self.saldo(**cambio)))

	def fila_de_iva(self):
		return {
			"charge_type": "On Net Total",
			"account_head": datos_mh(),
			"rate": 13,
			"description": "IVA 13 %",
		}

	def test_solo_la_valida_contabilidad_o_administracion(self):
		frappe.db.commit()
		operativos = ["Accounts User", "Sales User", "Purchase User", "Stock User"]
		usuario(VENDEDOR, operativos)
		doc = self.saldo().insert()
		with (
			como(VENDEDOR),
			self.assertRaisesRegex(frappe.ValidationError, "Pide que la valide un usuario con"),
		):
			frappe.get_doc(self.tipo, doc.name).submit()
		for rol in ("Accounts Manager", "Administrador DTE", "System Manager"):
			usuario(VENDEDOR, [*operativos, rol])
			doc = self.saldo().insert()
			with como(VENDEDOR):
				frappe.get_doc(self.tipo, doc.name).submit()
			self.sin_dte(doc)

	def test_un_borrador_que_deja_de_ser_saldo_inicial_vuelve_a_pedir_los_datos(self):
		doc = self.saldo().insert()
		self.assertEqual((doc.dte_situacion, doc.dte_tipo_dte), (reglas.SALDO_INICIAL, None))
		doc.is_opening = "No"
		doc.save()
		self.assertFalse(doc.dte_situacion)
		self.assertTrue(doc.dte_tipo_dte and doc.dte_punto_venta)

	def test_el_formulario_dice_por_que_no_emite(self):
		datos = {"doctype": self.tipo, "company": EMPRESA, "is_opening": "Yes"}
		v = eventos.valores_propuestos(**datos)
		self.assertEqual((v["aplica"], v["saldo_inicial"]), (False, reglas.SALDO_INICIAL))
		self.assertFalse(eventos.valores_propuestos(**{**datos, "is_opening": "No"}).get("saldo_inicial"))


class TestSaldoInicialDeVenta(CasosDeSaldoInicial, PruebaFactura):
	tipo = SI
	cuenta_normal = "Cash - _TC"  # ERPNext rechaza una cuenta de ingresos, pero no una de balance

	def setUp(self):
		super().setUp()
		# La herramienta usa la cuenta por cobrar de la empresa, que ERPNext trae en INR; las demás pruebas cuentan con eso.
		self.addCleanup(
			self.moneda_por_cobrar, frappe.db.get_value("Account", "Debtors - _TC", "account_currency")
		)
		self.moneda_por_cobrar("USD")

	def moneda_por_cobrar(self, moneda):
		frappe.db.set_value("Account", "Debtors - _TC", "account_currency", moneda)
		frappe.db.commit()
		frappe.clear_cache(doctype="Account")

	def saldo(self, cuenta=None, **valores):
		si = factura()
		si.update({"is_opening": "Yes", "taxes": [], **valores})
		si.items[0].income_account = cuenta or _temporal()
		return si

	def test_la_nota_de_un_saldo_inicial_se_detiene_como_antes(self):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		si = self.validar(self.saldo())
		nota = make_return_doc(SI, si.name)
		self.assertEqual(nota.is_opening, "Yes")
		self.assertRegex(self.error_al_validar(nota), "DTE-(NOTA-02|RET-01)")


class TestSaldoInicialDeCompra(CasosDeSaldoInicial, PruebaSujetoExcluido):
	tipo = COMPRA
	cuenta_normal = "Stock In Hand - _TC"

	def saldo(self, cuenta=None, **valores):
		pi = self.compra(is_paid=0, paid_amount=0, base_paid_amount=0)
		pi.update({"is_opening": "Yes", **valores})
		pi.items[0].expense_account = cuenta or _temporal()
		return pi

	def test_la_marca_no_se_cambia_despues_de_validar(self):
		pi = self.validar(self.saldo())
		pi.is_opening = "No"
		with self.assertRaisesRegex(frappe.ValidationError, "no se cambia después de validarla"):
			pi.save()
		pi.reload()
		pi.items[0].expense_account = self.cuenta_normal
		with self.assertRaisesRegex(frappe.ValidationError, "La línea 1 no usa la cuenta temporal"):
			pi.save()


class TestSaldoInicialConRetencion(PruebaRetencion):
	def test_el_saldo_no_cambia(self):
		"""Un borrador con la fila de retención del 1 % que pasa a ser saldo inicial la pierde."""
		pi = self.compra().insert()
		self.assertTrue(any(t.description.startswith("Retención") for t in pi.taxes))
		antes = pi.grand_total
		pi.is_opening = "Yes"
		pi.save()
		self.assertFalse(any(t.description.startswith("Retención") for t in pi.taxes))
		self.assertGreater(pi.grand_total, antes)
