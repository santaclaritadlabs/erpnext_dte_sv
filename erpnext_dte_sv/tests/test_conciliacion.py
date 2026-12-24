"""«Conciliación» (ESP-017): cada documento validado cae en su situación, las cifras cuadran y quien la abre ve solo lo que toca."""

import datetime

import frappe
from frappe.utils import add_days, add_to_date

from erpnext_dte_sv import conciliacion, correccion, emision
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.dte_sv.report.conciliacion import conciliacion as reporte
from erpnext_dte_sv.patches import activo_desde
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.reglas import conciliacion as reglas
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	DN,
	EMPRESA,
	PI,
	SI,
	SOLICITUD,
	PruebaCreditoFiscal,
	PruebaNoInscritos,
	PruebaRemision,
	administrador_dte,
	como,
)
from erpnext_dte_sv.tests.utils_caja import PruebaCaja, usuario


class Conciliada:
	"""Lee el reporte de los últimos días: las pruebas validan los documentos hoy."""

	def reporte(self, **kw):
		hoy = ahora_sv().date()
		return reporte.execute({"empresa": EMPRESA, "desde": add_days(hoy, -5), "hasta": hoy, **kw})

	def ver(self, **kw):
		return [(f["situacion"], f["documento"], f["motivo"]) for f in self.reporte(**kw)[1]]

	def cifras(self, **kw):
		return {c["label"]: c["value"] for c in self.reporte(**kw)[4]}

	def activar(self, valor):
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.activo, em.confirmar_cambio = valor, 1
		em.save()
		frappe.db.commit()

	def emitida(self, doc, rechazo=None):
		with mh() as simulador:
			if rechazo:
				simulador.rechazar_recepcion("020", rechazo)
			emision.emitir(doc.dte)
			frappe.db.commit()
		return doc


