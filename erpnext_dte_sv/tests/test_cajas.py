"""Ventas de caja sin DTE: los siete casos de la simulación de ESP-005 y la prueba de compatibilidad CMP-01."""

import frappe

from erpnext_dte_sv import datos
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	PI,
	SI,
	PruebaDTE,
	datos_mh,
	direccion,
	emisor,
	establecimiento,
	mensaje,
	punto_de_venta,
)


def _sitio_guarda_ventas_de_caja_como(doctype):
	frappe.db.set_single_value("POS Settings", "invoice_type", doctype)


def _perfil(**kw):
	from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

	return make_pos_profile(**kw)


def _abrir_caja(perfil):
	from erpnext.accounts.doctype.pos_opening_entry.test_pos_opening_entry import create_opening_entry

	create_opening_entry(perfil, frappe.session.user)


class TestVentasDeCajaSinDTE(PruebaDTE):
	def test_caso_1_configuracion_inicial(self):
		_sitio_guarda_ventas_de_caja_como(PI)
		_perfil()
		from erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte import filas_propuestas

		# lo normal: el emisor nuevo ya trae las dos filas y no ve el bloqueo
		self.assertEqual([f["doctype_origen"] for f in filas_propuestas()], [SI, PI])
		with self.assertRaises(frappe.ValidationError) as cm:
			emisor(filas=(("01", SI),))
		self.assertEqual(
			mensaje(cm),
			"[DTE-CAJA-01] Las ventas de caja de este sitio se guardan como factura de punto de venta. "
			"Agrega en Tipos de DTE la fila «01 · Factura desde factura de punto de venta».",
		)
		emisor(filas=(("01", SI), ("01", PI)))

	def test_caso_2_cajas_creadas_despues(self):
		emisor(filas=(("01", SI),))
		_sitio_guarda_ventas_de_caja_como(PI)
		with self.assertRaises(frappe.ValidationError) as cm:
			_perfil()
		self.assertTrue(
			mensaje(cm).startswith(
				f"[DTE-CAJA-02] La empresa {EMPRESA} emite DTE pero no desde factura de punto de venta"
			)
		)

	def test_caso_3_y_5_cambio_de_pos_settings_tambien_por_api(self):
		frappe.get_doc("User", "test@example.com").add_roles("Administrador DTE")
		emisor(filas=(("01", SI),))
		_perfil()
		for guardar in (
			lambda d: d.save(),
			lambda d: frappe.client.set_value("POS Settings", "POS Settings", "invoice_type", PI),
		):
			ajustes = frappe.get_single("POS Settings")
			ajustes.invoice_type = PI
			with self.assertRaises(frappe.ValidationError) as cm:
				guardar(ajustes)
			self.assertEqual(
				mensaje(cm),
				f"[DTE-CAJA-03] Este cambio dejaría sin DTE las ventas de caja de: {EMPRESA}. Pide al técnico "
				f"(System Manager: {', '.join(datos.tecnicos())}) que agregue «01 · Factura desde factura de punto de "
				"venta» en sus Emisor DTE y vuelve a intentarlo.",
			)
		# con las dos filas a la vez, el cambio se guarda sin ventana sin servicio
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.append("tipos_dte", {"tipo_documento": "01", "doctype_origen": PI})
		em.save()
		ajustes = frappe.get_single("POS Settings")
		ajustes.invoice_type = PI
		ajustes.save()

	def test_caso_3_en_el_otro_sentido(self):
		_sitio_guarda_ventas_de_caja_como(PI)
		emisor(filas=(("01", PI),))
		_perfil()
		ajustes = frappe.get_single("POS Settings")
		ajustes.invoice_type = SI
		with self.assertRaises(frappe.ValidationError) as cm:
			ajustes.save()
		self.assertTrue(
			mensaje(cm).startswith(
				f"[DTE-CAJA-03] Este cambio dejaría sin DTE las ventas de caja de: {EMPRESA}."
			)
		)
		self.assertIn("«01 · Factura desde factura de venta»", mensaje(cm))

	def test_caso_4_venta_bloqueada_si_se_desalinea_por_fuera(self):
		from erpnext.accounts.doctype.pos_invoice.test_pos_invoice import create_pos_invoice

		_sitio_guarda_ventas_de_caja_como(PI)
		perfil = _perfil()
		emisor(filas=(("01", SI), ("01", PI)))
		punto_de_venta(establecimiento(), pos_profile=perfil.name)
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "doctype_origen": PI})  # por consola
		_abrir_caja(perfil)
		venta = create_pos_invoice(pos_profile=perfil.name, rate=100, do_not_submit=1)
		venta.append("payments", {"mode_of_payment": "Cash", "account": "Cash - _TC", "amount": 100})
		venta.save()
		with self.assertRaises(frappe.ValidationError) as cm:
			venta.submit()
		self.assertIn("[DTE-CAJA-04] No se puede completar esta venta", mensaje(cm))
		self.assertIn(
			f"Detalle: la empresa {EMPRESA} no emite DTE desde factura de punto de venta.", mensaje(cm)
		)

	def test_caso_4_aviso_a_los_administradores(self):
		from erpnext_dte_sv.eventos import _avisar_bloqueo_de_caja

		frappe.get_doc("User", "test@example.com").add_roles("Administrador DTE")
		frappe.db.commit()
		try:
			venta = frappe._dict(company=EMPRESA, pos_profile="Caja 1")
			_avisar_bloqueo_de_caja(venta, "Detalle de prueba.")
			frappe.db.rollback()  # la venta se deshace; el aviso queda
			self.assertTrue(
				frappe.db.exists(
					"Notification Log",
					{"for_user": "test@example.com", "subject": ["like", "[DTE-CAJA-04]%"]},
				)
			)
			self.assertTrue(frappe.db.exists("Error Log", {"method": ["like", "[DTE-CAJA-04]%"]}))
		finally:
			frappe.db.delete("Notification Log", {"subject": ["like", "[DTE-CAJA-04]%"]})
			frappe.db.delete("Error Log", {"method": ["like", "[DTE-CAJA-04]%"]})
			frappe.db.delete("Has Role", {"parent": "test@example.com", "role": "Administrador DTE"})
			frappe.db.commit()

	def test_caso_6_desactivar_un_emisor_con_cajas(self):
		emisor()
		_perfil()
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.activo = 0
		self.assertRaisesRegex(frappe.ValidationError, r"^\[DTE-EMISOR-02\]", em.save)

	def test_caso_7_empresa_sin_emisor(self):
		from erpnext.accounts.doctype.pos_invoice.test_pos_invoice import create_pos_invoice

		_sitio_guarda_ventas_de_caja_como(PI)
		perfil = _perfil()
		_abrir_caja(perfil)
		frappe.clear_messages()
		venta = create_pos_invoice(pos_profile=perfil.name, rate=100, do_not_submit=1)
		venta.append("payments", {"mode_of_payment": "Cash", "account": "Cash - _TC", "amount": 100})
		venta.save()
		venta.submit()
		self.assertFalse(venta.get("dte_tipo_dte"))
		self.assertFalse([m for m in frappe.local.message_log if "DTE-" in str(m)])


