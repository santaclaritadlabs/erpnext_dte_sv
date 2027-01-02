"""ESP-022: lo que se registra otra vez después de perder datos se une al DTE que el MH ya selló, sin emitir otro."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

from erpnext_dte_sv import emision, pendientes, recuperacion, registro
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas.configuracion import NOTA_CREDITO, RETORNO
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, SI, PruebaCreditoFiscal, administrador_dte, como, datos_mh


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

	def asuntos(self):
		return [(a.nombre, a.accion) for a in pendientes.asuntos(EMPRESA) if "falta" in a.problema]

	def test_registrar_venta_y_despues_su_devolucion(self):
		si = self.sellada()
		with mh():
			nota = self.validar(make_sales_return(si.name))
			emision.emitir(nota.dte)
		(de_la_nota,) = self.perder(nota, dias=3)
		(de_la_venta,) = self.perder(si, dias=5)
		# La devolución espera a su factura: con ella falta, no se ofrece ni se puede registrar.
		self.assertEqual(self.asuntos(), [(de_la_venta, "Registrar venta")])
		self.assertError("Registra primero esa factura", recuperacion.registrar, de_la_nota)

		nueva = recuperacion.registrar(de_la_venta)
		self.assertEqual(
			(nueva.doctype, nueva.customer, nueva.set_posting_time, nueva.dte_recuperado),
			(SI, si.customer, 1, de_la_venta),
		)
		self.assertEqual(nueva.posting_date, frappe.db.get_value(DT, de_la_venta, "fecha_emision"))
		nueva = self.copia_recuperada(si, de_la_venta, dias=5).insert()
		self.assertEqual(self.asuntos(), [(nueva.name, "Abrir factura")])
		nueva.submit()
		frappe.db.commit()

		self.assertEqual(self.asuntos(), [(de_la_nota, "Registrar devolución")])
		devolucion = recuperacion.registrar(de_la_nota)
		self.assertEqual((devolucion.return_against, devolucion.items[0].qty), (nueva.name, -si.items[0].qty))
		self.assertEqual(self.validar(devolucion).dte, de_la_nota)
		self.assertEqual(self.asuntos(), [])

		self.assertError("ya está unido a", recuperacion.registrar, de_la_venta)

	def test_una_devolucion_cuyo_dte_original_tampoco_esta(self):
		si = self.sellada()
		with mh():
			nota = self.validar(make_sales_return(si.name))
			emision.emitir(nota.dte)
		(codigo,) = self.perder(nota)
		documento = frappe.db.get_value(DT, codigo, "documento_validado")
		frappe.db.set_value(DT, codigo, "documento_validado", documento.replace(si.dte, "OTRO"))
		self.assertEqual(self.asuntos(), [(codigo, "Abrir DTE")])

	def test_el_cliente_sin_documento_se_busca_por_su_nombre(self):
		si = self.sellada(fiscal=False)
		(codigo,) = self.perder(si)
		documento = json.loads(frappe.db.get_value(DT, codigo, "documento_validado"))
		documento["receptor"] |= {"tipoDocumento": None, "numDocumento": None}
		registro.escribir(codigo, documento_validado=json.dumps(documento))
		self.assertEqual(recuperacion.registrar(codigo).customer, si.customer)
		registro.escribir(codigo, receptor="Nadie con ese nombre")
		self.assertIsNone(recuperacion.registrar(codigo).customer)

	def test_solo_registra_quien_puede_crear_el_documento(self):
		(codigo,) = self.perder(self.sellada(fiscal=False))
		with como(administrador_dte()):
			self.assertRaises(frappe.PermissionError, recuperacion.registrar, codigo)
