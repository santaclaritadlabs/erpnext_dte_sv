"""ESP-013: la nota de remisión desde la entrega, su invalidación y su contingencia. El MH se simula: ninguna prueba sale
a la red."""

import io
import json

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_delivery_note
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice, make_sales_return
from frappe.utils import add_to_date, getdate
from pypdf import PdfReader

from erpnext_dte_sv import (
	archivos,
	conexion,
	contingencia,
	emision,
	entrega,
	impresion,
	invalidacion,
	invalidacion_envio,
	regularizacion,
)
from erpnext_dte_sv.eventos import valores_propuestos
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import CLIENTE, DN, EMPRESA, SOLICITUD, PruebaRemision


def estado(dte):
	return frappe.db.get_value("DTE", dte, "estado")


class TestRemision(PruebaRemision):
	def test_la_que_se_registra_otra_vez_se_une_a_su_dte(self):
		with mh():
			dn = self.validar(self.entrega())
			emision.emitir(dn.dte)
		self.registrar_otra_vez(dn)

	def test_de_la_entrega_al_sello(self):
		with mh() as simulador:
			dn = self.entrega()
			dn.update({"transporter_name": "Transportes Izalco", "vehicle_no": "C 123-456"})
			dn = self.validar(dn)
			self.assertEqual((dn.dte_tipo_dte, dn.dte_titulo_bienes), ("04", "02"))
			emision.emitir(dn.dte)
			enviado = simulador.recibidos[0]
			self.assertEqual((enviado["tipoDte"], enviado["version"]), ("04", 4))
			entrega.generar_y_entregar(dn.dte)
		dte = frappe.get_doc("DTE", dn.dte)
		self.assertEqual((dte.estado, dte.total_pagar, dte.documento_tipo), ("Procesado", 406.80, DN))
		self.assertTrue(dte.titulo.startswith("NRE · DTE-04-M001P001-"))
		d = self.json_de(dn)
		self.assertEqual((d["receptor"]["bienTitulo"], d["receptor"]["direccion"]["distrito"]), ("02", "02"))
		self.assertEqual([f["etiqueta"] for f in d["apendice"]], ["Transportista", "Placa"])
		self.assertEqual(d["resumen"]["montoTotalOperacion"], dn.grand_total)
		hojas = PdfReader(io.BytesIO(archivos.leer(dte.name, f"{dte.name}.pdf"))).pages
		self.assertEqual(len(hojas), 1)  # el reparto en hojas mide con las letras ya cargadas
		self.assertTrue(dte.correo_cola)
		self.assertEqual(dte.fecha_evento_hasta, getdate(dte.fecha_emision))  # en días hábiles
		self.assertError("DTE-ORIGEN-02: Esta entrega tiene un DTE con sello", dn.cancel)

	def test_sin_precios_y_sin_impuestos_sale_en_cero(self):
		dn = self.entrega()
		dn.items[0].update({"rate": 0, "price_list_rate": 0})  # la utilidad de ERPNext cambia un 0 por 100
		dn.update({"taxes": [], "taxes_and_charges": None, "dte_titulo_bienes": "05"})
		dn.shipping_address_name = None
		with mh():
			dn = self.validar(dn)
			emision.emitir(dn.dte)
		d = self.json_de(dn)
		self.assertEqual((d["resumen"]["montoTotalOperacion"], d["resumen"]["tributos"]), (0, None))
		self.assertEqual((d["receptor"]["bienTitulo"], d["receptor"]["direccion"]), ("05", None))

	def test_con_precios_y_sin_iva_no_se_valida(self):
		frappe.db.set_value(
			"Customer", CLIENTE, "customer_primary_address", self.direccion.name
		)  # en El Salvador
		self.addCleanup(frappe.db.set_value, "Customer", CLIENTE, "customer_primary_address", None)
		dn = self.entrega()
		dn.taxes = []
		self.assertIn("El documento no tiene la fila de IVA 13 %", self.error_al_validar(dn))

	def test_falta_un_dato_del_cliente(self):
		frappe.db.set_value("Customer", CLIENTE, "dte_actividad_economica", None)
		self.assertIn(
			f"DTE-NRE-01: Para emitir la nota de remisión de una entrega a {CLIENTE} falta su actividad económica.",
			self.error_al_validar(self.entrega()),
		)

	def test_las_que_no_dan_una_nota(self):
		"""Una devolución, la entrega que el conector hace por un reemplazo y la de un cliente que es la misma empresa."""
		with mh():
			dn = self.sellada()
		devolucion = self.validar(make_sales_return(dn.name))
		self.assertFalse(devolucion.dte or devolucion.dte_tipo_dte)
		propia = self.entrega()
		propia.dte_entrega_de_reemplazo_de = "SINV-DE-OTRO"  # por la API no se salta la nota
		propia.run_method("before_validate")
		self.assertFalse(propia.dte_entrega_de_reemplazo_de)
		self.assertTrue(self.propuestos()["aplica"])
		self.assertFalse(self.propuestos(dte_entrega_de_reemplazo_de="SINV-1")["aplica"])
		interno = {"is_internal_customer": 1, "represents_company": EMPRESA}
		frappe.db.set_value("Customer", CLIENTE, interno)
		self.assertFalse(self.propuestos()["aplica"])
		frappe.db.set_value("Customer", CLIENTE, "represents_company", "_Test Company 1")
		self.assertTrue(self.propuestos()["aplica"])
		frappe.db.set_value("Customer", CLIENTE, {"is_internal_customer": 0, "represents_company": None})

	def propuestos(self, **kw):
		return valores_propuestos(
			DN, EMPRESA, customer=CLIENTE, posting_date="2026-12-23", documento=json.dumps(kw)
		)

	def test_lo_que_propone_el_formulario(self):
		v = self.propuestos()
		self.assertEqual((v["dte_tipo_dte"], v["habilitados"], v["tipo_fijo"]), ("04", ["04"], True))
		self.assertEqual((v["dte_titulo_bienes"], v["con_mandantes"]), ("02", False))
		factura = valores_propuestos("Sales Invoice", EMPRESA, customer=CLIENTE, posting_date="2026-12-23")
		self.assertNotIn("04", factura["habilitados"])

	def test_despues_de_una_factura_con_retencion(self):
		"""ERPNext copia los impuestos de la factura; la retención no es de la entrega."""
		self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		with mh():
			si = self.validar(self.borrador(currency="USD"))
			self.assertEqual(len(si.taxes), 2)
			emision.emitir(si.dte)
			dn = make_delivery_note(si.name)
			dn.shipping_address_name = self.direccion.name
			dn = self.validar(dn)
			emision.emitir(dn.dte)
		self.assertEqual((len(dn.taxes), dn.grand_total), (1, 226))
		self.assertEqual(self.json_de(dn)["resumen"]["montoTotalOperacion"], 226)

	def test_en_contingencia(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			dn = self.validar(self.entrega())
			self.caer(falso, dn)
			self.assertEqual(estado(dn.dte), "Contingencia")
			nombre = frappe.db.get_value("DTE", dn.dte, "contingencia")
			falso.caido = False
			contingencia.revisar()
			for _ in range(3):
				regularizacion.regularizar(nombre)
				frappe.db.set_value(
					"Lote DTE", {"contingencia": nombre}, "proxima_consulta", add_to_date(None, minutes=-1)
				)
				frappe.db.commit()
		self.assertEqual(estado(dn.dte), "Procesado")

	def test_formato_del_mh(self):
		texto = json.dumps(impresion.valores(EMPRESA), ensure_ascii=False, default=str)
		for valor in (
			"fe-nr-v4.json",
			"Bienes remitidos a título de",
			"Una nota por entrega y por transferencia.",
			"nota de entrega",
		):
			self.assertIn(valor, texto)


class TestInvalidarRemision(PruebaRemision):
	def test_motivo_2_cancela_la_entrega(self):
		with mh(sin_esperas=True) as simulador:
			dn = self.sellada()
			cuadro = invalidacion.datos_del_cuadro(dn.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["2"])
			self.assertEqual(invalidacion.facturas_de_reemplazo(dn.dte), [])
			self.assertIn(f"la entrega {dn.name} se cancela", cuadro["confirmacion"])
			with self.assertRaises(frappe.ValidationError):
				invalidacion.invalidar(dn.dte, json.dumps({**SOLICITUD, "motivo": "1"}))
			r = invalidacion.invalidar(dn.dte, json.dumps(SOLICITUD))
			frappe.db.commit()
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(archivos.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(evento["documento"]["tipoDte"], "04")
		self.assertEqual(evento["identificacion"]["fecEmi"], str(dn.posting_date))
		dn.reload()
		self.assertEqual((dn.docstatus, dn.dte_estado), (2, "Invalidado"))

	def test_facturada_o_devuelta_no_se_invalida(self):
		with mh(sin_esperas=True):
			dn = self.sellada()
			si = make_sales_invoice(dn.name)
			si.customer_address = self.direccion.name
			si.due_date = add_to_date(si.posting_date, days=30)
			si = self.validar(si)
			por_que_no = invalidacion.de_la_factura(DN, dn.name, dn.dte)["por_que_no"]
			self.assertIn("primero cancela el documento que usa esta entrega", por_que_no)
			self.assertIn(si.name, por_que_no)
			otra = self.sellada()
			devolucion = self.validar(make_sales_return(otra.name))
			self.assertIn(
				f"Esta entrega tiene la devolución {devolucion.name}: primero cancélala.",
				invalidacion.de_la_factura(DN, otra.name, otra.dte)["por_que_no"],
			)