class TestCMP01CierreDeCaja(PruebaDTE):
	"""CMP-01 (crítica): cierre de caja real con el sitio en factura de punto de venta."""

	def _cerrar_caja(self, filas):
		from erpnext.accounts.doctype.mode_of_payment.test_mode_of_payment import (
			set_default_account_for_mode_of_payment,
		)
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
			make_closing_entry_from_opening,
		)
		from erpnext.accounts.doctype.pos_closing_entry.test_pos_closing_entry import init_user_and_profile
		from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return
		from erpnext.accounts.doctype.pos_invoice.test_pos_invoice import create_pos_invoice
		from erpnext.accounts.doctype.pos_opening_entry.test_pos_opening_entry import create_opening_entry

		_sitio_guarda_ventas_de_caja_como(PI)
		frappe.db.set_single_value("Selling Settings", "validate_selling_price", 0)
		set_default_account_for_mode_of_payment(
			frappe.get_doc("Mode of Payment", "Bank Draft"), EMPRESA, "_Test Bank - _TC"
		)
		emisor(filas=filas)
		est = establecimiento(direccion=direccion().name)
		try:
			usuario, perfil = init_user_and_profile()
			frappe.set_user("Administrator")
			pdv = punto_de_venta(est, pos_profile=perfil.name)
			frappe.set_user(usuario.name)
			apertura = create_opening_entry(perfil, usuario.name)

			ventas = []
			for monto in (300, 200):
				v = create_pos_invoice(rate=monto, do_not_submit=1)
				v.append("payments", {"mode_of_payment": "Cash", "account": "Cash - _TC", "amount": monto})
				v.append(
					"taxes",
					{
						"charge_type": "On Net Total",
						"account_head": datos_mh(),
						"rate": 13,
						"included_in_print_rate": 1,
						"description": "IVA 13 %",
						"cost_center": v.items[0].cost_center,
					},
				)
				v.save()
				v.submit()
				self.assertEqual((v.dte_tipo_dte, v.dte_punto_venta), ("01", pdv.name))
				ventas.append(v)
			devolucion = make_sales_return(ventas[1].name)
			devolucion.insert()
			devolucion.submit()

			cierre = make_closing_entry_from_opening(apertura)
			cierre.insert()
			cierre.submit()  # el cierre termina sin error
		finally:
			frappe.set_user("Administrator")

		ventas[0].reload()
		devolucion.reload()
		consolidada = frappe.get_doc("Sales Invoice", ventas[0].consolidated_invoice)
		nota = frappe.get_doc("Sales Invoice", devolucion.consolidated_invoice)
		for doc in (consolidada, nota):
			self.assertEqual(doc.docstatus, 1)
			self.assertEqual(doc.is_consolidated, 1)  # la marca existe al validarla
			self.assertFalse(doc.get("dte_tipo_dte") or doc.get("dte_punto_venta"))  # sin sección ni campos
		self.assertTrue(nota.is_return)
		# el vínculo con el registro de consolidación existe cuando termina el cierre
		self.assertTrue(frappe.db.exists("POS Invoice Merge Log", {"consolidated_invoice": consolidada.name}))
		self.assertTrue(frappe.db.exists("POS Invoice Merge Log", {"consolidated_credit_note": nota.name}))

	def test_emisor_desde_factura_de_venta_y_de_punto_de_venta(self):
		self._cerrar_caja((("01", SI), ("01", PI)))

	def test_emisor_solo_desde_factura_de_punto_de_venta(self):
		self._cerrar_caja((("01", PI),))
