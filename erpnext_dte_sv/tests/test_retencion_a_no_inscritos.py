"""ESP-012: la retención del 13 % a una persona no inscrita, que da dos DTE en una misma compra y en su devolución. El MH se
simula: ninguna prueba sale a la red."""

import json

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.utils import add_to_date

from erpnext_dte_sv import (
	conservacion,
	contingencia,
	emision,
	entrega,
	invalidacion,
	invalidacion_envio,
	notas,
	registro,
	retencion,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.impresion import formato_mh_html
from erpnext_dte_sv.personas import se_retiene_a_no_inscritos
from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	COMPRA,
	EMPRESA,
	SOLICITUD,
	PruebaSujetoExcluido,
	avisos,
	mensaje,
)

ARTICULO = "_Test Item"


class PruebaNoInscritos(PruebaSujetoExcluido):
	"""Una empresa mediana le paga a Juan Pérez USD 500.00 de alquiler y le retiene USD 65.00 de IVA."""

	def setUp(self):
		super().setUp()
		self.habilitar("07")
		self.proveedor.update({"dte_actividad_economica": "46900"}).save()
		self.cuenta_del_trece = self.cuenta("cuenta_iva_retenido_no_inscritos", "Liability")
		frappe.db.set_value("Account", self.cuenta_del_trece, "account_currency", "USD")
		frappe.db.set_value("Emisor DTE", EMPRESA, "mediano_contribuyente", 1)
		self.marcar(1)
		self.addCleanup(self.marcar, 0)

	def marcar(self, valor):
		frappe.db.set_value("Item", ARTICULO, "dte_retencion_no_inscritos", valor)
		frappe.clear_document_cache("Item", ARTICULO)

	def compra(self, precio=5, pagado=None, **kw):
		"""A crédito, salvo que se diga cuánto se paga al validar."""
		pago = (
			{"paid_amount": pagado, "base_paid_amount": pagado}
			if pagado
			else {
				"is_paid": 0,
				"paid_amount": 0,
				"base_paid_amount": 0,
				"mode_of_payment": None,
				"cash_bank_account": None,
			}
		)
		pi = super().compra(**{**pago, **kw})
		pi.items[0].rate = precio
		return pi

	def dtes(self, pi):
		return registro.de_documento(COMPRA, pi.name)

	def emitir(self, pi):
		"""Los dos DTE, en su orden. Devuelve sus códigos."""
		principal, segundo = [d.name for d in self.dtes(pi)]
		emision.emitir(principal)
		emision.emitir(segundo)
		return principal, segundo

	def estados(self, pi):
		return [(d.tipo_dte, d.estado) for d in self.dtes(pi)]

	def json(self, codigo):
		return json.loads(conservacion.leer(codigo, f"{codigo}.json"))


