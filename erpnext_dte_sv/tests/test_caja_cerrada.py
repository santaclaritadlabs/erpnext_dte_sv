"""«Corregir venta de caja cerrada» (ESP-009): una venta de caja que el MH no aceptó después de cerrar la caja se corrige en
un turno abierto, en los dos modos de caja de ERPNext."""

import threading
import time
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening
from erpnext.accounts.doctype.pos_opening_entry.test_pos_opening_entry import create_opening_entry
from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile
from erpnext.stock.doctype.item.test_item import make_item
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.utils import get_stock_balance
from frappe.utils import add_to_date, flt, get_first_day, nowdate

from erpnext_dte_sv import caja, datos, emision, transmision
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas.configuracion import VENTA
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	PI,
	SI,
	PruebaFactura,
	avisos,
	como,
	datos_mh,
	mensaje,
	punto_de_venta,
)

CAJERO, ENCARGADO = "cajero.dte@example.com", "encargado.dte@example.com"
ALMACEN = "Stores - _TC"
CLIENTE_2 = "_Test Customer 1"
LOTE = {"has_batch_no": 1, "create_new_batch": 1, "batch_number_series": "TL-.####"}
SERIE = {"has_serial_no": 1, "serial_no_series": "TS-.####"}


def usuario(correo, roles):
	if not frappe.db.exists("User", correo):
		frappe.get_doc(
			{"doctype": "User", "email": correo, "first_name": correo.split(".")[0], "send_welcome_email": 0}
		).insert()
	u = frappe.get_doc("User", correo)
	u.set("roles", [{"role": r} for r in roles])
	u.save()


def borrar_cajas():
	"""La corrección empieza deshaciendo la transacción, así que cada prueba confirma sus datos: aquí se borran."""
	documentos = (
		"POS Opening Entry",
		"POS Closing Entry",
		"POS Invoice Merge Log",
		SI,
		PI,
		"Serial and Batch Bundle",
		"Stock Entry",
	)
	for dt in documentos:
		for campo in frappe.get_meta(dt).get_table_fields():
			frappe.db.delete(campo.options, {"parenttype": dt})
		frappe.db.delete(dt)
	for dt in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry", "Bin", "Repost Item Valuation"):
		frappe.db.delete(dt)


