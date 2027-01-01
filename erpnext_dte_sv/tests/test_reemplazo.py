"""La factura de reemplazo de una invalidación (ESP-009): conserva la orden, la entrega, el inventario y la caja de la
factura que reemplaza, en los dos modos de caja de ERPNext."""

import json
from unittest.mock import patch

import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.utils import get_stock_balance
from frappe.utils import add_days, add_to_date, flt, now_datetime, nowdate

from erpnext_dte_sv import (
	emision,
	emision_validar,
	invalidacion,
	invalidacion_base,
	invalidacion_envio,
	reemplazo,
)
from erpnext_dte_sv.caja import copiar_lotes_y_series
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, PI, SI, SOLICITUD, avisos, como, datos_mh, factura, mensaje
from erpnext_dte_sv.tests.utils_caja import (
	ALMACEN,
	CAJERO,
	ENCARGADO,
	LOTE,
	SERIE,
	PruebaCaja,
	usuario,
)

DN = "Delivery Note"


class PruebaReemplazo(PruebaCaja):
	def setUp(self):
		super().setUp()
		simulacion = mh(sin_esperas=True)
		simulacion.__enter__()
		self.addCleanup(simulacion.__exit__, None, None, None)

	def sellar(self, venta):
		emision.emitir(venta.reload().dte)
		frappe.db.commit()
		venta.reload()
		self.assertEqual(venta.dte_estado, "Procesado", venta.dte_situacion)
		return venta

	def pedir(self, a, **cambios):
		"""(evento, factura de reemplazo) como lo pide Administrator desde la oficina."""
		solicitud = {**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear", **cambios}
		r = invalidacion.invalidar(a.dte, json.dumps(solicitud))
		frappe.db.commit()
		b = r["borrador"]
		return r["evento"], b and frappe.get_doc(a.doctype, b)

	def validar(self, b):
		b.submit()
		frappe.db.commit()
		return b.reload()

	def transmitir(self, evento):
		invalidacion_envio.transmitir(evento)
		frappe.db.commit()
		estado, situacion = frappe.db.get_value("DTE", evento, ["estado", "situacion"])
		self.situacion = situacion
		return estado

	def reemplazar(self, a):
		evento, b = self.pedir(a)
		self.sellar(self.validar(b))
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(a.doctype, a.name, "docstatus"), 2)
		return b.reload()

	def entregas(self, b):
		return frappe.get_all(DN, {"dte_entrega_de_reemplazo_de": b.name, "docstatus": 1}, pluck="name")

	def ingreso(self):
		filas = frappe.get_all("GL Entry", {"account": "Sales - _TC", "is_cancelled": 0}, ["credit", "debit"])
		return round(sum(g.credit - g.debit for g in filas), 2)


