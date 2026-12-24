"""ESP-016: la renta que un cliente retiene al pagar, su constancia, el informe y el recordatorio."""

import datetime
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.desk.query_report import run

from erpnext_dte_sv import bitacora, datos, renta_cobro
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta, factura

INFORME = "Renta retenida por clientes"


class TestRentaDeClientes(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Account", {"company": EMPRESA}, "account_currency", "USD")
		self.activo = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": "Renta retenida por clientes",
					"company": EMPRESA,
					"parent_account": "Current Assets - _TC",
					"account_currency": "USD",
				}
			)
			.insert()
			.name
		)
		self.emisor.reload()
		self.emisor.cuenta_renta_clientes = self.activo
		self.emisor.save()
		cliente = frappe.get_doc("Customer", "_Test Customer")
		cliente.db_set({"customer_type": "Company", "default_currency": "USD"})
		casa = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Cliente",
				"address_type": "Billing",
				"address_line1": "Calle 1",
				"city": "San Salvador",
				"country": "El Salvador",
				"links": [{"link_doctype": "Customer", "link_name": cliente.name}],
			}
		).insert()
		cliente.db_set("customer_primary_address", casa.name)
		frappe.clear_cache()

	def venta(self, item, monto):
		"""Más 13 % de IVA. El DTE no cambia con la renta: aquí la venta va sin él."""
		with patch.object(datos, "emisor_activo", return_value=False):
			return factura(item=item, rate=round(monto * 1.13, 2), qty=1, currency="USD").submit()

	def licencia(self):
		return self.venta("Licencia", 1000)

	def cobro(self, si, recibido, *filas):
		pe = get_payment_entry("Sales Invoice", si.name, bank_account="Cash - _TC")
		pe.update(
			{
				"paid_amount": recibido,
				"received_amount": recibido,
				"reference_no": "1",
				"reference_date": pe.posting_date,
			}
		)
		pe.references[0].allocated_amount = min(recibido, si.outstanding_amount)
		for base, monto in filas:
			pe.append(renta_cobro.TABLA, {"factura": si.name, "base": base, "tasa": 5, "monto": monto})
		return pe

	def propuesta(self, pe):
		return renta_cobro.del_cobro(pe.as_json())

	def archivo(self, **kw):
		return (
			frappe.get_doc(
				{"doctype": "File", "file_name": "constancia.txt", "is_private": 1, "content": "x", **kw}
			)
			.insert()
			.file_url
		)

	def informe(self, **filtros):
		filtros = {"company": EMPRESA, "from_date": "2000-01-01", "to_date": "2099-12-31", **filtros}
		return [f for f in run(INFORME, filtros)["result"] if isinstance(f, dict)]

	def test_venta_y_cobro_de_una_licencia(self):
		si = self.licencia()
		self.assertEqual((si.grand_total, si.total_taxes_and_charges), (1130, 130))
		pe = self.cobro(si, 1080)
		p = self.propuesta(pe)
		self.assertEqual(p["pregunta"], "Este cliente pudo retenerte $50.00 de renta. ¿Lo hizo?")
		self.assertEqual(
			p["filas"], [{"factura": si.name, "base": 1000, "tasa": 5, "monto": 50, "completa": 0}]
		)
		pe.append(renta_cobro.TABLA, {"factura": si.name, "base": 1000, "tasa": 5})
		pe.insert()
		self.assertEqual(
			[(d.account, d.amount, d.description) for d in pe.deductions],
			[(self.activo, 50, f"Renta retenida por el cliente en {si.name}")],
		)
		self.assertEqual(
			(pe.references[0].allocated_amount, pe.unallocated_amount, pe.difference_amount), (1130, 0, 0)
		)
		self.assertEqual(self.propuesta(pe)["filas"], [])
		pe.submit()
		self.assertEqual(si.reload().outstanding_amount, 0)
		saldo = frappe.get_all(
			"GL Entry", {"voucher_no": pe.name, "account": self.activo, "is_cancelled": 0}, pluck="debit"
		)
		self.assertEqual(saldo, [50])

	def test_guardar_dos_veces_y_quitar_la_fila(self):
		si = self.licencia()
		pe = self.cobro(si, 1080, (1000, 50)).insert()
		pe.save()
		self.assertEqual((len(pe.deductions), pe.references[0].allocated_amount), (1, 1130))
		pe.set(renta_cobro.TABLA, [])
		pe.save()
		self.assertEqual(pe.deductions, [])

	def test_cobro_parcial_y_el_resto(self):
		si = self.licencia()
		pe = self.cobro(si, 540)
		self.assertEqual([(f["base"], f["monto"]) for f in self.propuesta(pe)["filas"]], [(500, 25)])
		self.cobro(si, 540, (500, 25)).insert().submit()
		self.assertEqual(si.reload().outstanding_amount, 565)
		resto = self.cobro(si, 565)
		self.assertEqual(
			[(f["base"], f["monto"], f["completa"]) for f in self.propuesta(resto)["filas"]], [(500, 25, 1)]
		)
		with self.assertRaisesRegex(frappe.ValidationError, "ya se registraron \\$500.00"):
			self.cobro(si, 540, (501, 25)).insert()
		self.cobro(si, 540, (500, 25)).insert().submit()
		self.assertEqual(si.reload().outstanding_amount, 0)

	def test_un_pago_de_dos_facturas(self):
		"""Una con renta y otra sin ella."""
		licencia, bien = self.licencia(), self.venta("_Test Item", 100)
		pe = self.cobro(licencia, 1193)
		pe.references[0].allocated_amount = 1080
		pe.append(
			"references",
			{"reference_doctype": "Sales Invoice", "reference_name": bien.name, "allocated_amount": 113},
		)
		self.assertEqual([f["factura"] for f in self.propuesta(pe)["filas"]], [licencia.name])
		pe.append(renta_cobro.TABLA, {"factura": licencia.name, "base": 1000, "tasa": 5, "monto": 50})
		pe.insert().submit()
		self.assertEqual((licencia.reload().outstanding_amount, bien.reload().outstanding_amount), (0, 0))

	def test_a_quien_no_se_le_propone(self):
		pe = self.cobro(self.licencia(), 1080)
		frappe.db.set_value("Customer", "_Test Customer", "customer_type", "Individual")
		frappe.clear_cache()
		self.assertEqual(self.propuesta(pe)["filas"], [])
		frappe.db.set_value("Customer", "_Test Customer", "customer_type", "Company")
		casa = frappe.db.get_value("Customer", "_Test Customer", "customer_primary_address")
		frappe.db.set_value("Address", casa, "country", "Guatemala")
		frappe.clear_cache()
		self.assertEqual(self.propuesta(pe)["filas"], [])

	def test_lo_que_no_se_acepta(self):
		si, otra = self.licencia(), self.licencia()
		pe = self.cobro(si, 1080, (1000, 50))
		pe.get(renta_cobro.TABLA)[0].factura = otra.name
		self.assertError("no está en las referencias de este pago", pe.insert)
		self.assertError("mayor que cero y menor que la base", self.cobro(si, 1080, (1000, -50)).insert)
		self.assertError("pasa del valor sin IVA", self.cobro(si, 1080, (1130, 50)).insert)
		self.assertError("pasa del valor sin IVA", self.cobro(si, 1080, (1000, 50), (1000, 50)).insert)
		self.emisor.reload()
		self.emisor.cuenta_renta_clientes = None
		self.emisor.save()
		self.assertError(
			"DTE-RENTA-05: Falta «Cuenta de renta retenida por clientes»",
			self.cobro(si, 1080, (1000, 50)).insert,
		)

	def test_aviso_de_un_monto_que_no_sale_de_la_tasa(self):
		si = self.licencia()
		self.cobro(si, 1080, (1000, 50)).insert()
		self.assertNotIn("Compárelo con la constancia", str(frappe.get_message_log()))
		self.cobro(si, 131, (1000, 999)).insert()
		self.assertIn("fila 1: el monto es de $999.00", str(frappe.get_message_log()))

	def test_sin_el_calculo_no_hay_tabla(self):
		si = self.licencia()
		self.emisor.reload()
		self.emisor.calcular_renta = 0
		self.emisor.save()
		pe = self.cobro(si, 1080, (1000, 50))
		self.assertEqual(self.propuesta(pe), {"aplica": False})
		pe.insert()
		self.assertEqual((pe.get(renta_cobro.TABLA), pe.deductions), ([], []))

	def test_la_constancia_llega_despues(self):
		si = self.licencia()
		pe = self.cobro(si, 1080, (1000, 50)).insert().submit()
		self.assertEqual([f["pago"] for f in self.informe(sin_constancia=1)], [pe.name])
		fila = pe.get(renta_cobro.TABLA)[0]
		fila.constancia = self.archivo(is_private=0)
		self.assertError("es un archivo público", pe.save)
		pe.reload()
		fila = pe.get(renta_cobro.TABLA)[0]
		fila.update(
			{"constancia": self.archivo(), "numero_constancia": "77", "fecha_constancia": pe.posting_date}
		)
		pe.save()
		self.assertEqual(self.informe(sin_constancia=1), [])
		f = self.informe()[0]
		self.assertEqual(
			(f["factura"], f["base"], f["monto"], f["numero_constancia"]), (si.name, 1000, 50, "77")
		)
		pe.append(renta_cobro.TABLA, {"factura": si.name, "base": 1, "tasa": 5, "monto": 0.05})
		self.assertError("solo se puede completar la constancia", pe.save)
		pe.reload()
		pe.get(renta_cobro.TABLA)[0].monto = 20
		with self.assertRaises(frappe.UpdateAfterSubmitError):
			pe.save()
		pe.reload().cancel()
		self.assertEqual(self.informe(), [])

	def test_recordatorio_una_vez_al_mes(self):
		self.cobro(self.licencia(), 1080, (1000, 50)).insert().submit()
		avisos = {"subject": ["like", "[DTE-RENTA-11]%"], "document_name": EMPRESA}
		quien = patch.multiple(
			datos, contadores=lambda: ["test@example.com"], administradores=lambda: ["test@example.com"]
		)

		def correr(dia):
			with quien, patch.object(bitacora, "ahora_sv", lambda: datetime.datetime(2027, 2, dia, 8)):
				renta_cobro.recordar()
			return frappe.db.count("Notification Log", avisos)

		self.assertEqual([correr(1), correr(2)], [1, 1])

	def test_retencion_de_erpnext_en_una_venta(self):
		si = factura(item="Licencia", rate=1000, qty=1)
		si.append("tax_withholding_entries", {"withholding_amount": 50})
		self.assertError("DTE-RENTA-13", renta_cobro.revisar_venta, si)