class PruebaCaja(PruebaFactura):
	"""Un cajero con su caja y su turno, un encargado y artículos con existencias contadas."""

	modo = SI

	def setUp(self):
		super().setUp()
		borrar_cajas()
		frappe.db.set_single_value("POS Settings", "invoice_type", self.modo)
		# ERPNext trae las cuentas de su empresa de prueba en INR; el DTE solo admite USD.
		self.en_inr = frappe.get_all("Account", {"company": EMPRESA, "account_currency": "INR"}, pluck="name")
		self.moneda_de_las_cuentas("USD")
		frappe.flags.company_currency = {}  # ERPNext recuerda la moneda que la empresa tenía antes de las pruebas
		frappe.db.set_value("Company", EMPRESA, "default_warehouse_for_sales_return", None)
		usuario(CAJERO, ["Accounts User"])
		usuario(ENCARGADO, ["Sales Manager", "Accounts Manager", "Sales User"])
		self.perfil = make_pos_profile(currency="USD", warehouse=ALMACEN, income_account="Sales - _TC")
		self.perfil.update({"update_stock": 1, "write_off_limit": 1})
		self.perfil.save()
		self.pdv.pos_profile = self.perfil.name
		self.pdv.save()
		self.articulo = self.con_existencias("TETERA-DTE", 1)
		self.turno = self.abrir()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		borrar_cajas()
		frappe.db.set_single_value("POS Settings", "invoice_type", SI)
		self.moneda_de_las_cuentas("INR")
		frappe.db.commit()
		super().tearDown()

	def moneda_de_las_cuentas(self, moneda):
		frappe.db.set_value("Account", {"name": ["in", self.en_inr]}, "account_currency", moneda)
		frappe.clear_cache(doctype="Account")

	def con_existencias(self, codigo, cantidad, **propiedades):
		articulo = make_item(
			codigo, {"is_stock_item": 1, "stock_uom": "Nos", "dte_tipo_item": "1", **propiedades}
		).name
		frappe.db.set_value("Item", articulo, "dte_tipo_item", "1")
		make_stock_entry(item_code=articulo, to_warehouse=ALMACEN, qty=cantidad, basic_rate=1)
		return articulo

	def abrir(self, perfil=None, cajero=CAJERO):
		apertura = create_opening_entry(perfil or self.perfil, cajero, get_obj=True)
		frappe.db.commit()
		return apertura

	def vender(self, articulo=None, cantidad=1, **valores):
		"""Una venta de $20 cobrada en efectivo por el cajero."""
		with como(CAJERO):
			venta = frappe.get_doc(
				{
					"doctype": self.modo,
					"company": EMPRESA,
					"customer": "_Test Customer",
					"is_pos": 1,
					"is_created_using_pos": 1,
					"update_stock": 1,
					"pos_profile": self.perfil.name,
					"currency": "USD",
					"contact_email": "cliente@example.com",
					"items": [
						{
							"item_code": articulo or self.articulo,
							"qty": cantidad,
							"rate": 20,
							"warehouse": ALMACEN,
						}
					],
					"payments": [{"mode_of_payment": "Cash", "amount": 20 * cantidad}],
					"taxes": [
						{
							"charge_type": "On Net Total",
							"account_head": datos_mh(),
							"rate": 13,
							"included_in_print_rate": 1,
							"description": "IVA 13 %",
						}
					],
					**valores,
				}
			).insert()
			venta.submit()
		frappe.db.commit()
		return venta.reload()

	def cerrar(self, turno, cajero=CAJERO):
		with como(cajero):
			cierre = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", turno.name))
		cierre.insert()
		cierre.submit()
		frappe.db.commit()
		return cierre

	def efectivo(self, cierre):
		return sum(flt(p.expected_amount) for p in cierre.payment_reconciliation)

	def ventas_del(self, cierre):
		return {
			r.get("sales_invoice") or r.get("pos_invoice")
			for r in cierre.sales_invoices + cierre.pos_invoices
		}

	def rechazar(self, venta):
		with mh(SimuladorMH().rechazar_recepcion("020", "[receptor.nombre] DATO INCORRECTO")):
			emision.emitir(venta.dte)
		frappe.db.commit()

	def rechazada_y_cerrada(self, **kw):
		"""Venta de una caja que cerró con su DTE en espera, que el MH rechaza después, y un turno nuevo."""
		venta = self.vender(**kw)
		self.cierre = self.cerrar(self.turno)
		self.turno = self.abrir()
		self.rechazar(venta)
		return venta.reload()

	def corregir(self, venta, turno=None, **cambios):
		"""Como la hace el encargado, con los datos que propone el cuadro."""
		with como(ENCARGADO):
			d = caja.datos_del_cuadro(venta.doctype, venta.name)
			propuestos = {c: d[c] for c in ("cliente", "direccion", "correo", "telefono", "lineas")}
			nueva = caja.corregir(
				venta.doctype,
				venta.name,
				(turno or self.turno).name,
				frappe.as_json({**propuestos, **cambios}),
			)
		frappe.db.commit()
		return frappe.get_doc(venta.doctype, nueva)

	def devolucion_de(self, venta):
		return frappe.get_doc(venta.doctype, {"return_against": venta.name, "docstatus": 1})

	def boton(self, venta, quien=ENCARGADO):
		with como(quien):
			return caja.de_la_venta(venta.doctype, venta.name)["boton"]


