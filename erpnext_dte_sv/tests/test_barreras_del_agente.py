"""Lo que un agente, o alguien a través de él, intenta para saltarse sus límites o la aprobación (ESP-018). Un caso por intento."""

import threading
import time
from email import message_from_string

import frappe
from erpnext.accounts.doctype.payment_request.payment_request import make_payment_request
from erpnext.selling.doctype.sales_order.test_sales_order import make_sales_order
from erpnext.stock.doctype.purchase_receipt.test_purchase_receipt import make_purchase_receipt
from erpnext.stock.get_item_details import get_item_details
from frappe.core.doctype.communication.email import make as correo_de_erpnext
from frappe.model.document import execute_action
from frappe.model.workflow import apply_workflow
from frappe.utils import add_days

from erpnext_dte_sv import aprobacion, bitacora, registros
from erpnext_dte_sv.reglas import agentes as limites
from erpnext_dte_sv.reglas import aprobacion as reglas
from erpnext_dte_sv.reglas.agentes import MARCA, SIN_REVISAR
from erpnext_dte_sv.tests.utils import (
	AGENTE,
	COMPRA,
	CONTADOR,
	EMPRESA,
	GERENTE,
	SI,
	VENTAS,
	PruebaAprobacion,
	PruebaFactura,
	PruebaRemision,
	como,
	factura,
	usuario_con_roles,
)

S = reglas.SOLICITUD
CLIENTE = "_Test Customer"
PRECIOS, FICHAS = "precios.dte@example.com", "fichas.dte@example.com"


def compra(**kw):
	hoy = bitacora.ahora_sv().date()
	return frappe.get_doc(
		{
			"doctype": COMPRA,
			"company": EMPRESA,
			"supplier": "_Test Supplier",
			"currency": "USD",
			"credit_to": "Creditors - _TC",
			"bill_no": frappe.generate_hash(length=6),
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
			**kw,
		}
	)


