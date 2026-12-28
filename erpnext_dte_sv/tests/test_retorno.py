"""ESP-010: el Evento de Retorno sobre una factura, de punta a punta: la devolución de ERPNext, sus revisiones, la espera del
sello, el lote de contingencia, los archivos y la invalidación. El MH se simula."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_days, add_months, add_to_date, get_datetime, getdate

from erpnext_dte_sv import (
	archivos,
	conexion,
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
from erpnext_dte_sv.patches import retornar_hasta
from erpnext_dte_sv.personas import tipos_configurados
from erpnext_dte_sv.tests.simulador_mh import codigo_de, mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	SI,
	SOLICITUD,
	PruebaContingencia,
	PruebaCreditoFiscal,
	avisos,
	factura,
)


def estado(dte):
	return frappe.db.get_value("DTE", dte, "estado")


class PruebaRetorno(PruebaContingencia):
	def setUp(self):
		super().setUp()
		self.habilitar("18")

	def factura(self, *, sellada=True):
		"""Dos licuadoras de USD 56.50 con IVA incluido."""
		si = factura(rate=56.5, qty=2)
		si.disable_rounded_total = 1  # una devolución parcial tiene centavos
		si.contact_email = "cliente@example.com"
		self.validar(si)
		if sellada:
			emision.emitir(si.dte)
		return si

	def devolucion(self, si, cantidad=1):
		nota = make_sales_return(si.name)
		nota.items[0].qty = -cantidad
		return nota

	def retorno(self, si, cantidad=1):
		return self.validar(self.devolucion(si, cantidad))


class TestRetorno(PruebaRetorno):
	def test_una_licuadora_devuelta(self):
		with mh() as simulador:
			si = self.factura()
			nota = self.retorno(si)
			emision.emitir(nota.dte)
			enviado = simulador.recibidos[1]
			entrega.generar_y_entregar(nota.dte)
		self.assertEqual((nota.dte_tipo_dte, nota.grand_total), ("18", -56.5))
		self.assertEqual((enviado["tipoDte"], enviado["version"]), ("18", 1))
		firmado = json.loads(archivos.contenido_firmado(enviado["documento"]))
		self.assertNotIn("numeroControl", firmado["identificacion"])
		self.assertEqual(firmado["identificacion"]["codigoGeneracion"], nota.dte)
		self.assertEqual(firmado["documentoRelacionado"][0]["codigoGeneracion"], si.dte)
		self.assertEqual(firmado["documentoRelacionado"][0]["fechaEmision"], str(getdate(si.posting_date)))
		self.assertEqual((firmado["resumen"]["totalIva"], firmado["resumen"]["totalPagar"]), (6.5, 56.5))
		dte = frappe.get_doc("DTE", nota.dte)
		self.assertEqual((dte.clase, dte.estado, dte.total_pagar), ("Evento de Retorno", "Procesado", 56.5))
		self.assertEqual((dte.numero_control, dte.documento_original), (None, si.dte))
		self.assertTrue(archivos.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		# Un retorno no usa número: la factura siguiente toma el que sigue a la primera.
		with mh():
			otra = self.factura()
		numeros = [frappe.db.get_value("DTE", s.dte, "numero_control") for s in (si, otra)]
		self.assertEqual(int(numeros[1][-15:]) - int(numeros[0][-15:]), 1)

	def test_lo_que_muestra_la_factura(self):
		with mh():
			si = self.factura(sellada=False)
			self.assertEqual(notas.de_la_factura(SI, si.name)["se_ofrecen"], [])  # sin sello todavía
			emision.emitir(si.dte)
			antes = notas.de_la_factura(SI, si.name)
			self.assertEqual((antes["filas"], antes["se_ofrecen"]), ([], ["18"]))
			self.assertEqual(antes["seccion"]["titulo"], "Retornos sobre esta factura")
			nota = self.retorno(si, 2)
			emision.emitir(nota.dte)
		v = notas.de_la_factura(SI, si.name)
		(fila,) = v["filas"]
		self.assertEqual(
			(fila["tipo"], fila["referencia"], fila["monto"], fila["documento"]),
			("Evento de Retorno", nota.dte, 113, nota.name),
		)
		self.assertEqual((v["con_valor_ajustado"], v["se_ofrecen"]), (True, []))  # ya se devolvió todo
		self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)
		self.assertEqual(notas.de_la_factura(SI, nota.name)["filas"], [])

	def test_valores_propuestos_de_una_devolucion(self):
		with mh():
			si = self.factura()
		v = valores_propuestos(
			doctype=SI, company=EMPRESA, customer=si.customer, is_return=1, return_against=si.name
		)
		self.assertEqual((v["tipo_fijo"], v["habilitados"], v["dte_tipo_dte"]), (True, ["18"], "18"))
		self.assertNotIn("18", tipos_configurados())

	def test_formato_del_mh(self):
		grupos = dict(impresion.valores(EMPRESA))
		self.assertIn("Valores fijos del JSON · Evento de Retorno", grupos)
		self.assertIn(
			"fe-eret-v1.json", " ".join(n for n, _ in grupos["Archivos del MH que trae el conector"])
		)

	def test_retornar_hasta(self):
		"""Tres meses desde la emisión y el sello, que son de hoy; el parche lo llena en las facturas ya selladas."""
		with mh():
			si = self.factura()
		hasta = get_datetime(f"{add_months(getdate(si.posting_date), 3)} 23:59:59")
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "retornar_hasta"), hasta)
		frappe.db.set_value("DTE", si.dte, "retornar_hasta", None)
		retornar_hasta.execute()
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "retornar_hasta"), hasta)


class TestCuandoNoSeEmite(PruebaRetorno):
	def test_sin_una_factura_vigente_del_conector(self):
		with mh() as simulador:
			si = self.factura()
			frappe.db.set_value("DTE", si.dte, "ambiente", "Producción")
			self.assertIn("en otro ambiente del MH", self.error_al_validar(self.devolucion(si)))
			frappe.db.set_value("DTE", si.dte, "ambiente", "Pruebas")
			frappe.db.set_value("DTE", si.dte, {"estado": "Pendiente", "motivo_espera": "DTE-FECHA-02"})
			self.assertIn("DTE-FECHA-02: El DTE de la factura", self.error_al_validar(self.devolucion(si)))
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			self.assertIn("DTE-RET-01: La factura", self.error_al_validar(self.devolucion(self.factura())))

	def test_la_empresa_no_emite_retornos(self):
		with mh():
			si = self.factura()
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.tipos_dte = [t for t in em.tipos_dte if t.tipo_documento != "18"]
		em.save()
		frappe.db.commit()
		self.assertIn("no emite eventos de retorno", self.error_al_validar(self.devolucion(si)))
		v = notas.de_la_factura(SI, si.name)
		self.assertEqual((v["con_valor_ajustado"], v["se_ofrecen"]), (False, []))

	def test_fuera_de_plazo(self):
		with mh():
			si = self.factura()
			en_espera = self.factura(sellada=False)
		frappe.db.set_value("DTE", si.dte, "retornar_hasta", add_days(getdate(), -3))
		frappe.db.commit()
		self.assertIn("DTE-RET-02", self.error_al_validar(self.devolucion(si)))
		self.assertEqual(notas.de_la_factura(SI, si.name)["se_ofrecen"], [])
		# Sin sello cuenta desde la emisión.
		frappe.db.set_value("DTE", en_espera.dte, "fecha_emision", add_days(add_months(getdate(), -3), -3))
		self.assertIn("DTE-RET-02", self.error_al_validar(self.devolucion(en_espera)))

	def test_devoluciones_parciales_hasta_la_ultima(self):
		"""De cuatro unidades de 12.50 más IVA, una por retorno: cada una vale 14.125 y las cuatro suman 56.50."""
		with mh():
			si = factura(rate=12.5, qty=4)
			si.disable_rounded_total = 1
			si.taxes[0].included_in_print_rate = 0
			self.validar(si)
			emision.emitir(si.dte)
			for _ in range(4):
				self.retorno(si)
		self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 0)

	def test_no_se_retorna_mas_de_lo_facturado(self):
		with mh():
			si = self.factura(sellada=False)
			emision.emitir(si.dte)
			resumen = json.loads(frappe.db.get_value("DTE", si.dte, "documento_validado"))
			resumen["resumen"]["montoTotalOperacion"] = 100
			frappe.db.set_value("DTE", si.dte, "documento_validado", json.dumps(resumen))
			self.retorno(si)
			texto = self.error_al_validar(self.devolucion(si))
		self.assertIn("DTE-RET-03: Este retorno es por USD 56.50", texto)
		self.assertIn("le quedan USD 43.50 por retornar", texto)


class TestEsperaDelSello(PruebaRetorno):
	def test_el_retorno_espera_el_sello_de_su_factura(self):
		with mh(sin_esperas=True) as simulador:
			si = self.factura(sellada=False)
			nota = self.retorno(si)
			emision.emitir(nota.dte)
			self.assertEqual((estado(nota.dte), simulador.recibidos), ("Pendiente", []))
			nota.reload()
			self.assertEqual(nota.dte_situacion, "Esperando el sello del documento original. Saldrá solo.")
			simulador.cola.clear()
			emision.emitir(si.dte)
			self.assertIn(nota.dte, str(simulador.cola))
			emision.emitir(nota.dte)
		self.assertEqual(estado(nota.dte), "Procesado")

	def test_el_mh_rechaza_la_factura_que_el_retorno_esperaba(self):
		with mh() as simulador:
			si = self.factura(sellada=False)
			nota = self.retorno(si)
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			emision.emitir(si.dte)
			emision.emitir(nota.dte)
		self.assertEqual(estado(nota.dte), "Pendiente")
		self.assertEqual(frappe.db.get_value("DTE", nota.dte, "motivo_espera"), "DTE-RET-04")
		self.assertTrue(avisos("DTE-RET-04"))

	def test_en_contingencia_va_en_un_lote_posterior_al_de_su_factura(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.factura(sellada=False)
			self.caer(falso, si)
			nota = self.retorno(si)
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
		self.assertEqual((lotes[0], lotes[-1]), ({si.dte}, {nota.dte}))
		self.assertEqual((estado(si.dte), estado(nota.dte)), ("Procesado", "Procesado"))


class TestInvalidarUnRetorno(PruebaRetorno):
	def test_se_invalida_sin_reemplazo_y_despues_su_factura(self):
		with mh(sin_esperas=True) as simulador:
			si = self.factura()
			nota = self.retorno(si)
			emision.emitir(nota.dte)
			self.assertIn(
				f"Esta factura tiene la devolución {nota.name}: primero invalida su Evento de Retorno",
				invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"],
			)
			cuadro = invalidacion.datos_del_cuadro(nota.dte)
			self.assertEqual(([m["value"] for m in cuadro["motivos"]], cuadro["con_reemplazo"]), (["1"], []))
			r = invalidacion.invalidar(nota.dte, json.dumps({**SOLICITUD, "motivo": "1"}))
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(archivos.contenido_firmado(simulador.ultima_invalidacion["documento"]))
			entrega.generar_y_entregar(r["evento"])
			self.assertIsNone(invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"])
		documento = evento["documento"]
		self.assertEqual(
			(documento["tipoDte"], documento["codigoGeneracion"], documento["numeroControl"]),
			("18", nota.dte, None),
		)
		self.assertIsNone(documento["codigoGeneracionR"])
		self.assertEqual((estado(nota.dte), estado(si.dte)), ("Invalidado", "Procesado"))
		self.assertEqual(frappe.db.get_value(SI, nota.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 113)


class TestRetornoConRetencion(PruebaCreditoFiscal):
	def test_devolver_a_un_agente_de_retencion(self):
		"""Dos de USD 100.00 más IVA, con 2.00 retenidos: por una vuelven 113.00 menos 1.00."""
		self.habilitar("18")
		self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		with mh():
			si = self.borrador()
			si.dte_tipo_dte = "01"
			si.items[0].update({"rate": 100, "qty": 2})
			self.validar(si)
			emision.emitir(si.dte)
			nota = make_sales_return(si.name)
			nota.items[0].qty = -1
			self.validar(nota)
			emision.emitir(nota.dte)
		self.assertEqual((si.grand_total, nota.dte_tipo_dte, nota.grand_total), (224, "18", -112))
		self.assertEqual([t.tax_amount for t in nota.taxes if t.description == retencion.RETENCION], [1])
		self.assertEqual(frappe.db.get_value("DTE", nota.dte, ["estado", "total_pagar"]), ("Procesado", 112))
