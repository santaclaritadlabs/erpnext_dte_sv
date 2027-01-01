"""Los límites de un usuario con el rol «Agente DTE» (ESP-018)."""

from io import BytesIO
from unittest.mock import patch

import frappe
from erpnext.buying.doctype.purchase_order.test_purchase_order import create_purchase_order
from erpnext.selling.doctype.sales_order.test_sales_order import make_sales_order
from erpnext.stock.doctype.item.test_item import make_item
from erpnext.stock.doctype.purchase_receipt.test_purchase_receipt import make_purchase_receipt
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from frappe.desk.doctype.bulk_update.bulk_update import submit_cancel_or_update_docs
from frappe.desk.page.setup_wizard.setup_wizard import create_or_update_user
from frappe.model.rename_doc import rename_doc
from frappe.utils import add_days
from pypdf import PdfWriter

from erpnext_dte_sv import (
	bitacora,
	constancia_renta,
	correccion,
	emision,
	emision_validar,
	entrega,
	invalidacion,
)
from erpnext_dte_sv.reglas import agentes as reglas
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	AGENTE,
	COMPRA,
	DE_TRABAJO,
	EMPRESA,
	SI,
	SOLICITUD,
	ComoAgente,
	PruebaFactura,
	PruebaRemision,
	administrador_dte,
	agente,
	como,
	factura,
)


def pdf():
	escritor, salida = PdfWriter(), BytesIO()
	escritor.add_blank_page(100, 100)
	escritor.write(salida)
	return salida.getvalue()


