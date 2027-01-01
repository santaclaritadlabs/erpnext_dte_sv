import frappe
from frappe.utils import add_days, nowdate

from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	PI,
	PruebaDTE,
	configurado,
	establecimiento,
	factura,
	lista,
	mensaje,
	punto_de_venta,
)


def _propuestos(**kw):
	args = {
		"doctype": "Sales Invoice",
		"company": EMPRESA,
		"customer": "_Test Customer",
		"posting_date": nowdate(),
		"due_date": nowdate(),
		**kw,
	}
	return valores_propuestos(**args)


class TestValoresPropuestos(PruebaDTE):
	def test_tipo_de_item_segun_inventario(self):
		from erpnext.stock.doctype.item.test_item import make_item

		self.assertEqual(make_item("_Test DTE Bien", {"is_stock_item": 1}).dte_tipo_item, "1")
		self.assertEqual(make_item("_Test DTE Servicio", {"is_stock_item": 0}).dte_tipo_item, "2")

	def test_tipo_de_dte_segun_el_cliente(self):
		configurado()
		self.assertEqual(_propuestos()["dte_tipo_dte"], "01")
		frappe.db.set_value("Customer", "_Test Customer", "dte_tipo_dte_habitual", "03")  # no habilitado
		self.assertEqual(_propuestos()["dte_tipo_dte"], "")

	def test_punto_de_venta_perfil_usuario_o_unico(self):
		from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

		_, est, p1 = configurado()
		self.assertEqual(_propuestos()["dte_punto_venta"], p1.name)  # el único activo
		p2 = punto_de_venta(est, "P002", usuarios=[{"usuario": "Administrator"}])
		self.assertEqual(_propuestos()["dte_punto_venta"], p2.name)  # el del usuario
		perfil = make_pos_profile()
		p3 = punto_de_venta(est, "P003", pos_profile=perfil.name)
		v = _propuestos(pos_profile=perfil.name)
		self.assertEqual(
			(v["dte_punto_venta"], v["dte_establecimiento"], v["punto_de_venta_fijo"]),
			(p3.name, est.name, True),
		)

	def test_el_punto_de_venta_elegido_limita_los_tipos(self):
		_, est, _ = configurado()
		p2 = punto_de_venta(est, "P002", tipos_dte=[{"tipo_documento": "01"}])
		self.assertEqual(_propuestos(doctype=PI)["habilitados"], ["01"])  # la factura sale también de la caja
		v = _propuestos(punto_de_venta=p2.name)
		self.assertEqual((v["dte_punto_venta"], v["habilitados"]), (p2.name, ["01"]))

	def test_los_datos_sin_valor_llegan_del_navegador_como_texto_vacio(self):
		configurado()
		vacios = ("supplier", "pos_profile", "return_against", "punto_de_venta", "documento")
		for doctype in ("Sales Invoice", "POS Invoice"):
			v = _propuestos(doctype=doctype, **dict.fromkeys(vacios, ""))
			self.assertEqual((v["aplica"], v["dte_tipo_dte"]), (True, "01"))

	def test_condicion_segun_vencimiento(self):
		configurado()
		self.assertEqual(_propuestos()["dte_condicion_operacion"], "1")
		self.assertEqual(_propuestos(due_date=add_days(nowdate(), 30))["dte_condicion_operacion"], "2")

	def test_sin_emisor_o_devolucion_sin_original_no_aplica(self):
		self.assertFalse(_propuestos()["aplica"])
		configurado()
		self.assertFalse(_propuestos(is_return=1)["aplica"])