class TestEnlaces(PruebaReemplazo):
	"""Factura de oficina con orden de venta y entrega."""

	def facturada(self, **propiedades):
		"""Orden por 40, entrega de 38 y factura A por las 38."""
		articulo = self.con_existencias("BOLSA-DTE", 38, **propiedades)
		orden = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"company": EMPRESA,
				"customer": "_Test Customer",
				"currency": "USD",
				"delivery_date": nowdate(),
				"items": [{"item_code": articulo, "qty": 40, "rate": 1, "warehouse": ALMACEN}],
			}
		).insert()
		orden.submit()
		entrega = make_delivery_note(orden.name)
		entrega.items[0].qty = 38
		entrega.insert()
		entrega.submit()
		a = make_sales_invoice(entrega.name)
		a.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": datos_mh(),
				"rate": 13,
				"included_in_print_rate": 1,
				"description": "IVA 13 %",
			},
		)
		a.contact_email = "cliente@example.com"
		a.set_posting_time = 1
		a.payment_terms_template, a.payment_schedule = None, []
		a.due_date = add_days(nowdate(), 30)
		a.insert()
		a.submit()
		frappe.db.commit()
		return orden, entrega, self.sellar(a)

	def facturado(self, orden, entrega):
		return (
			flt(frappe.db.get_value("Sales Order", orden.name, "per_billed")),
			flt(frappe.db.get_value("Sales Order Item", orden.items[0].name, "billed_amt")),
			flt(frappe.db.get_value(DN, entrega.name, "per_billed")),
		)

	def test_al_cancelar_la_original_la_orden_y_la_entrega_quedan_facturadas(self):
		orden, entrega, a = self.facturada()
		antes = self.facturado(orden, entrega)
		self.assertEqual(antes, (95, 38, 100))
		evento, b = self.pedir(a)
		fila = b.items[0]
		self.assertEqual((fila.sales_order, fila.delivery_note), (None, None))
		self.assertEqual(
			(fila.dte_orden_original, fila.dte_fila_orden_original), (orden.name, orden.items[0].name)
		)
		self.assertEqual(
			(fila.dte_entrega_original, fila.dte_fila_entrega_original), (entrega.name, entrega.items[0].name)
		)
		self.assertFalse(b.dte_entrega_pendiente)
		self.sellar(self.validar(b))
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(SI, a.name, "docstatus"), 2)
		self.assertEqual(self.facturado(orden, entrega), antes)
		fila = b.reload().items[0]
		self.assertEqual((fila.so_detail, fila.dn_detail), (orden.items[0].name, entrega.items[0].name))
		self.assertFalse(self.entregas(b))
		# y el reemplazo del reemplazo
		self.reemplazar(b)
		self.assertEqual(self.facturado(orden, entrega), antes)

	def test_si_no_se_puede_conectar_la_original_sigue_validada(self):
		orden, entrega, a = self.facturada()
		evento, b = self.pedir(a)
		self.sellar(self.validar(b))
		with patch.object(reemplazo, "_recalcular", side_effect=frappe.ValidationError("orden cerrada")):
			self.assertEqual(self.transmitir(evento), "Pendiente")  # el ensayo lo encuentra antes de enviar
		self.assertEqual(frappe.db.get_value(SI, a.name, "docstatus"), 1)
		self.assertIsNone(b.reload().items[0].so_detail)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(self.facturado(orden, entrega), (95, 38, 100))

	def test_una_linea_que_cambio_de_articulo_queda_sin_enlace(self):
		orden, entrega, a = self.facturada()
		evento, b = self.pedir(a)
		b.items[0].update({"item_code": self.articulo, "item_name": None, "description": None})
		b.save()
		self.sellar(self.validar(b))
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertIsNone(b.reload().items[0].so_detail)
		self.assertEqual(self.facturado(orden, entrega), (0, 0, 0))

	def test_a_mano_no_se_ponen_los_campos_del_reemplazo(self):
		si = factura(currency="USD")
		si.dte_entrega_pendiente = 1
		si.items[0].dte_fila_orden_original = "x"
		si.insert()
		self.assertFalse(si.dte_entrega_pendiente or si.items[0].dte_fila_orden_original)