class CasosDeCorreccion:
	"""Los mismos casos en los dos modos de caja."""

	def test_dentro_de_24_horas_conserva_el_dte_y_la_caja_cuadra(self):
		venta = self.rechazada_y_cerrada()
		original = frappe.get_doc("DTE", venta.dte)
		self.assertEqual(self.boton(venta), rcj.BOTON)
		nueva = self.corregir(venta, correo="nuevo@example.com", cliente=CLIENTE_2, direccion=None)
		devolucion = self.devolucion_de(venta)
		venta.reload()

		self.assertEqual((nueva.customer, nueva.contact_email), (CLIENTE_2, "nuevo@example.com"))
		self.assertEqual((nueva.dte, nueva.dte_corrige_a), (original.name, venta.name))
		self.assertFalse(
			venta.dte or venta.dte_estado or venta.dte_numero_control or venta.dte_codigo_generacion
		)
		self.assertEqual(venta.dte_situacion, f"Corregida por {nueva.name}")
		self.assertTrue(devolucion.dte_correccion_no_aceptada)
		self.assertFalse(devolucion.get("dte"))
		# Tampoco emite cuando otro tipo de DTE salga de las devoluciones.
		with patch.object(factura, "condicion", lambda es_devolucion, sin_dte: None if sin_dte else VENTA):
			self.assertFalse(datos.aplica(devolucion))
			devolucion.dte_correccion_no_aceptada = 0
			self.assertTrue(datos.aplica(devolucion))
			devolucion.reload()
		self.assertEqual(frappe.db.count("DTE"), 1)
		for doc in (devolucion, nueva):
			self.assertEqual((doc.owner, str(doc.posting_date)), (CAJERO, nowdate()))

		dte = frappe.get_doc("DTE", original.name)
		self.assertEqual(
			(dte.documento, dte.facturas_anteriores, dte.estado), (nueva.name, venta.name, "Pendiente")
		)
		self.assertEqual(
			(dte.fecha_emision, dte.hora_emision, dte.numero_control),
			(original.fecha_emision, original.hora_emision, original.numero_control),
		)
		self.assertTrue(
			frappe.db.exists("Bitacora DTE", {"dte": dte.name, "tipo": "Documento de origen cambiado"})
		)
		with mh() as recepcion:
			emision.emitir(dte.name)
		nueva.reload()
		self.assertEqual(nueva.dte_estado, "Procesado")
		self.assertEqual(recepcion.recibidos[0]["codigoGeneracion"], original.name)

		self.assertEqual(get_stock_balance(self.articulo, ALMACEN), 0)
		cierre = self.cerrar(self.turno)
		self.assertEqual(self.ventas_del(cierre), {devolucion.name, nueva.name})
		self.assertEqual(self.efectivo(cierre), 0)
		self.assertEqual(self.efectivo(frappe.get_doc("POS Closing Entry", self.cierre.name)), 20)
		self.assertEqual(get_stock_balance(self.articulo, ALMACEN), 0)
		ingreso = frappe.get_all(
			"GL Entry", {"account": "Sales - _TC", "is_cancelled": 0}, ["credit", "debit"]
		)
		self.assertAlmostEqual(sum(g.credit - g.debit for g in ingreso), 17.70, 2)
		# ya corregida: ni botón ni segunda corrección
		self.assertIsNone(self.boton(venta))
		self.assertEqual(caja.de_la_venta(venta.doctype, venta.name)["corregida_por"], nueva.name)

	def test_vencidas_las_24_horas_lleva_un_dte_nuevo_y_avisa_el_cambio_de_mes(self):
		venta = self.rechazada_y_cerrada()
		frappe.db.set_value("DTE", venta.dte, "corregir_hasta", add_to_date(None, days=-1))
		mes_anterior = add_to_date(get_first_day(nowdate()), days=-1)
		frappe.db.set_value(venta.doctype, venta.name, "posting_date", mes_anterior)
		frappe.db.commit()
		nueva = self.corregir(venta)
		anterior = frappe.get_doc("DTE", venta.dte)
		self.assertNotEqual(nueva.dte, venta.dte)
		self.assertEqual((anterior.estado, anterior.dte_nuevo), ("Descartado", nueva.dte))
		self.assertEqual(anterior.situacion, f"Corregida por {nueva.name}")
		self.assertEqual(str(frappe.db.get_value("DTE", nueva.dte, "fecha_emision")), nowdate())
		self.assertIn(self.administrador, avisos("[DTE-CAJA-07]"))

	def test_rechazada_en_el_mismo_mes_no_avisa_el_mes(self):
		venta = self.rechazada_y_cerrada()
		frappe.db.set_value("DTE", venta.dte, "corregir_hasta", None)
		frappe.db.commit()
		self.assertNotEqual(self.corregir(venta).dte, venta.dte)
		self.assertFalse(avisos("[DTE-CAJA-07]"))

	def test_fuera_de_fecha_lleva_su_primer_dte(self):
		venta = self.vender()
		self.cerrar(self.turno)
		self.turno = self.abrir()
		frappe.db.set_value(
			"DTE", venta.dte, {"estado": "Pendiente", "motivo_espera": factura.FUERA_DE_TOLERANCIA}
		)
		frappe.db.commit()
		self.assertEqual(self.boton(venta), rcj.BOTON)
		nueva = self.corregir(venta)
		self.assertNotEqual(nueva.dte, venta.dte)
		anterior = frappe.get_doc("DTE", venta.dte)
		self.assertEqual((anterior.estado, anterior.motivo_espera), ("Descartado", None))

	def test_el_boton_solo_aparece_cuando_se_puede(self):
		venta = self.vender()
		self.rechazar(venta)
		self.assertIsNone(self.boton(venta))  # su caja sigue abierta: se cancela y se corrige
		frappe.db.set_value("DTE", venta.dte, "estado", "Transmitiendo")
		self.cerrar(self.turno)
		frappe.db.set_value("DTE", venta.dte, "estado", "Rechazado")
		self.assertIsNone(self.boton(venta))  # ningún turno abierto
		self.turno = self.abrir()
		self.assertEqual(self.boton(venta), rcj.BOTON)
		self.assertIsNone(self.boton(venta, CAJERO))
		with como(CAJERO):
			self.assertError(
				rcj.NO_SE_PUEDE_CORREGIR, caja.corregir, venta.doctype, venta.name, self.turno.name, "{}"
			)
			self.assertError(rcj.NO_SE_PUEDE_CORREGIR, caja.datos_del_cuadro, venta.doctype, venta.name)
		# un turno de ayer sigue «Open», pero ERPNext ya no vende en él
		frappe.db.set_value(
			"POS Opening Entry", self.turno.name, "period_start_date", add_to_date(None, days=-1)
		)
		frappe.db.commit()
		self.assertIsNone(self.boton(venta))
		with como(ENCARGADO):
			self.assertError(
				rcj.TURNO_CERRADO, caja.corregir, venta.doctype, venta.name, self.turno.name, "{}"
			)

	def test_si_la_venta_corregida_falla_no_queda_la_devolucion(self):
		venta = self.rechazada_y_cerrada()
		frappe.db.set_value("DTE", venta.dte, "corregir_hasta", None)
		frappe.db.set_value("Item", self.articulo, "dte_tipo_item", None)  # su DTE nuevo no se puede armar
		frappe.db.commit()
		with self.assertRaises(frappe.ValidationError):
			self.corregir(venta)
		frappe.db.rollback()
		self.assertFalse(frappe.db.exists(venta.doctype, {"return_against": venta.name}))
		self.assertFalse(frappe.db.exists(venta.doctype, {"dte_corrige_a": venta.name}))
		self.assertEqual(self.boton(venta), rcj.BOTON)

	def test_en_otra_caja_conserva_el_punto_de_venta_del_dte(self):
		venta = self.vender()
		self.cerrar(self.turno)
		self.rechazar(venta)
		otra = frappe.copy_doc(self.perfil)
		otra.name = "_Test POS Profile 2"
		otra.insert()
		punto_de_venta(self.est, "P002", pos_profile=otra.name)
		nueva = self.corregir(venta, self.abrir(otra, "test@example.com"))
		self.assertEqual((nueva.pos_profile, nueva.owner), (otra.name, "test@example.com"))
		self.assertEqual((nueva.dte, nueva.dte_punto_venta), (venta.dte, self.pdv.name))

	def vende_con_lote_o_serie(self):
		# ERPNext pide «Stock User» para vender o devolver artículos con lote o serie.
		usuario(CAJERO, ["Accounts User", "Stock User"])
		usuario(ENCARGADO, ["Sales Manager", "Accounts Manager", "Sales User", "Stock User"])

	def corregir_y_comparar_el_lote(self, articulo, quedan):
		venta = self.rechazada_y_cerrada(articulo=articulo)
		nueva = self.corregir(venta)
		antes, despues = (
			frappe.get_all(
				"Serial and Batch Entry",
				{"parent": d.items[0].serial_and_batch_bundle},
				["serial_no", "batch_no", "qty"],
			)
			for d in (venta, nueva)
		)
		self.assertTrue(antes)
		self.assertEqual(antes, despues)
		self.cerrar(self.turno)
		self.assertEqual(get_stock_balance(articulo, ALMACEN), quedan)

	def test_sale_con_el_mismo_lote(self):
		self.vende_con_lote_o_serie()
		self.corregir_y_comparar_el_lote(self.con_existencias("TETERA-LOTE", 2, **LOTE), 1)

	def test_aviso_a_los_cajeros_con_turno_abierto(self):
		venta = self.rechazada_y_cerrada()
		self.assertIn(CAJERO, avisos(f"Venta {venta.name} sin corregir"))
		abierta = self.vender(self.con_existencias("TETERA-DTE-2", 1))
		self.rechazar(abierta)
		self.assertFalse(avisos(f"Venta {abierta.name} sin corregir"))

	def test_la_correccion_rechazada_se_enmienda_en_su_turno(self):
		venta = self.rechazada_y_cerrada()
		nueva = self.corregir(venta)
		self.rechazar(nueva)
		nueva.reload()
		nueva.cancel()
		otra = frappe.copy_doc(nueva, ignore_no_copy=False)
		otra.update({"docstatus": 0, "amended_from": nueva.name})
		otra.insert()
		self.assertEqual(otra.dte_corrige_a, venta.name)

	def test_a_mano_no_se_pueden_poner_las_marcas(self):
		venta = self.vender()
		self.assertFalse(self.vender_con_marcas(venta))

	def vender_con_marcas(self, venta):
		otra = self.vender(
			self.con_existencias("TETERA-DTE-2", 1), dte_corrige_a=venta.name, dte_correccion_no_aceptada=1
		)
		return otra.dte_corrige_a or otra.dte_correccion_no_aceptada

	# --- La corrección y el cierre no se cruzan ---

	def en_otra_conexion(self, venta, resultado):
		sitio = frappe.local.site

		def correr():
			frappe.init(sitio)
			frappe.connect()
			frappe.set_user(ENCARGADO)
			try:
				resultado.append(
					caja.corregir(venta.doctype, venta.name, self.turno.name, {"cliente": venta.customer})
				)
				frappe.db.commit()
			except Exception as e:  # la prueba comprueba cuál fue
				frappe.db.rollback()
				resultado.append(e)
			finally:
				frappe.destroy()

		hilo = threading.Thread(target=correr)
		hilo.start()
		return hilo

	def test_un_cierre_a_medias_se_entera_de_la_correccion(self):
		venta, resultado = self.rechazada_y_cerrada(), []
		with como(CAJERO):
			cierre = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", self.turno.name))
		self.en_otra_conexion(venta, resultado).join()
		self.assertIsInstance(resultado[0], str, resultado)
		with self.assertRaises(frappe.ValidationError) as cm:
			cierre.insert()
		self.assertEqual(mensaje(cm), rcj.CAJA_08)
		frappe.db.rollback()
		cierre = self.cerrar(self.turno)
		self.assertIn(resultado[0], self.ventas_del(cierre))
		self.assertEqual(self.efectivo(cierre), 0)

	def test_la_correccion_espera_al_cierre_y_falla_limpia(self):
		venta, resultado = self.rechazada_y_cerrada(), []
		with como(CAJERO):
			cierre = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", self.turno.name))
		cierre.insert()
		hilo = self.en_otra_conexion(venta, resultado)
		time.sleep(2)
		self.assertFalse(resultado)  # espera el turno, que el cierre tiene bloqueado
		cierre.submit()
		frappe.db.commit()
		hilo.join()
		self.assertIn(rcj.TURNO_CERRADO, str(resultado[0]))
		self.assertFalse(frappe.db.exists(venta.doctype, {"return_against": venta.name}))


