"""«Resumen del período» (ESP-017): los montos que quedan en el registro al firmar, en qué mes cuenta cada cosa y quién lo ve."""

import datetime
from unittest.mock import patch

import frappe

from erpnext_dte_sv import emision, resumen_periodo
from erpnext_dte_sv.dte_sv.report.resumen_del_periodo import resumen_del_periodo
from erpnext_dte_sv.patches import montos_del_dte
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.registro import INVALIDACION
from erpnext_dte_sv.reglas import montos
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, EMPRESA_2, PruebaCreditoFiscal, administrador_dte, como

DICIEMBRE, ENERO = datetime.date(2026, 12, 28), datetime.date(2027, 1, 8)


class TestResumenDelPeriodo(PruebaCreditoFiscal):
	def sellado(self, fecha=ENERO, *, credito_fiscal=False, **kw):
		"""Un DTE con sello, llevado a esa fecha."""
		with mh():
			si = self.validar(self.borrador()) if credito_fiscal else self.validada()
			emision.emitir(si.dte)
		frappe.db.set_value("DTE", si.dte, {"fecha_emision": fecha, "fecha_procesamiento": fecha, **kw})
		frappe.db.commit()
		return si.dte

	def invalidar(self, dte, fecha):
		frappe.db.set_value("DTE", dte, "estado", "Invalidado")
		evento = frappe.copy_doc(frappe.get_doc("DTE", dte))
		evento.update(
			{
				"codigo_generacion": frappe.generate_hash(length=36).upper(),
				"clase": INVALIDACION,
				"estado": "Procesado",
				"tipo_dte": None,
				"documento": dte,
				"documento_tipo": "DTE",
				"dte_invalidado": dte,
				"fecha_emision": fecha,
				"archivos": [],
				**dict.fromkeys(montos.CAMPOS, 0),
			}
		)
		with patch.dict(frappe.flags, {"dte_conector": True}):
			evento.insert()
		frappe.db.commit()
		return evento.name

	def reporte(self, desde="2027-01-01", hasta="2027-01-31", **kw):
		return resumen_del_periodo.execute({"empresa": EMPRESA, "desde": desde, "hasta": hasta, **kw})

	def filas(self, *args, **kw):
		return [(f["documento"], f.get("cantidad"), f.get("total")) for f in self.reporte(*args, **kw)[1]]

	def abre(self, fila):
		"""Los DTE que muestra la lista al pulsar el número de esa fila."""
		return frappe.get_all("DTE", filters=fila["filtros"], pluck="name")

	def test_los_montos_salen_del_documento_firmado_y_la_migracion_da_lo_mismo(self):
		campos = ["name", *montos.CAMPOS]
		dtes = [self.sellado(), self.sellado(credito_fiscal=True)]
		al_firmar = [frappe.db.get_value("DTE", d, campos, as_dict=True) for d in dtes]
		self.assertEqual((al_firmar[1].monto_gravado, al_firmar[1].monto_iva), (200, 26))
		self.assertGreater(al_firmar[0].monto_iva, 0)
		for d in dtes:
			frappe.db.set_value("DTE", d, dict.fromkeys(montos.CAMPOS, 0))
		montos_del_dte.execute()
		self.assertEqual([frappe.db.get_value("DTE", d, campos, as_dict=True) for d in dtes], al_firmar)

	def test_cada_invalidacion_resta_en_la_fecha_de_su_evento(self):
		factura, credito = self.sellado(DICIEMBRE), self.sellado(DICIEMBRE, credito_fiscal=True)
		evento = self.invalidar(factura, ENERO)
		self.invalidar(credito, DICIEMBRE)
		total = frappe.db.get_value("DTE", factura, "total_pagar")
		self.assertEqual(
			self.filas("2026-12-01", "2026-12-31"),
			[
				("Ventas a contribuyentes", None, None),
				("Comprobantes de crédito fiscal", 1, 226),
				("Invalidados", 1, -226),
				("Total", None, 0),
				("Ventas a consumidor final", None, None),
				("Facturas", 1, total),
			],
		)
		(_, linea) = self.reporte()[1]
		self.assertEqual((linea["documento"], linea["total"]), ("Invalidado, generado el 28/12/2026", -total))
		self.assertEqual(self.abre(linea), [evento])
		self.assertEqual([c["value"] for c in self.reporte()[4]], [0, -total, linea["monto_iva"], 0])

	def test_lo_que_el_mh_sella_despues_y_lo_que_no_tiene_sello(self):
		tarde = self.sellado(DICIEMBRE, fecha_procesamiento="2027-01-01 00:10:00")
		sin_sello = self.sellado(DICIEMBRE, estado="Contingencia")
		filas = {f["documento"]: f for f in self.reporte("2026-12-01", "2026-12-31")[1]}
		self.assertEqual(filas["Facturas"]["cantidad"], 1)
		self.assertEqual(self.abre(filas["Facturas"]), [tarde])
		self.assertEqual(self.abre(filas[montos.DESPUES_DEL_CIERRE]), [tarde])
		self.assertEqual(self.abre(filas[montos.SIN_SELLO]), [sin_sello])
		self.assertNotIn(
			montos.DESPUES_DEL_CIERRE, [f["documento"] for f in self.reporte("2026-12-01", "2027-01-31")[1]]
		)

	def test_invalidado_fuera_del_conector_y_venta_de_un_tercero(self):
		self.sellado(estado="Invalidado", invalidado_fuera=1)
		self.sellado(mandante="_Test Customer")
		filas = self.filas()
		self.assertEqual([f[:2] for f in filas[1:3]], [("Facturas", 1), ("Invalidados", 1)])
		self.assertEqual(filas[3][2], 0)
		self.assertEqual(
			[f[:2] for f in filas[4:]], [("Ventas por cuenta de terceros", None), ("Facturas", 1)]
		)

	def test_la_venta_que_liquido_un_consignatario(self):
		"""No lleva DTE: sus montos son los de la factura de ERPNext, y solo en el ambiente en uso."""
		si = self.validada()
		frappe.db.set_value("Sales Invoice", si.name, {"dte_operacion": LIQUIDADA, "posting_date": ENERO})
		# El DTE Pendiente de la prueba sale del mes del reporte.
		frappe.db.set_value("DTE", si.dte, "fecha_emision", DICIEMBRE)
		self.assertEqual(
			self.filas(),
			[
				("Ventas en consignación liquidadas", None, None),
				(montos.SIN_CLE, 1, si.base_grand_total),
			],
		)

	def test_cantidades_por_estado_y_por_ambiente(self):
		self.sellado()
		self.sellado(estado="Rechazado")
		self.sellado(ambiente="Producción")
		(fila,) = self.reporte(vista="Cantidades")[1]
		self.assertEqual((fila["Procesado"], fila["Rechazado"], fila["total"]), (1, 1, 2))
		# Un emisor que volvió a Pruebas todavía ve sus meses de Producción.
		(de_produccion,) = self.reporte(vista="Cantidades", ambiente="Producción")[1]
		self.assertEqual(de_produccion["total"], 1)
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		self.addCleanup(frappe.db.set_value, "Emisor DTE", EMPRESA, "ambiente", "Pruebas")
		self.assertEqual(self.reporte(vista="Cantidades")[1][0]["total"], 1)
		self.assertEqual(self.reporte(vista="Cantidades", ambiente="Pruebas")[1], [fila])

	def test_quien_lo_ve_y_hasta_doce_meses(self):
		with self.assertRaises(frappe.ValidationError) as cm:
			self.reporte("2026-01-01", "2027-01-01")
		self.assertIn("DTE-PANEL-02", str(cm.exception))
		correo = administrador_dte()
		frappe.get_doc("User", correo).add_roles("Administrador DTE")
		permiso = frappe.get_doc(
			{"doctype": "User Permission", "user": correo, "allow": "Company", "for_value": EMPRESA_2}
		).insert()
		self.addCleanup(permiso.delete)
		with como(correo), self.assertRaises(frappe.PermissionError):
			self.reporte()
		with como("Guest"), self.assertRaises(frappe.PermissionError):
			self.reporte()

	def test_las_consultas_no_dependen_de_cuantos_dte_hay(self):
		self.sellado()
		self._consultas()
		antes = self._consultas()
		self.sellado()
		self.sellado(credito_fiscal=True)
		self.assertEqual(self._consultas(), antes)

	def _consultas(self):
		original, cuantas = frappe.db.sql, []
		with patch.object(frappe.db, "sql", lambda *a, **kw: cuantas.append(a[0]) or original(*a, **kw)):
			resumen_periodo.con_sello(
				Periodo({"empresa": EMPRESA, "desde": "2027-01-01", "hasta": "2027-01-31"})
			)
		return len(cuantas)
