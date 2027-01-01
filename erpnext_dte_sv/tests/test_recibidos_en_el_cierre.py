"""Los documentos recibidos en las pantallas que cierran el mes (ESP-017): Conciliación, Resumen del período, Por atender e Inicio."""

import frappe
from frappe.utils import add_months, get_first_day, get_last_day

from erpnext_dte_sv import conciliacion, pendientes, recibidos, resumen_periodo
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.reglas import conciliacion as reglas
from erpnext_dte_sv.reglas import montos
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta
from erpnext_dte_sv.tests.utils_recibidos import CODIGO, PDF, con_firma, dte, invalidacion

SI, ENERO = "Sales Invoice", ("2027-01-01", "2027-01-31")


class TestRecibidosEnElCierre(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo_desde", add_months(ahora_sv(), -3))
		self.clavo = self.proveedor("El Clavo", empresa=True)

	def comprada(self, proveedor=None, **kw):
		return self.compra(proveedor or self.clavo, ("Asesoría sin tipo", 1, 100), **kw).insert().submit()

	def periodo(self, desde=None, hasta=None):
		hoy = ahora_sv().date()
		desde, hasta = desde or get_first_day(hoy), hasta or get_last_day(hoy)
		return Periodo({"empresa": EMPRESA, "desde": desde, "hasta": hasta})

	def faltan(self):
		filas, _ = conciliacion.conciliar(self.periodo())
		return {
			f["documento"]: f["situacion"] for f in filas if f["situacion"].cifra == reglas.FALTAN_RECIBIDOS
		}

	def liquidada(self, monto=200, iva=26):
		"""Una venta en consignación liquidada de enero, como la deja la validación."""
		si = frappe.get_doc(
			{
				"doctype": SI,
				"company": EMPRESA,
				"customer": "_Test Customer",
				"posting_date": ENERO[0],
				"docstatus": 1,
				"dte_operacion": LIQUIDADA,
				"dte_cle_recibido": CODIGO,
				"base_net_total": monto,
				"base_total_taxes_and_charges": iva,
			}
		)
		si.name = frappe.generate_hash(length=10)
		si.db_insert()
		return si.name

	def cle(self, **kw):
		json_ = dte(
			ident={"tipoDte": "08", "numeroControl": "DTE-08-M001P001-000000000000001", **kw},
			resumen={"subTotalVentas": 180.0, "total": 203.4},
			cuerpoDocumento=[{"ivaItem": 23.4}],
		)
		return recibidos.recibir(EMPRESA, "cle.json", con_firma(json_))["documento"]

	def test_la_compra_sin_su_documento_falta_hasta_que_se_sube(self):
		lumen = self.proveedor("Lumen Software", "Germany", dte_domiciliado=0, tax_id=None)
		juana = self.proveedor("Juana", tax_id="01234567-9", dte_sujeto_excluido=1)
		del_pais, exterior = self.comprada(), self.comprada(lumen)
		self.comprada(juana, dte_tipo_dte=None)
		self.compra(self.clavo, ("Asesoría sin tipo", 1, 100)).insert()  # un borrador
		self.assertEqual(self.faltan(), {del_pais.name: reglas.SIN_DOCUMENTO, exterior.name: reglas.SIN_PDF})
		recibidos.recibir_pdf(exterior.name, "factura.pdf", PDF)
		recibidos.recibir(EMPRESA, "compra.json", con_firma(dte()), del_pais.name)
		self.assertEqual(self.faltan(), {del_pais.name: reglas.SIN_PDF_DEL_DTE})
		recibidos.recibir(EMPRESA, f"{CODIGO}.pdf", PDF)
		self.assertEqual(self.faltan(), {})
		# Un DTE invalidado ya no respalda la compra.
		recibidos.recibir(EMPRESA, "evento.json", con_firma(invalidacion()))
		self.assertEqual(self.faltan(), {del_pais.name: reglas.SIN_DOCUMENTO})

	def test_lo_comprado_antes_de_activar_el_emisor_no_falta(self):
		self.comprada()
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo_desde", add_months(ahora_sv(), 1))
		self.assertEqual(self.faltan(), {})

	def test_inicio_dice_cuantos_faltan(self):
		inv = self.comprada()
		self.assertEqual(conciliacion.cierre(EMPRESA)["recibidos"], ("Completos", "green"))
		mes_pasado = add_months(get_first_day(ahora_sv().date()), -1)
		frappe.db.set_value("Purchase Invoice", inv.name, "posting_date", mes_pasado)
		cierre = conciliacion.cierre(EMPRESA)
		self.assertEqual((cierre["recibidos"], cierre["texto"]), (("Falta 1", "orange"), "Completa"))

	def consignacion(self, *periodo):
		filas, _ = resumen_periodo.con_sello(self.periodo(*(periodo or ENERO)))
		return [
			(f["documento"], f["cantidad"], float(f["total"])) for f in filas if f["nivel"] and f.get("total")
		]

	def ventas_sin_cle(self, *ventas):
		return conciliacion.FALTA_RECIBIDO[SI](list(ventas))

	def test_lo_liquidado_es_lo_del_cle_y_mientras_falta_lo_de_la_factura(self):
		venta = self.liquidada()
		self.assertEqual(self.consignacion(), [(montos.SIN_CLE, 1, 226)])
		self.assertEqual(self.ventas_sin_cle(venta), {venta: reglas.SIN_CLE})
		cle = self.cle(fecEmi="2027-02-03")
		# El mes es el del comprobante, no el de la factura.
		self.assertEqual(self.consignacion(), [])
		self.assertEqual(self.consignacion("2027-02-01", "2027-02-28"), [(montos.CLE_RECIBIDO, 1, 203.4)])
		self.assertEqual(self.ventas_sin_cle(venta), {})
		frappe.db.set_value("Documento Recibido", cle, "estado", "Invalidado")
		self.assertEqual(self.consignacion(), [(montos.SIN_CLE, 1, 226)])

	def test_un_cle_sin_sello_no_cuenta(self):
		venta = self.liquidada()
		cle = self.cle()
		frappe.db.set_value("Documento Recibido", cle, "estado", "Sin sello")
		self.assertEqual(self.consignacion(), [(montos.SIN_CLE, 1, 226)])
		self.assertEqual(self.ventas_sin_cle(venta), {venta: reglas.SIN_CLE})

	def test_un_cle_de_dos_facturas_cuenta_una_vez(self):
		self.liquidada()
		self.liquidada()
		self.cle()
		self.assertEqual(self.consignacion(), [(montos.CLE_RECIBIDO, 1, 203.4)])

	def test_un_dte_sin_sello_se_atiende(self):
		json_ = con_firma(dte(selloRecibido=None))
		nombre = recibidos.recibir(EMPRESA, "compra.json", json_)["documento"]
		(asunto,) = [a for a in pendientes.asuntos(EMPRESA) if a.tipo == "Documento Recibido"]
		self.assertEqual((asunto.nombre, asunto.vence), (nombre, None))
		recibidos.recibir(EMPRESA, "compra.json", con_firma(dte()))
		self.assertFalse([a for a in pendientes.asuntos(EMPRESA) if a.tipo == "Documento Recibido"])
