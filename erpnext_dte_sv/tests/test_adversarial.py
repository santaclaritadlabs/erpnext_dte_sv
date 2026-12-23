"""Casos adversariales: lo que intentaría quien quiere que el conector emita, calle o registre algo que no debe. Datos puestos
por la API en campos que solo escribe el conector, respuestas del MH que no corresponden al DTE enviado y funciones públicas
llamadas sin el rol que piden. El MH se simula."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.core.doctype.deleted_document.deleted_document import restore

from erpnext_dte_sv import caja, emision, invalidacion
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	EN_EFECTIVO,
	PI,
	SI,
	SOLICITUD,
	PruebaDonacion,
	PruebaFactura,
	como,
	factura,
)
from erpnext_dte_sv.tests.utils_caja import ALMACEN, CAJERO, ENCARGADO, LOTE, PruebaCaja, usuario

VENDEDOR = "vendedor.dte@example.com"
PAQUETE = "Serial and Batch Bundle"


class OtroCodigo(SimuladorMH):
	"""Un MH que sella, pero responde con el código de generación de otro documento."""

	def _procesado(self, codigo):
		return {**super()._procesado(codigo), "codigoGeneracion": "00000000-0000-4000-8000-000000000000"}


class TestCamposDelConector(PruebaFactura):
	def test_un_borrador_no_toma_el_dte_de_otra_factura(self):
		sellada = self.validada()
		with mh():
			emision.emitir(sellada.dte)
		borrador = factura().insert()
		borrador.update(
			{"dte": sellada.dte, "dte_estado": "Procesado", "dte_numero_control": "DTE-01-M001P001-1"}
		)
		borrador.save()
		borrador.submit()
		borrador.reload()
		self.assertNotEqual(borrador.dte, sellada.dte)
		self.assertEqual(borrador.dte_estado, "Pendiente")
		self.assertEqual(frappe.db.get_value("DTE", sellada.dte, "documento"), sellada.name)

	def test_una_devolucion_no_se_calla_con_la_marca_puesta_por_la_api(self):
		sellada = self.validada()
		with mh():
			emision.emitir(sellada.dte)
		devolucion = make_sales_return(sellada.name)
		devolucion.dte_correccion_no_aceptada = 1
		devolucion.insert()
		self.assertFalse(devolucion.dte_correccion_no_aceptada)
		devolucion.dte_correccion_no_aceptada = 1
		devolucion.save()
		self.assertFalse(devolucion.dte_correccion_no_aceptada)

	def descartar_una_invalidacion(self, dte):
		"""Pide el reemplazo y se arrepiente. Devuelve el borrador que creó el conector."""
		solicitud = {**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"}
		r = invalidacion.invalidar(dte, json.dumps(solicitud))
		invalidacion.descartar(r["evento"])
		return r["borrador"]

	def test_descartar_no_borra_un_borrador_con_reemplaza_a_puesto_por_la_api(self):
		usuario(VENDEDOR, ["Sales User", "Accounts User"])
		sellada = self.validada()
		with mh():
			emision.emitir(sellada.dte)
			with como(VENDEDOR):
				ajeno = factura()
				ajeno.dte_reemplaza_a = sellada.name
				ajeno.insert()
				self.assertFalse(ajeno.dte_reemplaza_a)
				ajeno.dte_reemplaza_a = sellada.name
				ajeno.save()
				self.assertFalse(ajeno.dte_reemplaza_a)
			creado = self.descartar_una_invalidacion(sellada.dte)
		self.assertTrue(creado)
		self.assertNotEqual(creado, ajeno.name)
		self.assertFalse(frappe.db.exists(SI, creado))
		self.assertTrue(frappe.db.exists(SI, ajeno.name))

	def test_un_borrador_de_reemplazo_restaurado_ya_no_reemplaza(self):
		sellada = self.validada()
		with mh():
			emision.emitir(sellada.dte)
			creado = self.descartar_una_invalidacion(sellada.dte)
			borrado = frappe.db.get_value("Deleted Document", {"deleted_name": creado}, "name")
			restore(borrado)
			restaurado = frappe.db.get_value("Deleted Document", borrado, "new_name")
			self.assertFalse(frappe.db.get_value(SI, restaurado, "dte_reemplaza_a"))
			self.descartar_una_invalidacion(sellada.dte)
		self.assertTrue(frappe.db.exists(SI, restaurado))


class TestRespuestasDelMH(PruebaFactura):
	def test_un_sello_con_el_codigo_de_otro_documento_no_sella_este(self):
		si = self.validada()
		with mh(OtroCodigo()):
			emision.emitir(si.dte)
		self.assertNotEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")

	def test_emitir_dos_veces_envia_una(self):
		si = self.validada()
		with mh() as recepcion:
			emision.emitir(si.dte)
			emision.emitir(si.dte)
		self.assertEqual(len(recepcion.recibidos), 1)


class TestSinElRol(PruebaFactura):
	def setUp(self):
		super().setUp()
		usuario(VENDEDOR, ["Sales User", "Accounts User"])

	def test_quien_solo_vende_no_invalida(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		with como(VENDEDOR), self.assertRaises(frappe.ValidationError):
			invalidacion.invalidar(si.dte, json.dumps({**SOLICITUD, "motivo": "2"}))
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")

	def test_quien_solo_vende_no_emite_ni_consulta_a_mano(self):
		si = self.validada()
		with como(VENDEDOR):
			for funcion in (emision.emitir_ahora, emision.consultar_en_el_mh):
				with self.assertRaises(frappe.PermissionError):
					funcion(si.dte)

	def test_corregir_una_venta_que_no_es_de_caja(self):
		si = self.validada()
		with self.assertRaises(frappe.ValidationError):
			caja.corregir(si.doctype, si.name, "NO-EXISTE", json.dumps({}))


class TestDineroDeLaDonacion(PruebaDonacion):
	def entrada_de_pago(self, monto=500, **kw):
		return frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Receive",
				"company": EMPRESA,
				"party_type": "Customer",
				"party": CLIENTE,
				"mode_of_payment": "Cash",
				"paid_from": frappe.get_cached_value("Company", EMPRESA, "default_receivable_account"),
				"paid_to": self.cuentas["Cash"],
				"paid_amount": monto,
				"received_amount": monto,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
				"reference_no": "1",
				"reference_date": frappe.utils.today(),
				**kw,
			}
		).insert()

	def cobro_de_una_venta(self):
		"""Una entrada de pago con que el donante pagó una factura de venta: no es una donación."""
		venta = factura(customer=CLIENTE).insert()
		venta.submit()
		referencia = {
			"reference_doctype": "Sales Invoice",
			"reference_name": venta.name,
			"allocated_amount": venta.outstanding_amount,
		}
		pago = self.entrada_de_pago(venta.outstanding_amount, references=[referencia])
		pago.submit()
		return pago

	def test_el_cobro_de_una_venta_no_es_una_donacion(self):
		pago = self.cobro_de_una_venta()
		with self.assertRaises(frappe.ValidationError):
			self.donacion([EN_EFECTIVO], pagos=(), payment_entry=pago.name).insert()

	def test_la_entrada_de_pago_de_una_donacion_validada_no_se_cancela(self):
		pago = self.entrada_de_pago()
		pago.submit()
		doc = self.donacion([EN_EFECTIVO], pagos=(), payment_entry=pago.name).insert()
		doc.submit()
		with self.assertRaises(frappe.ValidationError):
			pago.reload().cancel()


class CasosDeLoteEnCajaCerrada:
	"""«Corregir venta de caja cerrada» guarda lotes sin pedir un rol de inventario: ese permiso no sale de la corrección."""

	def setUp(self):
		super().setUp()
		usuario(CAJERO, ["Accounts User", "Stock User"])
		usuario(VENDEDOR, ["Sales User", "Accounts User"])

	def lote_rechazado(self):
		return self.rechazada_y_cerrada(articulo=self.con_existencias("TETERA-LOTE", 3, **LOTE))

	def sin_permiso_de_paquetes(self, quien):
		with como(quien):
			self.assertFalse(frappe.has_permission(PAQUETE, "create"))
			self.assertFalse(frappe.new_doc(PAQUETE).flags.ignore_permissions)

	def lotes(self, venta):
		return frappe.get_all(
			"Serial and Batch Entry", {"parent": venta.items[0].serial_and_batch_bundle}, ["batch_no", "qty"]
		)

	def test_quien_no_es_encargado_no_corrige_ni_gana_el_permiso(self):
		venta = self.lote_rechazado()
		with como(VENDEDOR), self.assertRaises(frappe.ValidationError):
			caja.corregir(venta.doctype, venta.name, self.turno.name, "{}")
		frappe.db.rollback()
		self.assertFalse(frappe.db.exists(venta.doctype, {"return_against": venta.name}))
		self.sin_permiso_de_paquetes(VENDEDOR)

	def test_una_correccion_que_falla_no_deja_el_permiso(self):
		venta = self.lote_rechazado()
		with self.assertRaises(frappe.ValidationError):
			self.corregir(venta, cliente="No existe")
		frappe.db.rollback()
		self.sin_permiso_de_paquetes(ENCARGADO)

	def test_el_encargado_no_cambia_lote_cantidad_ni_precio(self):
		venta = self.lote_rechazado()
		self.con_existencias("TETERA-LOTE", 3)  # otro lote del mismo artículo
		frappe.db.commit()
		suyo = self.lotes(venta)[0].batch_no
		otro = frappe.db.get_value("Batch", {"item": "TETERA-LOTE", "name": ["!=", suyo]})
		self.assertTrue(otro)
		cambio = {"batch_no": otro, "qty": 3, "rate": 1, "serial_and_batch_bundle": None}
		nueva = self.corregir(
			venta,
			lineas=[{"fila": venta.items[0].name, "descripcion": "x", **cambio}],
			items=[{"item_code": "TETERA-LOTE", **cambio}],
		)
		self.assertEqual(self.lotes(venta), self.lotes(nueva))
		self.assertEqual((nueva.items[0].qty, nueva.items[0].rate), (venta.items[0].qty, venta.items[0].rate))

	def test_despues_de_corregir_el_encargado_no_guarda_lotes_por_su_cuenta(self):
		venta = self.lote_rechazado()
		self.corregir(venta)
		self.sin_permiso_de_paquetes(ENCARGADO)
		entrada = {"batch_no": self.lotes(venta)[0].batch_no, "qty": -1, "warehouse": ALMACEN}
		with como(ENCARGADO):
			paquete = frappe.get_doc(
				{
					"doctype": PAQUETE,
					"item_code": "TETERA-LOTE",
					"warehouse": ALMACEN,
					"company": venta.company,
					"type_of_transaction": "Outward",
					"voucher_type": "Stock Entry",
					"entries": [entrada],
				}
			)
			self.assertRaises(frappe.PermissionError, paquete.insert)


class TestLoteEnCajaCerradaFacturaDeVenta(CasosDeLoteEnCajaCerrada, PruebaCaja):
	modo = SI


class TestLoteEnCajaCerradaFacturaDePuntoDeVenta(CasosDeLoteEnCajaCerrada, PruebaCaja):
	modo = PI
