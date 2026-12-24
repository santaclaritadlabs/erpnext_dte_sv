"""ESP-009: invalidar una factura con DTE sellado. El MH se simula: ninguna prueba sale a la red."""

import datetime
import json
import quopri
from unittest.mock import patch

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
	invalidacion_base,
	invalidacion_envio,
	invalidacion_revision,
	verificacion,
)
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	SOLICITUD,
	PruebaFactura,
	avisos,
	como,
	factura,
	punto_de_venta,
)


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


class TrabajoMuerto(BaseException):
	"""El trabajador se detiene (reinicio, tiempo agotado) en medio del trabajo."""


def muere_despues_de_enviar():
	"""llamar_mh que envía de verdad y después mata el trabajo, sin guardar la respuesta."""
	real = conexion.llamar_mh

	def llamar(*args, **kw):
		real(*args, **kw)
		raise TrabajoMuerto

	return patch.object(conexion, "llamar_mh", llamar)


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
			seccion = invalidacion.de_la_factura("Sales Invoice", si.name, si.dte)
			self.assertEqual((seccion["acciones"], seccion["por_que_no"]), (["invalidar"], None))

			r = self.pedir(si)
			codigo = r["evento"]
			self.assertIsNone(r["borrador"])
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
			self.assertEqual(rei.problemas(enviado), [])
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
		self.assertIsNone(invalidacion_base.ensayar_cancelacion(si.dte, "Administrator"))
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
				error = invalidacion_base.ensayar_cancelacion(si.dte, contable) or ""
				self.assertIn("not authorized to add or update entries before", error)
				self.assertIn(
					"Cuentas congeladas hasta la fecha", ri.por_que_no_cancela(error, "Sales Invoice")
				)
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
			codigo, b = r["evento"], r["borrador"]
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

	def test_el_borrador_de_reemplazo_conserva_el_punto_de_venta(self):
		"""Con dos activos y sin uno asignado a la persona, no hay cuál proponer."""
		otro = punto_de_venta(self.est, "P002").name
		si = factura()
		si.dte_establecimiento, si.dte_punto_venta = self.est.name, otro
		with mh(sin_esperas=True):
			self.validar(si)
			emision.emitir(si.dte)
			solicitud = {"motivo": "1", "reemplazo_modo": "crear"}
			r = self.pedir(si, **solicitud)
			campos = ["dte_establecimiento", "dte_punto_venta"]
			copiados = frappe.db.get_value("Sales Invoice", r["borrador"], campos)
			self.assertEqual(copiados, (self.est.name, otro))
			invalidacion.descartar(r["evento"])
			frappe.db.set_value("Punto de Venta DTE", otro, "activo", 0)
			r = self.pedir(si, **solicitud)
		# El otro ya no emite: se propone el único activo.
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", r["borrador"], "dte_punto_venta"), self.pdv.name
		)

	def test_reemplazo_borrado_descarta_la_invalidacion(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="3", reemplazo_modo="crear")
			frappe.delete_doc("Sales Invoice", r["borrador"])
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
			self.assertEqual([(f["value"], f["cliente"]) for f in lista], [(b.name, b.customer_name)])
			self.assertIn(f"{b.name} · {b.customer_name} · ", lista[0]["label"])
			codigo = self.pedir(si, motivo="1", reemplazo_modo="elegir", reemplazo=b.name)["evento"]
			self.assertEqual(frappe.db.get_value("Sales Invoice", b.name, "dte_reemplaza_a"), si.name)
			# Ya reemplaza a otra: no aparece más en la lista ni se puede elegir otra vez.
			self.assertEqual(invalidacion.facturas_de_reemplazo(b.dte), [])
			invalidacion_envio.transmitir(codigo)
			self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Procesado")
			numero_b = frappe.db.get_value("DTE", b.dte, "numero_control")
			# Sin el PDF del evento todavía no se imprime ni se reenvía.
			self.assertEqual(entrega.acciones_del_dte(codigo), [])
			self.assertEqual(invalidacion.de_la_factura(si.doctype, si.name, si.dte)["acciones"], [])
			entrega.generar_y_entregar(codigo)
			self.assertEqual(
				entrega.acciones_del_dte(codigo), ["imprimir_invalidacion", "reenviar_invalidacion"]
			)
			self.assertIn(numero_b, self.correo(codigo))
			# Si la factura de reemplazo es de otro cliente de ERPNext, el correo no la menciona.
			frappe.db.set_value("Sales Invoice", b.name, "customer", "_Test Customer 1")
			frappe.db.commit()
			entrega.reenviar(codigo)
		self.assertNotIn(numero_b, self.correo(codigo))

	def test_el_json_alterado_de_una_invalidacion_no_se_entrega(self):
		simulador = SimuladorMH()
		with mh(simulador, sin_esperas=True):
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			invalidacion_envio.transmitir(codigo)
		archivo = f"{codigo}.json"
		fila = frappe.db.get_value(
			"DTE Archivo", {"parent": codigo, "nombre": archivo}, ["name", "archivo", "sha256"], as_dict=True
		)
		self.assertEqual(conservacion.hash_en_bitacora(codigo, archivo), fila.sha256)
		self.assertTrue(conservacion.entregar(codigo, archivo))
		# Aunque alguien cambie también el hash guardado junto al archivo.
		with open(frappe.get_doc("File", {"file_url": fila.archivo}).get_full_path(), "wb") as f:
			f.write(b"{}")
		frappe.db.set_value("DTE Archivo", fila.name, "sha256", conservacion.sha256(b"{}"))
		with self.assertRaisesRegex(frappe.ValidationError, "DTE-ARCH-03"):
			conservacion.entregar(codigo, archivo)

	def correo(self, codigo):
		cola = frappe.get_doc("Email Queue", frappe.db.get_value("DTE", codigo, "correo_cola"))
		return quopri.decodestring(cola.message.encode()).decode("utf-8", "replace")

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
		with como(usuario_contable()), patch.object(frappe, "msgprint") as aviso:
			self.assertEqual(
				invalidacion.confirmar_descarte(r["evento"]), ri.confirmar_descarte([r["borrador"]])
			)
			invalidacion.descartar(r["evento"])
		frappe.db.commit()
		self.assertEqual(aviso.call_args.args[0], ri.msg_borrador_borrado(r["borrador"]))
		self.assertFalse(frappe.db.exists("Sales Invoice", r["borrador"]))
		self.assertEqual(
			frappe.db.get_value("DTE", r["evento"], ["estado", "factura_reemplazo"]), ("Descartado", None)
		)
		self.assertEqual(
			invalidacion.de_la_factura("Sales Invoice", si.name, si.dte)["acciones"], ["invalidar"]
		)

	def test_vencido_el_plazo_se_borra_el_borrador(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
			ayer = frappe.utils.add_days(bitacora.ahora_sv(), -1)
			frappe.db.set_value("DTE", si.dte, "invalidar_hasta", ayer)
			invalidacion_envio.transmitir(r["evento"])
		self.assertEqual(frappe.db.get_value("DTE", r["evento"], "estado"), "Descartado")
		self.assertFalse(frappe.db.exists("Sales Invoice", r["borrador"]))
		aviso = frappe.get_last_doc("Notification Log", {"subject": ["like", "%DTE-INV-10%"]})
		self.assertIn(ri.msg_borrador_borrado(r["borrador"]), aviso.email_content)

	def test_invalidado_por_otro_camino_el_borrador_se_conserva(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
			frappe.db.set_value("DTE", si.dte, "estado", "Invalidado")
			invalidacion_envio.transmitir(r["evento"])
		self.assertEqual(frappe.db.get_value("DTE", r["evento"], "estado"), "Descartado")
		self.assertTrue(frappe.db.exists("Sales Invoice", r["borrador"]))

	def test_un_reemplazo_validado_no_se_borra(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
			frappe.get_doc("Sales Invoice", r["borrador"]).submit()
			frappe.db.commit()
			self.assertEqual(invalidacion.confirmar_descarte(r["evento"]), ri.confirmar_descarte([]))
			invalidacion.descartar(r["evento"])
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", r["borrador"], ["docstatus", "dte_reemplaza_a"]), (1, None)
		)

	def test_un_borrador_que_erpnext_no_deja_borrar(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			r = self.pedir(si, motivo="1", reemplazo_modo="crear")
		en_uso = frappe.LinkExistsError("<b>está en uso</b>")
		with (
			patch.object(frappe, "delete_doc", side_effect=en_uso),
			patch.object(frappe, "msgprint") as aviso,
		):
			invalidacion.descartar(r["evento"])
		self.assertEqual(aviso.call_args.args[0], ri.msg_borrador_sin_borrar(r["borrador"], "está en uso"))
		self.assertEqual(frappe.db.get_value("DTE", r["evento"], "estado"), "Descartado")
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", r["borrador"], ["docstatus", "dte_reemplaza_a"]), (0, None)
		)

	def test_formato_del_mh_muestra_la_invalidacion(self):
		grupos = dict(impresion.valores(EMPRESA))
		filas = dict(grupos["Invalidación"])
		self.assertEqual(
			filas["Tipos de DTE que el conector invalida"], "01, 11, 03, 04, 05, 06, 07, 14, 08, 18, 15"
		)
		self.assertIn("47721", filas["Plazos del tipo 01"])
		self.assertIn("día hábil número 10", filas["Plazos del tipo 03"])
		self.assertIn(rei.ESQUEMA, " ".join(n for n, _ in grupos["Archivos del MH que trae el conector"]))
		self.assertIn(rei.RUTA, json.dumps(grupos, default=str))

	def test_el_ensayo_no_toca_la_sesion_web(self):
		contable = usuario_contable()
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
		sesion = frappe.local.session
		sesion.data["csrf_token"] = "token-de-prueba"
		self.assertIsNone(invalidacion_base.ensayar_cancelacion(si.dte, contable))
		self.assertIs(frappe.local.session, sesion)
		self.assertEqual(
			(frappe.session.user, frappe.session.data.get("csrf_token")), ("Administrator", "token-de-prueba")
		)

	def test_retoma_la_cancelacion_interrumpida_despues_del_sello(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			with patch.object(invalidacion_envio, "cancelar_factura"):  # el trabajo murió después del sello
				invalidacion_envio.transmitir(codigo)
			self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 1)
			invalidacion_revision.revisar()  # recién sellado: todavía no se retoma
			self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 1)
			hace_rato = frappe.utils.add_to_date(None, minutes=-15)
			frappe.db.set_value("DTE", si.dte, "modified", hace_rato, update_modified=False)
			frappe.db.commit()
			invalidacion_revision.revisar()
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)

	def test_reenvio_despues_de_que_el_trabajo_murio_y_004(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			with muere_despues_de_enviar(), self.assertRaises(TrabajoMuerto):
				invalidacion_envio.transmitir(codigo)
			frappe.db.rollback()
			self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Transmitiendo")
			invalidacion_envio.transmitir(codigo)
		ev = frappe.db.get_value("DTE", codigo, ["estado", "sello", "envios"], as_dict=True)
		self.assertEqual((ev.estado, ev.sello, ev.envios), ("Procesado", None, 2))
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Invalidado")

	def test_sin_token_no_cuenta_como_enviada(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			conexion.borrar_token(EMPRESA, "Pruebas")
			frappe.db.commit()
			simulador.caido = True
			invalidacion_envio.transmitir(codigo)
		ev = frappe.db.get_value("DTE", codigo, ["estado", "envios", "sin_respuesta_desde"], as_dict=True)
		self.assertEqual((ev.estado, ev.envios, ev.sin_respuesta_desde), ("Pendiente", 0, None))
		self.assertNotIn(codigo, simulador.invalidaciones)

	def test_con_el_plazo_de_transmision_vencido_no_se_reenvia(self):
		with mh(sin_esperas=True) as simulador:
			si = self.sellada(simulador)
			codigo = self.pedir(si)["evento"]
			with muere_despues_de_enviar(), self.assertRaises(TrabajoMuerto):
				invalidacion_envio.transmitir(codigo)
			frappe.db.rollback()
			ayer = frappe.utils.add_to_date(None, days=-1)
			frappe.db.set_value("DTE", si.dte, "transmitir_invalidacion_hasta", ayer)
			frappe.db.set_value("DTE", codigo, "ultimo_envio", ayer)
			frappe.db.commit()
			enviada = simulador.ultima_invalidacion
			simulador.cola.clear()
			invalidacion_revision.revisar()
			self.assertNotIn(
				"erpnext_dte_sv.invalidacion_envio.transmitir", [a[0] for a, _ in simulador.cola]
			)
			invalidacion_envio.transmitir(codigo)
		self.assertIs(simulador.ultima_invalidacion, enviada)
		self.assertEqual(frappe.db.get_value("DTE", codigo, "estado"), "Transmitiendo")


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