class TestRetencionANoInscritos(PruebaNoInscritos):
	def test_una_compra_pagada_sin_monto_paga_el_total_menos_la_retencion(self):
		"""ERPNext llena «Monto pagado» con USD 500.00 antes de que el conector ponga la fila de USD 65.00."""
		pi = self.validar(
			self.compra(is_paid=1, mode_of_payment="Cash", cash_bank_account="Cash - _TC", paid_amount=0)
		)
		self.assertEqual(
			(pi.dte_condicion_operacion, pi.paid_amount, pi.base_paid_amount, pi.outstanding_amount),
			("1", 435, 435, 0),
		)

	def test_compra_con_los_dos_dte(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			fsee, comprobante = self.emitir(pi)
			entrega.generar_y_entregar(comprobante)
		self.assertEqual([r["tipoDte"] for r in simulador.recibidos], ["14", "07"])
		self.assertEqual((pi.dte, pi.dte_tipo_dte, pi.outstanding_amount), (fsee, "14", 435))
		self.assertEqual(
			[(t.description, t.account_head, t.add_deduct_tax, t.tax_amount) for t in pi.taxes],
			[(cre.ROTULOS[cre.TRECE], self.cuenta_del_trece, "Deduct", 65)],
		)
		factura = self.json(fsee)["resumen"]
		self.assertEqual((factura["totalPagar"], factura["condicionOperacion"]), (500, 2))
		linea = self.json(comprobante)["cuerpoDocumento"][0]
		self.assertEqual(
			(linea["tipoDte"], linea["codigoRetencionMH"], linea["montoSujetoGrav"], linea["ivaRetenido"]),
			(None, "C4", 500, 65),
		)
		self.assertTrue(conservacion.leer(comprobante, f"{comprobante}.pdf").startswith(b"%PDF"))
		self.assertEqual(frappe.db.get_value("DTE", comprobante, "espera_a"), fsee)
		self.assertEqual([d["sigla"] for d in entrega.del_documento(COMPRA, pi.name)], ["FSEE", "CRE"])

	def test_pagada_al_validar(self):
		"""Los pagos suman el total a pagar de la factura con el IVA retenido, que el proveedor no recibe."""
		with mh():
			pi = self.validar(self.compra(pagado=435))
			fsee, _ = self.emitir(pi)
		resumen = self.json(fsee)["resumen"]
		self.assertEqual((resumen["totalPagar"], resumen["condicionOperacion"]), (500, 1))
		self.assertEqual(
			[(p["codigo"], p["montoPago"], p["referencia"]) for p in resumen["pagos"]],
			[("01", 435, None), ("99", 65, "IVA retenido 13 %")],
		)

	def test_pagada_en_parte(self):
		with mh():
			pi = self.validar(self.compra(pagado=100))
			fsee, _ = self.emitir(pi)
		resumen = self.json(fsee)["resumen"]
		self.assertEqual(resumen["condicionOperacion"], 3)
		self.assertEqual([p["montoPago"] for p in resumen["pagos"]], [100, 65, 335])

	def test_cuando_no_se_retiene(self):
		def siglas(**kw):
			return [d.tipo_dte for d in self.dtes(self.validar(self.compra(**kw)))]

		self.assertEqual(siglas(precio=0.99), ["14"])
		self.assertEqual(siglas(precio=1), ["14", "07"])
		self.marcar(0)
		self.assertEqual(siglas(), ["14"])
		self.marcar(1)
		frappe.db.set_value("Emisor DTE", EMPRESA, "mediano_contribuyente", 0)
		self.assertEqual(siglas(), ["14"])
		frappe.db.set_value("Emisor DTE", EMPRESA, "gran_contribuyente", 1)
		self.assertEqual(siglas(), ["14", "07"])

	def test_sin_la_cuenta(self):
		frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_iva_retenido_no_inscritos", None)
		with self.assertRaises(frappe.ValidationError) as cm:
			self.compra().insert()
		self.assertEqual(mensaje(cm), cre.SIN_CUENTA_DEL_TRECE)
		frappe.db.rollback()  # la copia al técnico se guarda al deshacer
		self.assertTrue(avisos("DTE-CRE-07"))

	def test_sin_actividad_economica(self):
		frappe.db.set_value("Supplier", self.proveedor.name, "dte_actividad_economica", None)
		frappe.clear_document_cache("Supplier", self.proveedor.name)
		self.assertIn("DTE-CRE-02", self.error_al_validar(self.compra()))

	def test_el_formulario(self):
		compra = self.compra()
		v = valores_propuestos(
			COMPRA, EMPRESA, supplier=self.proveedor.name, documento=json.dumps(compra.as_dict(), default=str)
		)
		self.assertEqual((v["dte_tipo_dte"], v["retiene"], v["pide_documento"]), ("14", True, False))
		filas = retencion.filas_propuestas(json.dumps(compra.as_dict(), default=str))
		self.assertEqual(([f["tax_amount"] for f in filas["filas"]], filas["total_al_proveedor"]), ([65], ""))
		self.assertTrue(se_retiene_a_no_inscritos())
		texto = formato_mh_html(EMPRESA)
		self.assertIn("código C4, 13% de los artículos marcados", texto)
		self.assertIn("el tipo 07 espera el sello del tipo 14", texto)

	def test_persona_inscrita_por_opcion(self):
		"""Una empresa mediana le retiene el 1 % de lo marcado, y la persona lo quita con «Otro»."""
		self.proveedor.update(
			{"dte_sujeto_excluido": 0, "dte_nrc": "123456-7", "dte_tipo_documento_identificacion": "36"}
		).save()
		self.cuenta("cuenta_iva_retenido_proveedores", "Liability")
		documento = {
			"dte_documento_proveedor": "Factura",
			"bill_no": "15",
			"bill_date": ahora_sv().date(),
		}
		pi = self.compra(precio=5.65, **documento).insert()
		self.assertEqual((pi.dte_tipo_dte, pi.taxes[0].tax_amount), ("07", 5))
		self.assertIn(
			cre.AVISO_POR_OPCION, json.dumps(frappe.get_message_log(), ensure_ascii=False, default=str)
		)
		v = valores_propuestos(
			COMPRA, EMPRESA, supplier=self.proveedor.name, documento=json.dumps(pi.as_dict(), default=str)
		)
		self.assertTrue(v["pide_documento"])
		pi.dte_documento_proveedor = "Otro"
		pi.save()
		self.assertEqual((pi.dte_tipo_dte, pi.taxes), (None, []))


class TestDosDTE(PruebaNoInscritos):
	def test_el_segundo_espera_al_primero(self):
		with mh():
			pi = self.validar(self.compra())
			fsee, comprobante = [d.name for d in self.dtes(pi)]
			emision.emitir(comprobante)
			self.assertEqual(
				frappe.db.get_value("DTE", comprobante, ["estado", "motivo_espera"]),
				("Pendiente", "Esperando el sello del documento original"),
			)
			with mh(sin_esperas=True) as simulador:
				emision.emitir(fsee)
				self.assertIn(comprobante, [kw.get("nombre") for _, kw in simulador.cola])
				emision.emitir(comprobante)
		self.assertEqual(self.estados(pi), [("14", "Procesado"), ("07", "Procesado")])
		pi.reload()
		self.assertEqual(
			(pi.dte_estado, pi.dte_numero_control),
			("Procesado", frappe.db.get_value("DTE", fsee, "numero_control")),
		)

	def test_el_primero_rechazado_se_corrige(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			fsee, comprobante = [d.name for d in self.dtes(pi)]
			simulador.rechazar_recepcion("020", "[receptor] DATO INCORRECTO")
			emision.emitir(fsee)
			simulador.rechazo_recepcion = None
			emision.emitir(comprobante)
			self.assertEqual(self.estados(pi), [("14", "Rechazado"), ("07", "Pendiente")])
			pi.reload()
			pi.cancel()
			self.assertEqual(frappe.db.get_value("DTE", comprobante, "estado"), "Descartado")
			corregida = frappe.copy_doc(pi)
			corregida.docstatus = 0
			corregida.amended_from = pi.name
			corregida = self.validar(corregida)
			self.assertEqual(corregida.dte, fsee)
			self.emitir(corregida)
		self.assertEqual(self.estados(corregida), [("14", "Procesado"), ("07", "Procesado")])

	def test_el_segundo_rechazado(self):
		"""La compra no se cancela: se invalida la factura con reemplazo y, con su sello, el rechazado se descarta."""
		with mh() as simulador:
			pi = self.validar(self.compra())
			fsee, comprobante = [d.name for d in self.dtes(pi)]
			emision.emitir(fsee)
			simulador.rechazar_recepcion("020", "[receptor] DATO INCORRECTO")
			emision.emitir(comprobante)
			simulador.rechazo_recepcion = None
			pi.reload()
			self.assertEqual(pi.dte_estado, "Procesado · CRE rechazado")
			self.assertIsNone(frappe.db.get_value("DTE", comprobante, "corregir_hasta"))
			with self.assertRaisesRegex(frappe.ValidationError, "DTE-ORIGEN-02"):
				pi.cancel()
			evento = self.invalidar(fsee, "2")
			invalidacion_envio.transmitir(evento)
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 2)
		self.assertEqual(self.estados(pi), [("14", "Invalidado"), ("07", "Descartado")])
		# El ensayo de cancelación también descarta el CRE, pero se deshace: en la bitácora solo queda la cancelación real.
		self.assertEqual(
			frappe.get_all(
				"Bitacora DTE",
				filters={
					"dte": ["in", [evento, comprobante]],
					"tipo": ["in", ["Descarte", "Envío de invalidación"]],
				},
				pluck="tipo",
				order_by="numero asc",
			),
			["Envío de invalidación", "Descarte"],
		)

	def invalidar(self, codigo, motivo, **kw):
		return invalidacion.invalidar(codigo, json.dumps({**SOLICITUD, "motivo": motivo, **kw}))["evento"]

	def test_invalidar_los_dos(self):
		with mh():
			pi = self.validar(self.compra())
			fsee, comprobante = self.emitir(pi)
			cuadro = invalidacion.datos_del_cuadro(fsee)
			self.assertIn("Esta compra tiene otro DTE vigente: CRE DTE-07-", cuadro["aviso"])
			self.assertIn("cuando se invalide también su otro DTE", cuadro["confirmacion"])
			invalidacion_envio.transmitir(self.invalidar(fsee, "2"))
			self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 1)
			self.assertIsNone(invalidacion.datos_del_cuadro(comprobante)["aviso"])
			invalidacion_envio.transmitir(self.invalidar(comprobante, "2"))
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 2)
		self.assertEqual(self.estados(pi), [("14", "Invalidado"), ("07", "Invalidado")])

	def test_un_solo_reemplazo_para_los_dos(self):
		with mh():
			pi = self.validar(self.compra())
			fsee, comprobante = self.emitir(pi)
			evento = self.invalidar(fsee, "1", reemplazo_modo="crear")
			nueva = frappe.get_doc(COMPRA, frappe.db.get_value("DTE", evento, "factura_reemplazo"))
			otro_evento = self.invalidar(comprobante, "1", reemplazo_modo="crear")
			self.assertEqual(frappe.db.get_value("DTE", otro_evento, "factura_reemplazo"), nueva.name)
			invalidacion.descartar(otro_evento)  # el otro evento todavía la usa
			self.assertEqual(frappe.db.get_value(COMPRA, nueva.name, "dte_reemplaza_a"), pi.name)
			nueva.reload()
			nueva.submit()
			nueva.reload()
			fsee_nueva, cre_nuevo = self.emitir(nueva)
			opciones = invalidacion.facturas_de_reemplazo(comprobante)
			self.assertEqual([o["value"] for o in opciones], [nueva.name])
			otro_evento = self.invalidar(comprobante, "1", reemplazo_modo="elegir", reemplazo=nueva.name)
			invalidacion_envio.transmitir(evento)
			invalidacion_envio.transmitir(otro_evento)
		self.assertEqual(
			[frappe.db.get_value("DTE", e, "dte_reemplazo") for e in (evento, otro_evento)],
			[fsee_nueva, cre_nuevo],
		)
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 2)

	def test_el_borrador_de_los_dos_se_borra_con_la_ultima_invalidacion(self):
		with mh():
			pi = self.validar(self.compra())
			eventos = [self.invalidar(c, "1", reemplazo_modo="crear") for c in self.emitir(pi)]
			nueva = frappe.db.get_value("DTE", eventos[0], "factura_reemplazo")
			invalidacion.descartar(eventos[0])
			self.assertTrue(frappe.db.exists(COMPRA, nueva))
			invalidacion.descartar(eventos[1])
		self.assertFalse(frappe.db.exists(COMPRA, nueva))
		# ERPNext puede dar ese número a otra compra.
		self.assertFalse(frappe.db.exists("DTE", {"factura_reemplazo": nueva}))

	def test_la_correccion_en_borrador_del_reemplazo_se_borra(self):
		"""El MH rechazó el reemplazo y su corrección sigue en borrador."""
		with mh():
			pi = self.validar(self.compra())
			_, comprobante = self.emitir(pi)
			evento = self.invalidar(comprobante, "1", reemplazo_modo="crear")
			nueva = frappe.get_doc(COMPRA, frappe.db.get_value("DTE", evento, "factura_reemplazo"))
			nueva.submit()
			nueva.reload()
			for codigo in self.emitir(nueva):
				frappe.db.set_value("DTE", codigo, "estado", "Rechazado")
			nueva.reload()
			nueva.cancel()
			corregida = frappe.copy_doc(nueva, ignore_no_copy=False)
			corregida.docstatus = 0
			corregida.amended_from = nueva.name
			corregida.dte_reemplaza_a = pi.name
			corregida.insert()
			invalidacion.descartar(evento)
		self.assertFalse(frappe.db.exists(COMPRA, corregida.name))
		self.assertEqual(frappe.db.get_value(COMPRA, nueva.name, "docstatus"), 2)

	def test_la_correccion_del_reemplazo_no_descarta_la_invalidacion(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			_, comprobante = self.emitir(pi)
			evento = self.invalidar(comprobante, "1", reemplazo_modo="crear")
			nueva = frappe.get_doc(COMPRA, frappe.db.get_value("DTE", evento, "factura_reemplazo"))
			nueva.submit()
			nueva.reload()
			invalidacion_envio.transmitir(evento)
			simulador.rechazar_recepcion("020", "[receptor] DATO INCORRECTO")
			emision.emitir(nueva.dte)
			simulador.rechazo_recepcion = None
			nueva.reload()
			nueva.cancel()
			invalidacion_envio.transmitir(evento)
			self.assertEqual(frappe.db.get_value("DTE", evento, "estado"), "Pendiente")
			corregida = frappe.copy_doc(nueva)
			corregida.docstatus = 0
			corregida.amended_from = nueva.name
			corregida = self.validar(corregida)
			_, segundo = self.emitir(corregida)
			invalidacion_envio.transmitir(evento)
		self.assertEqual(
			frappe.db.get_value("DTE", evento, ["estado", "dte_reemplazo", "factura_reemplazo"]),
			("Procesado", segundo, corregida.name),
		)

	def test_vencido_el_plazo_del_comprobante(self):
		with mh():
			pi = self.validar(self.compra())
			fsee, comprobante = self.emitir(pi)
			frappe.db.set_value("DTE", comprobante, "invalidar_hasta", add_to_date(ahora_sv(), days=-1))
			for codigo in (fsee, comprobante):
				s = invalidacion.de_la_factura(COMPRA, pi.name, codigo)
				self.assertIn("El plazo para invalidar el CRE DTE-07-", s["por_que_no"])
				self.assertEqual(s["acciones"], [])

	def test_el_mh_rechaza_la_segunda_invalidacion(self):
		"""La compra sigue validada: la persona corrige el evento o, si el plazo ya venció, lo ve en la compra."""
		with mh() as simulador:
			pi = self.validar(self.compra())
			fsee, comprobante = self.emitir(pi)
			invalidacion_envio.transmitir(self.invalidar(fsee, "2"))
			simulador.rechazar_invalidacion = ("020", "DATO INCORRECTO")
			evento = self.invalidar(comprobante, "2")
			invalidacion_envio.transmitir(evento)
			self.assertEqual(frappe.db.get_value("DTE", evento, "estado"), "Rechazado")
			self.assertIn("un dato de la invalidación", frappe.db.get_value("DTE", evento, "situacion"))
			self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 1)
			simulador.rechazar_invalidacion = None
			invalidacion.descartar(evento)
			vence = frappe.db.get_value("DTE", comprobante, "invalidar_hasta")
			frappe.db.set_value("DTE", comprobante, "invalidar_hasta", add_to_date(ahora_sv(), days=-1))
			self.assertIn(
				"la compra no se puede cancelar ni devolver",
				invalidacion.de_la_factura(COMPRA, pi.name, comprobante)["por_que_no"],
			)
			frappe.db.set_value("DTE", comprobante, "invalidar_hasta", vence)
			invalidacion_envio.transmitir(self.invalidar(comprobante, "2"))
		self.assertEqual(frappe.db.get_value(COMPRA, pi.name, "docstatus"), 2)

	def test_contingencia(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			contingencia.iniciar(EMPRESA, "Pruebas", ahora_sv(), intento_fallido=("autenticación", "prueba"))
			self.emitir(pi)
			self.assertEqual(self.estados(pi), [("14", "Contingencia"), ("07", "Contingencia")])
			self.assertEqual(simulador.recibidos, [])


class TestDevolucionConDosDTE(PruebaNoInscritos):
	def setUp(self):
		super().setUp()
		self.habilitar("18")
		self.habilitar("05")

	def devolucion(self, pi, cantidad=20):
		nota = make_debit_note(pi.name)
		nota.items[0].qty = -cantidad
		return nota

	def test_devolver_una_parte_y_el_resto(self):
		with mh() as simulador:
			pi = self.validar(self.compra())
			_, comprobante = self.emitir(pi)
			devolucion = self.validar(self.devolucion(pi))
			retorno, nota = self.emitir(devolucion)
			resto = self.validar(self.devolucion(pi, 80))
			self.emitir(resto)
		self.assertEqual([r["tipoDte"] for r in simulador.recibidos[2:]], ["18", "05", "18", "05"])
		self.assertEqual((devolucion.dte_tipo_dte, devolucion.grand_total), ("18", -87))
		self.assertEqual(devolucion.taxes[0].tax_amount, -13)
		self.assertEqual(self.json(retorno)["resumen"]["totalPagar"], 100)
		resumen = self.json(nota)["resumen"]
		self.assertEqual((resumen["codigoRetencionMH"], resumen["ivaRete"]), ("C4", 13))
		self.assertEqual(
			frappe.db.get_value("DTE", nota, ["documento_original", "espera_a"]), (comprobante, retorno)
		)
		self.assertEqual(resto.taxes[0].tax_amount, -52)
		filas = notas.de_la_factura(COMPRA, pi.name)["filas"]
		self.assertEqual(sorted(f["monto"] for f in filas), [13, 52, 100, 400])

	def test_con_el_comprobante_invalidado(self):
		"""Ya no hay retención que revertir: la devolución solo da el retorno."""
		with mh():
			pi = self.validar(self.compra())
			_, comprobante = self.emitir(pi)
			codigo = invalidacion.invalidar(comprobante, json.dumps({**SOLICITUD, "motivo": "2"}))["evento"]
			invalidacion_envio.transmitir(codigo)
			devolucion = self.validar(self.devolucion(pi))
		self.assertEqual((self.estados(devolucion), devolucion.taxes), ([("18", "Pendiente")], []))
