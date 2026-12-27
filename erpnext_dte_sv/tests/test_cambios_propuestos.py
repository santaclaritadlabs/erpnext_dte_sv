"""Los precios y los datos que propone un agente, y los registros que crea (ESP-018)."""

import frappe
from erpnext.stock.doctype.item.test_item import make_item

from erpnext_dte_sv import aprobacion, propuestas, registros
from erpnext_dte_sv.reglas import aprobacion as reglas
from erpnext_dte_sv.reglas.agentes import SIN_REVISAR
from erpnext_dte_sv.tests.utils import (
	AGENTE,
	CONTADOR,
	GERENTE,
	SI,
	VENTAS,
	PruebaAprobacion,
	PruebaFactura,
	como,
	factura,
	usuario_con_roles,
)

PRECIOS, FICHAS = "precios.dte@example.com", "fichas.dte@example.com"
S = reglas.SOLICITUD
ARTICULO, CON_PRECIO = "_Test Item", "_Test DTE con precio"


class PruebaCambios(PruebaAprobacion, PruebaFactura):
	def setUp(self):
		super().setUp()
		make_item(CON_PRECIO)
		frappe.db.delete("Item Price", {"item_code": CON_PRECIO})
		usuario_con_roles(PRECIOS, "Sales User", "Sales Master Manager", "Purchase Master Manager")
		usuario_con_roles(FICHAS, "Sales Master Manager", "Purchase Master Manager", "Item Manager")
		self.aprueban(
			(reglas.TODO, GERENTE),
			("Factura", VENTAS),
			(reglas.DE_PRECIOS, PRECIOS),
			(reglas.DE_FICHAS, FICHAS),
		)

	def proponer(self, *cambios):
		"""cambios: (doctype, name, {campo: valor})."""
		with como(AGENTE):
			salida = aprobacion.pedir_cambios(
				[dict(zip(("doctype", "name", "valores"), c, strict=True)) for c in cambios]
			)
		frappe.db.commit()
		return frappe.get_doc(S, salida["solicitud"])

	def precio(self, valor, **kw):
		return frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": CON_PRECIO,
				"price_list": "_Test Price List",
				"price_list_rate": valor,
				**kw,
			}
		).insert()

	def cliente(self, **kw):
		"""Lo crea el agente."""
		return self.borrador(
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"Cliente {frappe.generate_hash(length=6)}",
					"customer_group": "_Test Customer Group",
					"territory": "_Test Territory",
					**kw,
				}
			)
		)


