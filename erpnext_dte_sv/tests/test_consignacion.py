"""ESP-013: la factura de lo que un consignatario ya vendió y liquidó con su comprobante no da un DTE."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from erpnext.stock.doctype.stock_entry.test_stock_entry import make_stock_entry
from erpnext.stock.doctype.warehouse.test_warehouse import create_warehouse

from erpnext_dte_sv import emision, impresion
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.retencion import RETENCION
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import CLIENTE, EMPRESA, PruebaRemision, factura

SI = "Sales Invoice"
CLE = "7F3C2A10-5B6D-4E8F-9A1B-2C3D4E5F6071"


class TestConsignacion(PruebaRemision):
	"""Una librería tiene 100 bolsas en consignación y liquida las que vende."""

	def setUp(self):
		super().setUp()
		self.libreria = create_warehouse("Consignación Librería", company=EMPRESA)
		self.del_cliente(CLIENTE, "Consignación")
		self.addCleanup(self.del_cliente, None, None)
		make_stock_entry(item_code="_Test Item", target=self.libreria, qty=100, basic_rate=5)
		frappe.db.commit()

	def del_cliente(self, cliente, titulo):
		frappe.db.set_value("Warehouse", self.libreria, {"dte_cliente": cliente, "dte_titulo": titulo})
		frappe.db.commit()

	def liquidada(self, **kw):
		"""La venta de 30 bolsas que la librería ya documentó, sin guardar."""
		si = factura(qty=30, rate=9, currency="USD", warehouse=self.libreria, update_stock=1)
		return si.update({"dte_operacion": LIQUIDADA, "dte_cle_recibido": CLE.lower(), **kw})

	def existencias(self):
		return frappe.db.get_value(
			"Bin", {"item_code": "_Test Item", "warehouse": self.libreria}, "actual_qty"
		)

	def test_venta_liquidada_y_su_devolucion(self):
		antes = self.existencias()
		si = self.validar(self.liquidada())
		self.assertFalse(si.dte or si.dte_estado or si.dte_tipo_dte or si.dte_condicion_operacion)
		self.assertEqual(si.dte_situacion, f"Sin DTE: venta liquidada con el CLE {CLE}")
		self.assertEqual(self.existencias(), antes - 30)
		self.assertFalse(impresion.lleva_leyenda(si))
		devolucion = make_sales_return(si.name)
		devolucion.items[0].qty = -10
		self.validar(devolucion)
		self.assertFalse(devolucion.dte or devolucion.dte_tipo_dte)
		self.assertEqual(self.existencias(), antes - 20)
		debito = frappe.copy_doc(si, ignore_no_copy=False).update(
			{"is_debit_note": 1, "return_against": si.name, "update_stock": 0}
		)
		self.assertIn("DTE-NOTA-02", self.error_al_validar(debito))
		devolucion.cancel()
		si.reload()
		si.cancel()
		self.assertEqual(self.existencias(), antes)
		corregida = self.validar(frappe.copy_doc(si).update({"amended_from": si.name, "docstatus": 0}))
		self.assertEqual((corregida.dte, corregida.dte_cle_recibido), (None, CLE))

	def test_el_mismo_cle_en_otra_factura(self):
		def avisos():
			textos = [m["message"] for m in frappe.get_message_log() if "ya está en" in m["message"]]
			frappe.clear_messages()
			return textos

		frappe.clear_messages()  # los que dejó otra prueba
		primera = self.validar(self.liquidada())
		self.assertFalse(avisos())
		segunda = self.liquidada().insert()
		(aviso,) = avisos()
		self.assertIn(f"El CLE {CLE} ya está en la factura validada {primera.name}.", aviso)
		segunda.submit()  # avisa, no bloquea
		self.assertEqual(segunda.docstatus, 1)
		avisos()
		segunda.cancel()
		primera.reload()
		primera.cancel()
		self.validar(self.liquidada())
		self.assertFalse(avisos())

	def test_la_venta_normal_desde_consignacion(self):
		"""Lo que la librería compra para sí lleva su factura, que no relaciona la nota de consignación."""
		with mh():
			si = self.validar(self.liquidada(dte_operacion="Venta"))
			emision.emitir(si.dte)
		si.reload()
		self.assertEqual((si.dte_estado, si.dte_cle_recibido), ("Procesado", None))
		self.assertIsNone(self.json_de(si)["documentoRelacionado"])

	def test_cambiar_la_operacion_de_un_borrador(self):
		self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		self.addCleanup(frappe.db.set_value, "Customer", CLIENTE, "dte_gran_contribuyente", 0)
		si = self.liquidada(dte_operacion="Venta", dte_tipo_dte="03").insert()
		filas = [t.description for t in si.taxes]
		self.assertIn(RETENCION, filas)
		si.update({"dte_operacion": LIQUIDADA, "dte_cle_recibido": CLE}).save()
		self.assertFalse(si.dte_tipo_dte or RETENCION in [t.description for t in si.taxes])
		si.update({"dte_operacion": "Venta"}).save()
		self.assertTrue(si.dte_tipo_dte)
		self.assertFalse(si.dte_cle_recibido or si.dte_situacion)

	def test_lo_que_no_ampara_el_comprobante(self):
		otra = self.liquidada()
		otra.append("items", {**otra.items[0].as_dict(), "name": None, "warehouse": "_Test Warehouse - _TC"})
		for si, texto in (
			(otra, "La línea de _Test Item no sale"),
			(self.liquidada(dte_cle_recibido=None), "Falta el «CLE recibido»"),
			(self.liquidada(update_stock=0), "Marca «Actualizar el Inventario»"),
			(
				self.liquidada(customer="_Test Customer 1"),
				"no puede ser una «Venta en consignación liquidada»",
			),
		):
			error = self.error_al_validar(si)
			self.assertIn("DTE-NRE-07", error)
			self.assertIn(texto, error)

	def test_lo_que_propone_el_formulario(self):
		def propuestos(operacion="Venta", **kw):
			documento = json.dumps({"dte_operacion": operacion})
			return valores_propuestos(SI, EMPRESA, customer=CLIENTE, documento=documento, **kw)

		v = propuestos()
		self.assertEqual((v["aplica"], v["en_consignacion"]), (True, [self.libreria]))
		v = propuestos(LIQUIDADA)
		self.assertEqual((v["aplica"], v["en_consignacion"]), (False, [self.libreria]))
		self.assertFalse(propuestos(is_pos=1)["en_consignacion"])
		self.del_cliente(CLIENTE, "Depósito")
		self.assertFalse(propuestos()["en_consignacion"])