class TestValidarDocumento(PruebaDTE):
	def test_la_factura_se_llena_sola_y_se_valida(self):
		_, est, pdv = configurado()
		si = factura()
		si.insert()
		self.assertEqual(
			(si.dte_tipo_dte, si.dte_establecimiento, si.dte_punto_venta, si.dte_condicion_operacion),
			("01", est.name, pdv.name, "2"),  # sin cobro: crédito (ESP-007)
		)
		si.submit()

	def test_falta_un_campo_al_validar(self):
		_, est, _ = configurado()
		punto_de_venta(est, "P002")  # dos activos y ninguno del usuario: no se propone
		si = factura()
		si.dte_establecimiento = est.name
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertEqual(
			mensaje(cm), "Falta el punto de venta. Elige uno en la sección Facturación electrónica (MH)."
		)

	def test_punto_de_venta_de_otro_establecimiento(self):
		_, _, pdv = configurado()
		otro = establecimiento(codigo="S001")
		si = factura()
		si.dte_establecimiento = otro.name
		si.dte_punto_venta = pdv.name
		with self.assertRaises(frappe.ValidationError) as cm:
			si.insert()
		self.assertEqual(mensaje(cm), "El punto de venta P001 no pertenece al establecimiento S001.")

	def test_tipo_no_habilitado_elegido_a_mano(self):
		configurado()
		si = factura()
		si.dte_tipo_dte = "03"
		with self.assertRaises(frappe.ValidationError) as cm:
			si.insert()
		self.assertEqual(
			mensaje(cm),
			f"La empresa {EMPRESA} no emite comprobantes de crédito fiscal.",
		)

	def test_la_devolucion_de_una_factura_se_llena_sola(self):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

		configurado(tipos=("01", "18"), lista_asuetos=lista().name)
		si = factura()
		si.insert()
		si.submit()
		nota = make_sales_return(si.name)
		nota.dte_punto_venta = None
		nota.insert()
		nota.submit()
		self.assertEqual((nota.dte_tipo_dte, nota.dte_punto_venta), ("18", si.dte_punto_venta))


class TestInactivosYBorrado(PruebaDTE):
	def assertMensaje(self, texto, funcion, *args):
		with self.assertRaises(frappe.ValidationError) as cm:
			funcion(*args)
		self.assertEqual(mensaje(cm), texto)

	def test_inactivos_no_se_aceptan_por_api(self):
		_, est, pdv = configurado()
		frappe.db.set_value("Punto de Venta DTE", pdv.name, "activo", 0)
		si = factura()
		si.dte_establecimiento, si.dte_punto_venta = est.name, pdv.name
		self.assertMensaje("El punto de venta P001 está inactivo. Elige otro.", si.insert)
		frappe.db.set_value("Establecimiento DTE", est.name, "activo", 0)
		si = factura()
		si.dte_establecimiento, si.dte_punto_venta = est.name, pdv.name
		self.assertMensaje("El establecimiento M001 está inactivo. Elige otro.", si.insert)
		# tampoco se proponen
		self.assertEqual(_propuestos()["dte_punto_venta"], "")

	def test_sin_uso_se_borra(self):
		_, est, pdv = configurado()
		pdv.delete()
		est.delete()
		self.assertFalse(frappe.db.exists("Establecimiento DTE", est.name))

	def test_con_factura_cancelada_no_se_borra(self):
		_, _est, pdv = configurado()
		si = factura()
		si.insert()
		si.submit()
		si.cancel()
		self.assertMensaje(
			"El punto de venta P001 lo usan 1 facturas, 1 DTE. Desactívalo en lugar de borrarlo.", pdv.delete
		)

	def test_con_punto_de_venta_o_correlativo_no_se_borra(self):
		from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero

		_, est, _ = configurado()
		self.assertMensaje(
			"El establecimiento M001 lo usan 1 puntos de venta. Desactívalo en lugar de borrarlo.", est.delete
		)
		otro = establecimiento(codigo="S001")
		frappe.db.set_value("Emisor DTE", EMPRESA, "numeracion", "Uno por establecimiento")
		siguiente_numero(EMPRESA, otro.name, "Producción", frappe.utils.getdate())
		self.assertMensaje(
			"El establecimiento S001 lo usan 1 correlativos. Desactívalo en lugar de borrarlo.", otro.delete
		)