class TestConciliacion(Conciliada, PruebaCreditoFiscal):
	def test_cada_factura_en_su_situacion_y_las_cifras_suman(self):
		con_sello = self.emitida(self.validada())
		en_cola = self.validada()
		rechazada = self.emitida(self.validada(), "DATO INVALIDO")
		self.activar(0)
		sin_dte = self.validada()
		self.activar(1)
		vigente, invalidada = self.emitida(self.validada()), self.emitida(self.validada())
		frappe.db.set_value(SI, vigente.name, "docstatus", 2)
		frappe.db.set_value("DTE", invalidada.dte, "estado", "Invalidado")
		self.assertFalse(sin_dte.dte)
		self.assertEqual(
			self.ver(),
			[
				("Falta el DTE", sin_dte.name, "Emisor desactivado al validar"),
				("Rechazado", rechazada.name, frappe.db.get_value("DTE", rechazada.dte, "descripcion_msg")),
				("No coinciden", vigente.name, "Documento cancelado"),
				("No coinciden", invalidada.name, "DTE invalidado"),
				("En camino", en_cola.name, "En cola"),
			],
		)
		self.assertEqual(
			self.cifras(),
			{
				"DTE esperados": 4,
				"Con sello": 1,
				"En camino": 1,
				"Rechazados": 1,
				"No existen": 1,
				"No coinciden": 2,
			},
		)
		filas = {f["documento"]: f for f in self.reporte()[1]}
		self.assertEqual(filas[vigente.name]["abre"], ["DTE", vigente.dte])
		self.assertEqual(filas[sin_dte.name]["abre"], [SI, sin_dte.name])
		self.assertEqual(filas[sin_dte.name]["validado_por"], frappe.session.user)
		self.assertEqual(filas[sin_dte.name]["contraparte"], sin_dte.customer_name)
		self.assertNotIn(con_sello.name, filas)
		self.assertEqual(self.reporte(documento="Purchase Invoice")[1], [])

	def test_una_factura_puesta_en_la_base_de_datos_dice_que_nunca_se_intento(self):
		si = self.validada()
		frappe.db.delete("DTE", {"name": si.dte})
		self.assertEqual(self.ver(), [("Falta el DTE", si.name, "Nunca se intentó emitir")])

	def test_un_rechazo_que_se_corrige_ya_no_aparece(self):
		si = self.emitida(self.validada(), "DATO INVALIDO")
		si.reload()
		si.cancel()
		self.emitida(self.validar(frappe.copy_doc(si).update({"amended_from": si.name, "docstatus": 0})))
		self.assertEqual(self.ver(), [])
		self.assertEqual(self.cifras()["DTE esperados"], 1)

	def test_el_mes_es_el_del_documento_y_se_dice_si_el_dte_es_de_otra_fecha(self):
		si = self.validada()
		ayer = add_days(ahora_sv().date(), -1)
		frappe.db.set_value(SI, si.name, "posting_date", ayer)
		(fila,) = self.reporte(hasta=ayer)[1]
		self.assertEqual((fila["fecha"], fila["fecha_dte"]), (ayer, ahora_sv().date()))
		self.assertEqual(self.reporte(desde=add_days(ayer, 1))[1], [])

	def test_lo_validado_antes_de_activar_el_emisor_no_falta(self):
		self.activar(0)
		self.validada()
		self.activar(1)
		self.assertEqual(self.cifras()["No existen"], 1)
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo_desde", add_to_date(ahora_sv(), minutes=5))
		self.assertEqual(self.cifras()["No existen"], 0)
		self.assertEqual(self.ver(sin_dte=1), [])

	def test_activo_desde_se_pone_una_vez_y_la_migracion_lo_saca_de_la_bitacora(self):
		primera = frappe.db.get_value("Emisor DTE", EMPRESA, "activo_desde")
		self.assertTrue(primera)
		self.activar(0)
		self.activar(1)
		self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, "activo_desde"), primera)
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo_desde", None)
		activo_desde.execute()
		puesta = frappe.db.get_value("Emisor DTE", EMPRESA, "activo_desde")
		self.assertEqual(puesta, reglas.primera_activacion(conciliacion.historia(EMPRESA)))
		self.assertLess(abs(puesta - primera), datetime.timedelta(minutes=1))

	def test_un_dte_de_pruebas_no_vale_para_lo_validado_en_produccion(self):
		si = self.emitida(self.validada())
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		linea = {"documento": ["Emisor DTE", em.name], "cambios": {"ambiente": ["Pruebas", "Producción"]}}
		conciliacion_en_produccion = Periodo(
			{"empresa": EMPRESA, "desde": si.posting_date, "hasta": si.posting_date, "ambiente": "Producción"}
		)
		self.assertEqual(conciliacion.conciliar(conciliacion_en_produccion), ([], 0))
		frappe.get_doc(
			{
				"doctype": "Bitacora DTE",
				"cadena": EMPRESA,
				"tipo": "Cambio de configuración",
				"fecha": add_to_date(ahora_sv(), hours=-1),
				"numero": 99999,
				"detalle": frappe.as_json(linea),
			}
		).db_insert()
		((fila,), _) = conciliacion.conciliar(conciliacion_en_produccion)
		self.assertEqual((fila["situacion"], fila["motivo"]), (reglas.FALTA, reglas.SOLO_PRUEBAS))

	def test_lo_que_no_lleva_dte_dice_por_que_y_los_saldos_iniciales_se_cuentan_arriba(self):
		for campos in ({"is_opening": "Yes"}, {"is_consolidated": 1}, {"dte_operacion": LIQUIDADA}):
			si = self.validada()
			frappe.db.delete("DTE", {"name": si.dte})
			frappe.db.set_value(SI, si.name, campos)
		falta_el_cle = ("Falta el CLE", si.name, "Venta en consignación sin su comprobante de liquidación")
		self.assertEqual(self.ver(), [falta_el_cle])
		self.assertEqual(self.cifras()["Saldos iniciales, sin DTE"], 1)
		self.assertEqual(self.cifras()["DTE esperados"], 0)
		self.assertEqual(
			sorted(motivo for situacion, _, motivo in self.ver(sin_dte=1) if situacion == "No lleva DTE"),
			["Resumen del cierre de caja", "Saldo inicial", "Venta en consignación ya liquidada"],
		)

	def test_una_reemplazada_sin_su_dte_no_falta(self):
		vieja, nueva = self.validada(), self.emitida(self.validada())
		frappe.db.delete("DTE", {"name": vieja.dte})
		frappe.db.set_value(SI, nueva.name, "dte_reemplaza_a", vieja.name)
		self.assertEqual(self.ver(), [])
		self.assertEqual(self.ver(sin_dte=1), [("No lleva DTE", vieja.name, f"Reemplazada por {nueva.name}")])

	def test_cuantas_consultas_no_depende_de_cuantos_documentos(self):
		def consultas():
			original, cuantas = frappe.db.sql, []
			frappe.db.sql = lambda *a, **kw: cuantas.append(a[0]) or original(*a, **kw)
			try:
				self.reporte(sin_dte=1)
			finally:
				frappe.db.sql = original
			return len(cuantas)

		self.activar(0)
		self.validada()
		consultas()  # la primera llena la caché
		antes = consultas()
		for _ in range(3):
			self.validada()
		self.assertEqual(consultas(), antes)

	def test_quien_y_en_que_columnas(self):
		self.activar(0)
		self.validada()
		self.activar(1)
		with como(administrador_dte()):
			columnas = self.reporte(columnas="total,motivo,ya_no_existe")[0]
		visibles = [c["fieldname"] for c in columnas if not c.get("hidden")]
		self.assertEqual(visibles, ["total", "motivo", "accion"])
		usuario("contador.dte@example.com", ["Accounts User"])
		with como("contador.dte@example.com"):
			self.assertRaises(frappe.PermissionError, self.reporte)
			self.assertRaises(frappe.PermissionError, conciliacion.cierre, EMPRESA)

	def test_inicio_dice_como_va_el_mes_pasado(self):
		self.assertIsNone(conciliacion.cierre(EMPRESA))  # el emisor se activó este mes
		frappe.db.set_value("Emisor DTE", EMPRESA, "activo_desde", add_to_date(ahora_sv(), months=-3))
		self.assertEqual(conciliacion.cierre(EMPRESA)["texto"], "Completa")
		si = self.emitida(self.validada(), "DATO INVALIDO")
		frappe.db.set_value(SI, si.name, "posting_date", conciliacion.cierre(EMPRESA)["hasta"])
		self.assertEqual(conciliacion.cierre(EMPRESA)["texto"], "Falta 1 DTE")