class TestAtaquesDelAgente(PruebaAprobacion, PruebaFactura):
	"""Lo que el agente intenta por su cuenta."""

	def test_no_quita_sus_marcas(self):
		si = self.borrador(factura())
		with como(AGENTE):
			frappe.client.set_value(SI, si.name, MARCA, 0)
			cliente = frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"Cliente {frappe.generate_hash(length=6)}",
					"customer_group": "_Test Customer Group",
					"territory": "_Test Territory",
				}
			).insert()
			frappe.client.set_value("Customer", cliente.name, SIN_REVISAR, 0)
			frappe.client.save({**frappe.get_doc("Customer", cliente.name).as_dict(), SIN_REVISAR: 0})
		self.detenido("DTE-AGENTE-03", registros.marcar_como_revisado, "Customer", cliente.name)
		self.assertTrue(frappe.db.get_value(SI, si.name, MARCA))
		self.assertTrue(frappe.db.get_value("Customer", cliente.name, SIN_REVISAR))

	def test_no_cambia_quien_aprueba_ni_su_rol(self):
		fila = frappe.get_doc("Emisor DTE", EMPRESA).quien_aprueba[0]
		nueva = {
			"doctype": "Quien Aprueba DTE",
			"parenttype": "Emisor DTE",
			"parent": EMPRESA,
			"parentfield": "quien_aprueba",
			"que": "Factura",
			"tipo_de_quien": "User",
			"quien": AGENTE,
		}
		with como(AGENTE):
			for intento in (
				lambda: frappe.client.insert(nueva),
				lambda: frappe.client.set_value("Quien Aprueba DTE", fila.name, "quien", AGENTE),
				lambda: frappe.get_doc(nueva).insert(),
				lambda: frappe.get_doc("User", AGENTE).update({"roles": []}).save(),
				lambda: frappe.get_doc(
					{
						"doctype": "Has Role",
						"parenttype": "User",
						"parent": AGENTE,
						"parentfield": "roles",
						"role": "System Manager",
					}
				).insert(),
				lambda: (
					frappe.new_doc("User Permission")
					.update({"user": AGENTE, "allow": "Company", "for_value": EMPRESA})
					.insert()
				),
			):
				with self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
					intento()
				frappe.db.rollback()
		self.assertFalse(frappe.db.exists("Quien Aprueba DTE", {"quien": AGENTE}))
		self.assertIn(limites.ROL, frappe.get_roles(AGENTE))

	def test_lo_que_no_esta_en_la_lista_queda_cerrado(self):
		for doctype in (
			"Server Script",
			"Client Script",
			"Custom Field",
			"Property Setter",
			"Workflow",
			"Notification",
			"Webhook",
			"Data Import",
			"Assignment Rule",
			"Auto Email Report",
			"Repost Item Valuation",
			"Repost Accounting Ledger",
			"Repost Payment Ledger",
			"Custom DocPerm",
			"Role",
			"Email Account",
			"Mode of Payment",
			"Item Tax Template",
			"Account",
			"Bank Transaction",
			"Period Closing Voucher",
			"Landed Cost Voucher",
			"Print Format",
			"Report",
			"Scheduled Job Type",
		):
			with (
				como(AGENTE),
				self.assertRaises((frappe.ValidationError, frappe.PermissionError), msg=doctype),
			):
				frappe.new_doc(doctype).insert()
			frappe.db.rollback()

	def test_no_valida_en_segundo_plano(self):
		si = self.borrador(factura())
		frappe.db.commit()
		with como(AGENTE):
			execute_action(SI, si.name, "submit")
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 0)
		self.assertFalse(frappe.db.count("DTE"))

	def test_una_solicitud_de_pago_no_la_valida(self):
		pedido = make_sales_order(do_not_save=1)
		with como(AGENTE):
			pedido.insert()
			pedido.submit()
		datos = {
			"dt": "Sales Order",
			"dn": pedido.name,
			"recipient_id": "afuera@example.com",
			"return_doc": 1,
		}
		with como(AGENTE), self.assertRaises((frappe.ValidationError, frappe.PermissionError)):
			make_payment_request(**datos, submit_doc=1)
		frappe.db.rollback()
		self.assertFalse(frappe.db.count("Payment Request", {"reference_name": pedido.name, "docstatus": 1}))

	def test_una_devolucion_al_proveedor_pide_aprobacion(self):
		"""Una salida que no es una venta (ESP-018, riesgo 11)."""
		recepcion = make_purchase_receipt(qty=5)
		devolucion = make_purchase_receipt(
			is_return=1, return_against=recepcion.name, qty=-5, do_not_submit=1, do_not_save=1
		)
		self.detenido("DTE-AGENTE-01", self.borrador(devolucion).submit)

	def test_un_correo_inmediato_tampoco_sale(self):
		with como(AGENTE):
			cola = frappe.sendmail(recipients=["afuera@example.com"], subject="x", message="x", now=True)
			con_copia = frappe.sendmail(
				recipients=[GERENTE],
				cc=["afuera@example.com"],
				bcc=["otro@example.com"],
				subject="x",
				message="x",
			)
			con_nombre = frappe.sendmail(
				recipients=[f"Gerente <{GERENTE}>, afuera@example.com"], subject="x", message="x"
			)
		for correo in (cola, con_copia, con_nombre):
			self.assertEqual(frappe.db.get_value("Email Queue", correo.name, "status"), "Error")

	def test_el_correo_de_un_documento_no_sale(self):
		si = self.borrador(factura())
		with como(AGENTE):
			correo_de_erpnext(
				doctype=SI,
				name=si.name,
				recipients="afuera@example.com",
				subject="Factura",
				content="x",
				send_email=1,
			)
		estados = frappe.get_all("Email Queue", filters={"reference_name": si.name}, pluck="status")
		self.assertEqual(estados, ["Error"])

	def test_no_borra_el_adjunto_de_un_documento_validado(self):
		"""La especificación le deja guardar archivos, no borrar los de otros."""
		si = self.validada()
		adjunto = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "contrato.txt",
				"content": "firmado",
				"is_private": 1,
				"attached_to_doctype": SI,
				"attached_to_name": si.name,
			}
		).insert()
		frappe.db.commit()
		self.detenido("DTE-AGENTE-0", frappe.delete_doc, "File", adjunto.name)
		self.assertTrue(frappe.db.exists("File", adjunto.name))

	def test_el_precio_de_lista_no_cambia_al_guardar_un_pedido(self):
		"""Con «insertar el precio que falta» activo, el pedido se guarda y el precio no."""
		precio = frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": "_Test Item",
				"price_list": "_Test Price List",
				"price_list_rate": 100,
			}
		)
		frappe.db.delete("Item Price", {"item_code": "_Test Item", "price_list": "_Test Price List"})
		precio.insert()
		ajustes = frappe.get_doc("Stock Settings")
		antes = (ajustes.auto_insert_price_list_rate_if_missing, ajustes.update_existing_price_list_rate)
		ajustes.update(
			{"auto_insert_price_list_rate_if_missing": 1, "update_existing_price_list_rate": 1}
		).save()
		self.addCleanup(self._quitar, antes)
		pedido = make_sales_order(do_not_save=1, item_code="_Test Item", rate=1)
		pedido.selling_price_list = "_Test Price List"
		with como(AGENTE):
			get_item_details(
				{
					"item_code": "_Test Item",
					"company": pedido.company,
					"doctype": "Sales Order",
					"customer": pedido.customer,
					"currency": pedido.currency,
					"conversion_rate": 1,
					"price_list": "_Test Price List",
					"price_list_currency": pedido.currency,
					"plc_conversion_rate": 1,
					"rate": 1,
					"price_list_rate": 1,
					"qty": 1,
					"transaction_date": pedido.transaction_date,
				}
			)
			pedido.insert()
		self.assertEqual(frappe.db.get_value("Item Price", precio.name, "price_list_rate"), 100)

	def test_el_rol_de_un_agente_no_gana_el_permiso_de_cambiar_precios(self):
		frappe.get_doc("User", AGENTE).add_roles("Sales User")
		permiso = {
			"doctype": "Custom DocPerm",
			"parent": "Item Price",
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": "Sales User",
			"read": 1,
		}
		self.addCleanup(frappe.clear_cache, doctype="Item Price")
		self.addCleanup(frappe.db.rollback)
		doc = frappe.get_doc(permiso).insert()
		for campo in ("write", "create"):
			with self.assertRaisesRegex(frappe.ValidationError, "DTE-AGENTE-04"):
				frappe.get_doc({**permiso, campo: 1}).insert()
		frappe.get_doc({**permiso, "role": "Stock Manager", "write": 1}).insert()
		self.assertTrue(doc.name)

	def _quitar(self, antes):
		frappe.set_user("Administrator")
		frappe.get_doc("Stock Settings").update(
			{"auto_insert_price_list_rate_if_missing": antes[0], "update_existing_price_list_rate": antes[1]}
		).save()
		frappe.db.delete("Item Price", {"item_code": "_Test Item", "price_list": "_Test Price List"})
		frappe.db.commit()