class TestAgente(ComoAgente, PruebaFactura):
	def test_no_emite_por_ningun_camino(self):
		si = self.borrador(factura())
		self.detenido("DTE-AGENTE-01", frappe.get_doc(SI, si.name).submit)
		self.detenido("DTE-AGENTE-01", frappe.client.submit, frappe.get_doc(SI, si.name).as_dict())
		self.detenido(
			"DTE-AGENTE-01", frappe.client.save, {**frappe.get_doc(SI, si.name).as_dict(), "docstatus": 1}
		)
		self.detenido("DTE-AGENTE-01", lambda: factura(do_not_submit=1).update({"docstatus": 1}).insert())
		frappe.db.commit()  # la acción masiva deshace la transacción de cada error
		with como(AGENTE):
			submit_cancel_or_update_docs(SI, [si.name])
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 0)
		self.assertFalse(frappe.db.count("DTE"))

	def test_la_persona_valida_como_siempre(self):
		si = self.validada()
		self.assertTrue(si.dte)

	def test_no_reutiliza_un_dte_ni_crea_uno(self):
		si = self.validada()
		with como(AGENTE):
			copia = frappe.copy_doc(frappe.get_doc("DTE", si.dte))
			self.assertError("DTE-AGENTE-01", copia.insert, ignore_permissions=True)
			self.assertError("DTE-AGENTE-01", emision_validar.reutilizar, si.dte, si, None)

	def test_no_invalida_ni_usa_los_botones_de_las_personas(self):
		si = self.validada()
		for metodo in (invalidacion.invalidar, invalidacion.corregir, correccion.corregir):
			self.detenido("DTE-AGENTE-01", metodo, si.dte, frappe.as_json(SOLICITUD))
		for metodo in (emision.emitir_ahora, emision.consultar_en_el_mh, entrega.imprimir):
			self.detenido("DTE-AGENTE-03", metodo, si.dte)
		self.detenido("DTE-AGENTE-03", constancia_renta.reenviar, "x", "a@example.com")
		si.flags.ignore_permissions = True  # el límite no depende de los permisos de sus otros roles
		self.detenido("DTE-AGENTE-01", si.cancel)

	def test_lee_el_dte_y_solo_ve_reenviar(self):
		with mh():
			si = self.validada()
			emision.emitir(si.dte)
		with patch("erpnext_dte_sv.representacion.generar", return_value=pdf()):
			entrega.generar_y_entregar(si.dte)
		with como(AGENTE):
			self.assertEqual(frappe.get_doc("DTE", si.dte).estado, "Procesado")
			frappe.has_permission("DTE", "read", si.dte, throw=True)
			self.assertEqual(entrega.acciones_del_dte(si.dte), ["reenviar"])
			leido = entrega.leer_json(si.dte)
		self.assertEqual(leido["identificacion"]["codigoGeneracion"], si.dte)
		# Una persona lo mandó después a otro correo: el agente sigue usando el del JSON emitido.
		entrega.reenviar(si.dte, "otro@example.com")
		self.detenido("DTE-AGENTE-02", entrega.reenviar, si.dte, "otro@example.com")
		with como(AGENTE):
			self.assertEqual(entrega.reenviar(si.dte), "cliente@example.com")
		cola = frappe.db.get_value("DTE", si.dte, "correo_cola")
		self.assertEqual(frappe.db.get_value("Email Queue", cola, "status"), "Not Sent")

	def test_un_correo_hacia_afuera_queda_sin_enviar(self):
		def enviar(*destinatarios):
			with como(AGENTE):
				return frappe.sendmail(recipients=list(destinatarios), subject="Aviso", message="x")

		afuera, adentro = enviar("cliente@example.com"), enviar(administrador_dte())
		mezclado = enviar(administrador_dte(), "cliente@example.com")
		for cola, estado in ((afuera, "Error"), (adentro, "Not Sent"), (mezclado, "Error")):
			self.assertEqual(frappe.db.get_value("Email Queue", cola.name, "status"), estado)
		self.assertEqual(frappe.db.get_value("Email Queue", afuera.name, "error"), reglas.CORREO_SIN_ENVIAR)
		self.assertEqual(
			frappe.sendmail(recipients=["cliente@example.com"], subject="x", message="x").status, "Not Sent"
		)

	def test_ventas_de_caja_automaticos_y_configuracion(self):
		de_caja = factura()
		de_caja.is_pos = 1
		self.detenido("DTE-AGENTE-05", de_caja.insert)
		self.detenido("DTE-AGENTE-05", frappe.new_doc("POS Opening Entry").insert, ignore_permissions=True)
		self.detenido("DTE-AGENTE-06", frappe.new_doc("Auto Repeat").insert, ignore_permissions=True)
		for doctype, nombre in (("Emisor DTE", EMPRESA), ("Punto de Venta DTE", self.pdv.name)):
			self.detenido("DTE-AGENTE-03", frappe.get_doc(doctype, nombre).save, ignore_permissions=True)
		self.detenido("DTE-AGENTE-03", frappe.get_doc("User", AGENTE).save, ignore_permissions=True)
		self.detenido(
			"DTE-AGENTE-03", rename_doc, "Customer", "_Test Customer", "Otro", ignore_permissions=True
		)
		self.detenido("DTE-AGENTE-03", frappe.new_doc("Note").update({"title": "x"}).insert)

	def test_un_precio_no_lo_cambia(self):
		for doctype in reglas.PRECIOS:
			self.detenido(
				"DTE-AGENTE-01",
				frappe.new_doc(doctype, name="x").insert,
				ignore_permissions=True,
				set_name="x",
			)

	def test_roles_que_no_van_juntos(self):
		for rol in (*reglas.ROLES_INCOMPATIBLES, "Sales Master Manager", "Purchase Master Manager"):
			self.assertError("DTE-AGENTE-04", agente, *DE_TRABAJO, rol)

	def test_el_asistente_inicial_crea_una_persona_y_no_un_agente(self):
		correo = "primer.usuario@example.com"
		self.addCleanup(frappe.delete_doc, "User", correo, force=True, ignore_permissions=True)
		with patch.dict(frappe.flags, in_setup_wizard=True):
			create_or_update_user({"email": correo, "full_name": "Ana López"})
		roles = frappe.get_roles(correo)
		self.assertIn("System Manager", roles)
		self.assertNotIn(reglas.ROL, roles)
		with self.assertRaisesRegex(frappe.ValidationError, "DTE-AGENTE-04"):
			frappe.get_doc("User", correo).add_roles(reglas.ROL)

	def test_el_rol_queda_en_la_bitacora(self):
		frappe.get_doc("User", AGENTE).remove_roles(reglas.ROL)
		frappe.db.commit()
		linea = frappe.get_last_doc("Bitacora DTE", {"tipo": "Rol retirado"})
		self.assertEqual(frappe.parse_json(linea.detalle)["rol"], reglas.ROL)

	def test_un_archivo_solo_privado(self):
		datos = {"doctype": "File", "file_name": "nota.txt", "content": "x"}
		self.detenido("DTE-AGENTE-03", frappe.get_doc({**datos, "is_private": 0}).insert)
		with como(AGENTE):
			frappe.get_doc({**datos, "is_private": 1}).insert()