class CasosDeCaja:
	"""Los mismos casos en los dos modos de caja: una tetera de $20, la única en existencia."""

	def test_la_caja_abierta_cierra_solo_con_el_reemplazo(self):
		a = self.sellar(self.vender())
		b = self.reemplazar(a)
		self.assertEqual((b.owner, b.pos_profile, flt(b.paid_amount)), (CAJERO, a.pos_profile, 20))
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), ({b.name}, 20))
		self.assertFalse(cierre.dte_fuera_del_cierre)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def cierre_a_medias(self):
		a = self.sellar(self.vender())
		evento, b = self.pedir(a)
		self.sellar(self.validar(b))
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), ({b.name}, 20))
		self.assertEqual(cierre.dte_fuera_del_cierre, rcj.msg_fuera_del_cierre(a.name, 20, b.name))
		return a, b.reload(), evento, cierre

	def test_un_cierre_con_el_reemplazo_a_medias_deja_fuera_la_original(self):
		a, _b, evento, _ = self.cierre_a_medias()
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(a.doctype, a.name, "docstatus"), 2)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def test_con_el_reemplazo_en_borrador_el_cierre_toma_la_original(self):
		a = self.sellar(self.vender())
		_, b = self.pedir(a)
		self.assertEqual(self.ventas_del(self.cerrar(self.turno)), {a.name})
		with self.assertRaises(frappe.ValidationError) as cm:
			b.submit()
		self.assertEqual(mensaje(cm), rcj.msg_turno_del_reemplazo(a.name))

	def test_un_cierre_que_cuenta_las_dos_se_crea_de_nuevo(self):
		a = self.sellar(self.vender())
		_, b = self.pedir(a)
		self.validar(b)
		self.sellar(b)
		cierre = reemplazo.make_closing_entry_from_opening(
			frappe.get_doc("POS Opening Entry", self.turno.name)
		)
		self.assertEqual(self.ventas_del(cierre), {a.name, b.name})
		with self.assertRaises(frappe.ValidationError) as cm:
			cierre.insert()
		self.assertEqual(mensaje(cm), rcj.msg_sobra_en_el_cierre([a.name]))

	def descartada(self):
		"""La invalidación de A se descarta con B dentro del cierre: sobran dos DTE por la misma venta."""
		a, b, evento, cierre = self.cierre_a_medias()
		invalidacion_envio.descartar_evento(frappe.get_doc("DTE", evento), "venció el plazo")
		frappe.db.commit()
		aviso = frappe.get_last_doc("Notification Log", {"subject": ["like", "%DTE-INV-10%"]})
		self.assertIn(f"{a.name}, que ningún cierre de caja tomó", aviso.email_content)
		return a, b, cierre

	def test_invalidar_el_reemplazo_rehace_el_cierre_con_la_original(self):
		a, b, cierre = self.descartada()
		self.assertEqual(invalidacion.datos_del_cuadro(b.dte)["reemplazo_propuesto"], a.name)
		evento, _ = self.pedir(b, reemplazo_modo="elegir", reemplazo=a.name)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(b.doctype, b.name, "docstatus"), 2)
		self.assertEqual(cierre.reload().docstatus, 2)
		nuevo = frappe.get_doc("POS Closing Entry", {"docstatus": 1})
		self.assertEqual((self.ventas_del(nuevo), self.efectivo(nuevo)), ({a.name}, 20))
		pago = nuevo.payment_reconciliation[0]
		self.assertEqual((flt(pago.closing_amount), flt(pago.difference)), (20, 0))
		self.assertEqual(
			(nuevo.posting_date, nuevo.posting_time, nuevo.period_end_date),
			(cierre.posting_date, cierre.posting_time, cierre.period_end_date),
		)
		self.assertEqual(frappe.db.get_value("POS Opening Entry", self.turno.name, "status"), "Closed")
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def test_con_la_invalidacion_rechazada_el_cierre_tambien_deja_fuera_la_original(self):
		a = self.sellar(self.vender())
		evento, b = self.pedir(a)
		self.sellar(self.validar(b))
		frappe.db.set_value("DTE", evento, "estado", "Rechazado")
		self.assertEqual(self.ventas_del(self.cerrar(self.turno)), {b.name})

	def test_descartada_con_la_caja_abierta_se_invalida_el_reemplazo(self):
		a = self.sellar(self.vender())
		evento, b = self.pedir(a)
		self.sellar(self.validar(b))
		frappe.clear_messages()
		invalidacion.descartar(evento)
		frappe.db.commit()
		self.assertIn(f"{a.name} y {b.name}. El cierre de la caja contará las dos", str(frappe.message_log))
		evento, _ = self.pedir(b, reemplazo_modo="elegir", reemplazo=a.name)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(b.doctype, b.name, "docstatus"), 2)
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), ({a.name}, 20))
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def test_con_otro_turno_abierto_la_invalidacion_del_reemplazo_espera(self):
		_a, b, _ = self.descartada()
		self.abrir()
		error = invalidacion_base.ensayar_cancelacion(b.dte, "Administrator")
		self.assertIn("is currently open", error)
		self.assertIn("cierra el turno abierto de esa caja", invalidacion.por_que_no(b.dte, "Administrator"))

	def test_el_ensayo_no_deja_nada_aunque_erpnext_confirme(self):
		_a, b, cierre = self.descartada()
		# Fuera de las pruebas, ERPNext hace commit al consolidar y al deshacerlo.
		with patch.object(frappe, "in_test", False), patch.dict(frappe.flags, in_test=False):
			self.assertIsNone(invalidacion_base.ensayar_cancelacion(b.dte, "Administrator"))
		frappe.db.rollback()
		self.assertEqual(frappe.db.get_value("POS Closing Entry", cierre.name, "docstatus"), 1)
		self.assertEqual(frappe.db.count("POS Closing Entry"), 1)
		self.assertEqual(frappe.db.get_value(b.doctype, b.name, "docstatus"), 1)

	def test_en_un_turno_de_ayer_entra_en_su_cierre_con_un_dte_de_hoy(self):
		a = self.sellar(self.vender())
		ayer = add_days(nowdate(), -1)
		inicio = add_to_date(now_datetime(), days=-1, hours=-1)
		if str(inicio.date()) != ayer:
			self.skipTest("El turno de ayer cruzaría la medianoche")
		# ERPNext no vende con fecha de ayer lo que entró hoy.
		make_stock_entry(
			item_code=self.articulo,
			to_warehouse=ALMACEN,
			qty=1,
			basic_rate=1,
			posting_date=add_days(ayer, -1),
		)
		frappe.db.set_value("POS Opening Entry", self.turno.name, "period_start_date", inicio)
		frappe.db.set_value(a.doctype, a.name, "posting_date", ayer)
		frappe.db.commit()
		evento, b = self.pedir(a.reload())
		self.validar(b)
		self.assertEqual(str(b.posting_date), ayer)
		self.assertEqual(str(frappe.db.get_value("DTE", b.dte, "fecha_emision")), nowdate())
		# El día 1, la venta de ayer ya es de otro mes.
		self.assertEqual(bool(avisos("[DTE-CAJA-07]")), ayer[:7] != nowdate()[:7])
		b.db_set("posting_date", add_days(nowdate(), -40))
		emision_validar.avisar_cambio_de_mes(b, b.dte)
		self.assertTrue(avisos("[DTE-CAJA-07]"))
		b.db_set("posting_date", ayer)
		self.sellar(b)
		cierre = self.cerrar(self.turno)
		self.assertEqual(self.ventas_del(cierre), {b.name})
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)

	def test_el_reemplazo_rechazado_con_su_caja_cerrada_se_corrige_y_sigue_reemplazando(self):
		usuario(ENCARGADO, ["Sales Manager", "Accounts Manager", "Sales User"])
		a = self.sellar(self.vender())
		evento, b = self.pedir(a)
		self.validar(b)
		frappe.db.set_value("DTE", b.dte, "estado", "Transmitiendo")
		cierre = self.cerrar(self.turno)
		self.assertEqual(self.ventas_del(cierre), {b.name})
		frappe.db.set_value("DTE", b.dte, "estado", "Pendiente")
		self.rechazar(b)
		self.turno = self.abrir(cajero="test@example.com")
		c = self.corregir(b.reload())
		self.assertEqual((c.dte, c.dte_reemplaza_a, c.owner), (b.dte, a.name, "test@example.com"))
		self.sellar(c)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value("DTE", evento, "factura_reemplazo"), c.name)
		self.assertEqual(frappe.db.get_value(a.doctype, a.name, "docstatus"), 2)
		cierre = self.cerrar(self.turno, "test@example.com")
		self.assertEqual(self.efectivo(cierre), 0)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def salida_de(self, a, b):
		"""Los lotes y series de A y los del reemplazo ya cerrado."""

		def paquete(fila):
			return frappe.get_all(
				"Serial and Batch Entry",
				{"parent": fila.serial_and_batch_bundle},
				["serial_no", "batch_no", "qty"],
			)

		if b.doctype == SI:
			b = frappe.get_doc(DN, self.entregas(b)[0])
		return paquete(a.items[0]), paquete(b.items[0])

	def con_permiso_de_lotes(self):
		usuario(CAJERO, ["Accounts User", "Stock User"])

	def test_con_menos_unidades_salen_solo_las_series_que_quedan(self):
		self.con_permiso_de_lotes()
		a = self.sellar(self.vender(self.con_existencias("TETERA-SERIE", 3, **SERIE), 2))
		evento, b = self.pedir(a)
		b.items[0].qty = 1
		b.payments[0].amount = 20
		if b.doctype == PI:  # con «Update Stock» apagado, la línea de una Sales Invoice no lleva paquete
			b.items[0].serial_and_batch_bundle = None
			copiar_lotes_y_series(a.items[0], b.items[0])
		b.save()
		self.sellar(self.validar(b))
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		antes, despues = self.salida_de(a, b.reload())
		self.assertEqual((len(antes), len(despues)), (2, 1))
		self.assertIn(despues[0], antes)

	def test_un_cierre_a_medias_con_serie(self):
		self.con_permiso_de_lotes()
		self.articulo = self.con_existencias("TETERA-SERIE", 1, **SERIE)
		self.test_un_cierre_con_el_reemplazo_a_medias_deja_fuera_la_original()

	def test_un_cierre_a_medias_con_lote(self):
		self.con_permiso_de_lotes()
		self.articulo = self.con_existencias("TETERA-LOTE", 1, **LOTE)
		self.test_un_cierre_con_el_reemplazo_a_medias_deja_fuera_la_original()

	def test_al_descartar_el_borrador_con_lote_se_borra_y_el_cierre_cuenta_la_original(self):
		self.con_permiso_de_lotes()
		articulo = self.con_existencias("TETERA-LOTE", 1, **LOTE)
		a = self.sellar(self.vender(articulo))
		evento, b = self.pedir(a)
		invalidacion.descartar(evento)
		frappe.db.commit()
		self.assertFalse(frappe.db.exists(b.doctype, b.name))
		self.assertFalse(frappe.db.exists("Serial and Batch Bundle", {"voucher_no": b.name}))
		self.assertEqual(self.ventas_del(self.cerrar(self.turno)), {a.name})
		self.assertEqual(get_stock_balance(articulo, ALMACEN), 0)

	def reemplazar_y_comparar(self, articulo, quedan):
		self.con_permiso_de_lotes()
		a = self.sellar(self.vender(articulo))
		b = self.reemplazar(a)
		antes, despues = self.salida_de(a, b)
		self.assertTrue(antes)
		self.assertEqual(antes, despues)
		self.cerrar(self.turno)
		self.assertEqual(get_stock_balance(articulo, ALMACEN), quedan)

	def test_sale_con_el_mismo_lote(self):
		self.reemplazar_y_comparar(self.con_existencias("TETERA-LOTE", 1, **LOTE), 0)

	def test_sale_con_la_misma_serie(self):
		self.reemplazar_y_comparar(self.con_existencias("TETERA-SERIE", 1, **SERIE), 0)


