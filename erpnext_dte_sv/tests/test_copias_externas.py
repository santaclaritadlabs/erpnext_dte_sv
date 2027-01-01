"""Qué DTE salen del servidor, a la nube y al correo de respaldo, y cuándo (ESP-021)."""

import email
import email.policy
import json
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from erpnext_dte_sv import (
	archivos,
	conservacion,
	datos,
	descarga,
	emision,
	entrega,
	pendientes,
	representacion,
	respaldo_correo,
)
from erpnext_dte_sv.patches import copias_externas
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura, mensaje, s3
from erpnext_dte_sv.tests.utils_recibidos import PDF

EMISOR = "Emisor DTE"
BUZON = "respaldo@example.com"
CUENTA = "Cuenta de respaldo de prueba"


class CasoDeCopias(PruebaFactura):
	def emitida(self, falso=None):
		si = self.validada()
		with mh(falso) if falso else mh():
			emision.emitir(si.dte)
		return si.dte

	def rechazada(self):
		return self.emitida(SimuladorMH().rechazar_recepcion("020", "CALCULO INCORRECTO"))

	def en_contingencia(self):
		dte = self.emitida()
		self.con_sello = archivos.leer(dte, f"{dte}.json")
		frappe.db.delete(
			"DTE Archivo", {"parent": dte, "nombre": ["in", (f"{dte}.json", f"{dte}-respuesta.json")]}
		)
		frappe.db.set_value(DT, dte, {"estado": "Contingencia", "sello": None})
		return dte

	def copias(self, dte):
		return dict(frappe.get_all("DTE Archivo", {"parent": dte}, ["nombre", "copia"], as_list=True))


class TestCopiaEnLaNube(CasoDeCopias):
	def test_un_rechazado_no_se_copia_y_probar_respaldo_no_lo_extrana(self):
		with s3() as cliente:
			dte = self.rechazada()
			conservacion.copiar(dte)
			self.assertEqual(set(self.copias(dte).values()), {"Al recibir el sello"})
			self.assertEqual(frappe.db.get_value(DT, dte, "copia_externa"), "Al recibir el sello")
			self.assertNotIn(
				"Contents", cliente.list_objects_v2(Bucket="dte-prueba", Prefix=f"{datos.nit(EMPRESA)}/00")
			)
			nombre = descarga.probar_respaldo(EMPRESA, str(frappe.db.get_value(DT, dte, "fecha_emision")))
			frappe.db.commit()
			descarga.probar(nombre)
			self.assertEqual(frappe.db.get_value("Descarga DTE", nombre, "estado"), "Completa")

	def test_en_contingencia_se_copia_sin_sello_y_otra_vez_con_el(self):
		with s3():
			dte = self.en_contingencia()
			conservacion.copiar(dte)
			self.assertEqual(self.copias(dte), {f"{dte}.jws": "Copiado"})
			archivos.guardar(dte, f"{dte}.json", self.con_sello)
			frappe.db.set_value(DT, dte, "estado", "Procesado")
			conservacion.copiar(empresa=EMPRESA)
			self.assertEqual(self.copias(dte), {f"{dte}.jws": "Copiado", f"{dte}.json": "Copiado"})

	def test_un_evento_de_invalidacion_sellado_deja_la_marca_del_dte(self):
		with s3() as cliente:
			dte = self.emitida()
			evento = frappe.copy_doc(frappe.get_doc(DT, dte))
			evento.update(
				{
					"name": frappe.generate_hash(length=10).upper(),
					"clase": "Evento de Invalidación",
					"dte_invalidado": dte,
					"archivos": [],
					"numero_control": None,
				}
			)
			evento.set_new_name = lambda *a, **k: None
			evento.db_insert()
			archivos.guardar(evento.name, f"{evento.name}.json", b"{}")
			conservacion.copiar(evento.name)
			clave = frappe.db.get_value("DTE Archivo", {"parent": evento.name}, "clave")
			marca = f"{datos.nit(EMPRESA)}/00/invalidados/{dte}"
			leida = cliente.get_object(Bucket="dte-prueba", Key=marca)["Body"].read().decode()
			self.assertEqual(leida, clave)
			# Al actualizar, un evento que ya estaba copiado deja también su marca.
			cliente.delete_object(Bucket="dte-prueba", Key=marca)
			copias_externas.execute()
			conservacion.copiar(evento.name)
			cliente.head_object(Bucket="dte-prueba", Key=marca)

	def test_al_actualizar_lo_que_no_tiene_sello_deja_de_esperar_su_copia(self):
		with s3():
			dte = self.rechazada()
			frappe.db.set_value("DTE Archivo", {"parent": dte}, "copia", "Error")
			frappe.db.set_value(DT, dte, "copia_externa", "Error")
			copias_externas.execute()
			self.assertEqual(set(self.copias(dte).values()), {"Al recibir el sello"})
			self.assertEqual(frappe.db.get_value(DT, dte, "copia_externa"), "Al recibir el sello")

	def test_empezar_a_copiar_y_dejar_de_hacerlo(self):
		sellado, rechazado = self.emitida(), self.rechazada()
		self.assertEqual(set(self.copias(sellado).values()), {"Sin copia externa"})
		with s3():
			conservacion.cambio_de_opcion(EMPRESA, 0, 1, False)
			self.assertEqual(set(self.copias(sellado).values()), {"Pendiente"})
			self.assertEqual(set(self.copias(rechazado).values()), {"Al recibir el sello"})
			conservacion.cambio_de_opcion(EMPRESA, 1, 0, False)
			self.assertEqual(
				{*self.copias(sellado).values(), *self.copias(rechazado).values()}, {"Sin copia externa"}
			)


