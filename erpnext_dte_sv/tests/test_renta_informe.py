"""ESP-016: el informe «Renta retenida a proveedores», mes a mes, contra la cuenta contable."""

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.desk.query_report import run

from erpnext_dte_sv import impresion
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta

INFORME = "Renta retenida a proveedores"
PAGADA = {"is_paid": 1, "mode_of_payment": "Cash", "cash_bank_account": "Cash - _TC"}


class TestInformeDeRenta(PruebaCompraConRenta):
	def informe(self, mes, vista="Detalle"):
		"""Las filas. La cuenta tiene que cuadrar siempre."""
		r = run(INFORME, {"company": EMPRESA, "ano": 2027, "mes": str(mes), "vista": vista})
		self.assertEqual([x["value"] for x in r["report_summary"]][2], 0)
		self.total = r["report_summary"][0]["value"]
		return r["result"]

	def resumen(self, mes):
		return [
			(f["fila"], f["proveedores"], f["base"], f["renta"]) for f in self.informe(mes, "Resumen del F14")
		]

	def devolver(self, pi, cantidad, fecha):
		nota = make_debit_note(pi.name)
		nota.items[0].qty = -cantidad
		return nota.update({"posting_date": fecha, "set_posting_time": 1}).insert().submit()

	def test_detalle_y_resumen_del_mes(self):
		ana, luis = self.proveedor("Ana"), self.proveedor("Luis")
		maple = self.proveedor("Maple", "Canada", empresa=True)
		for quien, monto in ((ana, 300), (luis, 200), (luis, 100), (maple, 1000)):
			self.compra(quien, ("Reparación", 1, monto), fecha="2027-01-15").insert().submit()
		# Una empresa del país no lleva retención en servicios: 0 % no va
		self.compra(
			self.proveedor("Códice", empresa=True), ("Reparación", 1, 50), fecha="2027-01-15"
		).insert().submit()
		filas = self.informe(1)
		self.assertEqual(len(filas), 4)
		f = next(f for f in filas if f["proveedor"] == maple.name)
		self.assertEqual(
			(f["base"], f["tasa"], f["renta"], f["grupo"], f["pais"], f["donde"], f["articulo"]),
			(1000, 20, 200, "No domiciliado", "Canadá", "70", "CT, art. 158"),
		)
		self.assertTrue(f["constancia"].startswith("RENTA-2027-"))
		self.assertEqual(self.resumen(1), [("31", 2, 600, 60), ("70", 1, 1000, 200)])
		self.assertEqual(self.resumen(2), [])
		self.assertEqual(self.resumen(0), [("31", 2, 600, 60), ("70", 1, 1000, 200)])

	def test_anticipo_y_factura_en_meses_distintos(self):
		juan = self.proveedor()
		self.pago(juan, 100, dte_tipo_renta="Servicios", posting_date="2027-01-20").insert().submit()
		pi = self.compra(juan, ("Reparación", 3, 100), fecha="2027-02-10", allocate_advances_automatically=1)
		pi.insert().submit()
		self.assertEqual((self.resumen(1), self.resumen(2)), ([("31", 1, 100, 10)], [("31", 1, 200, 20)]))
		# Devolver todo en febrero: lo de febrero se resta y lo del anticipo de enero va aparte
		self.devolver(pi, 3, "2027-02-20")
		self.assertEqual(self.resumen(2), [("Devoluciones de un mes anterior", 1, -100, -10)])
		self.assertEqual(self.resumen(1), [("31", 1, 100, 10)])

	def test_devoluciones_del_mismo_mes_y_de_otro(self):
		pi = (
			self.compra(self.proveedor(), ("Reparación", 10, 30), fecha="2027-03-05", **PAGADA)
			.insert()
			.submit()
		)
		self.devolver(pi, 4, "2027-03-25")
		self.assertEqual(self.resumen(3), [("31", 1, 180, 18)])
		self.devolver(pi, 3, "2027-04-10")
		self.assertEqual(self.resumen(3), [("31", 1, 180, 18)])
		self.assertEqual(self.resumen(4), [("Devoluciones de un mes anterior", 1, -90, -9)])
		self.assertEqual([f["renta"] for f in self.informe(0)], [30, -12, -9])

	def test_retencion_agregada_a_mano(self):
		"""Una empresa del país con 10 % en servicios: la tabla no lo prevé."""
		pi = self.compra(
			self.proveedor("Códice", empresa=True), ("Reparación", 1, 100), fecha="2027-05-05"
		).insert()
		pi.update({"override_tax_withholding_entries": 1})
		fila = pi.tax_withholding_entries[0]
		fila.update({"tax_rate": 10, "withholding_amount": 10})
		pi.save().submit()
		self.assertEqual(self.resumen(5), [("Sin fila asignada", 1, 100, 10)])

	def test_el_pago_al_mh_no_es_una_diferencia(self):
		self.compra(self.proveedor(), ("Reparación", 1, 100), fecha="2027-06-05").insert().submit()
		frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Internal Transfer",
				"company": EMPRESA,
				"posting_date": "2027-06-14",
				"paid_from": "Cash - _TC",
				"paid_to": self.cuenta,
				"paid_amount": 10,
				"received_amount": 10,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				"reference_no": "F14",
				"reference_date": "2027-06-14",
			}
		).insert().submit()
		self.assertEqual(self.resumen(6), [("31", 1, 100, 10)])

	def test_formato_del_mh(self):
		filas = dict(dict(impresion.valores(EMPRESA))["Retención de renta"])
		self.assertIn("casillas 60, 106, 152", filas["Fila 31 del F14, versión 17"])
