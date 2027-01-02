"""DTE-CIERRE-01: con el período cerrado, la cuenta de una factura validada no cambia, porque sus asientos tampoco cambiarían."""

import frappe
from frappe.utils import add_days

from erpnext_dte_sv import bitacora
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import COMPRA, EMPRESA, SI, PruebaSujetoExcluido


class TestCambiarCuenta(PruebaSujetoExcluido):
	def setUp(self):
		super().setUp()
		self.hoy = bitacora.ahora_sv().date()
		self.addCleanup(frappe.db.set_value, "Company", EMPRESA, "accounts_frozen_till_date", None)

	def validadas(self):
		"""Una venta y una compra, con el campo de la cuenta de su línea."""
		with mh():
			return (self.validada(), "income_account"), (self.validar(self.compra()), "expense_account")

	def otra(self, cuenta):
		"""Una cuenta igual a la de la línea."""
		nueva = frappe.copy_doc(frappe.get_doc("Account", cuenta))
		nueva.account_name = f"Otra de {nueva.account_name} {frappe.generate_hash(length=6)}"
		return nueva.insert().name

	def cambiar(self, doc, campo):
		nueva = self.otra(doc.items[0].get(campo))
		doc.items[0].set(campo, nueva)
		doc.save()
		return nueva

	def en_la_contabilidad(self, doc, cuenta):
		return frappe.db.exists("GL Entry", {"voucher_no": doc.name, "account": cuenta, "is_cancelled": 0})

	def test_con_el_periodo_abierto_cambian_los_asientos(self):
		for doc, campo in self.validadas():
			dte = doc.dte
			nueva = self.cambiar(doc, campo)
			doc.reload()
			self.assertEqual((doc.items[0].get(campo), doc.dte), (nueva, dte))
			self.assertTrue(self.en_la_contabilidad(doc, nueva))

	def test_con_cada_cierre_se_rechaza(self):
		facturas = self.validadas()
		for cerrar in (self.congelar, self.cerrar_el_periodo, self.cerrar_el_ano):
			with self.subTest(cerrar.__name__):
				frappe.db.savepoint("abierto")
				cerrar()
				for doc, campo in facturas:
					doc.reload()
					antes = doc.items[0].get(campo)
					self.assertError("DTE-CIERRE-01", self.cambiar, doc, campo)
					self.assertEqual(
						frappe.db.get_value(doc.items[0].doctype, doc.items[0].name, campo), antes
					)
					doc.reload()
					doc.letter_head = None  # otro dato sí se puede guardar
					doc.save()
				frappe.db.rollback(save_point="abierto")

	def test_un_cierre_que_no_cubre_la_fecha_no_estorba(self):
		facturas = self.validadas()
		self.congelar(add_days(self.hoy, -1))
		self.cerrar_el_periodo(de="Journal Entry")
		for doc, campo in facturas:
			self.cambiar(doc, campo)

	def congelar(self, hasta=None):
		frappe.db.set_value("Company", EMPRESA, "accounts_frozen_till_date", hasta or self.hoy)

	def cerrar_el_periodo(self, de=None):
		periodo = frappe.new_doc("Accounting Period")
		periodo.update(
			{"period_name": "Cerrado", "company": EMPRESA, "start_date": self.hoy, "end_date": self.hoy}
		)
		for tipo in [de] if de else [SI, COMPRA]:
			periodo.append("closed_documents", {"document_type": tipo, "closed": 1})
		periodo.insert()

	def cerrar_el_ano(self):
		# Solo su registro: cerrar de verdad pide cuentas y existencias que no vienen al caso.
		cierre = frappe.new_doc("Period Closing Voucher")
		cierre.update({"name": "Cierre DTE", "company": EMPRESA, "period_end_date": self.hoy, "docstatus": 1})
		cierre.db_insert()