class TestOperacionDelAgente(ComoAgente, PruebaRemision):
	"""Compras, ventas e inventario, en una empresa que emite notas de remisión."""

	def test_pedidos_y_ordenes_los_valida_solo(self):
		pedido, orden = make_sales_order(do_not_save=1), create_purchase_order(do_not_save=1)
		with como(AGENTE):
			for doc in (pedido, orden):
				doc.insert()
				doc.submit()
				self.assertEqual(doc.docstatus, 1)
				doc.cancel()

	def test_entradas_con_lote_y_con_serie(self):
		por_lote = make_item(
			properties={"has_batch_no": 1, "create_new_batch": 1, "batch_number_series": "LOTE-.####"}
		)
		por_serie = make_item(properties={"has_serial_no": 1, "serial_no_series": "SERIE-.####"})
		for articulo in ("_Test Item", por_lote.name, por_serie.name):
			recepcion = make_purchase_receipt(item_code=articulo, qty=2, do_not_save=1)
			entrada = make_stock_entry(
				item_code=articulo, target="_Test Warehouse - _TC", qty=2, basic_rate=5, do_not_save=1
			)
			with como(AGENTE):
				for doc in (recepcion, entrada):
					doc.insert()
					doc.submit()
					self.assertEqual(doc.docstatus, 1)

	def test_una_salida_y_un_ajuste_piden_aprobacion(self):
		agente(*DE_TRABAJO, "Stock Manager")  # quien en ERPNext prepara un ajuste
		salida = make_stock_entry(
			item_code="_Test Item",
			source="_Test Warehouse - _TC",
			qty=1,
			purpose="Material Issue",
			do_not_save=1,
		)
		ajuste = frappe.get_doc(
			{
				"doctype": "Stock Reconciliation",
				"purpose": "Stock Reconciliation",
				"company": EMPRESA,
				"items": [
					{
						"item_code": "_Test Item",
						"warehouse": "_Test Warehouse - _TC",
						"qty": 3,
						"valuation_rate": 5,
					}
				],
			}
		)
		for doc in (salida, ajuste):
			self.detenido("DTE-AGENTE-01", self.borrador(doc).submit)

	def test_una_entrega_con_nota_de_remision_pide_aprobacion(self):
		self.detenido("DTE-AGENTE-01", self.borrador(self.entrega()).submit)
		self.assertFalse(frappe.db.count("DTE"))

	def test_compras_pagos_y_asientos_piden_aprobacion(self):
		hoy = bitacora.ahora_sv().date()
		compra = frappe.get_doc(
			{
				"doctype": COMPRA,
				"company": EMPRESA,
				"supplier": "_Test Supplier",
				"currency": "USD",
				"credit_to": "Creditors - _TC",
				"bill_no": "15",
				"posting_date": hoy,
				"due_date": add_days(hoy, 30),
				"items": [
					{
						"item_code": "_Test Non Stock Item",
						"qty": 1,
						"rate": 10,
						"expense_account": "_Test Account Cost for Goods Sold - _TC",
						"cost_center": "_Test Cost Center - _TC",
					}
				],
			}
		)
		asiento = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": EMPRESA,
				"posting_date": hoy,
				"accounts": [
					{"account": "Cash - _TC", "debit_in_account_currency": 5},
					{
						"account": "_Test Account Cost for Goods Sold - _TC",
						"cost_center": "_Test Cost Center - _TC",
						"credit_in_account_currency": 5,
					},
				],
			}
		)
		pago = frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Pay",
				"company": EMPRESA,
				"party_type": "Supplier",
				"party": "_Test Supplier",
				"posting_date": hoy,
				"mode_of_payment": "Cash",
				"paid_from": "Cash - _TC",
				"paid_to": "Creditors - _TC",
				"paid_amount": 5,
				"received_amount": 5,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
			}
		)
		for doc in (compra, asiento, pago):
			self.borrador(doc)
			self.detenido("DTE-AGENTE-01", frappe.get_doc(doc.doctype, doc.name).submit)
		# Una compra que validó una persona tampoco la cambia.
		compra = frappe.copy_doc(compra).insert()
		compra.submit()
		self.detenido("DTE-AGENTE-01", compra.block_invoice, hold_comment="x")
		compra.reload()
		compra.flags.ignore_permissions = True
		self.detenido("DTE-AGENTE-01", compra.cancel)
		self.detenido("DTE-AGENTE-01", frappe.get_doc(COMPRA, compra.name).save, ignore_permissions=True)

	def test_las_herramientas_de_banco_y_de_conciliacion(self):
		for doctype in reglas.HERRAMIENTAS:
			with como(AGENTE):
				self.assertFalse(frappe.has_permission(doctype, "read", frappe.get_doc(doctype)), doctype)
			self.assertTrue(frappe.has_permission(doctype, "read", frappe.get_doc(doctype)), doctype)
		self.detenido("DTE-AGENTE-03", frappe.new_doc("Unreconcile Payment").insert)

	def test_una_cuenta_bancaria_nace_desactivada(self):
		if not frappe.db.exists("Bank", "Banco DTE"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Banco DTE"}).insert()

		def cuenta(**kw):
			return frappe.get_doc(
				{
					"doctype": "Bank Account",
					"account_name": f"Proveedor {frappe.generate_hash(length=6)}",
					"bank": "Banco DTE",
					"party_type": "Supplier",
					"party": "_Test Supplier",
					**kw,
				}
			)

		self.detenido("DTE-AGENTE-01", cuenta().insert)
		nueva = self.borrador(cuenta(disabled=1, is_default=1))
		self.assertFalse(nueva.is_default)
		self.detenido("DTE-AGENTE-01", nueva.update({"disabled": 0}).save)
		activa = cuenta().insert()
		self.detenido(
			"DTE-AGENTE-01", frappe.get_doc(activa.doctype, activa.name).update({"disabled": 1}).save
		)
		self.detenido("DTE-AGENTE-01", frappe.delete_doc, activa.doctype, activa.name)