class TestCambiosPropuestos(PruebaCambios):
	def test_varios_precios_van_en_una_solicitud_con_los_mas_grandes_primero(self):
		uno, otro = self.precio(100, valid_from="2020-01-01"), self.precio(50, valid_from="2021-01-01")
		with como(AGENTE):
			vistos = {p.name: p.price_list_rate for p in propuestas.precios("_Test Price List", CON_PRECIO)}
		self.assertEqual(vistos, {uno.name: 100, otro.name: 50})
		s = self.proponer(
			("Item Price", uno.name, {"price_list_rate": 105}),
			("Item Price", otro.name, {"price_list_rate": 100}),
		)
		self.assertEqual((s.clase, s.documento, s.ambiente), (reglas.DE_PRECIOS, None, "Pruebas"))
		self.assertEqual(
			[(f.registro.split(" · ")[0], f.campo) for f in s.cambios], [(CON_PRECIO, "Precio")] * 2
		)
		self.assertIn("50", s.cambios[0].anterior)
		self.assertIn("105", s.cambios[1].nuevo)
		self.assertEqual(frappe.db.get_value("Item Price", uno.name, "price_list_rate"), 100)
		cola = frappe.get_doc("Email Queue", {"reference_doctype": S, "reference_name": s.name})
		self.assertEqual([r.recipient for r in cola.recipients], [PRECIOS])
		self.assertIn("solicitud-de-aprobacion-dte", cola.message)
		self.como_falla(FICHAS, "DTE-APROBAR-02", aprobacion.aprobar, s.name)
		self.detenido("DTE-AGENTE-03", aprobacion.aprobar, s.name)
		with como(PRECIOS):
			self.assertTrue(aprobacion.puede_resolver(s.name))
			aprobacion.aprobar(s.name)
			self.assertFalse(aprobacion.puede_resolver(s.name))
		self.assertEqual(
			frappe.db.get_value("Item Price", uno.name, ["price_list_rate", "modified_by"]), (105, PRECIOS)
		)
		self.assertEqual(self.estado(s), reglas.APROBADA)

	def test_si_el_valor_anterior_ya_no_es_el_mismo_se_anula(self):
		p = self.precio(100)
		s = self.proponer(("Item Price", p.name, {"price_list_rate": 105}))
		self.assertEqual(self.proponer(("Item Price", p.name, {"price_list_rate": 105})).name, s.name)
		frappe.db.set_value("Item Price", p.name, "note", "otra cosa")
		p.reload()
		p.price_list_rate = 90
		p.save()
		frappe.db.commit()
		self.como_falla(PRECIOS, "DTE-APROBAR-03", aprobacion.aprobar, s.name)
		self.assertEqual(self.estado(s), reglas.ANULADA)
		self.assertEqual(frappe.db.get_value("Item Price", p.name, "price_list_rate"), 90)

	def test_se_rechaza_y_no_cambia_nada(self):
		p = self.precio(100)
		s = self.proponer(("Item Price", p.name, {"price_list_rate": 1}))
		with como(PRECIOS):
			aprobacion.rechazar(s.name, "Es muy bajo")
		self.assertEqual(frappe.db.get_value("Item Price", p.name, "price_list_rate"), 100)

	def test_un_precio_nuevo_y_una_direccion_de_un_cliente_que_ya_existe(self):
		nuevo = {
			"item_code": CON_PRECIO,
			"price_list": "_Test Price List",
			"price_list_rate": 7,
			"valid_from": "2030-01-01",
		}
		s = self.proponer(("Item Price", None, nuevo))
		self.assertEqual(
			{(f.registro, f.anterior or "") for f in s.cambios},
			{(f"{frappe._('Item Price', 'es')} · nuevo 1", "")},
		)
		with como(PRECIOS):
			aprobacion.aprobar(s.name)
		self.assertTrue(frappe.db.exists("Item Price", {"item_code": CON_PRECIO, "price_list_rate": 7}))
		direccion = {
			"address_title": "Bodega",
			"address_type": "Shipping",
			"address_line1": "Calle 1",
			"city": "San Salvador",
			"country": "India",
			"links": [{"link_doctype": "Customer", "link_name": "_Test Customer"}],
		}
		self.detenido("DTE-AGENTE-01", frappe.get_doc({"doctype": "Address", **direccion}).insert)
		s = self.proponer(("Address", None, direccion))
		self.assertTrue([f for f in s.cambios if "_Test Customer" in f.nuevo])
		with como(FICHAS):
			aprobacion.aprobar(s.name)
		self.assertTrue(frappe.db.exists("Address", {"address_title": "Bodega", "owner": FICHAS}))

	def test_lo_que_no_se_propone(self):
		def pedir(*cambios):
			return aprobacion.pedir_cambios([{"doctype": d, "name": n, "valores": v} for d, n, v in cambios])

		cliente = ("Customer", "_Test Customer", {"tax_id": "1"})
		self.detenido("No hay ningún cambio", aprobacion.pedir_cambios, [])
		self.detenido(reglas.MEZCLA, pedir, cliente, ("Item Price", None, {"price_list_rate": 1}))
		self.detenido("no se propone", pedir, ("Bank Account", None, {"account_name": "x"}))
		for campo in (SIN_REVISAR, "docstatus", "owner", "no_existe", "accounts_tab"):
			self.detenido("no se propone", pedir, ("Customer", "_Test Customer", {campo: 1}))
		# El ensayo le devuelve al agente el error de ERPNext, y no molesta a nadie.
		self.detenido(
			"Could not find", pedir, ("Customer", "_Test Customer", {"customer_group": "No existe"})
		)
		self.assertFalse(frappe.db.count(S))
		self.aprueban(("Factura", VENTAS))
		self.detenido("DTE-APROBAR-01", pedir, cliente)