class TestReemplazoFacturaDeVenta(CasosDeCaja, PruebaReemplazo):
	modo = SI

	def test_la_entrega_de_reemplazo_baja_el_inventario_una_vez(self):
		a = self.sellar(self.vender())
		evento, b = self.pedir(a)
		self.assertEqual((b.update_stock, b.dte_entrega_pendiente), (0, 1))
		b.update_stock = 1
		b.save()
		self.assertEqual(b.update_stock, 0)
		self.sellar(self.validar(b))
		self.assertEqual(self.entregas(b), [])
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(len(self.entregas(b)), 1)
		self.assertFalse(b.reload().dte_entrega_pendiente)
		self.assertEqual(get_stock_balance(self.articulo, ALMACEN), 0)
		# El reemplazo del reemplazo: la entrega de B se cancela con ella y C lleva la suya.
		c = self.reemplazar(b)
		self.assertEqual((self.entregas(b), len(self.entregas(c))), ([], 1))
		self.assertEqual(get_stock_balance(self.articulo, ALMACEN), 0)

	def test_la_puede_pedir_quien_solo_cancela_facturas(self):
		usuario(ENCARGADO, ["Administrador DTE", "Accounts Manager", "Accounts User"])
		a = self.sellar(self.vender())
		with como(ENCARGADO):
			self.assertIsNone(invalidacion.por_que_no(a.dte, ENCARGADO))
			evento, b = self.pedir(a)
			self.validar(b)
		self.sellar(b)
		self.assertIsNone(invalidacion_base.ensayar_cancelacion(a.dte, ENCARGADO))
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual((b.reload().owner, len(self.entregas(b))), (CAJERO, 1))


