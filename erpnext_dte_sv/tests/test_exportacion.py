"""ESP-011: la factura de exportación de punta a punta, con sus datos aduaneros, sus revisiones, su contingencia y su
invalidación. El MH se simula: ninguna prueba sale a la red."""

import json

import frappe

from erpnext_dte_sv import (
	conexion,
	conservacion,
	emision,
	entrega,
	impresion,
	invalidacion,
	invalidacion_envio,
)
from erpnext_dte_sv.eventos import documento_del_cliente, empresa_exporta, exportacion, valores_propuestos
from erpnext_dte_sv.reglas import fex
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	PI,
	SI,
	SOLICITUD,
	PruebaExportacion,
	mensaje,
)


class TestFacturaDeExportacion(PruebaExportacion):
	def json_de(self, dte):
		return json.loads(conservacion.leer(dte, f"{dte}.json"))

	def test_exportacion_de_bienes_sellada(self):
		with mh() as simulador:
			si = self.validar(self.de_bienes())
			emision.emitir(si.dte)
			self.assertEqual(
				(simulador.recibidos[0]["tipoDte"], simulador.recibidos[0]["version"]), ("11", 3)
			)
			entrega.generar_y_entregar(si.dte)
		self.assertEqual((si.dte_tipo_dte, si.dte_tipo_regimen), ("11", "EX-1 · Exportación Definitiva"))
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		self.assertTrue(dte.titulo.startswith("FEXE · DTE-11-M001P001-"))
		j = self.json_de(si.dte)
		self.assertEqual((j["resumen"]["montoTotalOperacion"], si.grand_total), (50430, 50430))
		self.assertEqual((j["resumen"]["seguro"], j["resumen"]["flete"]), (80, 350))
		self.assertEqual(
			[j["emisor"][c] for c in ("tipoItemExpor", "recintoFiscal", "tipoRegimen", "regimen")],
			[1, "02", "EX-1", "1000.000"],
		)
		self.assertEqual(j["resumen"]["descIncoterms"], "FOB-Libre a bordo")
		self.assertEqual([o["codDocAsociado"] for o in j["otrosDocumentos"]], [1, 4])
		receptor = j["receptor"]
		self.assertEqual(
			(receptor["codPais"], receptor["nombrePais"], receptor["numDocumento"], receptor["tipoPersona"]),
			("US", "Estados Unidos", "84-1234567", 2),
		)
		self.assertEqual(receptor["complemento"], "500 Market St, Suite 12, Oakland, CA, 94607")
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))

	def test_exportacion_de_servicios(self):
		si = self.de_servicios()
		si.update({"dte_recinto_fiscal": "02", "dte_regimen": "1000.000", "incoterm": "FOB"})
		si.append("taxes", self.fila_de_iva(0))
		si = self.validar(si)
		self.assertEqual(
			(si.dte_recinto_fiscal, si.dte_regimen, si.dte_nota), (None, None, fex.SOLO_SERVICIOS)
		)
		with mh():
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
		j = self.json_de(si.dte)
		self.assertEqual((j["emisor"]["tipoItemExpor"], j["emisor"]["recintoFiscal"]), (2, None))
		self.assertEqual((j["resumen"]["codIncoterms"], j["resumen"]["totalPagar"]), (None, 2000))

	def fila_de_iva(self, tasa):
		return {
			"charge_type": "On Net Total",
			"account_head": self.cuenta_iva,
			"rate": tasa,
			"description": "IVA",
			"cost_center": "_Test Cost Center - _TC",
		}

	def test_factura_en_euros_sale_en_dolares(self):
		# Las cuentas de la empresa de prueba llevan INR: aquí, la moneda de la empresa.
		self.cuentas_en("USD", "INR", 1)
		self.addCleanup(self.cuentas_en, "INR", "USD", 0)
		si = self.de_bienes(currency="EUR", conversion_rate=1.1, seguro=100, flete=0)
		si = self.validar(si)
		self.assertEqual((si.currency, si.base_grand_total), ("EUR", 55110))
		with mh():
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
		j = self.json_de(si.dte)
		self.assertEqual(j["cuerpoDocumento"][0]["precioUni"], 275)
		self.assertEqual((j["resumen"]["seguro"], j["resumen"]["montoTotalOperacion"]), (110, 55110))

	def cuentas_en(self, moneda, antes, varias_monedas):
		filtros = {"company": EMPRESA, "account_currency": antes}
		cuentas = frappe.get_all("Account", filters=filtros, pluck="name")
		frappe.db.set_value("Account", filtros, "account_currency", moneda)
		for cuenta in cuentas:
			frappe.clear_document_cache("Account", cuenta)
		# ERPNext recuerda por proceso la moneda de cada empresa, y la de prueba empieza en INR.
		frappe.flags.company_currency = None
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", varias_monedas
		)
		frappe.db.commit()

	def test_no_mezcla_bienes_y_servicios(self):
		si = self.de_bienes()
		si.append("items", {**self.de_servicios().items[0].as_dict(), "name": None, "idx": None})
		si.insert()
		self.assertIn("DTE-FEX-09: Esta factura de exportación mezcla", si.dte_nota)
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn(si.dte_nota, mensaje(cm))

	def test_lo_que_falta_se_dice_al_validar(self):
		for campo in ("dte_recinto_fiscal", "incoterm"):
			incompleta = self.de_bienes()
			incompleta.set(campo, None)
			self.assertIn("DTE-FEX-04", self.error_al_validar(incompleta))
		con_iva = self.de_bienes()
		con_iva.append("taxes", self.fila_de_iva(13))
		self.assertIn("DTE-FEX-02", self.error_al_validar(con_iva))
		con_flete = self.exportacion(item_code="Instalación DTE")
		self.assertIn("DTE-FEX-05", self.error_al_validar(con_flete))
		frappe.db.set_value("Customer", CLIENTE, "dte_actividad_texto", None)
		self.assertIn("DTE-FEX-01", self.error_al_validar(self.de_bienes()))
		frappe.db.set_value(
			"Customer",
			CLIENTE,
			{
				"dte_actividad_texto": "Tostado",
				"dte_tipo_documento_identificacion": "36",
				"tax_id": "0614-010190-101-3",
			},
		)
		self.assertIn("DTE-FEX-03", self.error_al_validar(self.de_bienes()))

	def test_nunca_en_una_venta_de_caja(self):
		"""El formulario no la ofrece y propone otro tipo; por la API, el guardado la rechaza."""
		ofrece = {"doctype": SI, "company": EMPRESA, "customer": CLIENTE}
		v = valores_propuestos(**ofrece)
		self.assertEqual((v["habilitados"], v["dte_tipo_dte"]), (["01", "11"], "11"))
		for caja in ({**ofrece, "is_pos": 1}, {**ofrece, "doctype": PI}):
			v = valores_propuestos(**caja)
			self.assertEqual((v["habilitados"], v["dte_tipo_dte"]), (["01"], "01"))
		si = self.de_bienes()
		si.is_pos = 1
		si.append("payments", {"mode_of_payment": "Cash", "account": "Cash - _TC", "amount": 50430})
		si.dte_tipo_dte = "11"
		self.assertIn("DTE-FEX-08", self.error_al_validar(si))

	def test_lo_que_muestra_el_formulario(self):
		si = self.de_bienes()
		si.dte_tipo_dte = "11"
		e = exportacion(frappe.as_json(si.as_dict()))
		self.assertEqual(
			(e["exporta"], e["con_aduana"], e["nota"], e["tipo_de_regimen"]),
			(True, True, None, "EX-1 · Exportación Definitiva"),
		)
		si.dte_tipo_dte = "01"
		e = exportacion(frappe.as_json(si.as_dict()))
		self.assertEqual((e["exporta"], e["con_aduana"], e["nota"]), (False, False, fex.SUGERENCIA))
		self.assertTrue(
			documento_del_cliente(frappe.get_doc("Customer", CLIENTE).as_json())["pide_actividad"]
		)
		self.assertTrue(empresa_exporta(EMPRESA))
		formato = dict(impresion.valores(EMPRESA))["Exportación"]
		self.assertIn("EX-1", str(formato))

	def test_contingencia(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.validar(self.de_bienes())
			self.caer(falso, si)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Contingencia")
		firmado = json.loads(
			conservacion.contenido_firmado(conservacion.leer(si.dte, f"{si.dte}-contingencia.jws").decode())
		)
		self.assertEqual(
			(firmado["identificacion"]["tipoDte"], firmado["identificacion"]["tipoContingencia"]), ("11", 1)
		)

	def test_invalidacion_con_reemplazo_copia_los_datos_aduaneros(self):
		with mh(sin_esperas=True) as simulador:
			si = self.validar(self.de_bienes())
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
			r = invalidacion.invalidar(
				si.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			frappe.db.commit()
			b = frappe.get_doc(SI, r["factura_reemplazo"])
			self.assertEqual(
				(b.dte_tipo_dte, b.dte_recinto_fiscal, b.dte_regimen, b.incoterm),
				("11", "02", "1000.000", "FOB"),
			)
			self.assertEqual((len(b.dte_documentos_asociados), len(b.dte_transportes)), (1, 1))
			b.submit()
			frappe.db.commit()
			b.reload()
			emision.emitir(b.dte)
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(
			(evento["documento"]["tipoDte"], evento["documento"]["codigoGeneracionR"]), ("11", b.dte)
		)
		self.assertEqual(evento["documento"]["numDocumento"], "84-1234567")
		self.assertEqual(frappe.db.get_value(SI, si.name, "docstatus"), 2)
