"""ESP-008: reintentos, contingencia automática y manual, Evento de Contingencia, lotes, plazos y entrega sin sello.
El MH se simula por dirección (recepción, consulta, evento, lote y consulta de lote): ninguna prueba sale a la red."""

import datetime
import json
from unittest.mock import patch

import frappe

from erpnext_dte_sv import (
	archivos,
	bitacora,
	conexion,
	contingencia,
	contingencia_botones,
	emision,
	entrega,
	registro,
	regularizacion,
	transmision,
	verificacion,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.tests.simulador_mh import codigo_de, mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaContingencia, avisos, como, mensaje

CT = "Contingencia DTE"


def _dte(nombre, *campos):
	return frappe.db.get_value("DTE", nombre, list(campos), as_dict=True)


def _firmado(nombre, archivo):
	return json.loads(archivos.contenido_firmado(archivos.leer(nombre, archivo).decode()))


class TestReintentos(PruebaContingencia):
	def test_sin_respuesta_tres_envios_y_contingencia_con_dte_regenerado(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)  # token guardado: la caída la detecta la recepción
			si = self.contingencia_automatica(falso)
		self.assertEqual(falso.rutas.count(transmision.RUTA_RECEPCION), rc.MAX_ENVIOS)
		d = _dte(
			si.dte,
			"estado",
			"envios",
			"contingencia",
			"documento_vigente",
			"etapa_contingencia",
			"numero_control",
			"consultar_antes_evento",
		)
		self.assertEqual(
			(d.estado, d.envios, d.documento_vigente, d.etapa_contingencia, d.consultar_antes_evento),
			("Contingencia", 3, "Contingencia", rc.SIN_INFORMAR, 1),
		)
		c = frappe.get_doc(CT, d.contingencia)
		self.assertEqual(
			(c.estado, c.como, c.tipo_contingencia), (rc.ACTIVA, "Automática", "1 · " + rc.TIPOS[1])
		)
		original = _firmado(si.dte, f"{si.dte}.jws")
		regenerado = _firmado(si.dte, f"{si.dte}-contingencia.jws")
		self.assertEqual(original["identificacion"]["tipoModelo"], 1)
		self.assertEqual(
			{k: regenerado["identificacion"][k] for k in ("tipoModelo", "tipoOperacion", "tipoContingencia")},
			{"tipoModelo": 2, "tipoOperacion": 2, "tipoContingencia": 1},
		)
		for k in ("codigoGeneracion", "numeroControl", "fecEmi", "horEmi"):
			self.assertEqual(regenerado["identificacion"][k], original["identificacion"][k])
		self.assertEqual(regenerado["cuerpoDocumento"], original["cuerpoDocumento"])
		self.assertTrue(avisos("DTE-CONT-01"))
		si.reload()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.cancel()
		self.assertIn("DTE-ORIGEN-01", mensaje(cm))

	def test_la_consulta_encuentra_el_sello_perdido_y_no_reenvia(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))
			emision.emitir(si.dte)
			contingencia.reintentar(si.dte)
		self.assertEqual(falso.rutas.count(transmision.RUTA_RECEPCION), 1)
		d = _dte(si.dte, "estado", "sello", "envios")
		self.assertEqual((d.estado, d.sello, d.envios), ("Procesado", falso.sellados[si.dte], 1))
		self.assertFalse(frappe.db.exists(CT))

	def test_el_sello_de_otro_documento_no_vale_y_la_consulta_trae_el_propio(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			ajeno = {
				"estado": "PROCESADO",
				"selloRecibido": "S" * 40,
				"codigoGeneracion": rc.CODIGO_DE_PRUEBA,
			}
			with patch.object(falso, "_procesado", lambda codigo: ajeno):
				emision.emitir(si.dte)
			self.assertEqual(_dte(si.dte, "estado", "sello"), {"estado": "Transmitiendo", "sello": None})
			contingencia.reintentar(si.dte)
		self.assertEqual(falso.rutas.count(transmision.RUTA_RECEPCION), 1)
		self.assertEqual(
			_dte(si.dte, "estado", "sello"), {"estado": "Procesado", "sello": falso.sellados[si.dte]}
		)

	def test_un_004_de_un_dte_ya_sellado_queda_procesado(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))  # el MH lo sella, pero la respuesta se pierde
			emision.emitir(si.dte)
			falso.sellados[si.dte] = "SELLO" + "0" * 35
			no_lo_tiene = (registro.resp.SIN_RESPUESTA, 200, {"estado": None, "codigoMsg": "999"})
			consultas = [no_lo_tiene, transmision.consultar]
			with patch.object(
				transmision,
				"consultar",
				lambda n, real=transmision.consultar: consultas.pop(0) if len(consultas) > 1 else real(n),
			):
				contingencia.reintentar(si.dte)
			self.assertEqual(falso.rutas.count(transmision.RUTA_RECEPCION), 2)
		d = _dte(si.dte, "estado", "sello")
		self.assertEqual((d.estado, d.sello), ("Procesado", "SELLO" + "0" * 35))

	def test_token_sin_respuesta_inicia_la_contingencia_y_la_venta_se_emite_sin_transmitir(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			self.assertEqual(falso.llamadas, [])  # el MH caído no recibe nada
			d = _dte(si.dte, "estado", "contingencia", "documento_vigente")
			self.assertEqual((d.estado, d.documento_vigente), ("Contingencia", "Original"))
			firmado = _firmado(si.dte, f"{si.dte}.jws")
			self.assertEqual(
				(firmado["identificacion"]["tipoModelo"], firmado["identificacion"]["tipoContingencia"]),
				(2, 1),
			)
			self.assertNotIn(transmision.RUTA_RECEPCION, falso.rutas)
			# La siguiente venta no pide token: firmar no lo necesita.
			otra = self.validada()
			emision.emitir(otra.dte)
			self.assertEqual(_dte(otra.dte, "contingencia").contingencia, d.contingencia)
		self.assertEqual(frappe.db.count(CT), 1)


class TestRegularizacion(PruebaContingencia):
	def test_mh_vuelve_evento_lote_y_sellos(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			primera = self.contingencia_automatica(falso)
			segunda = self.validada()
			emision.emitir(segunda.dte)
			nombre = _dte(primera.dte, "contingencia").contingencia
			self.assertEqual(_dte(segunda.dte, "contingencia").contingencia, nombre)

			falso.caido = False
			contingencia.revisar()
			c = frappe.get_doc(CT, nombre)
			self.assertEqual(c.estado, rc.ENVIANDO)
			# El evento y los lotes no esperan detrás de los trabajos largos (copias, verificación de la bitácora).
			self.assertIn(
				("short", f"dte-regularizar-{nombre}"),
				[(kw.get("queue"), kw.get("job_id")) for _, kw in falso.cola],
			)
			self.assertTrue(c.fin and c.evento_hasta)
			regularizacion.regularizar(nombre)

			evento = _dte(primera.dte, "evento").evento
			ev = _dte(evento, "estado", "clase", "sello", "lotes_hasta", "punto_de_venta")
			self.assertEqual(
				(ev.estado, ev.clase, ev.punto_de_venta),
				("Procesado", "Evento de Contingencia", self.pdv.name),
			)
			doc_evento = _firmado(evento, f"{evento}.jws")
			self.assertEqual(rc.problemas_evento(doc_evento), [])
			self.assertEqual(
				{d["codigoGeneracion"] for d in doc_evento["detalleDTE"]}, {primera.dte, segunda.dte}
			)
			self.assertEqual(
				(doc_evento["emisor"]["codEstableMH"], doc_evento["emisor"]["numeroDocResponsable"]),
				("M001", "012345678"),
			)
			# El lote lleva la versión vigente de cada DTE: la regenerada de la primera y el original de la segunda.
			self.assertEqual(falso.ultimo_lote["version"], rc.VERSION_LOTE)
			enviados = {codigo_de(d): d for d in falso.ultimo_lote["documentos"]}
			self.assertEqual(
				enviados[primera.dte],
				archivos.leer(primera.dte, f"{primera.dte}-contingencia.jws").decode(),
			)
			self.assertEqual(enviados[segunda.dte], archivos.leer(segunda.dte, f"{segunda.dte}.jws").decode())
			self.assertEqual(_dte(primera.dte, "etapa_contingencia").etapa_contingencia, rc.EN_LOTE)

			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value(
				"Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)

		for si in (primera, segunda):
			d = _dte(si.dte, "estado", "sello", "etapa_contingencia")
			self.assertEqual(
				(d.estado, d.sello, d.etapa_contingencia), ("Procesado", falso.sellados[si.dte], None)
			)
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.CERRADA)
		self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Consultado")
		archivo = json.loads(archivos.leer(primera.dte, f"{primera.dte}.json"))
		self.assertEqual(archivo["identificacion"]["tipoModelo"], 2)  # el Archivo DTE es el que selló el lote
		self.assertEqual(verificacion.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})

	def test_evento_rechazado_se_corrige_y_se_envia_con_el_mismo_codigo(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			falso.rechazar_evento = "Nombre del responsable no valido"
			contingencia.revisar()
			regularizacion.regularizar(nombre)
			evento = _dte(si.dte, "evento").evento
			self.assertEqual(_dte(evento, "estado").estado, "Rechazado")
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.EVENTO_RECHAZADO)
			self.assertTrue(avisos("DTE-CONT-03"))
			with como(self.administrador):
				contingencia_botones.enviar_evento_de_nuevo(evento)
		self.assertEqual(_dte(evento, "estado").estado, "Procesado")
		self.assertEqual(_dte(si.dte, "evento").evento, evento)
		self.assertIn(evento, falso.eventos)

	def test_evento_repetido_en_un_reenvio_queda_procesado_sin_sello(self):
		"""PMH-20: el primer envío llegó, la respuesta no; el reenvío se rechaza citando el código del propio evento."""
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			contingencia.revisar()
			original = falso.post

			def perder_evento(url, cuerpo, token, espera):
				if url.endswith(regularizacion.RUTA_EVENTO):
					falso.perder.add(("evento", codigo_de(cuerpo["documento"])))
				return original(url, cuerpo, token, espera)

			with patch.object(conexion, "_post", perder_evento):
				regularizacion.crear_evento(nombre, self.pdv.name, [si.dte])
			evento = _dte(si.dte, "evento").evento
			self.assertEqual(_dte(evento, "estado").estado, "Transmitiendo")
			regularizacion.regularizar(nombre)
		ev = _dte(evento, "estado", "sello", "situacion")
		self.assertEqual((ev.estado, ev.sello), ("Procesado", None))
		self.assertIn("ya lo tenía", ev.situacion)
		self.assertIn(_dte(si.dte, "etapa_contingencia").etapa_contingencia, (rc.INFORMADO, rc.EN_LOTE))

	def test_establecimiento_sin_responsable_no_arma_el_evento(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			frappe.db.set_value("Establecimiento DTE", self.est.name, "responsable_nombre", None)
			frappe.db.commit()
			falso.caido = False
			contingencia.revisar()
			regularizacion.regularizar(nombre)
		self.assertIsNone(_dte(si.dte, "evento").evento)
		self.assertTrue(avisos("DTE-CONT-09"))
		self.assertEqual(contingencia.sin_responsable(EMPRESA), [self.est.name])

	def test_plazo_vencido_detiene_y_la_prorroga_reanuda(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			frappe.db.set_value(
				CT, nombre, "evento_hasta", bitacora.ahora_sv() - datetime.timedelta(minutes=1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.DETENIDA)
			self.assertEqual(_dte(si.dte, "transmision_detenida", "evento").transmision_detenida, 1)
			self.assertIsNone(_dte(si.dte, "evento").evento)
			self.assertTrue(avisos("DTE-CONT-05"))
			with como(self.administrador):
				comprobante = frappe.get_doc(
					{
						"doctype": "File",
						"file_name": "prorroga.txt",
						"content": b"autorizacion del MH",
						"is_private": 1,
					}
				).insert(ignore_permissions=True)
				contingencia_botones.registrar_prorroga(
					nombre,
					bitacora.ahora_sv().date(),
					"MH-2026-1",
					bitacora.ahora_sv() + datetime.timedelta(days=2),
					comprobante.file_url,
				)
			self.assertEqual(_dte(si.dte, "transmision_detenida").transmision_detenida, 0)
			regularizacion.regularizar(nombre)
		self.assertEqual(_dte(_dte(si.dte, "evento").evento, "estado").estado, "Procesado")
		self.assertEqual(frappe.db.get_value("File", comprobante.name, "attached_to_name"), nombre)


class TestCasosDeBorde(PruebaContingencia):
	def caida(self, falso):
		falso.caido = True
		si = self.validada()
		emision.emitir(si.dte)
		if (
			_dte(si.dte, "estado").estado == "Transmitiendo"
		):  # con token guardado, la caída la detecta la recepción
			contingencia.reintentar(si.dte)
		return si, _dte(si.dte, "contingencia").contingencia

	def test_el_mh_cae_otra_vez_mientras_se_informa_la_anterior(self):
		with mh(sin_esperas=True) as falso:
			primera, anterior = self.caida(falso)
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			self.assertEqual(frappe.db.get_value(CT, anterior, "estado"), rc.ENVIANDO)
			segunda, nueva = self.caida(falso)
			self.assertNotEqual(nueva, anterior)
			self.assertEqual(frappe.db.get_value(CT, nueva, "estado"), rc.ACTIVA)
			falso.caido = False
			regularizacion.regularizar(anterior)
		evento = _dte(primera.dte, "evento").evento
		self.assertEqual(frappe.get_all("DTE", filters={"evento": evento}, pluck="name"), [primera.dte])
		self.assertIsNone(_dte(segunda.dte, "evento").evento)

	def test_credenciales_rechazadas_en_los_reintentos_no_llevan_a_contingencia(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.validada()
			falso.caido = True
			emision.emitir(si.dte)
			falso.caido = False
			conexion.borrar_token(EMPRESA, "Pruebas")
			frappe.db.commit()
			falso.http, falso.cuerpo = (
				200,
				{
					"status": "ERROR",
					"body": {
						"estado": "RECHAZADO",
						"codigoMsg": "100",
						"descripcionMsg": "USUARIO O CONTRASEÑA INCORRECTA",
					},
				},
			)
			contingencia.reintentar(si.dte)
		self.assertEqual(_dte(si.dte, "estado").estado, "Transmitiendo")
		self.assertFalse(frappe.db.exists(CT))

	def test_envio_interrumpido_se_retoma_con_los_reintentos(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.validada()
			falso.caido = True
			emision.emitir(si.dte)
			falso.cola = []
			frappe.db.set_value("DTE", si.dte, "ultimo_envio", frappe.utils.add_to_date(None, minutes=-3))
			frappe.db.commit()
			contingencia.revisar()
		self.assertIn(
			("short", f"dte-reintentos-{si.dte}"),
			[(kw.get("queue"), kw.get("job_id")) for _, kw in falso.cola],
		)

	def test_consulta_previa_original_sellado_vale_el_original(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.sellados[si.dte] = "ORIGINAL" + "0" * 32  # el primer envío sí llegó
			falso.caido = False
			contingencia.revisar()
			regularizacion.regularizar(nombre)
		d = _dte(si.dte, "estado", "sello", "documento_vigente", "evento")
		self.assertEqual(
			(d.estado, d.sello, d.documento_vigente, d.evento),
			("Procesado", "ORIGINAL" + "0" * 32, "Original", None),
		)
		self.assertTrue(avisos("DTE-CONT-07"))
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.CERRADA)

	def test_lote_rechazado_completo_espera_el_boton(self):
		with mh(sin_esperas=True) as falso:
			si, nombre = self.caida(falso)
			falso.caido = False
			falso.rechazar_lote = True
			contingencia.revisar()
			regularizacion.regularizar(nombre)
			self.assertTrue(avisos("DTE-CONT-10"))
			self.assertEqual(frappe.db.get_value(CT, nombre, "lotes_detenidos"), 1)
			lotes = frappe.db.count("Lote DTE")
			regularizacion.regularizar(nombre)
			self.assertEqual(frappe.db.count("Lote DTE"), lotes)  # no sale otro lote sin el botón
			with como(self.administrador):
				contingencia_botones.enviar_lotes_pendientes(nombre)
			regularizacion.regularizar(nombre)
		self.assertEqual(frappe.db.count("Lote DTE"), lotes + 1)
		self.assertEqual(_dte(si.dte, "etapa_contingencia").etapa_contingencia, rc.EN_LOTE)

	def test_informe_tecnico_antes_del_evento(self):
		with mh(sin_esperas=True) as falso:
			si, nombre = self.caida(falso)
			frappe.db.set_value(CT, nombre, "inicio", bitacora.ahora_sv() - datetime.timedelta(hours=73))
			frappe.db.commit()
			falso.caido = False
			contingencia.revisar()
			self.assertTrue(avisos("DTE-CONT-02"))
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ESPERANDO_INFORME)
			regularizacion.regularizar(nombre)
			self.assertIsNone(_dte(si.dte, "evento").evento)
			with como(self.administrador):
				comprobante = frappe.get_doc(
					{"doctype": "File", "file_name": "informe.txt", "content": b"informe", "is_private": 1}
				).insert(ignore_permissions=True)
				contingencia_botones.confirmar_informe(
					nombre, bitacora.ahora_sv().date(), comprobante.file_url
				)
			regularizacion.regularizar(nombre)
		self.assertEqual(_dte(_dte(si.dte, "evento").evento, "estado").estado, "Procesado")

	def test_programador_detenido_avisa(self):
		with mh(sin_esperas=True) as falso:
			self.caida(falso)
			frappe.db.set_global(
				contingencia.ULTIMA_REVISION, str(bitacora.ahora_sv() - datetime.timedelta(minutes=20))
			)
			frappe.db.commit()
			self.assertTrue(contingencia.sin_revision())
			self.assertTrue(contingencia_botones.resumen_emisor(EMPRESA)["sin_revision"])

	def test_formato_del_mh_muestra_los_valores_de_contingencia(self):
		from erpnext_dte_sv import impresion

		grupos = dict(impresion.valores(EMPRESA))
		filas = dict(grupos["Contingencia"])
		self.assertIn(
			f"unos {rc.tiempo_hasta_contingencia(8)} s", filas["Tiempo hasta entrar en contingencia"]
		)
		self.assertIn(f"{rc.MAX_POR_EVENTO} DTE por evento", filas["Límites"])
		direcciones = dict(grupos["Direcciones del MH"])
		self.assertTrue(any(v.endswith(regularizacion.RUTA_LOTE) for v in direcciones.values()))


class TestLotesEventosYPlazos(PruebaContingencia):
	def informado(self, falso):
		"""Una venta en contingencia con su evento sellado, lista para el lote."""
		falso.caido = True
		si = self.validada()
		emision.emitir(si.dte)
		nombre = _dte(si.dte, "contingencia").contingencia
		falso.caido = False
		with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
			contingencia.revisar()
		return si, nombre

	def test_lote_sin_respuesta_y_consulta_sellada_vale_la_version_de_contingencia(self):
		"""El sello que trae la consulta es del lote (modelo 2), no del original."""
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)  # regenerado: documento vigente «Contingencia»
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			falso.perder.add("lote")
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			regularizacion.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Envío sin respuesta")
			frappe.db.set_value(
				"Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)
		d = _dte(si.dte, "estado", "documento_vigente", "sello")
		self.assertEqual(
			(d.estado, d.documento_vigente, d.sello), ("Procesado", "Contingencia", falso.sellados[si.dte])
		)
		self.assertEqual(
			json.loads(archivos.leer(si.dte, f"{si.dte}.json"))["identificacion"]["tipoModelo"], 2
		)
		self.assertFalse(avisos("DTE-CONT-07"))

	def test_lote_que_quedo_enviado_se_retoma(self):
		"""El trabajo murió después de crear el lote y antes de la respuesta."""
		with mh(sin_esperas=True) as falso:
			si, nombre = self.informado(falso)
			regularizacion._consulta_previa(nombre)
			regularizacion._enviar_eventos(nombre, set())
			evento = _dte(si.dte, "evento").evento
			with patch.object(conexion, "llamar_mh", side_effect=SystemExit):
				with self.assertRaises(SystemExit):
					regularizacion.enviar_lote(nombre, evento, [si.dte])
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Enviado")
			frappe.db.set_value("Lote DTE", lote, "envio", frappe.utils.add_to_date(None, minutes=-15))
			frappe.db.commit()
			regularizacion.regularizar(
				nombre
			)  # el MH no lo tiene: vuelve a «Informado» y sale en un lote nuevo
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Consultado")
			regularizacion.regularizar(
				nombre
			)  # los lotes salen antes de consultar: el nuevo, en la vuelta siguiente
			nuevo = frappe.get_all(
				"Lote DTE", filters={"contingencia": nombre, "name": ["!=", lote]}, pluck="name"
			)[0]
			frappe.db.set_value(
				"Lote DTE", nuevo, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)
		self.assertEqual(_dte(si.dte, "estado").estado, "Procesado")

	def test_dte_en_vuelo_con_la_contingencia_activa_pasa_directo(self):
		"""Decisión del 19/12/2026: sin pausa ni consulta; la consulta previa al evento cubre un original sellado."""
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			primera = self.contingencia_automatica(falso)
			cont = _dte(primera.dte, "contingencia").contingencia
			en_vuelo = self.validada()
			frappe.db.set_value("DTE", en_vuelo.dte, "estado", "Pendiente")
			with patch.object(contingencia, "activa", return_value=None):  # validada antes de la contingencia
				emision.emitir(en_vuelo.dte)
			self.assertEqual(_dte(en_vuelo.dte, "estado").estado, "Transmitiendo")
			antes = len(falso.rutas)
			with patch.object(contingencia.time, "sleep", side_effect=AssertionError("sin pausa")):
				contingencia.reintentar(en_vuelo.dte)
			self.assertEqual(falso.rutas[antes:], [])  # ni consulta ni reenvío
			d = _dte(en_vuelo.dte, "estado", "contingencia")
		self.assertEqual((d.estado, d.contingencia), (registro.CONTINGENCIA, cont))

	def test_004_en_el_lote_sin_respuesta_de_la_consulta_queda_por_confirmar(self):
		with mh(sin_esperas=True) as falso:
			si, nombre = self.informado(falso)
			falso.duplicados_en_lote.add(si.dte)
			regularizacion.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value(
				"Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1)
			)
			frappe.db.commit()
			falso.consulta_caida = True
			regularizacion.regularizar(nombre)
			d = _dte(si.dte, "estado", "rechazo_004")
			self.assertEqual((d.estado, d.rechazo_004), ("Contingencia", 1))
			# Responde la consulta: el MH lo tiene sellado (el 004 era por un envío anterior).
			falso.consulta_caida = False
			falso.sellados[si.dte] = "SELLO" + "4" * 35
			contingencia.revisar()
		d = _dte(si.dte, "estado", "sello", "rechazo_004")
		self.assertEqual((d.estado, d.sello, d.rechazo_004), ("Procesado", "SELLO" + "4" * 35, 0))

	def test_contingencia_cerrada_cuenta_los_rechazados_en_la_situacion(self):
		with mh(sin_esperas=True) as falso:
			si, nombre = self.informado(falso)
			falso.invalidos_en_lote.add(si.dte)
			regularizacion.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value(
				"Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)
		self.assertEqual(_dte(si.dte, "estado").estado, "Rechazado")
		c = frappe.db.get_value(CT, nombre, ["estado", "situacion"], as_dict=True)
		self.assertEqual(c.estado, rc.CERRADA)
		self.assertIn("1 fue rechazado", c.situacion)

	def test_credenciales_rechazadas_en_la_regularizacion_detienen_sin_llenar_la_bitacora(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)  # regenerado: pide consulta previa
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			conexion.borrar_token(EMPRESA, "Pruebas")
			frappe.db.commit()
			falso.http, falso.cuerpo = (
				200,
				{
					"status": "ERROR",
					"body": {
						"estado": "RECHAZADO",
						"codigoMsg": "100",
						"descripcionMsg": "USUARIO O CONTRASEÑA INCORRECTA",
					},
				},
			)
			for _ in range(3):
				regularizacion.regularizar(nombre)
		self.assertIsNone(_dte(si.dte, "evento").evento)
		self.assertEqual(
			frappe.db.count(
				"Bitacora DTE",
				{"dte": si.dte, "tipo": "Consulta en el MH", "detalle": ["like", "%consulta previa%"]},
			),
			1,
		)

	def test_evento_rechazado_a_tiempo_no_se_detiene_por_el_plazo_del_evento(self):
		"""Al evento rechazado solo le aplica «Corregir evento hasta»."""
		with mh(sin_esperas=True) as falso:
			si, nombre = self.informado(falso)
			falso.rechazar_evento = "Documento del responsable no valido"
			regularizacion.regularizar(nombre)
			evento = _dte(si.dte, "evento").evento
			self.assertIn("Documento del responsable no valido", _dte(evento, "situacion").situacion)  # M5
			frappe.db.set_value(
				CT, nombre, "evento_hasta", bitacora.ahora_sv() - datetime.timedelta(minutes=1)
			)
			frappe.db.commit()
			regularizacion.regularizar(nombre)
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.EVENTO_RECHAZADO)
		self.assertEqual(_dte(si.dte, "transmision_detenida").transmision_detenida, 0)

	def test_el_comprobante_tiene_que_ser_un_archivo_propio_y_privado(self):
		"""No se toma el adjunto de otro documento."""
		with mh(sin_esperas=True) as falso:
			si, nombre = self.informado(falso)
			frappe.db.set_value(CT, nombre, {"estado": rc.ESPERANDO_INFORME, "informe_requerido": 1})
			ajeno = frappe.get_doc(
				{
					"doctype": "File",
					"file_name": "ajeno.txt",
					"content": b"x",
					"is_private": 1,
					"attached_to_doctype": "Sales Invoice",
					"attached_to_name": si.name,
				}
			).insert(ignore_permissions=True)
			frappe.db.commit()
			with como(self.administrador), self.assertRaises(frappe.ValidationError):
				contingencia_botones.confirmar_informe(nombre, bitacora.ahora_sv().date(), ajeno.file_url)
		self.assertEqual(frappe.db.get_value("File", ajeno.name, "attached_to_name"), si.name)


class TestContingenciaManual(PruebaContingencia):
	def test_iniciar_emitir_sin_transmitir_y_terminar(self):
		with mh(sin_esperas=True) as falso, como(self.administrador):
			with self.assertRaises(frappe.ValidationError):
				contingencia_botones.iniciar_contingencia(EMPRESA, rc.TIPO_OTRO)  # «Otro» pide motivo
			nombre = contingencia_botones.iniciar_contingencia(EMPRESA, 2, hasta=None)
			with self.assertRaises(frappe.ValidationError):
				contingencia_botones.iniciar_contingencia(EMPRESA, 2)  # solo una Activa por emisor y ambiente
			c = frappe.get_doc(CT, nombre)
			self.assertEqual(
				(c.como, c.iniciada_por, c.tipo_contingencia),
				("Manual", self.administrador, "2 · " + rc.TIPOS[2]),
			)
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			emision.emitir(si.dte)
			self.assertNotIn(transmision.RUTA_RECEPCION, falso.rutas)
			self.assertEqual(_firmado(si.dte, f"{si.dte}.jws")["identificacion"]["tipoContingencia"], 2)
			# El MH responde, pero una contingencia manual sin «Hasta» no termina sola: solo recuerda (DTE-CONT-08).
			contingencia.revisar()
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ACTIVA)
			self.assertTrue(avisos("DTE-CONT-08"))
			with como(self.administrador):
				contingencia_botones.terminar_contingencia(nombre)
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ENVIANDO)

	def test_quien_no_es_administrador_no_inicia(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				contingencia_botones.iniciar_contingencia(EMPRESA, 2)
		finally:
			frappe.set_user("Administrator")


class TestEntregaSinSello(PruebaContingencia):
	def test_sin_sello_y_luego_con_sello(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
			guardados = {a.nombre for a in frappe.get_doc("DTE", si.dte).archivos}
			self.assertTrue({f"{si.dte}-sin-sello.json", f"{si.dte}-sin-sello.pdf"} <= guardados)
			cola = frappe.get_doc("Email Queue", _dte(si.dte, "correo_cola").correo_cola)
			self.assertIn(f'filename="{si.dte}.pdf"', cola.message)
			self.assertIn("contingencia", cola.message.lower())
			sin_sello = json.loads(archivos.leer(si.dte, f"{si.dte}-sin-sello.json"))
			self.assertIsNone(sin_sello["selloRecibido"])