class TestReemplazoFacturaDePuntoDeVenta(CasosDeCaja, PruebaReemplazo):
	modo = PI

	def test_no_vende_mas_de_lo_que_la_original_reserva(self):
		a = self.sellar(self.vender())
		_, b = self.pedir(a)
		b.items[0].qty = 2
		b.payments[0].amount = 40
		b.save()
		with self.assertRaises(frappe.ValidationError):
			b.submit()
		frappe.db.rollback()
		self.assertEqual(len(b.items), 1)

	def test_un_cierre_grande_se_deshace_a_mano(self):
		_a, b, cierre = self.descartada()
		with patch.object(rcj, "VENTAS_EN_SEGUNDO_PLANO", 1):
			self.assertEqual(
				invalidacion_base.ensayar_cancelacion(b.dte, "Administrator"),
				rcj.error_cierre_grande(cierre.name, 1),
			)

	def corregida_con_serie(self):
		"""Una venta de caja cerrada con serie, ya corregida en el turno abierto y sellada."""
		self.con_permiso_de_lotes()
		usuario(ENCARGADO, ["Sales Manager", "Accounts Manager", "Sales User", "Stock User"])
		self.articulo = self.con_existencias("TETERA-SERIE", 1, **SERIE)
		venta = self.rechazada_y_cerrada(articulo=self.articulo)
		c = self.sellar(self.corregir(venta))
		self.assertTrue(c.consolidated_invoice)
		return c, self.devolucion_de(venta)

	def test_una_venta_corregida_se_reemplaza_en_su_turno(self):
		c, devolucion = self.corregida_con_serie()
		b = self.reemplazar(c)
		self.assertEqual(*self.salida_de(c, b))
		self.assertTrue(b.consolidated_invoice)
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), (set(), 0))
		self.assertEqual(
			cierre.dte_fuera_del_cierre,
			rcj.msg_correccion_fuera_del_cierre(
				devolucion.return_against, (devolucion.name, -20), (b.name, 20)
			),
		)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 17.7))

	def test_el_cierre_no_toma_el_reemplazo_a_medias_de_una_venta_corregida(self):
		c, _ = self.corregida_con_serie()
		evento, b = self.pedir(c)
		self.sellar(self.validar(b))
		# Sin ventas, ERPNext consolida en las pruebas todas las del sitio.
		otra = self.vender(self.con_existencias("TETERA-DTE-2", 1))
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), ({otra.name}, 20))
		self.assertIn(rcj.msg_reemplazo_fuera_del_cierre(b.name, 20, c.name), cierre.dte_fuera_del_cierre)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(PI, c.name, "docstatus"), 2)
		self.assertTrue(b.reload().consolidated_invoice)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (0, 35.4))

	def test_una_venta_corregida_se_invalida_y_el_cierre_cuenta_el_reembolso(self):
		c, devolucion = self.corregida_con_serie()
		evento, _ = self.pedir(c, motivo="2", reemplazo_modo=None)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(PI, c.name, "docstatus"), 2)
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), self.efectivo(cierre)), ({devolucion.name}, -20))
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (1, 0))

	def test_una_venta_corregida_se_invalida_sin_tocar_su_caja_cerrada(self):
		c, _ = self.corregida_con_serie()
		cierre = self.cerrar(self.turno)
		evento, _ = self.pedir(c, motivo="2", reemplazo_modo=None)
		self.assertEqual(self.transmitir(evento), "Procesado", self.situacion)
		self.assertEqual(frappe.db.get_value(PI, c.name, "docstatus"), 2)
		self.assertEqual(cierre.reload().docstatus, 1)
		self.assertEqual((get_stock_balance(self.articulo, ALMACEN), self.ingreso()), (1, 0))