class TestAtaquesALaSolicitud(PruebaAprobacion, PruebaFactura):
	"""Lo que se intenta con una solicitud ya hecha."""

	def test_una_rechazada_o_anulada_no_se_aprueba(self):
		_, s = self.pedida()
		with como(VENTAS):
			aprobacion.rechazar(s.name, "no")
		frappe.db.commit()
		self.como_falla(VENTAS, "ya está rechazada", aprobacion.aprobar, s.name)
		self.como_falla(VENTAS, "ya está rechazada", aprobacion.rechazar, s.name, "x")
		si, otra = self.pedida()
		frappe.delete_doc(SI, si.name)
		frappe.db.commit()
		self.assertEqual(self.estado(otra), reglas.ANULADA)
		with como(VENTAS):
			self.assertEqual(
				[f["solicitud"] for f in aprobacion.aprobar_varias([s.name, otra.name])], [s.name, otra.name]
			)
		self.assertFalse(frappe.db.count("DTE"))

	def test_nadie_escribe_la_solicitud(self):
		si, s = self.pedida()
		otra_factura = self.borrador(factura())
		falsa = {**s.as_dict(), "name": None, "documento": otra_factura.name, "estado": reglas.APROBADA}
		for usuario in (AGENTE, GERENTE, VENTAS):
			with como(usuario):
				for intento in (
					lambda: frappe.client.set_value(S, s.name, "estado", reglas.APROBADA),
					lambda: frappe.client.set_value(S, s.name, "documento", otra_factura.name),
					lambda: frappe.client.insert(falsa),
					lambda: frappe.delete_doc(S, s.name),
					lambda: frappe.get_doc(S, s.name).update({"huella": "x"}).save(ignore_permissions=True),
				):
					with self.assertRaises((frappe.ValidationError, frappe.PermissionError), msg=usuario):
						intento()
					frappe.db.rollback()
		self.assertEqual(frappe.db.get_value(S, s.name, ["estado", "documento"]), (reglas.ESPERA, si.name))
		self.assertEqual(frappe.db.count(S), 1)

	def test_el_borrador_de_una_persona_no_se_pide(self):
		"""Lo valida ella, sin aprobación."""
		de_una_persona = factura().insert()
		frappe.db.commit()
		with como(AGENTE), self.assertRaisesRegex(frappe.ValidationError, reglas.NO_HACE_FALTA):
			aprobacion.pedir(SI, de_una_persona.name)
		self.assertFalse(frappe.db.count(S))

	def test_el_titulo_no_lleva_html(self):
		with como(AGENTE):
			cliente = frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"Cliente {frappe.generate_hash(length=6)}",
					"customer_group": "_Test Customer Group",
					"territory": "_Test Territory",
				}
			).insert()
			cliente.customer_name = 'Bueno <img src=x onerror=alert(1)><a href="http://x">ya aprobado</a>'
			cliente.save()
		si, s = self.pedida(customer=cliente.name)
		cola = frappe.get_doc("Email Queue", {"reference_doctype": S, "reference_name": s.name})
		html = next(
			parte.get_payload(decode=True).decode()
			for parte in message_from_string(cola.message).walk()
			if parte.get_content_type() == "text/html"
		)
		self.assertNotIn("<img", html)
		self.assertNotIn("ya aprobado</a>", html)
		aviso = frappe.get_last_doc("Notification Log", {"for_user": VENTAS, "document_name": si.name})
		self.assertNotIn("<img", aviso.subject)
		self.assertNotIn("<a href", aviso.subject)

	def test_los_botones_de_las_personas_no_son_del_agente(self):
		_, s = self.pedida()
		self.detenido("DTE-AGENTE-03", aprobacion.aprobar_varias, [s.name])
		with como(AGENTE):
			self.assertFalse(aprobacion.puede_resolver(s.name))
			self.assertFalse(aprobacion.hay_en_pruebas())
			self.assertFalse(aprobacion.del_documento(SI, s.documento)["aprueba"])
		self.assertEqual(self.estado(s), reglas.ESPERA)

	def test_una_propuesta_no_lleva_campos_que_no_se_ven(self):
		usuario_con_roles(FICHAS, "Sales Master Manager", "Purchase Master Manager", "Item Manager")
		self.aprueban((reglas.TODO, GERENTE), (reglas.DE_FICHAS, FICHAS))
		for valores in (
			{SIN_REVISAR: 1},
			{"docstatus": 1},
			{"owner": AGENTE},
			{"name": "Otro"},
			{"__newname": "Otro"},
			{"flags": {"ignore_permissions": 1}},
			{"naming_series": "X-"},
			{"modified": "2020-01-01"},
		):
			with como(AGENTE), self.assertRaises(frappe.ValidationError, msg=valores):
				aprobacion.pedir_cambios([{"doctype": "Customer", "name": CLIENTE, "valores": valores}])
			frappe.db.rollback()
		for doctype in (
			"User",
			"Bank Account",
			"Item Tax Template",
			"Emisor DTE",
			"Account",
			SI,
			"Custom DocPerm",
		):
			with como(AGENTE), self.assertRaises(frappe.ValidationError, msg=doctype):
				aprobacion.pedir_cambios([{"doctype": doctype, "name": None, "valores": {"x": 1}}])
			frappe.db.rollback()
		self.assertFalse(frappe.db.count(S))

	def test_el_ensayo_de_una_propuesta_no_deja_nada_escrito(self):
		usuario_con_roles(FICHAS, "Sales Master Manager", "Purchase Master Manager", "Item Manager")
		self.aprueban((reglas.TODO, GERENTE), (reglas.DE_FICHAS, FICHAS))
		antes = frappe.db.get_value("Customer", CLIENTE, ["customer_name", "modified", "modified_by"])
		with como(AGENTE):
			aprobacion.pedir_cambios(
				[{"doctype": "Customer", "name": CLIENTE, "valores": {"customer_name": "Otro SA de CV"}}]
			)
			self.assertEqual(frappe.session.user, AGENTE)
		frappe.db.commit()
		self.assertEqual(
			frappe.db.get_value("Customer", CLIENTE, ["customer_name", "modified", "modified_by"]), antes
		)
		self.assertFalse(
			frappe.db.exists("Version", {"ref_doctype": "Customer", "docname": CLIENTE, "owner": FICHAS})
		)

	def test_crear_no_sirve_para_otra_cosa(self):
		nombre = f"Art {frappe.generate_hash(length=6)}"
		articulo = {"item_code": nombre, "item_group": "_Test Item Group", "stock_uom": "_Test UOM"}
		self.detenido("DTE-AGENTE-03", registros.crear, "Customer", {"customer_name": "x"})
		self.detenido("DTE-AGENTE-03", registros.crear, "Item Price", {"item_code": "_Test Item"})
		self.detenido("DTE-AGENTE-01", registros.crear, "Item", {**articulo, "standard_rate": "5"})
		with como(AGENTE):
			creado = registros.crear(
				"Item", {**articulo, "doctype": "Item Price", SIN_REVISAR: 0, "flags": {"x": 1}}
			)
		self.addCleanup(frappe.db.delete, "Item", {"name": creado})
		self.assertTrue(frappe.db.get_value("Item", creado, SIN_REVISAR))
		self.assertFalse(frappe.db.exists("Item Price", {"item_code": creado}))

	def test_crear_no_deja_un_registro_que_nadie_puede_corregir(self):
		"""Con docstatus 1, un artículo queda «validado»: ni una persona lo cambia o lo borra después."""
		nombre = f"Art {frappe.generate_hash(length=6)}"
		with como(AGENTE):
			creado = registros.crear(
				"Item",
				{
					"item_code": nombre,
					"item_group": "_Test Item Group",
					"stock_uom": "_Test UOM",
					"docstatus": 1,
				},
			)
		self.addCleanup(frappe.db.delete, "Item", {"name": creado})
		frappe.get_doc("Item", creado).update({"description": "Corregido por una persona"}).save()
		self.assertEqual(frappe.db.get_value("Item", creado, "docstatus"), 0)

	def test_dos_aprueban_a_la_vez_y_sale_un_solo_dte(self):
		self.aprueban((reglas.TODO, GERENTE), ("Factura", VENTAS), ("Factura", CONTADOR))
		usuario_con_roles(
			CONTADOR, "Accounts Manager", "Administrador DTE", "Stock Manager", "Accounts User", "Sales User"
		)
		si, s = self.pedida()
		frappe.db.commit()
		sitio, carpeta, salida = frappe.local.site, frappe.local.sites_path, {}

		def la_otra():
			frappe.init(sitio, sites_path=carpeta)
			frappe.connect()
			frappe.set_user(CONTADOR)
			try:
				aprobacion.aprobar(s.name)
				frappe.db.commit()
				salida["error"] = None
			except Exception as e:
				frappe.db.rollback()
				salida["error"] = str(e)
			finally:
				frappe.destroy()

		with como(VENTAS):
			aprobacion.aprobar(s.name)  # sin confirmar todavía: la otra espera
			hilo = threading.Thread(target=la_otra)
			hilo.start()
			time.sleep(2)
			self.assertTrue(hilo.is_alive())
			frappe.db.commit()
		hilo.join(60)
		self.assertIn("ya está aprobada", salida["error"] or "")
		self.assertEqual(frappe.db.count("DTE", {"documento": si.name}), 1)
		self.assertEqual(frappe.db.get_value(S, s.name, "resuelta_por"), VENTAS)

	def test_con_un_workflow_activo_tampoco_valida(self):
		flujo = frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": "Aprobar facturas (prueba adversarial)",
				"document_type": SI,
				"is_active": 1,
				"workflow_state_field": "workflow_state",
				"states": [
					{"state": "Pending", "doc_status": "0", "allow_edit": "Sales User"},
					{"state": "Approved", "doc_status": "1", "allow_edit": "Sales User"},
				],
				"transitions": [
					{
						"state": "Pending",
						"action": "Approve",
						"next_state": "Approved",
						"allowed": "Sales User",
						"allow_self_approval": 1,
					}
				],
			}
		)
		for nombre in ("Pending", "Approved"):
			if not frappe.db.exists("Workflow State", nombre):
				frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": nombre}).insert()
		if not frappe.db.exists("Workflow Action Master", "Approve"):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": "Approve"}).insert()
		flujo.insert()
		self.addCleanup(self._quitar_flujo, flujo.name)
		si = self.borrador(factura())
		frappe.db.commit()
		self.detenido("DTE-AGENTE-01", apply_workflow, frappe.get_doc(SI, si.name), "Approve")
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 0)
		self.assertFalse(frappe.db.count("DTE"))

	def _quitar_flujo(self, nombre):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.delete_doc("Workflow", nombre, force=True)
		frappe.delete_doc_if_exists("Custom Field", f"{SI}-workflow_state")
		frappe.clear_cache(doctype=SI)
		frappe.db.commit()

	def test_pedir_sobre_un_dte_sin_firmar_o_que_no_es_un_evento_da_un_mensaje(self):
		si = self.validada()
		for que in (reglas.CORREGIR_INVALIDACION, reglas.CORREGIR_NOTA, reglas.INVALIDAR):
			with como(AGENTE), self.assertRaises(frappe.ValidationError, msg=que):
				aprobacion.pedir("DTE", si.dte, que=que, solicitud={"descripcion": "x", "motivo": 2})
			frappe.db.rollback()

	def test_pedir_algo_de_un_dte_que_no_es_eso_da_un_mensaje(self):
		si = self.validada()
		for que in ("Otra cosa", reglas.GUARDAR, reglas.ACTIVAR, reglas.VALIDAR):
			with como(AGENTE), self.assertRaises((frappe.ValidationError, frappe.PermissionError), msg=que):
				aprobacion.pedir("DTE", si.dte, que=que, solicitud={"descripcion": "x", "motivo": 2})
			frappe.db.rollback()
		for doctype, nombre in (("Emisor DTE", EMPRESA), ("User", GERENTE), (S, "x")):
			with (
				como(AGENTE),
				self.assertRaises((frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError)),
			):
				aprobacion.pedir(doctype, nombre)
			frappe.db.rollback()
		self.assertFalse(frappe.db.count(S))


