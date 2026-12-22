"""Cajas, cajeros y artículos con existencias para las pruebas de punto de venta (sin pruebas propias)."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.pos_closing_entry import pos_closing_entry
from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening
from erpnext.accounts.doctype.pos_opening_entry.test_pos_opening_entry import create_opening_entry
from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile
from erpnext.stock.doctype.item.test_item import make_item
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from frappe.utils import flt

from erpnext_dte_sv import caja, emision
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	PI,
	SI,
	PruebaFactura,
	como,
	datos_mh,
)

CAJERO, ENCARGADO = "cajero.dte@example.com", "encargado.dte@example.com"
ALMACEN = "Stores - _TC"
CLIENTE_2 = "_Test Customer 1"
LOTE = {"has_batch_no": 1, "create_new_batch": 1, "batch_number_series": "TL-.####"}
SERIE = {"has_serial_no": 1, "serial_no_series": "TS-.####"}


def usuario(correo, roles):
	if not frappe.db.exists("User", correo):
		frappe.get_doc(
			{"doctype": "User", "email": correo, "first_name": correo.split(".")[0], "send_welcome_email": 0}
		).insert()
	u = frappe.get_doc("User", correo)
	u.set("roles", [{"role": r} for r in roles])
	u.save()


def borrar_cajas():
	"""La corrección empieza deshaciendo la transacción, así que cada prueba confirma sus datos: aquí se borran."""
	documentos = (
		"POS Opening Entry",
		"POS Closing Entry",
		"POS Invoice Merge Log",
		SI,
		PI,
		"Delivery Note",
		"Sales Order",
		"Serial and Batch Bundle",
		"Stock Entry",
	)
	for dt in documentos:
		for campo in frappe.get_meta(dt).get_table_fields():
			frappe.db.delete(campo.options, {"parenttype": dt})
		frappe.db.delete(dt)
	for dt in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry", "Bin", "Repost Item Valuation"):
		frappe.db.delete(dt)


class PruebaCaja(PruebaFactura):
	"""Un cajero con su caja y su turno, un encargado y artículos con existencias contadas."""

	modo = SI

	def setUp(self):
		super().setUp()
		borrar_cajas()
		frappe.db.set_single_value("POS Settings", "invoice_type", self.modo)
		# ERPNext trae las cuentas de su empresa de prueba en INR; el DTE solo admite USD.
		self.en_inr = frappe.get_all("Account", {"company": EMPRESA, "account_currency": "INR"}, pluck="name")
		self.moneda_de_las_cuentas("USD")
		frappe.flags.company_currency = {}  # ERPNext recuerda la moneda que la empresa tenía antes de las pruebas
		frappe.db.set_value("Company", EMPRESA, "default_warehouse_for_sales_return", None)
		usuario(CAJERO, ["Accounts User"])
		usuario(ENCARGADO, ["Sales Manager", "Accounts Manager", "Sales User"])
		self.perfil = make_pos_profile(currency="USD", warehouse=ALMACEN, income_account="Sales - _TC")
		self.perfil.update({"update_stock": 1, "write_off_limit": 1})
		self.perfil.save()
		self.pdv.pos_profile = self.perfil.name
		self.pdv.save()
		self.articulo = self.con_existencias("TETERA-DTE", 1)
		self.turno = self.abrir()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		borrar_cajas()
		frappe.db.set_single_value("POS Settings", "invoice_type", SI)
		self.moneda_de_las_cuentas("INR")
		frappe.db.commit()
		super().tearDown()

	def moneda_de_las_cuentas(self, moneda):
		frappe.db.set_value("Account", {"name": ["in", self.en_inr]}, "account_currency", moneda)
		frappe.clear_cache(doctype="Account")

	def con_existencias(self, codigo, cantidad, **propiedades):
		articulo = make_item(
			codigo, {"is_stock_item": 1, "stock_uom": "Nos", "dte_tipo_item": "1", **propiedades}
		).name
		frappe.db.set_value("Item", articulo, "dte_tipo_item", "1")
		make_stock_entry(item_code=articulo, to_warehouse=ALMACEN, qty=cantidad, basic_rate=1)
		return articulo

	def abrir(self, perfil=None, cajero=CAJERO):
		apertura = create_opening_entry(perfil or self.perfil, cajero, get_obj=True)
		frappe.db.commit()
		return apertura

	def vender(self, articulo=None, cantidad=1, **valores):
		"""Una venta de $20 cobrada en efectivo por el cajero."""
		with como(CAJERO):
			venta = frappe.get_doc(
				{
					"doctype": self.modo,
					"company": EMPRESA,
					"customer": "_Test Customer",
					"is_pos": 1,
					"is_created_using_pos": 1,
					"update_stock": 1,
					"pos_profile": self.perfil.name,
					"currency": "USD",
					"contact_email": "cliente@example.com",
					"items": [
						{
							"item_code": articulo or self.articulo,
							"qty": cantidad,
							"rate": 20,
							"warehouse": ALMACEN,
						}
					],
					"payments": [{"mode_of_payment": "Cash", "amount": 20 * cantidad}],
					"taxes": [
						{
							"charge_type": "On Net Total",
							"account_head": datos_mh(),
							"rate": 13,
							"included_in_print_rate": 1,
							"description": "IVA 13 %",
						}
					],
					**valores,
				}
			).insert()
			venta.submit()
		frappe.db.commit()
		return venta.reload()

	def cerrar(self, turno, cajero=CAJERO):
		# La pantalla del cierre pide la lista por HTTP, donde responde el conector (override_whitelisted_methods).
		with como(cajero), patch.object(pos_closing_entry, "get_invoices", caja.facturas_del_turno):
			cierre = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", turno.name))
		for pago in cierre.payment_reconciliation:
			pago.closing_amount = pago.expected_amount
		cierre.insert()
		cierre.submit()
		frappe.db.commit()
		return cierre

	def efectivo(self, cierre):
		return sum(flt(p.expected_amount) for p in cierre.payment_reconciliation)

	def ventas_del(self, cierre):
		return {
			r.get("sales_invoice") or r.get("pos_invoice")
			for r in cierre.sales_invoices + cierre.pos_invoices
		}

	def rechazar(self, venta):
		with mh(SimuladorMH().rechazar_recepcion("020", "[receptor.nombre] DATO INCORRECTO")):
			emision.emitir(venta.dte)
		frappe.db.commit()

	def rechazada_y_cerrada(self, **kw):
		"""Venta de una caja que cerró con su DTE en espera, que el MH rechaza después, y un turno nuevo."""
		venta = self.vender(**kw)
		self.cierre = self.cerrar(self.turno)
		self.turno = self.abrir()
		self.rechazar(venta)
		return venta.reload()

	def corregir(self, venta, turno=None, **cambios):
		"""Como la hace el encargado, con los datos que propone el cuadro."""
		with como(ENCARGADO):
			d = caja.datos_del_cuadro(venta.doctype, venta.name)
			propuestos = {c: d[c] for c in ("cliente", "direccion", "correo", "telefono", "lineas")}
			nueva = caja.corregir(
				venta.doctype,
				venta.name,
				(turno or self.turno).name,
				frappe.as_json({**propuestos, **cambios}),
			)
		frappe.db.commit()
		return frappe.get_doc(venta.doctype, nueva)

	def devolucion_de(self, venta):
		return frappe.get_doc(venta.doctype, {"return_against": venta.name, "docstatus": 1})

	def boton(self, venta, quien=ENCARGADO):
		with como(quien):
			return caja.de_la_venta(venta.doctype, venta.name)["boton"]
