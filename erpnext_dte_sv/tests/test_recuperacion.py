"""ESP-022: lo que se registra otra vez después de perder datos se une al DTE que el MH ya selló, sin emitir otro."""

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

from erpnext_dte_sv import emision, recuperacion
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas.configuracion import NOTA_CREDITO, RETORNO
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, SI, PruebaCreditoFiscal, datos_mh


class TestUnirAUnDTERecuperado(PruebaCreditoFiscal):
	def setUp(self):
		super().setUp()
		self.habilitar(NOTA_CREDITO, RETORNO)

	def sellada(self, *, fiscal=True):
		with mh():
			si = self.validar(self.borrador()) if fiscal else self.validada()
			emision.emitir(si.dte)
		si.reload()
		return si

	def no_coincide(self, nueva, texto):
		self.assertIn(
			f"DTE-NUM-03: La factura no coincide con el DTE recuperado {self.numero}: {texto}",
			self.error_al_validar(nueva),
		)

	def test_la_venta_de_hace_cuarenta_dias_desde_un_punto_de_venta_cerrado(self):
		si = self.sellada(fiscal=False)
		(codigo,) = self.perder(si, dias=40)
		frappe.db.set_value("Punto de Venta DTE", self.pdv.name, "activo", 0)
		cuantos = frappe.db.count(DT)
		with mh() as falso:
			nueva = self.validar(self.copia_recuperada(si, codigo, dias=40))
			self.assertEqual((falso.recibidos, falso.cola), ([], []))
		self.assertEqual(frappe.db.count(DT), cuantos)
		self.assertEqual((nueva.dte, nueva.dte_estado, nueva.dte_tipo_dte), (codigo, "Procesado", "01"))
		self.assertEqual(nueva.dte_numero_control, frappe.db.get_value(DT, codigo, "numero_control"))
		self.assertEqual(nueva.dte_valor_ajustado, nueva.grand_total)
		self.assertError("DTE-ORIGEN-02", nueva.cancel)
		frappe.db.rollback()
		nueva.reload()

		otra = self.copia_recuperada(si, codigo, dias=40)
		self.assertIn(f"ya está unido a {nueva.name}", self.error_al_validar(otra))

		recuperacion.soltar(nueva)
		nueva.cancel()
		self.assertEqual(frappe.db.get_value(DT, codigo, ["estado", "documento"]), ("Procesado", None))
		self.assertEqual(self.validar(self.copia_recuperada(si, codigo, dias=40)).dte, codigo)

	def test_sin_dte_recuperado_la_venta_vieja_se_rechaza_como_siempre(self):
		si = self.sellada(fiscal=False)
		self.perder(si, dias=40)
		nueva = self.copia_recuperada(si, None, dias=40)
		self.assertIn("DTE-FECHA-01", self.error_al_validar(nueva))
		self.assertError("DTE-NUM-03: Solo se suelta", recuperacion.soltar, si)

	def test_el_cliente_creado_de_nuevo_sin_direccion(self):
		si = self.sellada()
		(codigo,) = self.perder(si)
		frappe.db.delete("Dynamic Link", {"parenttype": "Address", "link_name": si.customer})
		frappe.db.set_value("Customer", si.customer, "customer_primary_address", None)
		nueva = self.validar(self.copia_recuperada(si, codigo, customer_address=None))
		self.assertEqual((nueva.dte, nueva.customer_address), (codigo, None))

	def test_lo_que_no_coincide(self):
		si = self.sellada()
		self.numero = si.dte_numero_control
		(codigo,) = self.perder(si)

		nueva = self.copia_recuperada(si, codigo)
		nueva.items[0].qty = 9
		self.no_coincide(nueva, "el total dice $203.40 y el DTE dice $226.00.")

		self.no_coincide(self.copia_recuperada(si, codigo, dias=1), "la fecha dice ")

		documento = frappe.db.get_value(DT, codigo, "documento_validado")
		nit = frappe.db.get_value("Customer", si.customer, "tax_id").replace("-", "")
		frappe.db.set_value(DT, codigo, "documento_validado", documento.replace(nit, "06140101901099"))
		self.no_coincide(
			self.copia_recuperada(si, codigo),
			f"el documento del cliente o proveedor dice {nit} y el DTE dice 06140101901099.",
		)

		frappe.db.set_value(DT, codigo, "estado", "Invalidado")
		self.assertIn(
			"no se puede unir: está Invalidado", self.error_al_validar(self.copia_recuperada(si, codigo))
		)

	def test_la_gravada_que_se_registra_exenta_por_el_mismo_total(self):
		si = self.sellada(fiscal=False)
		self.numero = si.dte_numero_control
		(codigo,) = self.perder(si)
		plantilla = {"doctype": "Item Tax Template", "title": "Venta exenta de prueba", "company": EMPRESA}
		plantilla = frappe.get_doc({**plantilla, "taxes": [{"tax_type": datos_mh(), "tax_rate": 0}]}).insert()
		self.addCleanup(frappe.delete_doc, "Item Tax Template", plantilla.name, force=True)
		frappe.db.commit()
		exenta = self.copia_recuperada(si, codigo)
		exenta.items[0].item_tax_template = plantilla.name
		self.no_coincide(exenta, "lo gravado dice $0.00 y el DTE dice $88.50.")

	def test_la_devolucion_fuera_de_plazo_se_une_a_su_nota_o_a_su_retorno(self):
		for fiscal in (True, False):
			with self.subTest(fiscal=fiscal):
				si = self.sellada(fiscal=fiscal)
				with mh():
					nota = self.validar(make_sales_return(si.name))
					emision.emitir(nota.dte)
				(codigo,) = self.perder(nota)
				frappe.db.set_value(
					DT, si.dte, {"fecha_emision": "2020-01-01", "retornar_hasta": "2020-02-01"}
				)
				self.assertRegex(
					self.error_al_validar(self.copia_recuperada(nota, None)), "DTE-(NOTA-03|RET-02)"
				)
				# Un DTE de venta no sale de una devolución.
				self.assertIn(
					"no puede salir de este documento",
					self.error_al_validar(self.copia_recuperada(nota, si.dte)),
				)
				nueva = self.validar(self.copia_recuperada(nota, codigo))
				self.assertEqual((nueva.dte, nueva.dte_estado), (codigo, "Procesado"))
				self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)
