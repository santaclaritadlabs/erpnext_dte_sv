"""ESP-014: la venta por cuenta de un mandante, de punta a punta: el ítem, la factura, sus revisiones y el DTE. El MH se
simula."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

from erpnext_dte_sv import conservacion, emision, entrega, eventos, impresion
from erpnext_dte_sv.reglas.configuracion import LIQUIDACION
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import CLIENTE, EMPRESA, LIBRO, MANDANTE, PI, SI, PruebaMandante

SECCION = {"nit": "06140101901015", "nombre": "Editorial Cuscatlán", "codDomiciliado": 1}


class TestVentaPorCuentaDeUnMandante(PruebaMandante):
	def firmado(self, nombre):
		return json.loads(conservacion.contenido_firmado(conservacion.leer(nombre, f"{nombre}.jws").decode()))

	def test_factura_credito_fiscal_nota_y_retorno(self):
		"""Todos llevan al mandante del ítem, y la nota y el retorno siguen con él aunque el ítem cambie después."""
		with mh():
			fe = self.validada(item_code=LIBRO)
			ccf = self.validar(self.borrador(item_code=LIBRO))
			for si in (fe, ccf):
				emision.emitir(si.dte)
			frappe.db.set_value("Item", LIBRO, "dte_mandante", None)
			ajustes = [self.validar(make_sales_return(si.name)) for si in (fe, ccf)]
			for nota in ajustes:
				emision.emitir(nota.dte)
			entrega.generar_y_entregar(fe.dte)
		self.assertEqual([n.dte_tipo_dte for n in ajustes], ["18", "05"])
		for doc in (fe, ccf, *ajustes):
			self.assertEqual(doc.dte_mandante, MANDANTE)
			self.assertEqual(self.firmado(doc.dte)["ventaTercero"], SECCION)
			self.assertEqual(
				frappe.db.get_value("DTE", doc.dte, ["estado", "mandante"]), ("Procesado", MANDANTE)
			)
		self.assertTrue(conservacion.leer(fe.dte, f"{fe.dte}.pdf").startswith(b"%PDF"))

	def test_una_venta_propia_no_lleva_mandante(self):
		with mh():
			si = self.borrador()
			si.dte_mandante = MANDANTE  # lo que alguien escriba por la API no cuenta
			si = self.validar(si)
			emision.emitir(si.dte)
		self.assertIsNone(si.dte_mandante)
		self.assertIsNone(self.firmado(si.dte)["ventaTercero"])

	def test_la_mezcla_avisa_en_el_borrador_y_no_se_valida(self):
		si = self.borrador(item_code=LIBRO)
		si.append("items", {**si.items[0].as_dict(), "name": None, "idx": 2, "item_code": "_Test Item"})
		aviso = eventos.borrador(si.as_json())["nota"]
		self.assertIn("DTE-TER-01: Esta venta mezcla ítems de distintos dueños", aviso)
		si.insert()
		self.assertEqual((si.dte_nota, si.dte_mandante), (aviso, None))
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn(aviso, str(cm.exception))

	def test_en_la_caja_tambien_se_avisa(self):
		venta = frappe.get_doc(
			{
				"doctype": PI,
				"company": EMPRESA,
				"customer": CLIENTE,
				"items": [
					{"item_code": LIBRO, "item_name": "Libro"},
					{"item_code": "_Test Item", "item_name": "Cuaderno"},
				],
			}
		)
		self.assertIn(
			"Libro (de Editorial Cuscatlán) y Cuaderno (venta propia)", eventos.borrador(venta)["nota"]
		)
		venta.items = venta.items[:1]
		self.assertEqual(eventos.borrador(venta)["mandante"], MANDANTE)

	def test_faltan_datos_del_mandante(self):
		frappe.db.set_value("Customer", MANDANTE, "dte_nrc", None)
		self.assertIn(
			"DTE-TER-02: Esta venta es por cuenta de Editorial Cuscatlán y falta su NRC",
			self.error_al_validar(self.borrador(item_code=LIBRO)),
		)

	def test_sin_el_comprobante_de_liquidacion_no_hay_mandantes(self):
		def lo_que_se_ofrece():
			propuestos = eventos.valores_propuestos(doctype=SI, company=EMPRESA, customer=CLIENTE)
			ficha = eventos.documento_del_cliente(frappe.get_doc("Customer", MANDANTE).as_json())
			return propuestos["con_mandantes"], eventos.con_mandantes(), ficha["ofrece_mandante"]

		self.assertEqual(lo_que_se_ofrece(), (True, True, True))
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "tipo_documento": LIQUIDACION})
		self.assertEqual(lo_que_se_ofrece(), (False, False, False))
		si = self.borrador(item_code=LIBRO)
		si.insert()
		self.assertIsNone(si.dte_mandante)

	def test_solo_mandantes_marcados_y_de_el_salvador(self):
		item = frappe.get_doc("Item", LIBRO)
		item.dte_mandante = CLIENTE
		self.assertError("no está marcado como «Mandante", item.save)
		self.direccion_del_mandante.country = "Colombia"
		self.assertError("DTE-TER-03: Editorial Cuscatlán", self.direccion_del_mandante.save)
		frappe.db.set_value("Address", self.direccion_del_mandante.name, "country", "Colombia")
		cliente = frappe.get_doc("Customer", MANDANTE)
		self.assertTrue(eventos.documento_del_cliente(cliente.as_json())["ofrece_mandante"])  # para quitarla
		self.assertError("DTE-TER-03: Editorial Cuscatlán", cliente.save)
		cliente.reload()
		cliente.dte_es_mandante = 0
		cliente.save()

	def test_formato_del_mh(self):
		grupos = dict(impresion.valores(EMPRESA))
		self.assertIn("Domicilio fiscal (CAT-032)", dict(grupos["Ventas por cuenta de terceros"]))
