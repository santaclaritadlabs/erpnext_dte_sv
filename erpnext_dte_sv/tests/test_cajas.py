"""Ventas de caja sin DTE: los casos de la simulación de ESP-005 y la prueba de compatibilidad CMP-01."""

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
	lista,
	mensaje,
	punto_de_venta,
)
from erpnext_dte_sv.tests.utils_caja import ALMACEN, PruebaCaja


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
		from erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte import valores_propuestos

		_perfil()
		# lo normal: el emisor nuevo ya trae la factura y no ve el bloqueo
		self.assertEqual(valores_propuestos()["tipos_dte"], [{"tipo_documento": "01"}])
		# sin la factura: con esta versión solo se llega sin tipos, que se bloquea antes que DTE-CAJA-01
		self.assertError("Agrega al menos un tipo de DTE", emisor, tipos=())
		emisor()

	def test_caso_2_cajas_creadas_despues(self):
		emisor()
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA})  # sin la factura, por consola
		with self.assertRaises(frappe.ValidationError) as cm:
			_perfil()
		self.assertEqual(
			mensaje(cm),
			f"[DTE-CAJA-02] La empresa {EMPRESA} emite DTE pero no tiene habilitada la factura (01), que necesitan "
			f"las ventas de caja. Pide al técnico (System Manager: {', '.join(datos.tecnicos())}) que la agregue en "
			f"el Emisor DTE de {EMPRESA} antes de crear cajas.",
		)

	def test_caso_3_cambio_de_pos_settings_no_pide_nada(self):
		emisor()
		_perfil()
		for doctype in (PI, SI):
			ajustes = frappe.get_single("POS Settings")
			ajustes.invoice_type = doctype
			ajustes.save()  # el conector sigue POS Settings: nada que repetir en el Emisor DTE
			self.assertEqual(datos.habilitados(frappe._dict(doctype=doctype, company=EMPRESA)), ["01"])

	def test_caso_4_venta_bloqueada_si_se_quita_la_factura_por_fuera(self):
		from erpnext.accounts.doctype.pos_invoice.test_pos_invoice import create_pos_invoice

		_sitio_guarda_ventas_de_caja_como(PI)
		perfil = _perfil()
		emisor()
		pdv = punto_de_venta(establecimiento(), pos_profile=perfil.name)
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA})  # por consola
		_abrir_caja(perfil)
		venta = create_pos_invoice(pos_profile=perfil.name, rate=100, do_not_submit=1)
		venta.append("payments", {"mode_of_payment": "Cash", "account": "Cash - _TC", "amount": 100})
		venta.save()
		with self.assertRaises(frappe.ValidationError) as cm:
			venta.submit()
		self.assertIn("[DTE-CAJA-04] No se puede completar esta venta", mensaje(cm))
		self.assertIn(
			f"Detalle: en la empresa {EMPRESA}, el punto de venta {pdv.titulo} no puede emitir la factura (01).",
			mensaje(cm),
		)

	def test_caso_8_caja_con_tipos_limitados(self):
		emisor()
		perfil = _perfil()
		pdv = punto_de_venta(establecimiento(), pos_profile=perfil.name)
		pdv.append("tipos_dte", {"tipo_documento": "01"})
		pdv.save()  # una caja limitada a la factura
		self.assertEqual(datos.tipos_del_punto_de_venta(pdv.name), ["01"])
		# un tipo que el emisor no tiene no se acepta; DTE-CAJA-06 lo prueban las reglas, porque esta versión
		# solo emite la factura y no se puede armar una caja limitada a otro tipo
		pdv.tipos_dte = []
		pdv.append("tipos_dte", {"tipo_documento": "03"})
		self.assertError(f"La empresa {EMPRESA} no emite comprobantes de crédito fiscal.", pdv.save)
		# el emisor no deja quitar un tipo que el punto de venta tiene en su lista
		pdv.reload()
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.tipos_dte = []
		self.assertError("Agrega al menos un tipo de DTE", em.save)
		em = frappe.get_doc("Emisor DTE", EMPRESA)  # el guardado fallido dejó otra fecha de modificación
		em.tipos_dte = []
		em.activo = 0
		em.confirmar_cambio = 1
		self.assertError(
			f"El punto de venta {pdv.titulo} emite facturas. Quítalo primero de sus Tipos de DTE.", em.save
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

	def _cerrar_caja(self, tipos_de_la_caja):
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
		emisor(tipos=("01", "18"), lista_asuetos=lista().name)
		est = establecimiento(direccion=direccion().name)
		try:
			usuario, perfil = init_user_and_profile()
			frappe.set_user("Administrator")
			pdv = punto_de_venta(est, pos_profile=perfil.name)
			for tipo in tipos_de_la_caja:
				pdv.append("tipos_dte", {"tipo_documento": tipo})
			pdv.save()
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

	def test_caja_sin_limite_de_tipos(self):
		self._cerrar_caja(())

	def test_caja_limitada_a_la_factura(self):
		self._cerrar_caja(("01", "18"))


class TestDescuentoEnCaja(PruebaCaja):
	modo = PI

	def test_un_descuento_pequeno_sobre_el_neto(self):
		"""El aviso sale aunque los pagos tampoco sumen el total del DTE, y con lo que dice la venta se valida."""
		venta = {
			"items": [{"item_code": self.articulo, "qty": 1, "rate": 5, "warehouse": ALMACEN}],
			"payments": [{"mode_of_payment": "Cash", "amount": 5}],
		}
		pide = (
			"(USD 4.65) no coincide con el total del documento (USD 4.69).*pon 0.35 en «Cantidad de descuento"
		)
		with self.assertRaisesRegex(frappe.ValidationError, pide.replace("(", "\\(").replace(")", "\\)")):
			self.vender(**venta, apply_discount_on="Net Total", additional_discount_percentage=7)
		frappe.db.rollback()
		hecha = self.vender(**venta, apply_discount_on="Grand Total", discount_amount=0.35)
		self.assertEqual((hecha.grand_total, hecha.change_amount), (4.65, 0.35))
