"""ESP-010: las notas de crédito y de débito de punta a punta: el documento de ERPNext, sus revisiones contra el crédito fiscal, la
espera de su sello, el lote de contingencia, el valor ajustado y la invalidación. El MH se simula."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_days, add_months, add_to_date, getdate

from erpnext_dte_sv import (
	conexion,
	conservacion,
	contingencia,
	emision,
	entrega,
	impresion,
	invalidacion,
	invalidacion_envio,
	notas,
	regularizacion,
	retencion,
)
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.patches import valor_ajustado
from erpnext_dte_sv.personas import tipos_configurados
from erpnext_dte_sv.tests.simulador_mh import codigo_de, mh
from erpnext_dte_sv.tests.utils import CLIENTE, EMPRESA, SI, SOLICITUD, PruebaCreditoFiscal, avisos


def estado(dte):
	return frappe.db.get_value("DTE", dte, "estado")


def ajustado(si):
	return frappe.db.get_value(SI, si.name, "dte_valor_ajustado")


class PruebaNota(PruebaCreditoFiscal):
	def setUp(self):
		super().setUp()
		self.habilitar("05", "06")

	def credito_fiscal(self, *, sellado=True, **kw):
		si = self.validar(self.borrador(**kw))
		if sellado:
			emision.emitir(si.dte)
		return si

	def devolucion(self, si, cantidad=2):
		nota = make_sales_return(si.name)
		nota.items[0].qty = -cantidad
		return nota

	def recargo(self, si, precio=5):
		"""La nota de débito del botón, con las líneas copiadas cambiadas por un cargo."""
		nota = notas.nota_de_debito(si.name)
		nota.items = nota.items[:1]
		nota.items[0].update({"qty": 1, "rate": precio, "price_list_rate": precio})
		return nota


class TestNotaDeCredito(PruebaNota):
	def test_devolver_con_un_descuento_pequeno_sobre_el_neto(self):
		"""Al devolver 4 de 11 unidades, ERPNext suma al total 0.05 del IVA del descuento. Con lo que dice el aviso, el total de
		la devolución es el del DTE."""
		si = self.borrador()
		si.items[0].update({"rate": 3.22, "price_list_rate": 3.22, "qty": 11})
		si.taxes[0].included_in_print_rate = 1
		si.update({"apply_discount_on": "Net Total", "additional_discount_percentage": 3.21})
		with mh():
			si = self.validar(si)
			emision.emitir(si.dte)
			nota = self.devolucion(si, 4).insert()
			self.assertEqual(nota.grand_total, -12.51)
			with self.assertRaisesRegex(frappe.ValidationError, "pon -0.41 en «Cantidad de descuento"):
				nota.submit()
			nota = self.devolucion(si, 4)
			nota.update({"apply_discount_on": "Grand Total", "additional_discount_percentage": 0})
			nota.discount_amount = -0.41
			nota = self.validar(nota)
		self.assertEqual((nota.grand_total, ajustado(si)), (-12.47, 21.81))

	def test_dos_sillas_devueltas_de_un_credito_fiscal_con_retencion(self):
		cuenta = self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		with mh() as simulador:
			si = self.credito_fiscal()
			self.assertEqual(ajustado(si), 226)
			# La retención de la nota sigue a la del crédito fiscal, no a la casilla de hoy del cliente.
			frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 0)
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			enviado = simulador.recibidos[1]
			entrega.generar_y_entregar(nota.dte)
		self.assertEqual(
			(nota.dte_tipo_dte, nota.dte_condicion_operacion), ("05", si.dte_condicion_operacion)
		)
		self.assertEqual(
			[(t.account_head, t.tax_amount) for t in nota.taxes if t.description == retencion.RETENCION],
			[(cuenta, 0.4)],
		)
		self.assertEqual(nota.grand_total, -44.8)
		self.assertEqual((enviado["tipoDte"], enviado["version"]), ("05", 4))
		firmado = json.loads(conservacion.contenido_firmado(enviado["documento"]))
		self.assertEqual(firmado["documentoRelacionado"][0]["numeroDocumento"], si.dte)
		self.assertEqual(firmado["documentoRelacionado"][0]["fechaEmision"], str(getdate(si.posting_date)))
		self.assertEqual((firmado["resumen"]["ivaRete"], firmado["resumen"]["totalPagar"]), (0.4, 44.8))
		dte = frappe.get_doc("DTE", nota.dte)
		self.assertEqual((dte.estado, dte.total_pagar, dte.documento_original), ("Procesado", 44.8, si.dte))
		self.assertTrue(dte.numero_control.startswith("DTE-05-M001P001-"))
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertEqual(
			ajustado(si), 180.8
		)  # 226.00 menos 45.20: el monto total de la operación, sin la retención
		self.assertFalse(ajustado(nota))

	def test_lo_que_muestra_el_credito_fiscal(self):
		with mh():
			si = self.credito_fiscal(sellado=False)
			self.assertEqual(notas.de_la_factura(SI, si.name)["se_ofrecen"], [])  # sin sello todavía
			emision.emitir(si.dte)
			antes = notas.de_la_factura(SI, si.name)
			self.assertEqual((antes["filas"], antes["se_ofrecen"]), ([], ["05", "06"]))
			nota = self.validar(self.devolucion(si, 10))
			emision.emitir(nota.dte)
			v = notas.de_la_factura(SI, si.name)
			(fila,) = v["filas"]
			self.assertEqual(
				(fila["tipo"], fila["monto"], fila["estado"], fila["documento"]),
				("Nota de crédito electrónica", 226, "Procesado", nota.name),
			)
			self.assertTrue(v["con_valor_ajustado"])
			self.assertEqual(v["se_ofrecen"], ["06"])  # ya se acreditó todo
			self.assertEqual(ajustado(si), 0)
			de_la_nota = notas.de_la_factura(SI, nota.name)
			self.assertEqual((de_la_nota["con_valor_ajustado"], de_la_nota["se_ofrecen"]), (False, []))
			de_consumidor = self.validada()
			self.assertFalse(notas.de_la_factura(SI, de_consumidor.name)["con_valor_ajustado"])

	def test_valores_propuestos_de_una_nota(self):
		with mh():
			si = self.credito_fiscal()
		v = valores_propuestos(
			doctype=SI, company=EMPRESA, customer=CLIENTE, is_return=1, return_against=si.name
		)
		self.assertEqual((v["aplica"], v["tipo_fijo"], v["habilitados"]), (True, True, ["05"]))
		self.assertEqual((v["dte_tipo_dte"], v["dte_condicion_operacion"]), ("05", "2"))
		self.assertFalse(valores_propuestos(doctype=SI, company=EMPRESA, customer=CLIENTE)["tipo_fijo"])
		self.assertNotIn("05", tipos_configurados())

	def test_descuento_de_la_factura(self):
		with mh():
			si = self.borrador()
			si.apply_discount_on, si.discount_amount = "Grand Total", 22.6
			si = self.validar(si)
			emision.emitir(si.dte)
			nota = self.validar(self.devolucion(si, 10))
			emision.emitir(nota.dte)
		self.assertEqual((nota.grand_total, estado(nota.dte)), (-203.4, "Procesado"))
		self.assertEqual(ajustado(si), 0)

	def test_formato_del_mh(self):
		grupos = dict(impresion.valores(EMPRESA))
		self.assertIn("Valores fijos del JSON · Nota de crédito electrónica", grupos)
		self.assertIn("fe-nc-v4.json", " ".join(n for n, _ in grupos["Archivos del MH que trae el conector"]))


class TestCuandoNoSeEmite(PruebaNota):
	def test_sin_un_credito_fiscal_vigente_del_conector(self):
		with mh() as simulador:
			si = self.credito_fiscal()
			sin_original = self.devolucion(si)
			sin_original.return_against = None
			self.assertIn("DTE-NOTA-02: Esta devolución no dice", self.error_al_validar(sin_original))
			frappe.db.set_value("DTE", si.dte, "ambiente", "Producción")
			self.assertIn("DTE-NOTA-02: El DTE de la factura", self.error_al_validar(self.devolucion(si)))
			frappe.db.set_value("DTE", si.dte, "ambiente", "Pruebas")
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			rechazado = self.credito_fiscal()
			self.assertIn(
				"El MH rechazó el crédito fiscal", self.error_al_validar(self.devolucion(rechazado))
			)

	def test_la_empresa_no_emite_notas(self):
		with mh():
			si = self.credito_fiscal()
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.tipos_dte = [t for t in em.tipos_dte if t.tipo_documento not in ("05", "06")]
		em.save()
		frappe.db.commit()
		self.assertIn("no emite notas de crédito", self.error_al_validar(self.devolucion(si)))
		self.assertIn("no emite notas de débito", self.error_al_validar(self.recargo(si)))
		v = notas.de_la_factura(SI, si.name)
		self.assertEqual((v["con_valor_ajustado"], v["se_ofrecen"]), (False, []))

	def test_fuera_de_plazo(self):
		with mh():
			si = self.credito_fiscal()
		frappe.db.set_value("DTE", si.dte, "fecha_emision", add_days(add_months(getdate(), -3), -3))
		self.assertIn("DTE-NOTA-03", self.error_al_validar(self.devolucion(si)))

	def test_no_se_acredita_mas_de_lo_facturado(self):
		"""ERPNext ya limita cantidades y precios, pero no un descuento de la factura que la devolución no repite."""
		with mh():
			si = self.borrador()
			si.apply_discount_on, si.discount_amount = "Grand Total", 22.6
			si = self.validar(si)
			emision.emitir(si.dte)

			def sin_descuento(cantidad):
				nota = self.devolucion(si, cantidad)
				nota.discount_amount = 0
				return nota

			self.validar(sin_descuento(2))  # cuenta desde que se valida, aunque no tenga sello
			texto = self.error_al_validar(sin_descuento(8))
			self.assertIn("DTE-NOTA-04: Esta nota acredita USD 160.00 de ventas y USD 20.80 de IVA", texto)
			self.assertIn("le quedan por acreditar USD 140.00 de ventas y USD 18.20 de IVA", texto)
			self.validar(sin_descuento(7))

	def test_la_ultima_nota_toma_lo_que_queda_aunque_el_iva_redondee_hacia_arriba(self):
		"""El IVA de 200.70 es 26.09; el de cada mitad, 13.0455, va como 13.05."""
		with mh():
			borrador = self.borrador()
			borrador.items[0].rate = 20.07
			si = self.validar(borrador)
			emision.emitir(si.dte)
			mitades = [self.validar(self.devolucion(si, 5)) for _ in range(2)]
		resumenes = [
			json.loads(frappe.db.get_value("DTE", n.dte, "documento_validado"))["resumen"] for n in mitades
		]
		self.assertEqual([r["tributos"][0]["valor"] for r in resumenes], [13.05, 13.04])
		self.assertEqual(ajustado(si), 0)

	def test_devoluciones_parciales_hasta_la_ultima(self):
		"""De cuatro sillas de 12.50, una por nota: su IVA es 1.625 y las cuatro suman los 6.50 del crédito fiscal."""
		with mh():
			borrador = self.borrador()
			borrador.items[0].update({"qty": 4, "rate": 12.5})
			si = self.validar(borrador)
			emision.emitir(si.dte)
			for _ in range(4):
				self.validar(self.devolucion(si, 1))
		self.assertEqual(ajustado(si), 0)


class TestNotaDeDebito(PruebaNota):
	def test_recargo_sobre_un_credito_fiscal_con_retencion(self):
		self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		with mh() as simulador:
			si = self.credito_fiscal()
			saldo = frappe.db.get_value(SI, si.name, "outstanding_amount")
			nota = self.validar(self.recargo(si, 4.48))
			emision.emitir(nota.dte)
			firmado = json.loads(conservacion.contenido_firmado(simulador.recibidos[1]["documento"]))
			entrega.generar_y_entregar(nota.dte)
		self.assertEqual((nota.dte_tipo_dte, nota.grand_total, nota.is_debit_note), ("06", 5.02, 1))
		self.assertEqual((simulador.recibidos[1]["tipoDte"], simulador.recibidos[1]["version"]), ("06", 4))
		self.assertEqual(firmado["documentoRelacionado"][0]["numeroDocumento"], si.dte)
		self.assertEqual((firmado["resumen"]["ivaRete"], firmado["resumen"]["totalPagar"]), (0.04, 5.02))
		dte = frappe.get_doc("DTE", nota.dte)
		self.assertEqual((dte.estado, dte.documento_original), ("Procesado", si.dte))
		self.assertTrue(dte.numero_control.startswith("DTE-06-M001P001-"))
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertEqual(ajustado(si), 231.06)
		# La nota es una cuenta por cobrar propia: el saldo de la factura original no cambia.
		self.assertEqual(frappe.db.get_value(SI, si.name, "outstanding_amount"), saldo)

	def test_la_nota_del_boton_copia_la_factura_sin_su_descuento_ni_sus_pagos(self):
		with mh():
			si = self.borrador()
			si.apply_discount_on, si.discount_amount = "Grand Total", 22.6
			si = self.validar(si)
		nota = notas.nota_de_debito(si.name)
		self.assertEqual((nota.is_debit_note, nota.return_against, nota.customer), (1, si.name, CLIENTE))
		self.assertEqual([(i.qty, i.rate) for i in nota.items], [(i.qty, i.rate) for i in si.items])
		self.assertEqual((nota.discount_amount, nota.update_stock, nota.dte), (0, 0, None))
		self.assertEqual(
			getdate(nota.due_date), getdate(si.due_date)
		)  # los mismos días de crédito, desde hoy
		v = valores_propuestos(
			doctype=SI, company=EMPRESA, customer=CLIENTE, is_debit_note=1, return_against=si.name
		)
		self.assertEqual((v["tipo_fijo"], v["habilitados"], v["dte_tipo_dte"]), (True, ["06"], "06"))

	def test_una_nota_de_debito_no_tiene_tope(self):
		with mh():
			si = self.credito_fiscal()
			self.validar(self.recargo(si, 500))
		self.assertEqual(ajustado(si), 791)

	def test_una_factura_no_admite_nota_de_debito(self):
		with mh():
			de_consumidor = self.validada()
			emision.emitir(de_consumidor.dte)
			self.assertIn("DTE-NOTA-01", self.error_al_validar(self.recargo(de_consumidor)))

	def test_solo_ajusta_un_credito_fiscal_del_mismo_cliente(self):
		with mh():
			si = self.credito_fiscal()
			nota = self.validar(self.recargo(si))
			emision.emitir(nota.dte)
			self.assertIn(f"La factura {nota.name} es una nota", self.error_al_validar(self.recargo(nota)))
			self.assertIn(
				f"La factura {nota.name} es una nota", self.error_al_validar(self.devolucion(nota, 1))
			)
			ajena = self.recargo(si)
			ajena.customer = "_Test Customer 1"
			ajena.customer_address = ajena.shipping_address_name = None
			ajena.contact_person = None
			self.assertIn("es de otro cliente", self.error_al_validar(ajena))
			sin_original = self.recargo(si)
			sin_original.return_against = None
			self.assertIn(
				"Esta nota de débito no dice a qué factura corresponde", self.error_al_validar(sin_original)
			)

	def test_se_invalida_con_otra_nota_que_la_reemplaza(self):
		with mh(sin_esperas=True) as simulador:
			si = self.credito_fiscal()
			nota = self.validar(self.recargo(si))
			emision.emitir(nota.dte)
			self.assertEqual(invalidacion.datos_del_cuadro(nota.dte)["con_reemplazo"], ["1"])
			r = invalidacion.invalidar(
				nota.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			nueva = frappe.get_doc(SI, r["borrador"])
			self.assertEqual((nueva.is_debit_note, nueva.return_against), (1, si.name))
			nueva.items[0].rate = 6
			nueva.submit()
			frappe.db.commit()
			nueva.reload()
			emision.emitir(nueva.dte)
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(evento["documento"]["codigoGeneracionR"], nueva.dte)
		self.assertEqual((estado(nota.dte), estado(nueva.dte)), ("Invalidado", "Procesado"))
		self.assertEqual(ajustado(si), 232.78)  # 226.00 más los 6.78 de la nota nueva


class TestEsperaDelSello(PruebaNota):
	def test_la_nota_espera_el_sello_de_su_credito_fiscal(self):
		with mh(sin_esperas=True) as simulador:
			si = self.credito_fiscal(sellado=False)
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			self.assertEqual((estado(nota.dte), simulador.recibidos), ("Pendiente", []))
			nota.reload()
			self.assertEqual(nota.dte_situacion, "Esperando el sello del documento original. Saldrá solo.")
			simulador.cola.clear()
			emision.emitir(si.dte)
			self.assertIn(nota.dte, str(simulador.cola))  # el sello del crédito fiscal la pone en la cola
			emision.emitir(nota.dte)
		self.assertEqual(estado(nota.dte), "Procesado")

	def test_el_mh_rechaza_el_credito_fiscal_que_la_nota_esperaba(self):
		with mh() as simulador:
			si = self.credito_fiscal(sellado=False)
			nota = self.validar(self.devolucion(si))
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			emision.emitir(si.dte)
			emision.emitir(nota.dte)
		self.assertEqual(estado(nota.dte), "Pendiente")
		self.assertEqual(frappe.db.get_value("DTE", nota.dte, "motivo_espera"), "DTE-NOTA-05")
		self.assertTrue(avisos("DTE-NOTA-05"))
		nota.reload()
		nota.cancel()
		frappe.db.commit()
		self.assertEqual((estado(nota.dte), ajustado(si)), ("Descartado", 226))

	def test_en_contingencia_va_en_un_lote_posterior_al_de_su_credito_fiscal(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.credito_fiscal(sellado=False)
			self.caer(falso, si)
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			self.assertEqual(estado(nota.dte), "Contingencia")
			nombre = frappe.db.get_value("DTE", si.dte, "contingencia")
			falso.caido = False
			contingencia.revisar()
			lotes = []
			for _ in range(3):
				regularizacion.regularizar(nombre)
				lotes.append({codigo_de(d) for d in falso.ultimo_lote["documentos"]})
				frappe.db.set_value(
					"Lote DTE", {"contingencia": nombre}, "proxima_consulta", add_to_date(None, minutes=-1)
				)
				frappe.db.commit()
			regularizacion.regularizar(nombre)
		self.assertEqual(lotes[0], {si.dte})
		self.assertEqual(lotes[-1], {nota.dte})
		self.assertEqual((estado(si.dte), estado(nota.dte)), ("Procesado", "Procesado"))


class TestInvalidarUnaNota(PruebaNota):
	def test_la_nota_se_invalida_sin_reemplazo_y_despues_su_credito_fiscal(self):
		with mh(sin_esperas=True) as simulador:
			si = self.credito_fiscal()
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			self.assertIn(
				f"Este crédito fiscal tiene la nota {nota.name}: primero invalida esa nota",
				invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"],
			)
			cuadro = invalidacion.datos_del_cuadro(nota.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2"])
			self.assertEqual(cuadro["con_reemplazo"], [])
			r = invalidacion.invalidar(nota.dte, json.dumps({**SOLICITUD, "motivo": "1"}))
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
			self.assertEqual(
				(evento["documento"]["tipoDte"], evento["documento"]["codigoGeneracionR"]), ("05", None)
			)
			self.assertEqual(evento["documento"]["numDocumento"], "06140101901013")
			self.assertEqual(estado(nota.dte), "Invalidado")
			self.assertEqual(frappe.db.get_value(SI, nota.name, "docstatus"), 2)
			self.assertEqual(ajustado(si), 226)
			self.assertIsNone(invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"])

	def test_vencido_el_plazo_recuerda_la_nota_de_credito(self):
		with mh():
			si = self.credito_fiscal()
		frappe.db.set_value("DTE", si.dte, "invalidar_hasta", add_to_date(None, days=-1))
		texto = invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"]
		self.assertIn(
			"Todavía puedes ajustarlo con una nota de crédito electrónica o una nota de débito electrónica, hasta el",
			texto,
		)


class TestValorAjustado(PruebaNota):
	def test_el_parche_llena_las_facturas_que_ya_tenian_dte(self):
		with mh():
			si = self.credito_fiscal()
			self.validar(self.devolucion(si))
		frappe.db.set_value(SI, si.name, "dte_valor_ajustado", 0)
		valor_ajustado.execute()
		self.assertEqual(ajustado(si), 180.8)

	def test_una_nota_rechazada_no_cuenta(self):
		with mh() as simulador:
			si = self.credito_fiscal()
			nota = self.validar(self.devolucion(si))
			self.assertEqual(ajustado(si), 180.8)
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			emision.emitir(nota.dte)
		self.assertEqual((estado(nota.dte), ajustado(si)), ("Rechazado", 226))