class TestRegistrosNuevos(PruebaCambios):
	def test_un_cliente_revisado_solo_lo_cambia_con_aprobacion(self):
		cliente = frappe.get_doc("Customer", "_Test Customer")
		with como(AGENTE):
			doc = frappe.get_doc("Customer", cliente.name)
			doc.customer_details = "Prefiere las tardes"
			doc.save()
		self.assertFalse(frappe.db.get_value("Customer", cliente.name, SIN_REVISAR))
		doc.customer_name = "Otro"
		self.detenido("DTE-AGENTE-01", doc.save, ignore_permissions=True)
		doc = frappe.get_doc("Item", ARTICULO)
		self.detenido("DTE-AGENTE-03", doc.delete, ignore_permissions=True)
		doc.description = "Otra"
		self.detenido("DTE-AGENTE-01", doc.save, ignore_permissions=True)

	def test_el_cliente_nuevo_lo_cambia_hasta_que_se_revisa(self):
		cliente = self.cliente(
			address_line1="Calle 1", city="San Salvador", country="India", email_id="n@example.com"
		)
		self.assertTrue(cliente.get(SIN_REVISAR))
		contacto = frappe.db.get_value("Customer", cliente.name, "customer_primary_contact")
		with como(AGENTE):
			doc = frappe.get_doc("Customer", cliente.name)
			doc.customer_name, doc.dte_sin_revisar = "Otro nombre", 0
			doc.save()
		self.assertTrue(frappe.db.get_value("Customer", cliente.name, SIN_REVISAR))
		self.detenido("DTE-AGENTE-03", registros.marcar_como_revisado, "Customer", cliente.name)
		with como(FICHAS):
			registros.marcar_como_revisado("Customer", cliente.name)
		self.assertFalse(frappe.db.get_value("Customer", cliente.name, SIN_REVISAR))
		doc = frappe.get_doc("Contact", contacto)
		doc.first_name = "Otra persona"
		self.detenido("DTE-AGENTE-01", doc.save, ignore_permissions=True)

	def test_crea_proveedores_y_articulos_con_el_metodo(self):
		proveedor = {"supplier_name": "Nuevo proveedor DTE", "supplier_group": "_Test Supplier Group"}
		articulo = {"item_code": "NUEVO-DTE", "item_group": "_Test Item Group", "stock_uom": "_Test UOM"}
		with como(AGENTE):
			nombres = [registros.crear("Supplier", proveedor), registros.crear("Item", articulo)]
		for doctype, nombre in zip(("Supplier", "Item"), nombres, strict=True):
			self.assertTrue(frappe.db.get_value(doctype, nombre, SIN_REVISAR))
		self.detenido(
			"DTE-AGENTE-01", registros.crear, "Item", {**articulo, "item_code": "X", "standard_rate": 5}
		)
		self.detenido("DTE-AGENTE-03", registros.crear, "Customer", {})
		with como(GERENTE):
			self.assertRaises(frappe.PermissionError, registros.crear, "Item", articulo)

	def test_una_persona_no_factura_con_un_registro_sin_revisar(self):
		cliente = self.cliente()
		si = factura(customer=cliente.name).insert()
		frappe.db.commit()
		self.como_falla("Administrator", "DTE-APROBAR-04", si.submit)
		registros.marcar_como_revisado("Customer", cliente.name)
		frappe.get_doc(SI, si.name).submit()

	def test_al_aprobar_la_factura_del_agente_sus_registros_quedan_revisados(self):
		cliente = self.cliente()
		si = self.borrador(factura(customer=cliente.name))
		frappe.db.commit()
		self.como_falla(VENTAS, "DTE-APROBAR-04", frappe.get_doc(SI, si.name).submit)  # sin haberla pedido
		s = self.pedir(si)
		with como(AGENTE):
			doc = frappe.get_doc("Customer", cliente.name)
			doc.website = "https://example.com"
			doc.save()
		frappe.db.commit()
		self.como_falla(VENTAS, "DTE-APROBAR-03", aprobacion.aprobar, s.name)
		s = self.pedir(si)
		with como(VENTAS):
			aprobacion.aprobar(s.name)
		self.assertFalse(frappe.db.get_value("Customer", cliente.name, SIN_REVISAR))
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 1)

	def test_la_caja_no_ofrece_un_articulo_sin_revisar(self):
		from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

		perfil = make_pos_profile()
		peticion = {
			"start": 0,
			"page_length": 100,
			"price_list": "_Test Price List",
			"item_group": "All Item Groups",
			"pos_profile": perfil.name,
			"search_term": ARTICULO,
		}

		def codigos():
			return {a["item_code"] for a in registros.articulos_de_la_caja(**peticion)["items"]}

		self.assertIn(ARTICULO, codigos())
		frappe.db.set_value("Item", ARTICULO, SIN_REVISAR, 1)
		self.assertNotIn(ARTICULO, codigos())

	def test_el_formulario_ofrece_revisarlo_a_quien_puede_cambiarlo(self):
		cliente = self.cliente()
		for usuario, ofrece in ((FICHAS, True), (AGENTE, False), (CONTADOR, False)):
			with como(usuario):
				doc = frappe.get_doc("Customer", cliente.name)
				doc.run_method("onload")
				self.assertEqual(doc.get_onload("dte_revisar"), ofrece, usuario)
