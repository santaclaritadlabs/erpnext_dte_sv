"""ESP-009: invalidar una factura con DTE sellado. El MH se simula: ninguna prueba sale a la red."""

import datetime
import json

import frappe
from frappe.utils import get_datetime

from erpnext_dte_sv import (
	bitacora,
	conexion,
	conservacion,
	contingencia,
	emision,
	entrega,
	impresion,
	invalidacion,
	invalidacion_envio,
	verificacion,
)
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura, avisos, como

SOLICITUD = {
	"motivo": "2",
	"descripcion": "El cliente desistió de la compra antes de la entrega",
	"solicita_nombre": "María López",
	"solicita_tipo": "13",
	"solicita_numero": "012345678",
	"realiza_nombre": "Ana Pérez",
	"realiza_tipo": "13",
	"realiza_numero": "023456789",
}


def usuario_contable(correo="contable.dte@example.com", roles=("Administrador DTE", "Accounts Manager")):
	"""Administrador DTE que además puede cancelar facturas (Accounts Manager), como lo pide ESP-009."""
	if not frappe.db.exists("User", correo):
		frappe.get_doc(
			{"doctype": "User", "email": correo, "first_name": "Contable", "send_welcome_email": 0}
		).insert()
	usuario = frappe.get_doc("User", correo)
	usuario.set("roles", [{"role": r} for r in roles])
	usuario.save()
	return correo