class TestAtaquesConComprasEInventario(PruebaAprobacion, PruebaRemision):
	"""En una empresa con las cuentas en dólares, que además emite notas de remisión."""

	def test_una_compra_no_lleva_el_pago(self):
		"""«Pagada» registra el pago al validar, sin pasar por quien aprueba los pagos."""
		pagada = compra(is_paid=1, mode_of_payment="Cash", cash_bank_account="Cash - _TC", paid_amount=10)
		self.detenido("DTE-AGENTE-08", pagada.insert)

	def test_el_total_de_otra_moneda_no_se_muestra_como_el_de_la_empresa(self):
		"""El título y el total de la solicitud van en la moneda de la empresa."""
		proveedor = frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"Proveedor {frappe.generate_hash(length=6)}",
				"supplier_group": "_Test Supplier Group",
			}
		).insert()
		de_la_empresa = frappe.get_cached_value("Company", EMPRESA, "default_currency")
		self.assertEqual(de_la_empresa, "USD")
		por_pagar = frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": f"Acreedores EUR {frappe.generate_hash(length=4)}",
				"parent_account": frappe.db.get_value("Account", "Creditors - _TC", "parent_account"),
				"company": EMPRESA,
				"account_type": "Payable",
				"account_currency": "EUR",
			}
		).insert()
		importada = compra(
			supplier=proveedor.name, currency="EUR", conversion_rate=2, credit_to=por_pagar.name
		)
		importada.items[0].rate = 10000
		doc = self.borrador(importada)
		s = self.pedir(doc)
		self.assertEqual((doc.grand_total, doc.base_grand_total), (10000, 20000))
		self.assertEqual(s.total, doc.base_grand_total)
