"""ESP-013: «Corregir NRE» emite otra nota desde la misma entrega e invalida la anterior. El MH se simula: ninguna prueba sale a la
red."""

import json

import frappe
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice, make_sales_return
from frappe.utils import add_days, add_to_date

from erpnext_dte_sv import (
	conservacion,
	correccion,
	emision,
	entrega,
	invalidacion,
	invalidacion_envio,
	invalidacion_revision,
)
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import CLIENTE, DN, SOLICITUD, PruebaRemision, administrador_dte, direccion


class TestCorregirNRE(PruebaRemision):
	"""La nota A dice 40 bolsas de cemento, pero salieron 38."""

	def setUp(self):
		super().setUp()
		self._mh = mh(sin_esperas=True)
		self.simulador = self._mh.__enter__()
		self.addCleanup(self._mh.__exit__, None, None, None)
		self.dn = self.sellada()
		self.a = self.dn.dte

	def corregir(self, *cantidades, **datos):
		"""Lo que envía el cuadro."""
		cuadro = correccion.datos_del_cuadro(self.a)
		lineas = [{"fila": l["fila"], "ahora": l["antes"]} for l in cuadro["lineas"]]
		for l, ahora in zip(lineas, cantidades, strict=False):
			l["ahora"] = ahora
		r = correccion.corregir(
			self.a, json.dumps({**SOLICITUD, **cuadro["valores"], "lineas": lineas, **datos}, default=str)
		)
		frappe.db.commit()
		return r["avisos"]

	def evento(self, **filtros):
		return frappe.get_last_doc(
			"DTE", filters={"clase": "Evento de Invalidación", "dte_invalidado": self.a, **filtros}
		)

	def enviar(self):
		"""Los dos trabajos en cola: la nota nueva y, con su sello, la invalidación de la anterior."""
		ev = self.evento()
		emision.emitir(ev.dte_reemplazo)
		invalidacion_envio.transmitir(ev.name)
		self.dn.reload()
		return ev.dte_reemplazo

	def estado(self, dte):
		return frappe.db.get_value("DTE", dte, "estado")

	def error(self, texto, *cantidades, **datos):
		self.assertError(texto, self.corregir, *cantidades, **datos)
		frappe.db.rollback()

	def facturar(self):
		si = make_sales_invoice(self.dn.name)
		si.customer_address = self.direccion.name
		si.due_date = add_days(si.posting_date, 30)
		return self.validar(si)

	def test_salieron_menos(self):
		self.assertEqual(self.corregir(38), [])
		self.dn.reload()
		self.assertEqual((self.dn.dte, self.dn.dte_estado), (self.a, "Procesado"))
		c = self.enviar()
		self.assertEqual((self.estado(self.a), self.estado(c)), ("Invalidado", "Procesado"))
		self.assertEqual((self.dn.docstatus, self.dn.dte, self.dn.dte_estado), (1, c, "Procesado"))
		self.assertEqual(self.dn.dte_numero_control, frappe.db.get_value("DTE", c, "numero_control"))
		d = self.json_de(self.dn)
		self.assertEqual(d["cuerpoDocumento"][0]["cantidad"], 38)
		self.assertEqual(d["resumen"]["montoTotalOperacion"], round(38 * 9 * 1.13, 2))
		evento = json.loads(conservacion.contenido_firmado(self.simulador.ultima_invalidacion["documento"]))
		self.assertEqual(
			(evento["motivo"]["tipoAnulacion"], evento["documento"]["codigoGeneracionR"]), (1, c)
		)
		(devolucion,) = frappe.get_all(
			DN,
			{"return_against": self.dn.name},
			["name", "issue_credit_note", "dte", "docstatus", correccion.MARCA],
		)
		self.assertIn(
			f"«Corregir NRE», que creó la devolución {devolucion.name}.",
			invalidacion.de_la_factura(DN, self.dn.name, c)["por_que_no"],
		)
		vuelven = {"voucher_no": devolucion.pop("name"), "warehouse": self.dn.items[0].warehouse}
		self.assertEqual(frappe.db.get_value("Stock Ledger Entry", vuelven, "actual_qty"), 2)
		self.assertEqual(tuple(devolucion.values()), (0, None, 1, 1))
		self.assertEqual({x.name for x in entrega.del_documento(DN, self.dn.name)}, {self.a, c})
		invalidacion_revision.revisar()  # no cancela la entrega de una nota corregida
		self.assertEqual(frappe.db.get_value(DN, self.dn.name, "docstatus"), 1)
		# La nota corregida se corrige igual: parte de las 38.
		self.a = c
		self.assertEqual(correccion.datos_del_cuadro(c)["lineas"][0]["antes"], 38)
		self.corregir(37)
		self.assertEqual(self.estado(self.enviar()), "Procesado")
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 37)

	def test_cancelan_la_devolucion_de_la_correccion(self):
		"""La entrega vuelve a 40 y la nota sigue en 38: «Corregir NRE» las iguala, con 38 o con lo que de verdad salió."""
		self.corregir(38)
		self.a = c = self.enviar()
		self._cancelar_devolucion()
		self.corregir(38)
		self.assertEqual(self.facturable(), 38)
		self.assertFalse(frappe.db.exists("DTE", {"dte_invalidado": c}))
		self._cancelar_devolucion()
		self.corregir()
		nueva = self.enviar()
		self.assertEqual((self.dn.dte, self.estado(c)), (nueva, "Invalidado"))
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 40)

	def facturable(self):
		return make_sales_invoice(self.dn.name).items[0].qty

	def _cancelar_devolucion(self):
		frappe.get_doc(DN, {"return_against": self.dn.name, "docstatus": 1}).cancel()
		frappe.db.commit()
		self.assertEqual(self.facturable(), 40)

	def test_solo_la_placa_y_la_direccion(self):
		casa = direccion(
			address_title="Obra",
			address_line1="Km 12",
			links=[{"link_doctype": "Customer", "link_name": CLIENTE}],
			is_your_company_address=0,
		)
		self.addCleanup(self._borrar_direccion, casa.name)
		self.corregir(vehicle_no="P123-456", shipping_address_name=casa.name, dte_titulo_bienes="05")
		self.enviar()
		d = self.json_de(self.dn)
		self.assertIn("Km 12", d["receptor"]["direccion"]["complemento"])
		self.assertEqual((d["receptor"]["bienTitulo"], d["apendice"][0]["valor"]), ("05", "P123-456"))
		self.assertEqual((self.dn.vehicle_no, self.dn.shipping_address_name), ("P123-456", casa.name))
		self.assertIn("Km 12", self.dn.shipping_address)
		self.assertFalse(frappe.db.exists(DN, {"return_against": self.dn.name}))

	def _borrar_direccion(self, nombre):
		"""Es del cliente que usan las demás pruebas: si queda, ERPNext la puede tomar como su dirección principal."""
		frappe.delete_doc("Address", nombre, force=True)
		frappe.db.commit()

	def test_lo_que_no_se_corrige(self):
		ajena = direccion(address_title="Otra")
		frappe.db.commit()
		self.error("la cantidad solo puede bajar", 41)
		self.error("queda sin bienes", 0)
		self.error("quedaría igual")
		self.error("La dirección de entrega no es del cliente", shipping_address_name=ajena.name)
		self.error("solo va a título", dte_titulo_bienes="03")
		self.error("Escribe la descripción", 38, descripcion="")
		self.assertFalse(frappe.db.exists(DN, {"return_against": self.dn.name}))
		frappe.db.set_value("Customer", CLIENTE, "dte_actividad_economica", None)
		self.error("DTE-NRE-01", 38)
		self.assertFalse(frappe.db.exists(DN, {"return_against": self.dn.name}))

	def test_ya_facturada(self):
		si = self.facturar()
		emision.emitir(si.dte)
		(aviso,) = self.corregir(38)
		self.assertEqual(aviso["factura"], si.name)
		self.assertIn("cobró 40", aviso["texto"])
		self.enviar()
		self.assertEqual((self.dn.docstatus, self.estado(self.a)), (1, "Invalidado"))
		si.reload()
		self.assertEqual((si.docstatus, si.dte_estado), (1, "Procesado"))

	def test_una_factura_durante_la_correccion_relaciona_la_nota_nueva(self):
		self.corregir(38)
		c = self.evento().dte_reemplazo
		si = self.facturar()
		self.assertEqual(si.items[0].qty, 38)
		emision.emitir(si.dte)
		self.assertEqual(self.estado(si.dte), "Pendiente")
		self.enviar()
		emision.emitir(si.dte)
		self.assertEqual(self.json_de(si)["documentoRelacionado"][0]["numeroDocumento"], c)

	def test_el_mh_rechaza_la_nota_nueva(self):
		self.corregir(38, vehicle_no="X")
		self.simulador.rechazar_recepcion("020", "[apendice] PLACA INVÁLIDA")
		c = self.enviar()
		self.assertEqual((self.estado(c), self.estado(self.a)), ("Rechazado", "Procesado"))
		self.assertEqual(self.dn.dte, self.a)
		self.assertIn("rechazado", self.dn.dte_estado)
		self.assertIn(
			"usa otra vez «Corregir NRE»",
			frappe.get_last_doc("Notification Log", {"subject": ["like", "%DTE-TX-02%"]}).email_content,
		)
		self.simulador.rechazo_recepcion = None
		ev = self.evento()
		seccion = invalidacion.de_la_factura(DN, self.dn.name, self.a)
		self.assertIn("corregir_nre", seccion["acciones"])
		self.corregir(vehicle_no="P123-456")  # las 2 bolsas ya volvieron
		self.assertEqual((self.evento().name, self.evento().dte_reemplazo), (ev.name, c))
		self.assertEqual(self.enviar(), c)
		self.assertEqual(
			(self.dn.dte, self.dn.dte_estado, self.estado(self.a)), (c, "Procesado", "Invalidado")
		)
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 38)
		self.assertEqual(frappe.db.count(DN, {"return_against": self.dn.name}), 1)

	def test_vence_la_correccion_de_la_rechazada(self):
		self.corregir(38)
		self.simulador.rechazar_recepcion("020", "[apendice] ERROR")
		c = self.enviar()
		self.simulador.rechazo_recepcion = None
		frappe.db.set_value("DTE", c, "corregir_hasta", add_to_date(None, days=-1))
		frappe.db.commit()
		invalidacion_envio.transmitir(self.evento().name)
		self.assertEqual((self.evento().estado, self.estado(c)), ("Descartado", "Descartado"))
		self.dn.reload()
		self.assertEqual((self.dn.dte, self.dn.dte_estado), (self.a, "Procesado"))
		self.corregir(37)
		nueva = self.enviar()
		self.assertNotEqual(nueva, c)
		self.assertEqual((self.dn.dte, self.estado(self.a)), (nueva, "Invalidado"))
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 37)

	def test_sale_de_la_tolerancia_sin_transmitirse(self):
		self.corregir(38)
		c = self.evento().dte_reemplazo
		dia = add_days(self.dn.posting_date, -5)
		frappe.db.set_value("DTE", c, {"fecha_emision": dia})
		frappe.db.commit()
		emision.emitir(c)
		self.assertIn(
			"DTE-FECHA-02: La nota de remisión corregida", frappe.db.get_value("DTE", c, "situacion")
		)
		self.corregir()
		self.assertEqual(self.estado(c), "Descartado")
		nueva = self.enviar()
		self.assertNotEqual(nueva, c)
		self.assertEqual((self.dn.dte, self.estado(self.a)), (nueva, "Invalidado"))
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 38)

	def test_la_corregida_llega_tarde(self):
		"""El MH rechazó la nota nueva, se corrigió a tiempo y el envío salió después del plazo: lleva otro código."""
		self.corregir(38)
		self.simulador.rechazar_recepcion("020", "[apendice] ERROR")
		c = self.enviar()
		self.simulador.rechazo_recepcion = None
		self.corregir(vehicle_no="P123-456")
		frappe.db.set_value("DTE", c, "corregir_hasta", add_to_date(None, days=-1))
		frappe.db.commit()
		emision.emitir(c)
		self.dn.reload()
		self.assertEqual((self.dn.dte, self.estado(self.a)), (self.a, "Procesado"))
		nueva = self.enviar()
		self.assertNotEqual(nueva, c)
		self.assertEqual((self.dn.dte, self.estado(self.a)), (nueva, "Invalidado"))

	def test_no_se_descarta_con_la_nota_nueva_en_camino(self):
		self.corregir(38)
		ev = self.evento()
		self.assertNotIn("descartar_invalidacion", entrega.acciones_del_dte(ev.name))
		self.assertError("la entrega queda con dos notas", invalidacion.descartar, ev.name)
		self.assertError("Ya hay una invalidación en curso", self.corregir, 37)
		self.simulador.rechazar_invalidacion = ("020", "DATO INVÁLIDO")
		c = self.enviar()
		self.assertEqual((self.evento().estado, self.estado(self.a)), ("Rechazado", "Procesado"))
		invalidacion.corregir(ev.name, json.dumps({**SOLICITUD, "descripcion": "Salieron 38"}))
		frappe.db.commit()
		self.assertEqual(self.enviar(), c)
		self.assertEqual((self.dn.dte, self.estado(self.a)), (c, "Invalidado"))

	def test_lo_que_devolvio_el_cliente_si_salio(self):
		devolucion = make_sales_return(self.dn.name)
		devolucion.items[0].qty = -5
		devolucion.set(correccion.MARCA, 1)  # solo la pone el conector
		self.validar(devolucion)
		self.assertFalse(devolucion.get(correccion.MARCA))
		self.assertEqual(correccion.datos_del_cuadro(self.a)["lineas"][0]["antes"], 40)
		self.corregir(vehicle_no="P123-456")
		self.enviar()
		self.assertEqual(self.json_de(self.dn)["cuerpoDocumento"][0]["cantidad"], 40)

	def test_quien_puede(self):
		self.assertIn("corregir_nre", invalidacion.de_la_factura(DN, self.dn.name, self.a)["acciones"])
		solo_dte = administrador_dte()
		frappe.db.commit()
		for quien, falta in (("Guest", "rol Administrador DTE"), (solo_dte, "rol Stock Manager")):
			frappe.set_user(quien)
			self.addCleanup(frappe.set_user, "Administrator")
			self.assertError(falta, correccion.datos_del_cuadro, self.a)
			self.assertError(falta, correccion.corregir, self.a, "{}")
		frappe.set_user("Administrator")
		si = self.facturar()
		self.assertError("es solo para la nota de remisión", correccion.corregir, si.dte, "{}")
