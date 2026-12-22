"""ESP-011: la factura de exportación de punta a punta, con sus datos aduaneros, sus revisiones, su contingencia, su
invalidación y su Evento de Retorno. El MH se simula: ninguna prueba sale a la red."""

import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_months, get_datetime, getdate

from erpnext_dte_sv import (
	conexion,
	conservacion,
	emision,
	entrega,
	impresion,
	invalidacion,
	invalidacion_envio,
	notas,
)
from erpnext_dte_sv.eventos import empresa_exporta, exportacion, valores_propuestos
from erpnext_dte_sv.personas import propuestas
from erpnext_dte_sv.reglas import fex
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	PI,
	SI,
	SOLICITUD,
	PruebaExportacion,
	avisos,
	mensaje,
)


def json_de(dte):
	return json.loads(conservacion.leer(dte, f"{dte}.json"))


class TestFacturaDeExportacion(PruebaExportacion):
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
		j = json_de(si.dte)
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
		j = json_de(si.dte)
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
		j = json_de(si.dte)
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
		self.assertTrue(propuestas(frappe.get_doc("Customer", CLIENTE).as_json())["pide_actividad"])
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


class TestRetornoDeUnaExportacion(PruebaExportacion):
	def setUp(self):
		super().setUp()
		self.habilitar("18")

	def fexe(self):
		"""Doscientos quintales de café, 80.00 de seguro y 350.00 de flete, con su sello."""
		si = self.validar(self.de_bienes())
		emision.emitir(si.dte)
		return si

	def devolucion(self, si, quintales=2, seguro=0.8, flete=3.5):
		nota = make_sales_return(si.name)
		nota.items[0].qty = -quintales
		cargos = dict(zip((self.cargos["Seguro"], self.cargos["Flete"]), (seguro, flete), strict=True))
		for t in nota.taxes:
			t.tax_amount = -cargos[t.account_head]
		return nota

	def test_dos_quintales_danados(self):
		"""El retorno repite la aduana de la FEXE firmada, aunque después cambie la factura de ERPNext."""
		with mh() as simulador:
			si = self.fexe()
			frappe.db.set_value(SI, si.name, {"dte_recinto_fiscal": None, "dte_regimen": None})
			antes = notas.de_la_factura(SI, si.name)
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			entrega.generar_y_entregar(nota.dte)
			self.assertEqual(simulador.recibidos[1]["tipoDte"], "18")
		self.assertEqual((antes["se_ofrecen"], antes["con_valor_ajustado"]), (["18"], True))
		self.assertEqual((nota.dte_tipo_dte, nota.grand_total), ("18", -504.3))
		j = json_de(nota.dte)
		self.assertEqual(
			[j["emisor"][c] for c in ("tipoItemExpor", "recintoFiscal", "tipoRegimen", "regimen")],
			[1, "02", "EX-1", "1000.000"],
		)
		r = j["resumen"]
		self.assertEqual(
			(r["totalSeguro"], r["totalFlete"], r["totalIva"], r["totalPagar"]), (0.8, 3.5, 0, 504.3)
		)
		self.assertEqual((j["documento"]["codPais"], j["documento"]["numDocumento"]), ("US", "84-1234567"))
		dte = frappe.get_doc("DTE", nota.dte)
		self.assertEqual((dte.estado, dte.documento_original), ("Procesado", si.dte))
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertEqual(frappe.db.get_value(SI, si.name, "dte_valor_ajustado"), 49925.7)
		self.assertEqual(
			frappe.db.get_value("DTE", si.dte, "retornar_hasta"),
			get_datetime(f"{add_months(getdate(si.posting_date), 3)} 23:59:59"),
		)

	def test_todo_y_nada_mas(self):
		"""La devolución de ERPNext trae las filas completas de seguro y flete: sirve para la devolución completa."""
		with mh():
			si = self.fexe()
			nota = self.validar(make_sales_return(si.name))
			emision.emitir(nota.dte)
			self.assertEqual(json_de(nota.dte)["resumen"]["totalPagar"], 50430)
			self.assertEqual(notas.de_la_factura(SI, si.name)["se_ofrecen"], [])
			otra = self.fexe()
			de_mas = self.devolucion(otra, quintales=200, seguro=80, flete=351)
			self.assertIn(
				"DTE-RET-03: Este retorno es por USD 50,431.00 y a la factura", self.error_al_validar(de_mas)
			)

	def test_sin_devolver_cargos(self):
		with mh():
			nota = self.validar(self.devolucion(self.fexe(), seguro=0, flete=0))
			emision.emitir(nota.dte)
		r = json_de(nota.dte)["resumen"]
		self.assertEqual((r["totalSeguro"], r["totalFlete"], r["totalPagar"]), (0, 0, 500))

	def test_el_recinto_ya_no_esta_en_el_catalogo(self):
		with mh():
			si = self.fexe()
		recinto = si.dte_recinto_fiscal
		frappe.db.set_value("Recinto fiscal MH", recinto, "vigente", 0)
		self.addCleanup(frappe.db.commit)
		self.addCleanup(frappe.db.set_value, "Recinto fiscal MH", recinto, "vigente", 1)
		frappe.db.commit()
		texto = self.error_al_validar(self.devolucion(si))
		self.assertIn(f"DTE-FEX-07: La factura de exportación {si.name} se emitió con el recinto", texto)
		self.assertTrue(avisos("DTE-FEX-07"))

	def test_primero_se_invalida_el_retorno_y_despues_la_exportacion(self):
		with mh(sin_esperas=True) as simulador:
			si = self.fexe()
			nota = self.validar(self.devolucion(si))
			emision.emitir(nota.dte)
			self.assertIn(
				f"Esta factura tiene la devolución {nota.name}: primero invalida su Evento de Retorno",
				invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"],
			)
			r = invalidacion.invalidar(nota.dte, json.dumps({**SOLICITUD, "motivo": "1"}))
			invalidacion_envio.transmitir(r["evento"])
			documento = json.loads(
				conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"])
			)["documento"]
			self.assertIsNone(invalidacion.de_la_factura(SI, si.name, si.dte)["por_que_no"])
			r = invalidacion.invalidar(si.dte, json.dumps({**SOLICITUD, "motivo": "2"}))
			invalidacion_envio.transmitir(r["evento"])
		self.assertEqual(
			[documento[c] for c in ("tipoDte", "tipoDocumento", "numDocumento", "nombre")],
			["18", "37", "84-1234567", si.customer_name],
		)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Invalidado")
