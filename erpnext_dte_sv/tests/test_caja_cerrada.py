"""«Corregir venta de caja cerrada» (ESP-009): una venta de caja que el MH no aceptó después de cerrar la caja se corrige en
un turno abierto, en los dos modos de caja de ERPNext."""

import threading
import time

import frappe
from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from erpnext.stock.utils import get_stock_balance
from frappe.utils import add_to_date, get_first_day, nowdate

from erpnext_dte_sv import caja, datos, emision, transmision
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	PI,
	SI,
	avisos,
	como,
	mensaje,
	punto_de_venta,
)
from erpnext_dte_sv.tests.utils import establecimiento as crear_establecimiento
from erpnext_dte_sv.tests.utils_caja import (
	ALMACEN,
	CAJERO,
	CLIENTE_2,
	ENCARGADO,
	LOTE,
	SERIE,
	PruebaCaja,
	usuario,
)

OTRO_ENCARGADO = "otro.encargado.dte@example.com"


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
		# No es un Evento de Retorno ni una nota: solo por la marca, porque sin ella es una devolución como las demás.
		self.assertFalse(datos.aplica(devolucion))
		self.assertIsNone(datos.condicion(devolucion))
		devolucion.dte_correccion_no_aceptada = 0
		self.assertEqual(datos.condicion(devolucion), factura.DEVOLUCION)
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
		self.assertEqual(
			(self.ventas_del(cierre), cierre.dte_fuera_del_cierre or ""), self.en_el_cierre(devolucion, nueva)
		)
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

	def rectificar(self, venta):
		"""El encargado cancela la venta rechazada, pulsa «Rectificar» y valida."""
		with como(ENCARGADO):
			venta.reload().cancel()
			nueva = frappe.copy_doc(venta, ignore_no_copy=False)
			nueva.update({"docstatus": 0, "amended_from": venta.name})
			nueva.insert().submit()
		frappe.db.commit()
		return nueva.reload()

	def test_la_venta_que_rectifica_el_encargado_entra_en_el_cierre_del_cajero(self):
		venta = self.vender()
		self.rechazar(venta)
		nueva = self.rectificar(venta)
		self.rechazar(nueva)  # otra vez: el cierre también la ve
		with self.assertRaisesRegex(frappe.ValidationError, "DTE-CAJA-05"):
			self.cerrar(self.turno)
		frappe.db.rollback()
		sellada = self.rectificar(nueva)
		with mh():
			emision.emitir(sellada.dte)
		cierre = self.cerrar(self.turno)
		self.assertEqual((sellada.owner, self.ventas_del(cierre)), (CAJERO, {sellada.name}))
		self.assertEqual(self.efectivo(cierre), 20)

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
		# ERPNext pide «Stock User» para vender artículos con lote o serie. El encargado corrige sin ese rol.
		usuario(CAJERO, ["Accounts User", "Stock User"])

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
		with como(ENCARGADO):  # fuera de la corrección, el permiso sigue haciendo falta
			paquete = frappe.get_doc("Serial and Batch Bundle", nueva.items[0].serial_and_batch_bundle)
			self.assertRaises(frappe.PermissionError, paquete.check_permission, "write")
		self.cerrar(self.turno)
		self.assertEqual(get_stock_balance(articulo, ALMACEN), quedan)

	def test_sale_con_el_mismo_lote(self):
		self.vende_con_lote_o_serie()
		self.corregir_y_comparar_el_lote(self.con_existencias("TETERA-LOTE", 2, **LOTE), 1)

	def test_sale_con_la_misma_serie(self):
		self.vende_con_lote_o_serie()
		self.corregir_y_comparar_el_lote(self.con_existencias("TETERA-SERIE", 1, **SERIE), 0)

	def test_aviso_a_los_cajeros_con_turno_abierto(self):
		venta = self.rechazada_y_cerrada()
		self.assertIn(CAJERO, avisos(f"Venta {venta.name} sin corregir"))
		abierta = self.vender(self.con_existencias("TETERA-DTE-2", 1))
		self.rechazar(abierta)
		self.assertFalse(avisos(f"Venta {abierta.name} sin corregir"))

	def test_aviso_al_encargado_del_establecimiento_sin_cajas_abiertas(self):
		establecimiento = frappe.get_doc("Establecimiento DTE", self.pdv.establecimiento)
		establecimiento.append("encargados", {"usuario": ENCARGADO})
		establecimiento.save()
		usuario(OTRO_ENCARGADO, ["Sales Manager"])
		otro = crear_establecimiento(codigo="S002", nombre="Otra tienda")
		otro.append("encargados", {"usuario": OTRO_ENCARGADO})
		otro.save()
		venta = self.vender()
		self.cerrar(self.turno)
		self.rechazar(venta)
		asunto = f"Venta {venta.name} sin corregir"
		self.assertEqual(avisos(asunto), [ENCARGADO])
		frappe.db.set_value("User", ENCARGADO, "enabled", 0)
		self.addCleanup(frappe.db.set_value, "User", ENCARGADO, "enabled", 1)
		self.assertFalse(datos.encargados(establecimiento.name))

	def test_a_mano_no_se_pueden_poner_las_marcas(self):
		venta = self.vender()
		self.assertFalse(self.vender_con_marcas(venta))

	def vender_con_marcas(self, venta):
		otra = self.vender(
			self.con_existencias("TETERA-DTE-2", 1), dte_corrige_a=venta.name, dte_correccion_no_aceptada=1
		)
		return otra.dte_corrige_a or otra.dte_correccion_no_aceptada

	# --- La corrección y el cierre no se cruzan ---

	def devolver_a_mano(self, venta, cantidad=1, **valores):
		"""Como la registra el encargado, sin validar."""
		with como(ENCARGADO):
			devolucion = make_return_doc(venta.doctype, venta.name)
			devolucion.update({"pos_profile": self.perfil.name, **valores})
			devolucion.items[0].qty = -cantidad
			devolucion.payments = devolucion.payments[:1]
			devolucion.payments[0].amount = -20 * cantidad
			return devolucion.insert()

	def validar_sin_dte(self, devolucion):
		"""La devolución se valida, no crea ningún DTE y avisa que falta la venta corregida."""
		self.assertTrue(devolucion.dte_correccion_no_aceptada)
		dtes = frappe.db.count("DTE")
		frappe.clear_messages()
		with como(ENCARGADO):
			devolucion.submit()
		self.assertFalse(devolucion.get("dte"))
		self.assertEqual(frappe.db.count("DTE"), dtes)
		self.assertIn(
			rcj.msg_devolucion_sin_dte(devolucion.return_against),
			[m.message for m in frappe.local.message_log],
		)

	def test_a_mano_se_devuelve_lo_que_falta_sin_enviarlo_al_mh(self):
		for estado in (
			{"estado": "Rechazado"},
			{"estado": "Pendiente", "motivo_espera": factura.FUERA_DE_TOLERANCIA},
		):
			venta = self.vender(self.con_existencias("TETERA-DTE-2", 2), 2)
			self.cerrar(self.turno)
			self.turno = self.abrir()
			# La primera se devolvió antes de la respuesta del MH.
			primera = self.devolver_a_mano(venta)
			self.assertFalse(primera.dte_correccion_no_aceptada)
			frappe.db.set_value(venta.doctype, primera.name, "docstatus", 1)
			frappe.db.set_value("DTE", venta.dte, estado)
			self.validar_sin_dte(self.devolver_a_mano(venta))

	def test_a_mano_no_se_devuelve_lo_que_se_corrige_de_la_forma_normal(self):
		venta = self.vender()
		self.rechazar(venta)
		# En un turno abierto se cancela y se corrige; en una caja cerrada, con el botón. La API no pone la marca.
		devolucion = self.devolver_a_mano(venta, dte_correccion_no_aceptada=1)
		self.assertFalse(devolucion.dte_correccion_no_aceptada)
		devolucion.dte_correccion_no_aceptada = 1
		self.assertFalse(devolucion.save().dte_correccion_no_aceptada)
		devolucion.delete()
		frappe.db.set_value("DTE", venta.dte, "estado", "Transmitiendo")
		self.cerrar(self.turno)
		self.turno = self.abrir()
		frappe.db.set_value("DTE", venta.dte, "estado", "Rechazado")
		self.assertEqual(self.boton(venta), rcj.BOTON)
		self.assertFalse(self.devolver_a_mano(venta).dte_correccion_no_aceptada)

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
		self.assertIn(resultado[0], f"{self.ventas_del(cierre)} {cierre.dte_fuera_del_cierre}")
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

	def en_el_cierre(self, devolucion, nueva):
		"""Las ventas del cierre y lo que muestra fuera de él."""
		return {devolucion.name, nueva.name}, ""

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


class TestCorreccionFacturaDePuntoDeVenta(CasosDeCorreccion, PruebaCaja):
	modo = PI

	def en_el_cierre(self, devolucion, nueva):
		"""Las dos se consolidaron al corregir: el cierre no las toma y las muestra aparte."""
		return set(), rcj.msg_correccion_fuera_del_cierre(
			nueva.dte_corrige_a, (devolucion.name, -20), (nueva.name, 20)
		)

	def test_la_correccion_rechazada_se_corrige_con_el_boton(self):
		self.vende_con_lote_o_serie()
		venta = self.rechazada_y_cerrada(articulo=self.con_existencias("TETERA-SERIE", 1, **SERIE))
		nueva = self.corregir(venta)
		self.rechazar(nueva)
		self.assertEqual(self.boton(nueva), rcj.BOTON)
		otra = self.corregir(nueva.reload())
		self.assertEqual((otra.dte, otra.dte_corrige_a), (venta.dte, nueva.name))
		cierre = self.cerrar(self.turno)
		self.assertEqual((self.ventas_del(cierre), len(cierre.dte_fuera_del_cierre.splitlines())), (set(), 2))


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