class TestCorreoDeRespaldo(CasoDeCopias):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Email Account", CUENTA):
			frappe.get_doc(
				{
					"doctype": "Email Account",
					"email_account_name": CUENTA,
					"email_id": "erp@example.com",
					"enable_outgoing": 1,
					"default_outgoing": 1,
					"smtp_server": "localhost",
					"no_smtp_authentication": 1,
				}
			).insert(ignore_permissions=True)
		self.opciones()

	def opciones(self, **valores):
		frappe.db.set_value(
			EMISOR,
			EMPRESA,
			{
				"copia_correo": 1,
				"correo_respaldo": BUZON,
				"respaldar_contingencia": 1,
				"respaldar_constancias": 0,
				"respaldar_pdf": 0,
				"fallos_correo_respaldo": 0,
				"error_correo_respaldo": None,
				**valores,
			},
		)

	def filas(self, dte):
		return frappe.get_all(
			"DTE Archivo",
			{"parent": dte, "correo": ["is", "set"]},
			["nombre", "correo", "correo_cola"],
			order_by="idx",
		)

	def correos(self, dte):
		"""[(asunto, [adjuntos])] que salieron hacia el buzón por ese DTE."""
		salida = []
		for nombre in frappe.get_all(
			"Email Queue", {"reference_name": dte}, pluck="name", order_by="creation"
		):
			cola = frappe.get_doc("Email Queue", nombre)
			if [r.recipient for r in cola.recipients] != [BUZON]:
				continue
			m = email.message_from_string(cola.message, policy=email.policy.default)
			salida.append((m["Subject"], sorted(a.get_filename() for a in m.iter_attachments())))
		return salida

	def responder(self, dte, **valores):
		for f in self.filas(dte):
			if f.correo_cola:
				frappe.db.set_value("Email Queue", f.correo_cola, valores)
		respaldo_correo.revisar()

	def test_cada_dte_sellado_sale_una_vez_aunque_el_cliente_no_tenga_correo(self):
		dte = self.emitida()
		frappe.db.set_value(DT, dte, "correo_receptor", None)
		respaldo_correo.enviar(dte)
		respaldo_correo.enviar(dte)
		numero = frappe.db.get_value(DT, dte, "numero_control")
		self.assertEqual(self.correos(dte), [(f"Respaldo: {numero}", [f"{dte}.json"])])
		self.assertNotIn(frappe.db.get_value(DT, dte, "estado_entrega"), ("Enviado", "Pendiente de envío"))
		self.responder(dte, status="Sent", message_id="<1@x>")
		self.assertEqual([f.correo for f in self.filas(dte)], ["Enviado"])
		linea = frappe.get_last_doc("Bitacora DTE", {"tipo": "Correo de respaldo"})
		self.assertEqual((linea.resultado, json.loads(linea.detalle)["message_id"]), ("Correcto", "<1@x>"))

	def test_un_rechazado_no_sale(self):
		dte = self.rechazada()
		respaldo_correo.enviar(dte)
		self.assertEqual((self.filas(dte), self.correos(dte)), ([], []))

	def test_en_contingencia_sale_sin_sello_solo_con_la_casilla(self):
		for marcada, asuntos in ((1, 1), (0, 0)):
			self.opciones(respaldar_contingencia=marcada)
			dte = self.en_contingencia()
			with patch.object(representacion, "generar", side_effect=Exception("sin Chrome")):
				entrega.generar_y_entregar(dte)
			respaldo_correo.enviar(dte)
			salieron = self.correos(dte)
			self.assertEqual(len(salieron), asuntos)
			if marcada:
				self.assertTrue(salieron[0][0].startswith("Respaldo SIN SELLO: DTE-01-"))

	def test_uno_de_contingencia_que_el_mh_rechazo_ya_no_sale(self):
		dte = self.en_contingencia()
		with patch.object(representacion, "generar", side_effect=Exception("sin Chrome")):
			entrega.generar_y_entregar(dte)
		self.assertEqual([f.correo for f in self.filas(dte)], ["Pendiente"])
		frappe.db.set_value(DT, dte, "estado", "Rechazado")
		respaldo_correo.enviar(dte)
		self.assertEqual((self.correos(dte), self.filas(dte)), ([], []))

	def test_un_correo_detenido_en_la_cola_queda_por_atender(self):
		dte = self.emitida()
		respaldo_correo.enviar(dte)
		self.assertFalse(self.asunto())
		cola = self.filas(dte)[0].correo_cola
		frappe.db.set_value("Email Queue", cola, "creation", add_to_date(now_datetime(), hours=-2))
		self.assertIn("1 DTE sin copia", self.asunto()[0].problema)

	def test_la_constancia_sale_sin_esperar_otro_pdf(self):
		self.opciones(respaldar_pdf=1)
		dte = self.emitida()
		archivos.guardar(dte, f"{dte}.pdf", PDF)
		frappe.db.set_value("DTE Archivo", {"parent": dte, "nombre": f"{dte}.json"}, "correo", None)
		frappe.db.set_value("DTE Archivo", {"parent": dte, "nombre": f"{dte}.pdf"}, "correo", "Pendiente")
		respaldo_correo.enviar(dte)
		self.assertEqual([a for _, a in self.correos(dte)], [[f"{dte}.pdf"]])

	def test_el_pdf_se_espera_pero_si_falla_sale_el_json_solo(self):
		self.opciones(respaldar_pdf=1)
		dte = self.emitida()
		respaldo_correo.enviar(dte)
		self.assertEqual(self.correos(dte), [])
		respaldo_correo.reintentar()  # recién sellado: todavía espera al PDF
		self.assertEqual(self.correos(dte), [])
		frappe.db.set_value("DTE Archivo", {"parent": dte}, "creation", add_to_date(now_datetime(), hours=-1))
		respaldo_correo.reintentar()
		self.assertEqual([a for _, a in self.correos(dte)], [[f"{dte}.json"]])
		otro = self.emitida()
		archivos.guardar(otro, f"{otro}.pdf", PDF)
		respaldo_correo.enviar(otro)
		self.assertEqual([a for _, a in self.correos(otro)], [[f"{otro}.json", f"{otro}.pdf"]])

	def test_tres_fallos_avisan_prueban_con_uno_solo_y_se_recuperan(self):
		dtes = [self.emitida() for _ in range(3)]
		for dte in dtes:
			respaldo_correo.enviar(dte)
			self.assertFalse(self.asunto())
			self.responder(dte, status="Error", error="Traceback\nSMTPAuthenticationError: (535, b'no')")
		self.assertIn("3 DTE sin copia", self.asunto()[0].problema)
		aviso = frappe.get_last_doc("Notification Log", {"subject": ["like", "%DTE-ARCH-04%"]})
		self.assertIn("no aceptó la contraseña", aviso.email_content)
		frappe.db.set_value(
			"DTE Archivo", {"parent": ["in", dtes]}, "creation", add_to_date(now_datetime(), hours=-1)
		)
		respaldo_correo.reintentar()
		en_cola = [d for d in dtes if self.filas(d)[0].correo == "En la cola"]
		self.assertEqual(len(en_cola), 1)
		self.responder(en_cola[0], status="Sent")
		self.assertFalse(self.asunto())
		respaldo_correo.reintentar()
		self.assertEqual({self.filas(d)[0].correo for d in dtes}, {"En la cola", "Enviado"})

	def asunto(self):
		return [a for a in pendientes.asuntos(EMPRESA) if "correo de respaldo" in a.problema]

	def test_un_archivo_alterado_no_sale(self):
		dte = self.emitida()
		with patch.object(archivos, "leer_disco", return_value=b"otro"):
			respaldo_correo.enviar(dte)
		self.assertEqual((self.correos(dte), self.filas(dte)[0].correo), ([], "Error"))

	def test_probar_el_correo_y_lo_que_pide_produccion(self):
		for resultado, bien in (
			({"status": "Sent"}, True),
			({"status": "Error", "error": "(535, b'no')"}, False),
		):
			with patch(
				"frappe.email.doctype.email_queue.email_queue.EmailQueue.send",
				lambda cola, r=resultado: frappe.db.set_value("Email Queue", cola.name, r),
			):
				frappe.db.set_value(EMISOR, EMPRESA, "correo_probado", None)
				self.assertEqual(respaldo_correo.probar(EMPRESA, BUZON)["ok"], bien)
				self.assertEqual(
					frappe.db.get_value(EMISOR, EMPRESA, "correo_probado"), BUZON if bien else None
				)
		self.assertRaises(frappe.ValidationError, respaldo_correo.probar, EMPRESA, "sin arroba")

	def test_sin_ninguna_copia_se_puede_seguir_en_pruebas_y_sin_direccion_no_se_guarda(self):
		em = frappe.get_doc(EMISOR, EMPRESA)
		em.update({"copia_correo": 0, "copia_nube": 0, "acepto_riesgo_copia": 0})
		em.save()
		em.update({"copia_correo": 1, "correo_respaldo": None})
		with self.assertRaises(frappe.ValidationError) as cm:
			em.save()
		self.assertIn("buzón de respaldo", mensaje(cm))