class TestInvalidacion(PruebaFactura):
	def sellada(self, simulador, **kw):
		si = self.validada(**kw)
		emision.emitir(si.dte)
		si.reload()
		self.assertEqual(si.dte_estado, "Procesado")
		return si

	def pedir(self, si, **cambios):
		r = invalidacion.invalidar(si.dte, json.dumps({**SOLICITUD, **cambios}))
		frappe.db.commit()
		return r

	def test_motivo_2_de_punta_a_punta(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			dte = frappe.get_doc("DTE", si.dte)
			# Los plazos se fijan con el sello: tres meses desde la emisión y desde el sello.
			self.assertEqual(
				get_datetime(dte.invalidar_hasta).time(),
				ri.FIN_DEL_DIA,
				"«Invalidar hasta» vence a las 23:59:59",
			)
			self.assertEqual(dte.fecha_evento_hasta, ri.mas_meses(dte.fecha_emision, 3))
			seccion = invalidacion.de_la_factura("Sales Invoice", si.name)
			self.assertEqual((seccion["acciones"], seccion["por_que_no"]), (["invalidar"], None))

			r = self.pedir(si)
			codigo = r["evento"]
			self.assertIsNone(r["factura_reemplazo"])
			ev = frappe.get_doc("DTE", codigo)
			self.assertEqual(
				(ev.clase, ev.estado, ev.dte_invalidado), ("Evento de Invalidación", "Pendiente", si.dte)
			)
			self.assertIn("erpnext_dte_sv.invalidacion_envio.transmitir", [a[0] for a, _ in simulador.cola])
			# Una sola invalidación en curso por DTE.
			with self.assertRaises(frappe.ValidationError):
				self.pedir(si)

			invalidacion_envio.transmitir(codigo)
			ev.reload()
			self.assertEqual(
				(ev.estado, ev.sello, ev.envios), ("Procesado", simulador.invalidaciones[codigo], 1)
			)
			enviado = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
			self.assertEqual(
				(simulador.ultima_invalidacion["idEnvio"], simulador.ultima_invalidacion["version"]), (1, 3)
			)
			self.assertEqual(enviado["documento"]["codigoGeneracion"], si.dte)
			self.assertIsNone(enviado["documento"]["codigoGeneracionR"])
			self.assertEqual(enviado["motivo"]["nombreSolicita"], "María López")
			self.assertEqual(ri.problemas(enviado), [])
			self.assertEqual(
				frappe.db.get_value("DTE", si.dte, ["estado", "invalidado_por"]), ("Invalidado", codigo)
			)
			si.reload()
			self.assertEqual((si.docstatus, si.dte_estado), (2, "Invalidado"))

			entrega.generar_y_entregar(codigo)
		archivos = {a.nombre for a in frappe.get_doc("DTE", codigo).archivos}
		self.assertEqual(
			archivos, {f"{codigo}.jws", f"{codigo}-respuesta.json", f"{codigo}.json", f"{codigo}.pdf"}
		)
		self.assertTrue(conservacion.leer(codigo, f"{codigo}.pdf").startswith(b"%PDF"))
		cola = frappe.get_doc("Email Queue", frappe.db.get_value("DTE", codigo, "correo_cola"))
		self.assertIn(f"del DTE {dte.numero_control} de ", cola.message)  # asunto
		self.assertIn("ya no tiene validez", cola.message)
		# Quien invalidó por primera vez queda en «Responsables de invalidación».
		self.assertEqual(
			frappe.db.get_value(
				"Responsable de Invalidacion DTE", {"parent": EMPRESA, "usuario": "Administrator"}, "nombre"
			),
			"Ana Pérez",
		)
		tipos = frappe.get_all("Bitacora DTE", filters={"dte": codigo}, pluck="tipo", order_by="numero asc")
		self.assertEqual(
			tipos[:3], ["Invalidación solicitada", "Envío de invalidación", "Respuesta a la invalidación"]
		)
		self.assertIn("DTE invalidado", frappe.get_all("Bitacora DTE", filters={"dte": si.dte}, pluck="tipo"))
		self.assertEqual(verificacion.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})

	def test_el_ensayo_de_cancelacion_no_deja_nada_escrito(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
		asientos = frappe.db.count("GL Entry", {"voucher_no": si.name, "is_cancelled": 0})
		self.assertIsNone(invalidacion_envio.ensayar_cancelacion(si.dte, "Administrator"))
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")
		self.assertEqual(frappe.db.count("GL Entry", {"voucher_no": si.name, "is_cancelled": 0}), asientos)

	def test_sin_permiso_de_cancelar_no_hay_boton(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
		# Solo Administrador DTE, sin Accounts Manager: no puede cancelar la factura, así que no invalida.
		self.assertIn("Accounts Manager", invalidacion.por_que_no(si.dte, self.administrador))
		with como(self.administrador), self.assertRaises(frappe.ValidationError):
			invalidacion.datos_del_cuadro(si.dte)

	def test_erpnext_no_deja_cancelar_con_el_periodo_congelado(self):
		contable = usuario_contable()
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			with como(contable):
				self.assertIsNone(invalidacion.por_que_no(si.dte, contable))
				codigo = self.pedir(si)["evento"]
			# Algo cambió en ERPNext mientras esperaba: el tercer ensayo, al enviar, lo detiene.
			frappe.db.set_value("Company", EMPRESA, "accounts_frozen_till_date", frappe.utils.today())
			frappe.db.commit()
			try:
				error = invalidacion_envio.ensayar_cancelacion(si.dte, contable) or ""
				self.assertIn("not authorized to add or update entries before", error)
				self.assertIn("Accounts Frozen Till Date", ri.por_que_no_cancela(error))
				invalidacion_envio.transmitir(codigo)
				ev = frappe.db.get_value("DTE", codigo, ["estado", "motivo_espera"], as_dict=True)
				self.assertEqual((ev.estado, ev.motivo_espera), ("Pendiente", ri.ESPERA_CANCELAR))
				self.assertNotIn(codigo, simulador.invalidaciones)
				self.assertIn(contable, avisos("DTE-INV-07"))
			finally:
				frappe.db.set_value("Company", EMPRESA, "accounts_frozen_till_date", None)
				frappe.db.commit()
			invalidacion_envio.transmitir(codigo)
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Procesado")
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)

	def test_motivo_1_crea_el_reemplazo_y_espera_su_sello(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
			codigo, b = r["evento"], r["factura_reemplazo"]
			self.assertEqual(
				frappe.db.get_value("Sales Invoice", b, ["docstatus", "dte_reemplaza_a"]), (0, si.name)
			)
			invalidacion_envio.transmitir(codigo)
			self.assertEqual(frappe.db.get_value("DTE", codigo, "motivo_espera"), ri.ESPERA_REEMPLAZO)
			self.assertNotIn(codigo, simulador.invalidaciones)

			factura_b = frappe.get_doc("Sales Invoice", b)
			factura_b.submit()
			frappe.db.commit()
			factura_b.reload()
			invalidacion_envio.transmitir(codigo)
			self.assertEqual(frappe.db.get_value("DTE", codigo, "motivo_espera"), ri.ESPERA_SELLO_REEMPLAZO)
			emision.emitir(factura_b.dte)
			invalidacion_envio.transmitir(codigo)
			enviado = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(enviado["documento"]["codigoGeneracionR"], factura_b.dte)
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Procesado")
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)

	def test_reemplazo_borrado_descarta_la_invalidacion(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="3", reemplazo_modo="crear")
			frappe.delete_doc("Sales Invoice", r["factura_reemplazo"])
			frappe.db.commit()
			invalidacion_envio.transmitir(r["evento"])
		self.assertEqual(frappe.db.get_value("DTE", r["evento"], "estado"), "Descartado")
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")
		self.assertIn(self.administrador, avisos("DTE-INV-10"))

	def test_elegir_una_factura_ya_emitida(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			b = self.sellada(simulador)
			lista = invalidacion.facturas_de_reemplazo(si.dte)
			self.assertEqual([f["value"] for f in lista], [b.name])
			codigo = self.pedir(si, motivo="1", reemplazo_modo="elegir", reemplazo=b.name)["evento"]
			self.assertEqual(frappe.db.get_value("Sales Invoice", b.name, "dte_reemplaza_a"), si.name)
			# Ya reemplaza a otra: no aparece más en la lista ni se puede elegir otra vez.
			self.assertEqual(invalidacion.facturas_de_reemplazo(b.dte), [])
			invalidacion_envio.transmitir(codigo)
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Procesado")

	def test_rechazo_se_corrige_con_el_mismo_codigo(self):
		simulador = SimuladorMH()
		simulador.rechazar_invalidacion = ("027", "DATO NO COINCIDE CON DTE")
		with mh(simulador, sin_esperas=True):
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			invalidacion_envio.transmitir(codigo)
			self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Rechazado")
			self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")
			self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 1)
			self.assertIn(self.administrador, avisos("DTE-INV-04"))

			invalidacion.corregir(codigo, json.dumps({**SOLICITUD, "descripcion": "Corregida"}))
			frappe.db.commit()
			invalidacion_envio.transmitir(codigo)
			enviado = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		self.assertEqual(enviado["identificacion"]["codigoGeneracion"], codigo)
		self.assertEqual(enviado["motivo"]["motivoAnulacion"], "Corregida")
		self.assertTrue(conservacion.existe(codigo, f"{codigo}-2.jws"))
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Procesado")

	def test_sin_respuesta_y_004_queda_procesado_sin_sello(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			simulador.perder.add(("invalidacion", codigo))
			invalidacion_envio.transmitir(codigo)
		ev = frappe.db.get_value("DTE", codigo, ["estado", "sello", "envios", "situacion"], as_dict=True)
		self.assertEqual((ev.estado, ev.sello, ev.envios), ("Procesado", None, 2))
		self.assertEqual(ev.situacion, ri.SIN_SELLO)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Invalidado")

	def test_015_invalidado_fuera_del_conector(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			simulador.invalidados.add(si.dte)
			codigo = self.pedir(si)["evento"]
			invalidacion_envio.transmitir(codigo)
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Descartado")
		dte = frappe.db.get_value("DTE", si.dte, ["estado", "invalidado_fuera", "factura_sin_cancelar"])
		self.assertEqual(tuple(dte), ("Invalidado", 1, 1))
		# El botón «Cancelar» de ERPNext vuelve a servir y al usarlo se limpia la marca.
		si.reload()
		si.cancel()
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "factura_sin_cancelar"), 0)

	def test_espera_la_contingencia_y_cuenta_24_horas_desde_su_fin(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			cont = contingencia.iniciar(EMPRESA, "Pruebas", bitacora.ahora_sv())
			codigo = self.pedir(si)["evento"]
			invalidacion_envio.transmitir(codigo)
			ev = frappe.db.get_value("DTE", codigo, ["motivo_espera", "contingencia_espera"], as_dict=True)
			self.assertEqual((ev.motivo_espera, ev.contingencia_espera), (ri.ESPERA_MH, cont))
			contingencia.terminar(cont)
			invalidacion_envio.transmitir(codigo)
		fin = get_datetime(frappe.db.get_value("Contingencia DTE", cont, "fin"))
		ev = frappe.db.get_value("DTE", codigo, ["estado", "transmitir_antes"], as_dict=True)
		self.assertEqual(
			(ev.estado, get_datetime(ev.transmitir_antes)), ("Procesado", fin + datetime.timedelta(hours=24))
		)

	def test_descartar_una_pendiente(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
		invalidacion.descartar(r["evento"])
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("DTE", r["evento"], "estado"), "Descartado")
		self.assertIsNone(frappe.db.get_value("Sales Invoice", r["factura_reemplazo"], "dte_reemplaza_a"))
		self.assertEqual(invalidacion.de_la_factura("Sales Invoice", si.name)["acciones"], ["invalidar"])

	def test_formato_del_mh_muestra_la_invalidacion(self):
		grupos = dict(impresion.valores(EMPRESA))
		filas = dict(grupos["Invalidación"])
		self.assertEqual(filas["Tipos de DTE que el conector invalida"], "01")
		self.assertIn("47721", filas["Plazos del tipo 01"])
		self.assertIn(ri.ESQUEMA, " ".join(n for n, _ in grupos["Archivos del MH que trae el conector"]))
		self.assertIn(ri.RUTA, json.dumps(impresion._servicios()))


class TestCodigoDelBloqueo(PruebaFactura):
	def test_el_codigo_del_bloqueo_viaja_como_valor(self):
		# R18: el texto guardado no trae el código; el código sale de su propio campo.
		frappe.db.set_value(
			"Emisor DTE",
			EMPRESA,
			{"bloqueo_pruebas": "Credenciales rechazadas por el MH.", "codigo_bloqueo_pruebas": "DTE-MH-01"},
		)
		with mh(), self.assertRaises(frappe.ValidationError) as cm:
			conexion.obtener_token(EMPRESA, "Pruebas")
		self.assertEqual(cm.exception.codigo, "DTE-MH-01")
		self.assertEqual(emision._codigo(cm.exception), "DTE-MH-01")