class TestCorreccionFacturaDeVenta(CasosDeCorreccion, PruebaCaja):
	modo = SI

	def test_sale_con_la_misma_serie(self):
		self.vende_con_lote_o_serie()
		self.corregir_y_comparar_el_lote(self.con_existencias("TETERA-SERIE", 1, **SERIE), 0)


class TestCorreccionFacturaDePuntoDeVenta(CasosDeCorreccion, PruebaCaja):
	modo = PI

	def test_la_serie_no_ha_regresado_al_inventario(self):
		self.vende_con_lote_o_serie()
		venta = self.rechazada_y_cerrada(articulo=self.con_existencias("TETERA-SERIE", 1, **SERIE))
		with self.assertRaises(frappe.ValidationError) as cm:
			self.corregir(venta)
		self.assertEqual(mensaje(cm), rcj.LOTE_O_SERIE_SIN_REGRESAR)
		frappe.db.rollback()
		self.assertFalse(frappe.db.exists(PI, {"return_against": venta.name}))


class TestAvisosDelCierre(PruebaCaja):
	def test_el_cierre_cuenta_las_ventas_en_espera_y_las_muestra(self):
		venta = self.vender()
		frappe.clear_messages()
		self.assertEqual(self.efectivo(self.cerrar(self.turno)), 20)
		textos = " ".join(str(m) for m in frappe.local.message_log)
		self.assertIn("1 factura por $20.00 espera la confirmación del MH", textos)
		self.assertIn(venta.name, textos)

	def test_rechazada_en_el_lote_de_contingencia(self):
		venta = self.vender()
		self.cerrar(self.turno)
		self.abrir()
		transmision._rechazar_en_lote(venta.dte, [("[receptor.nombre] DATO INCORRECTO", None, "")], {})
		self.assertIn(CAJERO, avisos(f"[DTE-CONT-06] Venta {venta.name} sin corregir"))