class TestConciliacionDeCompras(Conciliada, PruebaNoInscritos):
	def test_una_compra_con_dos_dte_aparece_por_el_que_falla(self):
		pi = self.validar(self.compra())
		excluido, retencion = self.dtes(pi)
		self.emitida(frappe._dict(dte=excluido.name))
		self.emitida(frappe._dict(dte=retencion.name), "DATO INVALIDO")
		((_, documento, _),) = self.ver()
		self.assertEqual(documento, pi.name)
		self.assertEqual(self.reporte()[1][0]["tipo_dte"], "Comprobante de retención electrónico")
		self.assertEqual(self.cifras()["DTE esperados"], 2)

	def test_de_una_compra_con_dos_dte_se_esperan_los_dos_aunque_solo_exista_uno(self):
		"""Falta el que no está en el registro, sea el primero o el segundo."""
		for posicion, tipo in enumerate(("Factura de sujeto excluido", "Comprobante de retención")):
			pi = self.validar(self.compra())
			dtes = self.dtes(pi)
			for dte in dtes:
				self.emitida(frappe._dict(dte=dte.name))
			frappe.db.delete("DTE", {"name": dtes[posicion].name})
			((_, documento, motivo),) = self.ver()
			self.assertEqual((documento, motivo), (pi.name, "Nunca se intentó emitir"))
			self.assertIn(tipo, self.reporte()[1][0]["tipo_dte"])
			self.assertEqual(self.cifras()["DTE esperados"], 2)
			frappe.db.delete("DTE", {"documento": pi.name})
			frappe.db.set_value("Purchase Invoice", pi.name, "docstatus", 0)

	def test_sin_emisor_activo_faltan_los_dos_y_la_de_otro_proveedor_no_lleva(self):
		self.activar(0)
		pi = self.validar(self.compra())
		self.assertEqual([d for _, d, _ in self.ver()], [pi.name, pi.name])
		self.proveedor.reload()
		self.proveedor.update({"dte_sujeto_excluido": 0}).save()
		falta = ("Sin documento", pi.name, "El proveedor no lo ha entregado")
		self.assertEqual(self.ver(), [falta])
		no_lleva = ("No lleva DTE", pi.name, "El documento es del proveedor")
		self.assertEqual(self.ver(sin_dte=1), [falta, no_lleva])


class TestConciliacionDeEntregas(Conciliada, PruebaRemision):
	def test_de_una_entrega_corregida_vale_la_nota_vigente(self):
		with mh(sin_esperas=True):
			dn = self.sellada()
			cuadro = correccion.datos_del_cuadro(dn.dte)
			lineas = [{"fila": l["fila"], "ahora": 38} for l in cuadro["lineas"]]
			correccion.corregir(dn.dte, frappe.as_json({**SOLICITUD, **cuadro["valores"], "lineas": lineas}))
			frappe.db.commit()
		self.assertGreater(frappe.db.count("DTE", {"documento": dn.name}), 1)
		self.assertEqual(self.cifras()["DTE esperados"], 1)
		self.assertNotIn("No coinciden", self.cifras())

	def test_una_transferencia_sin_nota_y_una_entrega_sin_dte(self):
		self.activar(0)
		dn = self.validar(self.entrega())
		self.assertEqual(self.ver(), [("Falta el DTE", dn.name, "Emisor desactivado al validar")])
		self.assertEqual({f["doctype"] for f in self.reporte(sin_dte=1)[1]}, {DN})


class CasosDeCaja(Conciliada):
	def test_una_venta_de_caja_corregida_cuenta_una_vez(self):
		venta = self.rechazada_y_cerrada()
		self.assertEqual([(s, d) for s, d, _ in self.ver()], [("Rechazado", venta.name)])
		nueva = self.corregir(venta)
		self.assertEqual(self.ver(), [("En camino", nueva.name, "En cola")])
		self.assertEqual(self.cifras()["DTE esperados"], 1)
		motivos = {d: m for s, d, m in self.ver(sin_dte=1) if s == "No lleva DTE"}
		self.assertEqual(motivos[venta.name], f"Corregida por {nueva.name}")
		self.assertEqual(motivos[self.devolucion_de(venta).name], "Devuelve una venta que el MH no aceptó")


class TestConciliacionDeCajaConFactura(CasosDeCaja, PruebaCaja):
	modo = SI


class TestConciliacionDeCajaConFacturaDePuntoDeVenta(CasosDeCaja, PruebaCaja):
	modo = PI

	def test_el_resumen_del_cierre_no_lleva_dte(self):
		self.vender()
		self.cerrar(self.turno)
		resumen = frappe.db.get_value(SI, {"is_consolidated": 1, "docstatus": 1})
		self.assertIn(("No lleva DTE", resumen, "Resumen del cierre de caja"), self.ver(sin_dte=1))
