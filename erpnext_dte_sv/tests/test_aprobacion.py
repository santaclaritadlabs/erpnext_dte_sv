"""El visto bueno de una persona a lo que hace un agente (ESP-018)."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days

from erpnext_dte_sv import aprobacion, bitacora, emision
from erpnext_dte_sv.reglas import aprobacion as reglas
from erpnext_dte_sv.reglas.agentes import MARCA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	AGENTE,
	CONTADOR,
	CUENTA_DE_LA_EMPRESA,
	EMPRESA,
	GERENTE,
	SI,
	SOLICITUD,
	VENTAS,
	PruebaAprobacion,
	PruebaFactura,
	PruebaRemision,
	PruebaSujetoExcluido,
	como,
	cuenta_de_la_empresa,
	factura,
	usuario_con_roles,
)

S = reglas.SOLICITUD


class TestAprobacion(PruebaAprobacion, PruebaFactura):
	def test_se_pide_se_aprueba_y_sale_el_dte(self):
		si, s = self.pedida()
		self.assertEqual((s.estado, s.clase, s.ambiente), (reglas.ESPERA, "Factura", "Pruebas"))
		self.assertEqual(frappe.db.get_value(SI, si.name, ["docstatus", MARCA]), (0, 1))
		cola = frappe.get_doc("Email Queue", {"reference_doctype": S, "reference_name": s.name})
		self.assertEqual(([r.recipient for r in cola.recipients], cola.status), ([VENTAS], "Not Sent"))
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": VENTAS, "document_name": si.name}))
		self.assertFalse(frappe.db.count("DTE"))
		with como(VENTAS):
			self.assertTrue(aprobacion.del_documento(SI, si.name)["aprueba"])
			aprobacion.aprobar(s.name)
		si.reload()
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual((si.docstatus, dte.validado_por), (1, VENTAS))
		s.reload()
		self.assertEqual((s.estado, s.resuelta_por, s.pedida_por), (reglas.APROBADA, VENTAS, AGENTE))
		frappe.db.commit()
		linea = frappe.parse_json(
			frappe.get_last_doc("Bitacora DTE", {"tipo": "Aprobación resuelta"}).detalle
		)
		self.assertEqual((linea["pedida_por"], linea["estado"]), (AGENTE, reglas.APROBADA))
		self.como_falla(VENTAS, "ya está aprobada", aprobacion.aprobar, s.name)
		self.assertEqual(frappe.db.count("DTE"), 1)

	def test_pedir_dos_veces_no_molesta_dos_veces(self):
		si, s = self.pedida()
		self.assertEqual(self.pedir(si).name, s.name)
		self.assertEqual(
			frappe.db.count("Email Queue", {"reference_doctype": S, "reference_name": s.name}), 1
		)

	def test_una_venta_de_contado_se_aprueba_una_vez(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		self.assertEqual((si.dte_condicion_operacion, si.outstanding_amount), ("1", 0))
		s = self.pedir(si)
		self.assertIn(" y su pago · ", s.titulo)
		self.assertEqual(frappe.db.count(S, {"estado": reglas.ESPERA}), 1)
		self.assertEqual((pago.reload().docstatus, frappe.db.count("DTE")), (0, 0))
		with como(GERENTE):
			visto = aprobacion.del_documento(SI, si.name)
			self.assertEqual(visto["pagos"], [(pago.name, "Cash", "Cash - _TC", si.grand_total)])
			aprobacion.aprobar(s.name)
		self.assertTrue(si.reload().dte)
		self.assertEqual((si.status, self.estado(s)), ("Paid", reglas.APROBADA))
		self.assertEqual((pago.reload().docstatus, pago.unallocated_amount), (1, 0))
		frappe.db.commit()
		resueltas = frappe.get_all("Bitacora DTE", {"tipo": "Aprobación resuelta"}, pluck="detalle")
		linea = next(d for d in map(frappe.parse_json, resueltas) if d["solicitud"] == s.name)
		self.assertEqual(linea["pagos"], [[pago.name, "Cash", "Cash - _TC", si.grand_total]])

	def test_de_contado_tambien_se_aprueba_al_dia_siguiente(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		hoy = bitacora.ahora_sv().date()
		ayer = add_days(hoy, -1)
		frappe.db.set_value(SI, si.name, {"posting_date": ayer, "due_date": ayer, "set_posting_time": 0})
		frappe.db.set_value("Payment Schedule", {"parent": si.name}, "due_date", ayer)
		s = self.pedir(si)
		with como(GERENTE):
			aprobacion.aprobar(s.name)
		si.reload()
		self.assertEqual((si.posting_date, si.due_date, si.dte_condicion_operacion), (hoy, hoy, "1"))
		self.assertEqual((si.status, pago.reload().docstatus), ("Paid", 1))

	def test_si_la_factura_falla_su_pago_no_se_registra(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		s = self.pedir(si)
		with patch(
			"erpnext_dte_sv.eventos.al_validar_documento", side_effect=frappe.ValidationError("falla")
		):
			self.como_falla(GERENTE, "falla", aprobacion.aprobar, s.name)
		self.assertEqual((pago.reload().docstatus, si.reload().docstatus), (0, 0))
		self.assertEqual(self.estado(s), reglas.ESPERA)
		self.assertFalse(frappe.db.count("GL Entry", {"voucher_no": pago.name}))

	def test_si_el_pago_cambia_hay_que_pedirla_de_nuevo(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		s = self.pedir(si)
		with como(AGENTE):
			pago.reload().update({"remarks": "Otro", "custom_remarks": 1})
			pago.save()
		frappe.db.commit()
		self.como_falla(GERENTE, "DTE-APROBAR-03", aprobacion.aprobar, s.name)
		self.assertEqual((self.estado(s), pago.reload().docstatus), (reglas.ANULADA, 0))

	def test_con_la_factura_solo_va_un_pago_exacto_y_de_ella(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		for campo, valor in (
			("paid_amount", 5000),
			("unallocated_amount", 5000),
			("payment_type", "Pay"),
			("party", "_Test Customer 1"),
			("company", "_Test Company 1"),
			(MARCA, 0),
		):
			antes = pago.get(campo)
			frappe.db.set_value(pago.doctype, pago.name, campo, valor)
			self.detenido("DTE-APROBAR-07", aprobacion.pedir, SI, si.name)
			frappe.db.set_value(pago.doctype, pago.name, campo, antes)
		with como(AGENTE):  # entra un centavo a caja y el resto va a un gasto
			pago.reload().update({"paid_amount": 0.01, "received_amount": 0.01})
			pago.append(
				"deductions",
				{
					"account": "_Test Write Off - _TC",
					"cost_center": "_Test Cost Center - _TC",
					"amount": 99.99,
				},
			)
			pago.save()
		self.assertEqual(pago.unallocated_amount, 100)
		self.detenido("DTE-APROBAR-07", aprobacion.pedir, SI, si.name)
		frappe.db.commit()
		self.como_falla(GERENTE, "DTE-APROBAR-07", frappe.get_doc(SI, si.name).submit)

	def test_sin_solicitud_tambien_se_ve_el_pago(self):
		self.aprueban((reglas.TODO, GERENTE))
		pago, si = self.de_contado()
		with como(GERENTE):
			self.assertEqual([p[0] for p in aprobacion.del_documento(SI, si.name)["pagos"]], [pago.name])

	def test_el_mismo_pago_en_dos_facturas_sale_en_una(self):
		self.aprueban((reglas.TODO, GERENTE))
		_, una = self.de_contado()
		otra = frappe.copy_doc(una)
		otra.update({"set_posting_time": 1, "due_date": una.due_date, "advances": una.advances})
		otra = self.borrador(otra)
		primera, segunda = self.pedir(una), self.pedir(otra)
		with como(GERENTE):
			aprobacion.aprobar(primera.name)
		frappe.db.commit()
		self.como_falla(GERENTE, "DTE-APROBAR-03", aprobacion.aprobar, segunda.name)
		self.assertEqual((otra.reload().docstatus, frappe.db.count("DTE")), (0, 1))

	def test_si_el_pago_lo_aprueba_otra_persona_se_pide_primero(self):
		pago, si = self.de_contado()
		self.detenido("DTE-APROBAR-06", aprobacion.pedir, SI, si.name)
		s = self.pedir(pago)
		with como(GERENTE):
			aprobacion.aprobar(s.name)
		self.assertEqual((self.estado(s), pago.reload().docstatus), (reglas.APROBADA, 1))
		s = self.pedir(si)
		with como(VENTAS):
			aprobacion.aprobar(s.name)
		self.assertEqual((si.reload().status, pago.reload().unallocated_amount), ("Paid", 0))

	def test_de_contado_y_sin_pago_no_se_pide(self):
		si = factura()
		si.dte_condicion_operacion = "1"
		self.detenido("DTE-FE-05", aprobacion.pedir, SI, self.borrador(si).name)

	def de_contado(self):
		"""El camino de la guía: el agente deja en borrador el pago y la factura que lo aplica."""
		nombres = frappe.get_all("Account", {"company": EMPRESA, "account_currency": "INR"}, pluck="name")
		self.moneda(nombres, "USD")
		self.addCleanup(self.moneda, nombres, "INR")
		hoy = bitacora.ahora_sv().date()
		# Uno propio: ERPNext fija la moneda de un cliente con su primer pago.
		cliente = frappe.get_doc(
			{"doctype": "Customer", "customer_name": frappe.generate_hash(), "default_currency": "USD"}
		).insert()
		pago = self.borrador(
			frappe.get_doc(
				{
					"doctype": "Payment Entry",
					"payment_type": "Receive",
					"company": EMPRESA,
					"party_type": "Customer",
					"party": cliente.name,
					"posting_date": hoy,
					"mode_of_payment": "Cash",
					"paid_from": "Debtors - _TC",
					"paid_to": "Cash - _TC",
					"paid_amount": 100,
					"received_amount": 100,
					"source_exchange_rate": 1,
					"target_exchange_rate": 1,
				}
			)
		)
		si = factura(customer=cliente.name, currency="USD", conversion_rate=1)
		si.due_date = hoy
		si.append(
			"advances",
			{
				"reference_type": pago.doctype,
				"reference_name": pago.name,
				"advance_amount": 100,
				"allocated_amount": 100,
			},
		)
		return pago, self.borrador(si)

	def moneda(self, cuentas, moneda):
		frappe.db.set_value("Account", {"name": ["in", cuentas]}, "account_currency", moneda)
		frappe.db.commit()
		frappe.clear_cache(doctype="Account")

	def test_el_aprobador_valida_directo_y_los_demas_no(self):
		si = self.borrador(factura())
		frappe.db.commit()
		self.como_falla(GERENTE, "DTE-APROBAR-02", frappe.get_doc(SI, si.name).submit)
		with como(VENTAS):
			frappe.get_doc(SI, si.name).submit()
		_, s = self.pedida()
		with como(VENTAS):  # con el botón de ERPNext también queda aprobada
			frappe.get_doc(SI, s.documento).submit()
		self.assertEqual(self.estado(s), reglas.APROBADA)

	def test_la_marca_no_se_quita_ni_pasa_a_las_copias(self):
		si = self.borrador(factura())
		doc = frappe.get_doc(SI, si.name)
		doc.set(MARCA, 0)
		with como(GERENTE):
			doc.save()
		self.assertTrue(frappe.db.get_value(SI, si.name, MARCA))
		self.assertFalse(frappe.copy_doc(doc).insert().get(MARCA))
		de_una_persona = factura().insert()
		with como(AGENTE):
			frappe.get_doc(SI, de_una_persona.name).save()
		frappe.db.commit()
		self.como_falla(GERENTE, "DTE-APROBAR-02", frappe.get_doc(SI, de_una_persona.name).submit)

	def test_no_aprueba_el_agente_ni_quien_no_es(self):
		_, s = self.pedida()
		self.detenido("DTE-AGENTE-03", aprobacion.aprobar, s.name)
		self.detenido("DTE-AGENTE-03", aprobacion.rechazar, s.name, "x")
		self.como_falla(GERENTE, "DTE-APROBAR-02", aprobacion.aprobar, s.name)
		self.como_falla(GERENTE, "DTE-APROBAR-02", aprobacion.rechazar, s.name, "x")
		self.assertEqual(self.estado(s), reglas.ESPERA)

	def test_si_el_aprobador_perdio_el_permiso_no_aprueba(self):
		_, s = self.pedida()
		usuario_con_roles(VENTAS, "Sales User")
		self.como_falla(VENTAS, "DTE-APROBAR-02", aprobacion.aprobar, s.name)

	def test_quien_no_lee_los_articulos_no_aprueba(self):
		_, s = self.pedida()
		usuario_con_roles(VENTAS, "Accounts Manager")
		self.como_falla(VENTAS, "DTE-APROBAR-02", aprobacion.aprobar, s.name)
		self.aprueban((reglas.TODO, GERENTE))
		usuario_con_roles(GERENTE, "Accounts Manager")
		_, si = self.de_contado()
		self.detenido("DTE-APROBAR-01", aprobacion.pedir, SI, si.name)

	def test_si_el_documento_o_el_cliente_cambian_se_anula(self):
		si, s = self.pedida()
		with como(AGENTE):
			doc = frappe.get_doc(SI, si.name)
			doc.items[0].rate += 1
			doc.save()
		frappe.db.commit()
		self.como_falla(VENTAS, "DTE-APROBAR-03", aprobacion.aprobar, s.name)
		self.assertEqual(self.estado(s), reglas.ANULADA)
		otra = self.pedir(si)
		nombre = frappe.db.get_value("Customer", si.customer, "customer_name")
		self.addCleanup(self.renombrar, si.customer, nombre)
		self.renombrar(si.customer, "Otro Nombre")
		self.como_falla(VENTAS, "DTE-APROBAR-03", frappe.get_doc(SI, si.name).submit)
		self.assertEqual(self.estado(otra), reglas.ANULADA)
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 0)

	def renombrar(self, cliente, nombre):
		frappe.db.set_value("Customer", cliente, "customer_name", nombre)
		frappe.db.commit()

	def test_se_aprueba_al_dia_siguiente(self):
		"""Sin una fecha fijada, el documento toma la del día en que se aprueba; con una vieja, no se puede pedir."""
		si = self.borrador(factura())
		ayer = add_days(bitacora.ahora_sv().date(), -1)
		frappe.db.set_value(
			SI, si.name, {"posting_date": ayer, "set_posting_time": 0, "due_date": add_days(ayer, 30)}
		)
		s = self.pedir(si)
		with como(VENTAS):
			aprobacion.aprobar(s.name)
		self.assertEqual(self.estado(s), reglas.APROBADA)
		self.assertGreater(frappe.db.get_value(SI, si.name, "posting_date"), ayer)
		vieja = self.borrador(factura())
		frappe.db.set_value(SI, vieja.name, {"posting_date": add_days(ayer, -20), "set_posting_time": 1})
		self.detenido("DTE-FECHA", aprobacion.pedir, SI, vieja.name)

	def test_se_rechaza_con_motivo_y_se_pide_otra_vez(self):
		si, s = self.pedida()
		self.como_falla(VENTAS, "Escribe el motivo", aprobacion.rechazar, s.name, " ")
		with como(VENTAS):
			aprobacion.rechazar(s.name, "El precio no es")
		with como(AGENTE):
			visto = aprobacion.del_documento(SI, si.name)
		self.assertEqual((visto["solicitud"].motivo, visto["aprueba"]), ("El precio no es", False))
		self.assertNotEqual(self.pedir(si).name, s.name)

	def test_borrar_el_borrador_anula_la_solicitud(self):
		si, s = self.pedida()
		with como(AGENTE):
			frappe.get_doc(SI, si.name).delete(ignore_permissions=True)
		self.assertEqual(self.estado(s), reglas.ANULADA)

	def test_sin_aprobador_o_con_un_error_no_se_pide(self):
		si = self.borrador(factura())
		self.aprueban(("Factura de exportación", VENTAS))
		self.detenido("DTE-APROBAR-01", aprobacion.pedir, SI, si.name)
		self.aprueban((reglas.TODO, VENTAS))
		frappe.db.set_value("Item", "_Test Item", "dte_tipo_item", None)
		frappe.db.set_value("UOM", "_Test UOM", "dte_unidad_medida", None)
		self.detenido("DTE-", aprobacion.pedir, SI, si.name)
		self.assertFalse(frappe.db.count(S))
		self.assertFalse(frappe.db.get_value(SI, si.name, "docstatus"))

	def test_la_tabla_solo_admite_a_quien_puede_aprobar(self):
		usuario_con_roles("solo.lee@example.com", "Sales User")
		frappe.db.commit()
		for fila in (
			("Factura", AGENTE),
			(reglas.PAGOS, "solo.lee@example.com"),
			(reglas.INVALIDACIONES, GERENTE),
			(reglas.TODO, "Agente DTE", "Role"),
		):
			self.assertError("DTE-APROBAR-05", self.aprueban, fila)
			frappe.db.rollback()

	def test_un_rol_le_llega_a_todos_sus_usuarios_menos_a_los_agentes(self):
		self.aprueban((reglas.TODO, "Accounts User", "Role"))
		_, s = self.pedida()
		cola = frappe.get_all("Email Queue", {"reference_doctype": S, "reference_name": s.name}, pluck="name")
		correos = frappe.get_all("Email Queue Recipient", {"parent": ["in", cola]}, pluck="recipient")
		self.assertTrue({VENTAS, GERENTE} <= set(correos))
		self.assertNotIn(AGENTE, correos)

	def test_cada_quien_ve_las_suyas(self):
		_, s = self.pedida()
		for persona, ve in ((VENTAS, True), (GERENTE, False), (CONTADOR, True), (AGENTE, True)):
			with como(persona):
				self.assertEqual(bool(frappe.get_list(S)), ve, persona)
				self.assertEqual(bool(frappe.has_permission(S, "read", s.name)), ve, persona)

	def test_la_solicitud_sale_por_la_cuenta_predeterminada_o_si_no_hay_por_la_de_la_empresa(self):
		cuenta_de_la_empresa()
		for hay, cuenta in ((1, "Facturas DTE Prueba"), (0, CUENTA_DE_LA_EMPRESA)):
			frappe.db.set_value("Email Account", "Facturas DTE Prueba", "default_outgoing", hay)
			_, s = self.pedida()
			colas = {"reference_doctype": S, "reference_name": s.name}
			self.assertEqual(set(frappe.get_all("Email Queue", colas, pluck="email_account")), {cuenta})

	def test_sin_cuenta_de_correo_queda_el_aviso_en_erpnext(self):
		with patch("erpnext_dte_sv.entrega.tiene_cuenta_de_correo", return_value=False):
			si, s = self.pedida()
		self.assertTrue(s.error_correo)
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": VENTAS, "document_name": si.name}))

	def test_un_aprobador_dado_de_baja_de_los_correos_queda_dicho(self):
		baja = frappe.get_doc({"doctype": "Email Unsubscribe", "email": VENTAS, "global_unsubscribe": 1})
		baja.insert()
		self.addCleanup(frappe.db.delete, "Email Unsubscribe", {"email": VENTAS})
		si, s = self.pedida()
		self.assertIn(f"{VENTAS} está dado de baja", s.error_correo)
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": VENTAS, "document_name": si.name}))

	def test_varias_a_la_vez_solo_en_pruebas(self):
		(_, una), (_, otra) = self.pedida(), self.pedida()
		frappe.db.set_value(S, otra.name, "ambiente", "Producción")
		frappe.db.commit()
		with como(VENTAS):
			self.assertTrue(aprobacion.hay_en_pruebas())
			fallos = aprobacion.aprobar_varias([una.name, otra.name])
		self.assertEqual([(f["solicitud"], f["error"]) for f in fallos], [(otra.name, reglas.UNA_POR_UNA)])
		self.assertEqual((self.estado(una), self.estado(otra)), (reglas.APROBADA, reglas.ESPERA))

	def test_una_invalidacion_la_aprueba_quien_administra_los_dte(self):
		with mh():
			si = self.validada()
			emision.emitir(si.dte)
			dte = frappe.get_doc("DTE", si.dte)
			malo = {**SOLICITUD, "descripcion": ""}
			self.detenido("", aprobacion.pedir, "DTE", dte.name, que=reglas.INVALIDAR, solicitud=malo)
			s = self.pedir(dte, que=reglas.INVALIDAR, solicitud=SOLICITUD)
			self.assertFalse(frappe.db.count("DTE", {"clase": "Evento de Invalidación"}))
			self.assertTrue(s.vence)
			# Que el cliente reciba su correo mientras tanto no cambia lo que se aprueba.
			frappe.db.set_value("DTE", dte.name, "estado_entrega", "Enviada")
			self.como_falla(VENTAS, "DTE-APROBAR-02", aprobacion.aprobar, s.name)
			with como(CONTADOR):
				evento = aprobacion.aprobar(s.name)["evento"]
			frappe.db.commit()
		self.assertEqual(self.estado(s), reglas.APROBADA)
		self.assertEqual(frappe.db.get_value("DTE", evento, "validado_por"), CONTADOR)
		self.assertTrue(frappe.db.exists("Bitacora DTE", {"tipo": "Aprobación resuelta"}))
		self.assertTrue(frappe.db.exists("Bitacora DTE", {"tipo": "Invalidación solicitada"}))

	def test_una_cuenta_bancaria_nace_desactivada_y_la_activa_su_aprobador(self):
		if not frappe.db.exists("Bank", "Banco DTE"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Banco DTE"}).insert()
		self.aprueban((reglas.CUENTAS, CONTADOR))
		cuenta = self.borrador(
			frappe.get_doc(
				{
					"doctype": "Bank Account",
					"account_name": f"Proveedor {frappe.generate_hash(length=6)}",
					"bank": "Banco DTE",
					"party_type": "Supplier",
					"party": "_Test Supplier",
					"disabled": 1,
				}
			)
		)
		s = self.pedir(cuenta, que=reglas.ACTIVAR)
		doc = frappe.get_doc("Bank Account", cuenta.name)
		doc.disabled = 0
		self.como_falla(GERENTE, "DTE-APROBAR-02", doc.save)
		with como(CONTADOR):
			aprobacion.aprobar(s.name)
		self.assertEqual(frappe.db.get_value("Bank Account", cuenta.name, "disabled"), 0)
		self.assertEqual(self.estado(s), reglas.APROBADA)

	def test_lo_que_no_necesita_aprobacion(self):
		si = self.validada()
		self.detenido(reglas.NO_HACE_FALTA, aprobacion.pedir, SI, si.name)
		self.detenido(reglas.NO_HACE_FALTA, aprobacion.pedir, SI, si.name, que=reglas.INVALIDAR)


class TestAprobacionDeUnaEntrega(PruebaAprobacion, PruebaRemision):
	def test_la_nota_de_remision_tiene_su_aprobador(self):
		self.aprueban((reglas.TODO, VENTAS), ("Nota de remisión", GERENTE))
		dn = self.borrador(self.entrega())
		s = self.pedir(dn)
		self.assertEqual(s.clase, "Nota de remisión")
		with como(GERENTE):
			aprobacion.aprobar(s.name)
		self.assertTrue(frappe.db.get_value("Delivery Note", dn.name, "dte"))

	def test_se_corrige_una_nota_de_remision(self):
		with mh():
			dn = self.sellada()
			datos = {k: v for k, v in SOLICITUD.items() if k != "motivo"}
			datos["lineas"] = [{"fila": dn.items[0].name, "ahora": 38}]
			s = self.pedir(frappe.get_doc("DTE", dn.dte), que=reglas.CORREGIR_NOTA, solicitud=datos)
			self.assertEqual(frappe.db.count("DTE"), 1)
			with como(CONTADOR):
				aprobacion.aprobar(s.name)
		self.assertEqual(self.estado(s), reglas.APROBADA)
		self.assertGreater(frappe.db.count("DTE"), 1)


class TestCompraDeContado(PruebaAprobacion, PruebaSujetoExcluido):
	def test_la_compra_a_un_sujeto_excluido_se_aprueba_con_su_pago(self):
		self.aprueban((reglas.TODO, GERENTE))
		hoy = bitacora.ahora_sv().date()
		pago = self.borrador(
			frappe.get_doc(
				{
					"doctype": "Payment Entry",
					"payment_type": "Pay",
					"company": EMPRESA,
					"party_type": "Supplier",
					"party": self.proveedor.name,
					"posting_date": hoy,
					"mode_of_payment": "Cash",
					"paid_from": "Cash - _TC",
					"paid_to": "Creditors - _TC",
					"paid_amount": 300,
					"received_amount": 300,
					"source_exchange_rate": 1,
					"target_exchange_rate": 1,
				}
			)
		)
		fila = {
			"reference_type": pago.doctype,
			"reference_name": pago.name,
			"advance_amount": 300,
			"allocated_amount": 300,
		}
		compra = self.borrador(
			self.compra(is_paid=0, paid_amount=0, base_paid_amount=0, due_date=hoy, advances=[fila])
		)
		s = self.pedir(compra)
		with como(GERENTE):
			aprobacion.aprobar(s.name)
		self.assertTrue(compra.reload().dte)
		self.assertEqual((compra.status, pago.reload().docstatus), ("Paid", 1))
