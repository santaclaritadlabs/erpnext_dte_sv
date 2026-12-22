"""ESP-012: el comprobante de retención del 1 % de punta a punta desde la factura de compra. El MH se simula: ninguna prueba
sale a la red."""

import json

import frappe
from frappe.utils import add_days, get_first_day, getdate

from erpnext_dte_sv import (
	conexion,
	conservacion,
	contingencia,
	emision,
	entrega,
	invalidacion,
	notas,
	retencion,
)
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.impresion import formato_mh_html
from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	COMPRA,
	EMPRESA,
	SOLICITUD,
	PruebaRetencion,
	avisos,
	mensaje,
)

UUID = "B90DD6E1-1B1D-425C-A339-D40BAAE408F3"


class TestComprobanteDeRetencion(PruebaRetencion):
	def fila(self, pi):
		return [(t.account_head, t.add_deduct_tax, t.tax_amount) for t in pi.taxes[1:]]

	def avisos_de_pantalla(self):
		return json.dumps(frappe.get_message_log(), ensure_ascii=False, default=str)

	def test_compra_sellada_y_entregada(self):
		with mh() as simulador:
			pi = self.validar(self.compra(bill_no=UUID.lower()))
			emision.emitir(pi.dte)
			enviado = simulador.recibidos[0]
			entrega.generar_y_entregar(pi.dte)
		self.assertEqual((enviado["tipoDte"], enviado["version"]), ("07", 2))
		self.assertEqual((pi.grand_total, pi.outstanding_amount, pi.bill_no), (1120, 1120, UUID))
		self.assertEqual(self.fila(pi), [(self.cuenta_retenido, "Deduct", 10)])
		asiento = frappe.db.get_value(
			"GL Entry", {"voucher_no": pi.name, "account": self.cuenta_retenido}, ["debit", "credit"]
		)
		self.assertEqual(asiento, (0, 10))
		dte = frappe.get_doc("DTE", pi.dte)
		self.assertEqual((dte.estado, dte.receptor, dte.total_pagar), ("Procesado", "La Pluma", 10))
		self.assertTrue(dte.titulo.startswith(f"CRE · {dte.numero_control}"))
		json_ = json.loads(conservacion.leer(dte.name, f"{dte.name}.json"))
		self.assertEqual(json_["receptor"]["nrc"], "1234567")
		linea = json_["cuerpoDocumento"][0]
		self.assertEqual(
			(linea["tipoDte"], linea["tipoGeneracion"], linea["numeroDocumento"]), ("03", 2, UUID)
		)
		self.assertEqual((linea["montoSujetoGrav"], linea["ivaRetenido"]), (1000, 10))
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertIsNone(notas.de_la_factura(COMPRA, pi.name))

	def test_cuando_se_retiene(self):
		def tipo(**kw):
			v = valores_propuestos(
				COMPRA,
				EMPRESA,
				supplier=self.proveedor.name,
				compra=json.dumps(self.compra(**kw).as_dict(), default=str),
			)
			return v["retiene"], v.get("dte_tipo_dte")

		# base_net_amount la calcula ERPNext: sin guardar, la compra todavía no tiene montos.
		self.assertEqual(tipo(), (True, None))
		pi = self.compra().insert()
		self.assertEqual((pi.dte_tipo_dte, len(pi.taxes)), ("07", 2))
		pi.items[0].rate = 0.99
		pi.save()  # base de 99.00: ya no se retiene
		self.assertEqual((pi.dte_tipo_dte, len(pi.taxes), round(pi.grand_total, 2)), (None, 1, 111.87))
		pi.items[0].rate = 10
		pi.dte_documento_proveedor = cre.OTRO
		pi.save()
		self.assertEqual((pi.dte_tipo_dte, pi.grand_total), (None, 1130))
		self.empresa(gran_contribuyente=0)
		pi.dte_documento_proveedor = cre.CREDITO_DEL_PROVEEDOR
		pi.save()
		self.assertIsNone(pi.dte_tipo_dte)
		self.assertFalse(valores_propuestos(COMPRA, EMPRESA, supplier=self.proveedor.name)["retiene"])

	def test_gran_contribuyente_y_agente_designado(self):
		self.proveedor.db_set("dte_gran_contribuyente", 1)
		frappe.clear_document_cache("Supplier", self.proveedor.name)
		self.assertEqual(self.compra().insert().grand_total, 1130)
		self.empresa(agente_retencion=1)
		self.assertEqual(self.compra().insert().grand_total, 1120)

	def test_factura_con_el_iva_dentro_del_precio(self):
		pi = self.compra(taxes=[], dte_documento_proveedor=cre.FACTURA_DEL_PROVEEDOR)
		pi.items[0].rate = 11.30
		pi = self.validar(pi)
		linea = json.loads(frappe.db.get_value("DTE", pi.dte, "documento_validado"))["cuerpoDocumento"][0]
		self.assertEqual((linea["tipoDte"], linea["montoSujetoGrav"], linea["ivaRetenido"]), ("01", 1000, 10))
		self.assertEqual(pi.grand_total, 1120)

	def test_linea_exenta_por_su_plantilla(self):
		pi = self.compra()
		pi.append("items", {**pi.items[0].as_dict(), "name": None, "item_code": "_Test Item 2", "qty": 50})
		plantilla = frappe.get_doc(
			{
				"doctype": "Item Tax Template",
				"title": "Compra exenta",
				"company": EMPRESA,
				"taxes": [{"tax_type": self.cuenta_iva, "tax_rate": 0}],
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Item Tax Template", plantilla.name, force=True)
		pi.items[1].item_tax_template = plantilla.name
		pi.insert()
		self.assertEqual(self.fila(pi), [(self.cuenta_retenido, "Deduct", 10)])

	def test_fila_repetida_a_mano(self):
		pi = self.compra()
		pi.append("taxes", self.impuesto(self.cuenta_retenido, add_deduct_tax="Deduct", tax_amount=10))
		frappe.clear_messages()
		pi.insert()
		self.assertEqual((pi.grand_total, len(pi.taxes)), (1120, 2))
		self.assertIn(cre.FILA_REPETIDA, self.avisos_de_pantalla())
		pi.taxes[1].tax_amount = 25  # cambiada a mano: al guardar vuelve la del conector
		pi.save()
		self.assertEqual(self.fila(pi), [(self.cuenta_retenido, "Deduct", 10)])

	def test_filas_para_el_formulario(self):
		propuesta = retencion.filas_propuestas(json.dumps(self.compra().as_dict(), default=str))
		self.assertEqual(
			[(f["description"], f["tax_amount"], f["add_deduct_tax"]) for f in propuesta["filas"]],
			[(retencion.AL_PROVEEDOR, 10, "Deduct")],
		)
		self.assertIn("$1,120.00", propuesta["total_al_proveedor"])
		sin_retener = self.compra(dte_documento_proveedor=cre.OTRO)
		propuesta = retencion.filas_propuestas(json.dumps(sin_retener.as_dict(), default=str))
		self.assertEqual((propuesta["filas"], propuesta["total_al_proveedor"]), ([], ""))

	def test_datos_que_faltan(self):
		self.assertIn(
			"DTE-CRE-01",
			self.error_al_validar(self.compra(dte_documento_proveedor=None, bill_no=None, bill_date=None)),
		)

	def test_datos_que_faltan_del_proveedor(self):
		self.direccion.db_set("dte_distrito", None)
		self.assertIn("DTE-CRE-02", self.error_al_validar(self.compra()))

	def test_sin_la_cuenta_no_se_guarda(self):
		self.empresa(cuenta_iva_retenido_proveedores=None)
		with self.assertRaises(frappe.ValidationError) as cm:
			self.compra().insert()
		self.assertEqual(mensaje(cm), cre.SIN_CUENTA)
		frappe.db.rollback()
		self.assertTrue(avisos("DTE-CRE-03"))

	def test_documento_repetido(self):
		pi = self.validar(self.compra())
		self.assertIn(f"DTE-CRE-08: La compra {pi.name}", self.error_al_validar(self.compra(bill_no=" 15 ")))
		self.assertTrue(self.validar(self.compra(bill_no="16")).dte)

	def test_devolucion_sin_dte(self):
		"""La devolución de una compra con comprobante de retención no emite un DTE."""
		self.assertFalse(
			valores_propuestos(
				COMPRA,
				EMPRESA,
				supplier=self.proveedor.name,
				is_return=1,
				return_against=self.validar(self.compra()).name,
			)["aplica"]
		)

	def test_se_invalida_con_reemplazo(self):
		with mh(sin_esperas=True):
			pi = self.validar(self.compra())
			emision.emitir(pi.dte)
			cuadro = invalidacion.datos_del_cuadro(pi.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2"])
			r = invalidacion.invalidar(
				pi.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			nueva = frappe.get_doc(COMPRA, r["factura_reemplazo"])
			self.assertEqual((nueva.bill_no, str(nueva.bill_date)), (pi.bill_no, str(pi.bill_date)))
			nueva.submit()  # el mismo documento del proveedor, en la compra que reemplaza a la otra
		self.assertEqual(frappe.db.get_value(COMPRA, nueva.name, "dte_tipo_dte"), "07")

	def test_formato_del_mh(self):
		texto = formato_mh_html(EMPRESA)
		self.assertIn("fe-cr-v2.json", texto)
		self.assertIn("código 22, 1% de la venta gravada sin IVA, desde una base de USD 100", texto)


class TestDocumentoDeOtroMes(PruebaRetencion):
	def setUp(self):
		super().setUp()
		self.fecha = add_days(get_first_day(getdate()), -1)

	def test_sale_con_la_fecha_del_documento(self):
		borrador = self.compra(bill_date=self.fecha).insert()
		aviso = retencion.aviso_al_validar(json.dumps(borrador.as_dict(), default=str))
		self.assertTrue(
			aviso.startswith(f"DTE-CRE-04: El crédito fiscal del proveedor es del {self.fecha:%d/%m/%Y}")
		)
		with mh() as simulador:
			pi = self.validar(self.compra(bill_date=self.fecha))
			self.assertTrue(avisos("DTE-CRE-04"))
			emision.emitir(pi.dte)
			firmado = json.loads(conservacion.contenido_firmado(simulador.recibidos[0]["documento"]))
		self.assertEqual(firmado["identificacion"]["fecEmi"], str(self.fecha))
		self.assertEqual(
			frappe.db.get_value("DTE", pi.dte, ["estado", "fecha_emision"]), ("Procesado", self.fecha)
		)

	def test_del_mismo_mes_no_avisa(self):
		borrador = self.compra(bill_date=getdate()).insert()
		self.assertIsNone(retencion.aviso_al_validar(json.dumps(borrador.as_dict(), default=str)))

	def test_no_entra_en_contingencia(self):
		"""Sin respuesta del MH sigue en Transmitiendo, con un reenvío en cada revisión después de los tres primeros envíos."""
		with mh(sin_esperas=True) as simulador:
			conexion.obtener_token(EMPRESA)
			pi = self.validar(self.compra(bill_date=self.fecha))
			self.caer(simulador, pi)
			self.assertEqual(frappe.db.get_value("DTE", pi.dte, ["estado", "envios"]), ("Transmitiendo", 4))
			contingencia.reintentar(pi.dte)
			self.assertEqual(frappe.db.get_value("DTE", pi.dte, ["estado", "envios"]), ("Transmitiendo", 5))
			simulador.caido = False
			contingencia.reintentar(pi.dte)
			self.assertEqual(frappe.db.get_value("DTE", pi.dte, "estado"), "Procesado")

	def test_el_del_mes_si_entra(self):
		with mh(sin_esperas=True) as simulador:
			conexion.obtener_token(EMPRESA)
			pi = self.validar(self.compra())
			self.caer(simulador, pi)
			self.assertEqual(frappe.db.get_value("DTE", pi.dte, "estado"), "Contingencia")
