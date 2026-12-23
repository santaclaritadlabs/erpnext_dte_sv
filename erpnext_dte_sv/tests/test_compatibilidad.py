"""Pruebas de compatibilidad con ERPNext (RNF-084). Si una falla, esa versión de ERPNext no se declara
soportada. CMP-01 está en test_cajas.py."""

import frappe

from erpnext_dte_sv.install import campos_de_documento, campos_de_erpnext
from erpnext_dte_sv.tests.utils import PruebaDTE

# Campos de ERPNext que usa el conector: (doctype, campo, tipo)
CAMPOS_DE_ERPNEXT = [
	("Company", "tax_id", "Data"),
	("Company", "company_name", "Data"),
	("Company", "abbr", "Data"),
	("Customer", "tax_id", "Data"),
	("Customer", "customer_type", "Select"),
	("Supplier", "tax_id", "Data"),
	("Supplier", "supplier_type", "Select"),
	("Supplier", "supplier_primary_address", "Link"),
	("Address", "country", "Link"),
	("Address", "address_title", "Data"),
	("Address", "state", "Data"),
	("Country", "code", "Data"),
	("Tax Withholding Category", "rates", "Table"),
	("Tax Withholding Category", "accounts", "Table"),
	("Tax Withholding Category", "tax_deduction_basis", "Select"),
	("Tax Withholding Category", "tax_on_excess_amount", "Check"),
	("Tax Withholding Category", "round_off_tax_amount", "Check"),
	("Tax Withholding Category", "disable_cumulative_threshold", "Check"),
	("Tax Withholding Category", "disable_transaction_threshold", "Check"),
	("Tax Withholding Rate", "tax_withholding_group", "Link"),
	("Tax Withholding Rate", "tax_withholding_rate", "Float"),
	("Item", "is_stock_item", "Check"),
	("Account", "account_type", "Select"),
	("Sales Invoice", "is_consolidated", "Check"),
	("Stock Entry", "purpose", "Select"),
	("Stock Entry", "total_incoming_value", "Currency"),
	("Stock Entry Detail", "s_warehouse", "Link"),
	("Stock Entry Detail", "t_warehouse", "Link"),
	("Stock Entry Detail", "amount", "Currency"),
	("Sales Invoice", "is_return", "Check"),
	("Sales Invoice", "is_debit_note", "Check"),
	("Sales Invoice", "pos_profile", "Link"),
	("Sales Invoice", "due_date", "Date"),
	("Sales Invoice", "posting_date", "Date"),
	("POS Invoice", "is_return", "Check"),
	("POS Invoice", "pos_profile", "Link"),
	("POS Invoice", "consolidated_invoice", "Link"),
	("Purchase Invoice", "is_return", "Check"),
	("Purchase Invoice", "is_paid", "Check"),
	("Purchase Invoice", "paid_amount", "Currency"),
	("Purchase Invoice", "mode_of_payment", "Link"),
	("Purchase Invoice", "outstanding_amount", "Currency"),
	("Purchase Invoice", "tax_withholding_entries", "Table"),
	("Purchase Invoice", "apply_tds", "Check"),
	("Purchase Invoice", "tax_withholding_group", "Link"),
	("Purchase Invoice", "advances", "Table"),
	("Purchase Invoice Item", "apply_tds", "Check"),
	("Purchase Invoice Item", "tax_withholding_category", "Link"),
	("Payment Entry", "apply_tds", "Check"),
	("Payment Entry", "tax_withholding_category", "Link"),
	("Payment Entry", "tax_withholding_group", "Link"),
	("Payment Entry", "tax_withholding_entries", "Table"),
	("Payment Entry", "unallocated_amount", "Currency"),
	("Purchase Taxes and Charges", "is_tax_withholding_account", "Check"),
	("Tax Withholding Entry", "taxable_name", "Dynamic Link"),
	("Tax Withholding Entry", "withholding_name", "Dynamic Link"),
	("Tax Withholding Entry", "withholding_amount", "Currency"),
	("Tax Withholding Entry", "taxable_amount", "Currency"),
	("Tax Withholding Entry", "tax_rate", "Percent"),
	("Tax Withholding Entry", "withholding_date", "Date"),
	("POS Profile", "company", "Link"),
	("POS Profile", "disabled", "Check"),
	("POS Settings", "invoice_type", "Select"),
	("POS Invoice Merge Log", "consolidated_invoice", "Link"),
	("POS Invoice Merge Log", "consolidated_credit_note", "Link"),
]


class TestCMP02Campos(PruebaDTE):
	def test_campos_de_erpnext_que_usa_el_conector(self):
		for dt, campo, tipo in CAMPOS_DE_ERPNEXT:
			df = frappe.get_meta(dt).get_field(campo)
			self.assertIsNotNone(df, f"{dt}.{campo} ya no existe")
			self.assertEqual(df.fieldtype, tipo, f"{dt}.{campo}")
		opciones = frappe.get_meta("POS Settings").get_field("invoice_type").options.split("\n")
		self.assertEqual(set(opciones) & {"Sales Invoice", "POS Invoice"}, {"Sales Invoice", "POS Invoice"})

	def test_campos_agregados_instalados(self):
		esperados = {
			**campos_de_erpnext(),
			**campos_de_documento("Sales Invoice"),
			**campos_de_documento("POS Invoice"),
			**campos_de_documento("Purchase Invoice"),
		}
		for dt, campos in esperados.items():
			for c in campos:
				self.assertTrue(frappe.get_meta(dt).has_field(c["fieldname"]), f"{dt}.{c['fieldname']}")


class TestCMP03Paises(PruebaDTE):
	def test_cada_pais_del_mh_existe_en_erpnext(self):
		erpnext = {c.upper() for c in frappe.get_all("Country", pluck="code") if c}
		faltan = [c for c in frappe.get_all("Pais MH", pluck="codigo") if c not in erpnext]
		self.assertEqual(faltan, [])
