"""ESP-008: reintentos, contingencia automática y manual, Evento de Contingencia, lotes, plazos y entrega sin sello.
El MH se simula por dirección (recepción, consulta, evento, lote y consulta de lote): ninguna prueba sale a la red."""

import datetime
import json
import time
import uuid
from contextlib import contextmanager
from unittest.mock import patch

import frappe

from erpnext_dte_sv import bitacora, conexion, conservacion, contingencia, emision, entrega
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.tests.test_factura_punta_a_punta import PruebaFactura
from erpnext_dte_sv.tests.test_firma_y_autenticacion import MH, avisos, como
from erpnext_dte_sv.tests.utils import EMPRESA, mensaje

CT = "Contingencia DTE"


def _codigo(jws):
	return json.loads(conservacion.contenido_firmado(jws))["identificacion"]["codigoGeneracion"]


class FalsoMH:
	"""El MH en memoria. caido: nada responde. perder: recibe pero la respuesta no llega (la del primer envío)."""

	def __init__(self):
		self.caido, self.perder, self.rechazar_evento, self.rechazar_lote = False, set(), None, False
		self.consulta_caida, self.duplicados_en_lote, self.invalidos_en_lote = False, set(), set()
		self.sellados, self.eventos, self.lotes, self.rutas = {}, {}, {}, []
		self.auth = MH()

	def _sello(self):
		return uuid.uuid4().hex[:40].upper()

	def _hora(self):
		return bitacora.ahora_sv().strftime("%d/%m/%Y %H:%M:%S")

	def _procesado(self, codigo):
		return {"version": 2, "ambiente": "00", "versionApp": 2, "estado": "PROCESADO", "codigoGeneracion": codigo,
			"selloRecibido": self.sellados[codigo], "fhProcesamiento": self._hora(), "clasificaMsg": "10",
			"codigoMsg": "001", "descripcionMsg": "RECIBIDO", "observaciones": []}

	def pedir_token(self, *args):
		return (None, None) if self.caido else self.auth(*args)

	def post(self, url, cuerpo, token, espera):
		ruta = url.split(".gob.sv", 1)[-1]
		self.rutas.append(ruta)
		if self.caido:
			return None, None
		if ruta == emision.RUTA_RECEPCION:
			codigo = cuerpo["codigoGeneracion"]
			if codigo in self.sellados:
				return 400, {"estado": "RECHAZADO", "codigoGeneracion": codigo, "codigoMsg": "004", "clasificaMsg": "11",
					"descripcionMsg": "[identificacion.codigoGeneracion] YA EXISTE UN REGISTRO CON ESE VALOR",
					"observaciones": [], "selloRecibido": None, "fhProcesamiento": self._hora()}
			self.sellados[codigo] = self._sello()
			if ("recepcion", codigo) in self.perder:
				self.perder.discard(("recepcion", codigo))
				return None, None
			return 200, self._procesado(codigo)
		if ruta == emision.RUTA_CONSULTA:
			if self.consulta_caida:
				return None, None
			codigo = cuerpo["codigoGeneracion"]
			if codigo in self.sellados:
				return 200, self._procesado(codigo)
			return 200, {"estado": None, "codigoMsg": "999", "descripcionMsg": "NO EXISTE"}
		if ruta == contingencia.RUTA_EVENTO:
			codigo = _codigo(cuerpo["documento"])
			if codigo in self.eventos:
				return 200, {"estado": "RECHAZADO", "fechaHora": self._hora(), "mensaje": "Error de validacion",
					"selloRecibido": None, "observaciones": [f"Ya existe envento de contingencia para codigo generacion: {codigo}"]}
			if self.rechazar_evento:
				texto, self.rechazar_evento = self.rechazar_evento, None
				return 200, {"estado": "RECHAZADO", "fechaHora": self._hora(), "mensaje": "Error de validacion",
					"selloRecibido": None, "observaciones": [texto]}
			self.eventos[codigo] = self._sello()
			if ("evento", codigo) in self.perder:
				self.perder.discard(("evento", codigo))
				return None, None
			return 200, {"estado": "RECIBIDO", "fechaHora": self._hora(), "mensaje": "Evento recibido",
				"selloRecibido": self.eventos[codigo], "observaciones": []}
		if ruta == contingencia.RUTA_LOTE and self.rechazar_lote:
			self.rechazar_lote = False
			return 400, {"estado": "RECHAZADO", "idEnvio": cuerpo["idEnvio"], "codigoMsg": "020",
				"descripcionMsg": "NIT DEL EMISOR NO COINCIDE"}
		if ruta == contingencia.RUTA_LOTE:
			codigo_lote = str(uuid.uuid4()).upper()
			self.lotes[codigo_lote] = [_codigo(d) for d in cuerpo["documentos"]]
			self.ultimo_lote = cuerpo
			if "lote" in self.perder:  # el MH lo procesa, la respuesta se pierde
				self.perder.discard("lote")
				for codigo in self.lotes[codigo_lote]:
					self.sellados.setdefault(codigo, self._sello())
				return None, None
			return 200, {"version": 2, "ambiente": "00", "estado": "RECIBIDO", "idEnvio": cuerpo["idEnvio"],
				"fhProcesamiento": self._hora(), "codigoLote": codigo_lote, "codigoMsg": "001", "descripcionMsg": "RECIBIDO"}
		raise AssertionError(f"ruta inesperada {ruta}")

	def get(self, url, token, espera):
		ruta = url.split(".gob.sv", 1)[-1]
		self.rutas.append(ruta)
		if self.caido:
			return None, None
		codigo_lote = ruta.rsplit("/", 1)[-1]
		procesados, rechazados = [], []
		for codigo in self.lotes[codigo_lote]:
			if codigo in self.duplicados_en_lote:
				rechazados.append({"estado": "RECHAZADO", "codigoGeneracion": codigo, "codigoMsg": "004", "clasificaMsg": "11",
					"descripcionMsg": "[identificacion.codigoGeneracion] YA EXISTE UN REGISTRO CON ESE VALOR",
					"selloRecibido": None, "fhProcesamiento": self._hora(), "observaciones": []})
				continue
			if codigo in self.invalidos_en_lote:
				rechazados.append({"estado": "RECHAZADO", "codigoGeneracion": codigo, "codigoMsg": "096", "clasificaMsg": "20",
					"descripcionMsg": "DATO INVALIDO", "selloRecibido": None, "fhProcesamiento": self._hora(),
					"observaciones": []})
				continue
			self.sellados.setdefault(codigo, self._sello())
			procesados.append(self._procesado(codigo))
		return 200, {"procesados": procesados, "rechazados": rechazados}


@contextmanager
def mh(falso=None):
	falso = falso or FalsoMH()
	with patch.object(conexion, "_pedir", falso.pedir_token), patch.object(emision, "_post", falso.post), \
		patch.object(emision, "_get", falso.get), patch.object(time, "sleep", lambda s: None), \
		patch.object(frappe, "enqueue", lambda *a, **kw: falso.__dict__.setdefault("cola", []).append((a, kw))):
		yield falso


def _dte(nombre, *campos):
	return frappe.db.get_value("DTE", nombre, list(campos), as_dict=True)


def _firmado(nombre, archivo):
	return json.loads(conservacion.contenido_firmado(conservacion.leer(nombre, archivo).decode()))


class PruebaContingencia(PruebaFactura):
	def contingencia_automatica(self, falso):
		"""Una venta que el MH recibe sin responder: tres envíos y la contingencia automática."""
		si = self.validada()
		falso.caido = True
		falso.auth.llamadas.clear()
		emision.emitir(si.dte)  # el token ya estaba: falla la recepción, no la autenticación
		self.assertEqual(_dte(si.dte, "estado").estado, "Transmitiendo")
		contingencia.reintentar(si.dte)
		return si


class TestReintentos(PruebaContingencia):
	def test_sin_respuesta_tres_envios_y_contingencia_con_dte_regenerado(self):
		with mh() as falso:
			conexion.obtener_token(EMPRESA)  # token guardado: la caída la detecta la recepción
			si = self.contingencia_automatica(falso)
		self.assertEqual(falso.rutas.count(emision.RUTA_RECEPCION), rc.MAX_ENVIOS)
		d = _dte(si.dte, "estado", "envios", "contingencia", "documento_vigente", "etapa_contingencia", "numero_control",
			"consultar_antes_evento")
		self.assertEqual((d.estado, d.envios, d.documento_vigente, d.etapa_contingencia, d.consultar_antes_evento),
			("Contingencia", 3, "Contingencia", rc.SIN_INFORMAR, 1))
		c = frappe.get_doc(CT, d.contingencia)
		self.assertEqual((c.estado, c.como, c.tipo_contingencia), (rc.ACTIVA, "Automática", "1 · " + rc.TIPOS[1]))
		original = _firmado(si.dte, f"{si.dte}.jws")
		regenerado = _firmado(si.dte, f"{si.dte}-contingencia.jws")
		self.assertEqual(original["identificacion"]["tipoModelo"], 1)
		self.assertEqual({k: regenerado["identificacion"][k] for k in ("tipoModelo", "tipoOperacion", "tipoContingencia")},
			{"tipoModelo": 2, "tipoOperacion": 2, "tipoContingencia": 1})
		for k in ("codigoGeneracion", "numeroControl", "fecEmi", "horEmi"):
			self.assertEqual(regenerado["identificacion"][k], original["identificacion"][k])
		self.assertEqual(regenerado["cuerpoDocumento"], original["cuerpoDocumento"])
		self.assertTrue(avisos("DTE-CONT-01"))
		si.reload()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.cancel()
		self.assertIn("DTE-ORIGEN-01", mensaje(cm))

	def test_la_consulta_encuentra_el_sello_perdido_y_no_reenvia(self):
		with mh() as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))
			emision.emitir(si.dte)
			contingencia.reintentar(si.dte)
		self.assertEqual(falso.rutas.count(emision.RUTA_RECEPCION), 1)
		d = _dte(si.dte, "estado", "sello", "envios")
		self.assertEqual((d.estado, d.sello, d.envios), ("Procesado", falso.sellados[si.dte], 1))
		self.assertFalse(frappe.db.exists(CT))

	def test_un_004_de_un_dte_ya_sellado_queda_procesado(self):
		with mh() as falso:
			si = self.validada()
			falso.sellados[si.dte] = "SELLO" + "0" * 35  # el MH ya lo tenía de un envío cuya respuesta se perdió
			emision.emitir(si.dte)
		d = _dte(si.dte, "estado", "sello")
		self.assertEqual((d.estado, d.sello), ("Procesado", "SELLO" + "0" * 35))

	def test_token_sin_respuesta_inicia_la_contingencia_y_la_venta_se_emite_sin_transmitir(self):
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			self.assertEqual(falso.auth.llamadas, [])  # el MH caído no recibe nada
			d = _dte(si.dte, "estado", "contingencia", "documento_vigente")
			self.assertEqual((d.estado, d.documento_vigente), ("Contingencia", "Original"))
			firmado = _firmado(si.dte, f"{si.dte}.jws")
			self.assertEqual((firmado["identificacion"]["tipoModelo"], firmado["identificacion"]["tipoContingencia"]), (2, 1))
			self.assertNotIn(emision.RUTA_RECEPCION, falso.rutas)
			# La siguiente venta no pide token: firmar no lo necesita.
			otra = self.validada()
			emision.emitir(otra.dte)
			self.assertEqual(_dte(otra.dte, "contingencia").contingencia, d.contingencia)
		self.assertEqual(frappe.db.count(CT), 1)


class TestRegularizacion(PruebaContingencia):
	def test_mh_vuelve_evento_lote_y_sellos(self):
		with mh() as falso:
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
			self.assertIn(("default", f"dte-regularizar-{nombre}"), [(kw.get("queue"), kw.get("job_id")) for _, kw in falso.cola])
			self.assertTrue(c.fin and c.evento_hasta)
			contingencia.regularizar(nombre)

			evento = _dte(primera.dte, "evento").evento
			ev = _dte(evento, "estado", "clase", "sello", "lotes_hasta", "punto_de_venta")
			self.assertEqual((ev.estado, ev.clase, ev.punto_de_venta), ("Procesado", "Evento de Contingencia", self.pdv.name))
			doc_evento = _firmado(evento, f"{evento}.jws")
			self.assertEqual(rc.problemas_evento(doc_evento), [])
			self.assertEqual({d["codigoGeneracion"] for d in doc_evento["detalleDTE"]}, {primera.dte, segunda.dte})
			self.assertEqual((doc_evento["emisor"]["codEstableMH"], doc_evento["emisor"]["numeroDocResponsable"]),
				("M001", "012345678"))
			# El lote lleva la versión vigente de cada DTE: la regenerada de la primera y el original de la segunda.
			self.assertEqual(falso.ultimo_lote["version"], rc.VERSION_LOTE)
			enviados = {_codigo(d): d for d in falso.ultimo_lote["documentos"]}
			self.assertEqual(enviados[primera.dte], conservacion.leer(primera.dte, f"{primera.dte}-contingencia.jws").decode())
			self.assertEqual(enviados[segunda.dte], conservacion.leer(segunda.dte, f"{segunda.dte}.jws").decode())
			self.assertEqual(_dte(primera.dte, "etapa_contingencia").etapa_contingencia, rc.EN_LOTE)

			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value("Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1))
			frappe.db.commit()
			contingencia.regularizar(nombre)

		for si in (primera, segunda):
			d = _dte(si.dte, "estado", "sello", "etapa_contingencia")
			self.assertEqual((d.estado, d.sello, d.etapa_contingencia), ("Procesado", falso.sellados[si.dte], None))
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.CERRADA)
		self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Consultado")
		archivo = json.loads(conservacion.leer(primera.dte, f"{primera.dte}.json"))
		self.assertEqual(archivo["identificacion"]["tipoModelo"], 2)  # el Archivo DTE es el que selló el lote
		self.assertEqual(bitacora.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})

	def test_evento_rechazado_se_corrige_y_se_envia_con_el_mismo_codigo(self):
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			falso.rechazar_evento = "Nombre del responsable no valido"
			contingencia.revisar()
			contingencia.regularizar(nombre)
			evento = _dte(si.dte, "evento").evento
			self.assertEqual(_dte(evento, "estado").estado, "Rechazado")
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.EVENTO_RECHAZADO)
			self.assertTrue(avisos("DTE-CONT-03"))
			with como(self.administrador):
				contingencia.enviar_evento_de_nuevo(evento)
		self.assertEqual(_dte(evento, "estado").estado, "Procesado")
		self.assertEqual(_dte(si.dte, "evento").evento, evento)
		self.assertIn(evento, falso.eventos)

	def test_evento_repetido_en_un_reenvio_queda_procesado_sin_sello(self):
		"""PMH-20: el primer envío llegó, la respuesta no; el reenvío se rechaza citando el código del propio evento."""
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			contingencia.revisar()
			original = falso.post

			def perder_evento(url, cuerpo, token, espera):
				if url.endswith(contingencia.RUTA_EVENTO):
					falso.perder.add(("evento", _codigo(cuerpo["documento"])))
				return original(url, cuerpo, token, espera)

			with patch.object(emision, "_post", perder_evento):
				contingencia.crear_evento(nombre, self.pdv.name, [si.dte])
			evento = _dte(si.dte, "evento").evento
			self.assertEqual(_dte(evento, "estado").estado, "Transmitiendo")
			contingencia.regularizar(nombre)
		ev = _dte(evento, "estado", "sello", "situacion")
		self.assertEqual((ev.estado, ev.sello), ("Procesado", None))
		self.assertIn("ya lo tenía", ev.situacion)
		self.assertIn(_dte(si.dte, "etapa_contingencia").etapa_contingencia, (rc.INFORMADO, rc.EN_LOTE))

	def test_establecimiento_sin_responsable_no_arma_el_evento(self):
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			frappe.db.set_value("Establecimiento DTE", self.est.name, "responsable_nombre", None)
			frappe.db.commit()
			falso.caido = False
			contingencia.revisar()
			contingencia.regularizar(nombre)
		self.assertIsNone(_dte(si.dte, "evento").evento)
		self.assertTrue(avisos("DTE-CONT-09"))
		self.assertEqual(contingencia.sin_responsable(EMPRESA), [self.est.name])

	def test_plazo_vencido_detiene_y_la_prorroga_reanuda(self):
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			frappe.db.set_value(CT, nombre, "evento_hasta", bitacora.ahora_sv() - datetime.timedelta(minutes=1))
			frappe.db.commit()
			contingencia.regularizar(nombre)
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.DETENIDA)
			self.assertEqual(_dte(si.dte, "transmision_detenida", "evento").transmision_detenida, 1)
			self.assertIsNone(_dte(si.dte, "evento").evento)
			self.assertTrue(avisos("DTE-CONT-05"))
			with como(self.administrador):
				comprobante = frappe.get_doc({"doctype": "File", "file_name": "prorroga.txt", "content": b"autorizacion del MH",
					"is_private": 1}).insert(ignore_permissions=True)
				contingencia.registrar_prorroga(nombre, bitacora.ahora_sv().date(), "MH-2026-1",
					bitacora.ahora_sv() + datetime.timedelta(days=2), comprobante.file_url)
			self.assertEqual(_dte(si.dte, "transmision_detenida").transmision_detenida, 0)
			contingencia.regularizar(nombre)
		self.assertEqual(_dte(_dte(si.dte, "evento").evento, "estado").estado, "Procesado")
		self.assertEqual(frappe.db.get_value("File", comprobante.name, "attached_to_name"), nombre)


class TestCasosDeBorde(PruebaContingencia):
	def caida(self, falso):
		falso.caido = True
		si = self.validada()
		emision.emitir(si.dte)
		if _dte(si.dte, "estado").estado == "Transmitiendo":  # con token guardado, la caída la detecta la recepción
			contingencia.reintentar(si.dte)
		return si, _dte(si.dte, "contingencia").contingencia

	def test_el_mh_cae_otra_vez_mientras_se_informa_la_anterior(self):
		with mh() as falso:
			primera, anterior = self.caida(falso)
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			self.assertEqual(frappe.db.get_value(CT, anterior, "estado"), rc.ENVIANDO)
			segunda, nueva = self.caida(falso)
			self.assertNotEqual(nueva, anterior)
			self.assertEqual(frappe.db.get_value(CT, nueva, "estado"), rc.ACTIVA)
			falso.caido = False
			contingencia.regularizar(anterior)
		evento = _dte(primera.dte, "evento").evento
		self.assertEqual(frappe.get_all("DTE", filters={"evento": evento}, pluck="name"), [primera.dte])
		self.assertIsNone(_dte(segunda.dte, "evento").evento)

	def test_credenciales_rechazadas_en_los_reintentos_no_llevan_a_contingencia(self):
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			si = self.validada()
			falso.caido = True
			emision.emitir(si.dte)
			falso.caido = False
			conexion.borrar_token(EMPRESA, "Pruebas")
			frappe.db.commit()
			falso.auth.http, falso.auth.cuerpo = 200, {"status": "ERROR", "body": {"estado": "RECHAZADO",
				"codigoMsg": "100", "descripcionMsg": "USUARIO O CONTRASEÑA INCORRECTA"}}
			contingencia.reintentar(si.dte)
		self.assertEqual(_dte(si.dte, "estado").estado, "Transmitiendo")
		self.assertFalse(frappe.db.exists(CT))

	def test_envio_interrumpido_se_retoma_con_los_reintentos(self):
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			si = self.validada()
			falso.caido = True
			emision.emitir(si.dte)
			falso.cola = []
			frappe.db.set_value("DTE", si.dte, "ultimo_envio", frappe.utils.add_to_date(None, minutes=-3))
			frappe.db.commit()
			contingencia.revisar()
		self.assertIn(f"dte-reintentos-{si.dte}", [kw.get("job_id") for _, kw in falso.cola])

	def test_consulta_previa_original_sellado_vale_el_original(self):
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.sellados[si.dte] = "ORIGINAL" + "0" * 32  # el primer envío sí llegó
			falso.caido = False
			contingencia.revisar()
			contingencia.regularizar(nombre)
		d = _dte(si.dte, "estado", "sello", "documento_vigente", "evento")
		self.assertEqual((d.estado, d.sello, d.documento_vigente, d.evento), ("Procesado", "ORIGINAL" + "0" * 32,
			"Original", None))
		self.assertTrue(avisos("DTE-CONT-07"))
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.CERRADA)

	def test_lote_rechazado_completo_espera_el_boton(self):
		with mh() as falso:
			si, nombre = self.caida(falso)
			falso.caido = False
			falso.rechazar_lote = True
			contingencia.revisar()
			contingencia.regularizar(nombre)
			self.assertTrue(avisos("DTE-CONT-10"))
			self.assertEqual(frappe.db.get_value(CT, nombre, "lotes_detenidos"), 1)
			lotes = frappe.db.count("Lote DTE")
			contingencia.regularizar(nombre)
			self.assertEqual(frappe.db.count("Lote DTE"), lotes)  # no sale otro lote sin el botón
			with como(self.administrador):
				contingencia.enviar_lotes_pendientes(nombre)
			contingencia.regularizar(nombre)
		self.assertEqual(frappe.db.count("Lote DTE"), lotes + 1)
		self.assertEqual(_dte(si.dte, "etapa_contingencia").etapa_contingencia, rc.EN_LOTE)

	def test_informe_tecnico_antes_del_evento(self):
		with mh() as falso:
			si, nombre = self.caida(falso)
			frappe.db.set_value(CT, nombre, "inicio", bitacora.ahora_sv() - datetime.timedelta(hours=73))
			frappe.db.commit()
			falso.caido = False
			contingencia.revisar()
			self.assertTrue(avisos("DTE-CONT-02"))
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ESPERANDO_INFORME)
			contingencia.regularizar(nombre)
			self.assertIsNone(_dte(si.dte, "evento").evento)
			with como(self.administrador):
				comprobante = frappe.get_doc({"doctype": "File", "file_name": "informe.txt", "content": b"informe",
					"is_private": 1}).insert(ignore_permissions=True)
				contingencia.confirmar_informe(nombre, bitacora.ahora_sv().date(), comprobante.file_url)
			contingencia.regularizar(nombre)
		self.assertEqual(_dte(_dte(si.dte, "evento").evento, "estado").estado, "Procesado")

	def test_programador_detenido_avisa(self):
		with mh() as falso:
			self.caida(falso)
			frappe.db.set_global(contingencia.ULTIMA_REVISION, str(bitacora.ahora_sv() - datetime.timedelta(minutes=20)))
			frappe.db.commit()
			self.assertTrue(contingencia.sin_revision())
			self.assertTrue(contingencia.resumen_emisor(EMPRESA)["sin_revision"])

	def test_formato_del_mh_muestra_los_valores_de_contingencia(self):
		from erpnext_dte_sv import impresion

		grupos = dict(impresion.valores(EMPRESA))
		filas = dict(grupos["Contingencia"])
		self.assertIn(f"unos {rc.tiempo_hasta_contingencia(8)} s", filas["Tiempo hasta entrar en contingencia"])
		self.assertIn(f"{rc.MAX_POR_EVENTO} DTE por evento", filas["Límites"])
		direcciones = dict(grupos["Direcciones del MH"])
		self.assertTrue(any(v.endswith(contingencia.RUTA_LOTE) for v in direcciones.values()))


class TestCorreccionesDeLaRevision(PruebaContingencia):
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
		"""A1: el sello que trae la consulta es del lote (modelo 2), no del original."""
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)  # regenerado: documento vigente «Contingencia»
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			falso.perder.add("lote")
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			contingencia.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Envío sin respuesta")
			frappe.db.set_value("Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1))
			frappe.db.commit()
			contingencia.regularizar(nombre)
		d = _dte(si.dte, "estado", "documento_vigente", "sello")
		self.assertEqual((d.estado, d.documento_vigente, d.sello), ("Procesado", "Contingencia", falso.sellados[si.dte]))
		self.assertEqual(json.loads(conservacion.leer(si.dte, f"{si.dte}.json"))["identificacion"]["tipoModelo"], 2)
		self.assertFalse(avisos("DTE-CONT-07"))

	def test_lote_que_quedo_enviado_se_retoma(self):
		"""A2: el trabajo murió después de crear el lote y antes de la respuesta."""
		with mh() as falso:
			si, nombre = self.informado(falso)
			contingencia._consulta_previa(nombre)
			contingencia._enviar_eventos(nombre, set())
			evento = _dte(si.dte, "evento").evento
			with patch.object(emision, "llamar_mh", side_effect=SystemExit):
				with self.assertRaises(SystemExit):
					contingencia.enviar_lote(nombre, evento, [si.dte])
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Enviado")
			frappe.db.set_value("Lote DTE", lote, "envio", frappe.utils.add_to_date(None, minutes=-15))
			frappe.db.commit()
			contingencia.regularizar(nombre)  # el MH no lo tiene: vuelve a «Informado» y sale en un lote nuevo
			self.assertEqual(frappe.db.get_value("Lote DTE", lote, "estado"), "Consultado")
			contingencia.regularizar(nombre)  # los lotes salen antes de consultar: el nuevo, en la vuelta siguiente
			nuevo = frappe.get_all("Lote DTE", filters={"contingencia": nombre, "name": ["!=", lote]}, pluck="name")[0]
			frappe.db.set_value("Lote DTE", nuevo, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1))
			frappe.db.commit()
			contingencia.regularizar(nombre)
		self.assertEqual(_dte(si.dte, "estado").estado, "Procesado")

	def test_dte_en_vuelo_con_la_contingencia_activa_hace_una_sola_consulta(self):
		"""M2, decisión del 19/12/2026."""
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			primera = self.contingencia_automatica(falso)
			cont = _dte(primera.dte, "contingencia").contingencia
			en_vuelo = self.validada()
			frappe.db.set_value("DTE", en_vuelo.dte, "estado", "Pendiente")
			with patch.object(contingencia, "activa", return_value=None):  # validada antes de la contingencia
				emision.emitir(en_vuelo.dte)
			self.assertEqual(_dte(en_vuelo.dte, "estado").estado, "Transmitiendo")
			antes = len(falso.rutas)
			contingencia.reintentar(en_vuelo.dte)
			self.assertEqual(falso.rutas[antes:], [emision.RUTA_CONSULTA])  # una consulta, sin reenvíos
			self.assertEqual(_dte(en_vuelo.dte, "estado", "contingencia").contingencia, cont)

			# El MH contesta que no lo tiene: está vivo; un envío normal y queda sellado.
			otra = self.validada()
			with patch.object(contingencia, "activa", return_value=None):
				emision.emitir(otra.dte)
			falso.caido = False
			contingencia.reintentar(otra.dte)
		self.assertEqual(_dte(otra.dte, "estado").estado, "Procesado")

	def test_004_en_el_lote_sin_respuesta_de_la_consulta_queda_por_confirmar(self):
		with mh() as falso:
			si, nombre = self.informado(falso)
			falso.duplicados_en_lote.add(si.dte)
			contingencia.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value("Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1))
			frappe.db.commit()
			falso.consulta_caida = True
			contingencia.regularizar(nombre)
			d = _dte(si.dte, "estado", "rechazo_004")
			self.assertEqual((d.estado, d.rechazo_004), ("Contingencia", 1))
			# Responde la consulta: el MH lo tiene sellado (el 004 era por un envío anterior).
			falso.consulta_caida = False
			falso.sellados[si.dte] = "SELLO" + "4" * 35
			contingencia.revisar()
		d = _dte(si.dte, "estado", "sello", "rechazo_004")
		self.assertEqual((d.estado, d.sello, d.rechazo_004), ("Procesado", "SELLO" + "4" * 35, 0))

	def test_contingencia_cerrada_cuenta_los_rechazados_en_la_situacion(self):
		with mh() as falso:
			si, nombre = self.informado(falso)
			falso.invalidos_en_lote.add(si.dte)
			contingencia.regularizar(nombre)
			lote = frappe.get_all("Lote DTE", filters={"contingencia": nombre}, pluck="name")[0]
			frappe.db.set_value("Lote DTE", lote, "proxima_consulta", frappe.utils.add_to_date(None, minutes=-1))
			frappe.db.commit()
			contingencia.regularizar(nombre)
		self.assertEqual(_dte(si.dte, "estado").estado, "Rechazado")
		c = frappe.db.get_value(CT, nombre, ["estado", "situacion"], as_dict=True)
		self.assertEqual(c.estado, rc.CERRADA)
		self.assertIn("1 fue rechazado", c.situacion)

	def test_credenciales_rechazadas_en_la_regularizacion_detienen_sin_llenar_la_bitacora(self):
		with mh() as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)  # regenerado: pide consulta previa
			nombre = _dte(si.dte, "contingencia").contingencia
			falso.caido = False
			with patch.object(contingencia, "encolar_regularizacion", lambda n: None):
				contingencia.revisar()
			conexion.borrar_token(EMPRESA, "Pruebas")
			frappe.db.commit()
			falso.auth.http, falso.auth.cuerpo = 200, {"status": "ERROR", "body": {"estado": "RECHAZADO",
				"codigoMsg": "100", "descripcionMsg": "USUARIO O CONTRASEÑA INCORRECTA"}}
			for _ in range(3):
				contingencia.regularizar(nombre)
		self.assertIsNone(_dte(si.dte, "evento").evento)
		self.assertEqual(frappe.db.count("Bitacora DTE", {"dte": si.dte, "tipo": "Consulta en el MH",
			"detalle": ["like", "%consulta previa%"]}), 1)

	def test_evento_rechazado_a_tiempo_no_se_detiene_por_el_plazo_del_evento(self):
		"""M6: al evento rechazado solo le aplica «Corregir evento hasta»."""
		with mh() as falso:
			si, nombre = self.informado(falso)
			falso.rechazar_evento = "Documento del responsable no valido"
			contingencia.regularizar(nombre)
			evento = _dte(si.dte, "evento").evento
			self.assertIn("Documento del responsable no valido", _dte(evento, "situacion").situacion)  # M5
			frappe.db.set_value(CT, nombre, "evento_hasta", bitacora.ahora_sv() - datetime.timedelta(minutes=1))
			frappe.db.commit()
			contingencia.regularizar(nombre)
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.EVENTO_RECHAZADO)
		self.assertEqual(_dte(si.dte, "transmision_detenida").transmision_detenida, 0)

	def test_el_comprobante_tiene_que_ser_un_archivo_propio_y_privado(self):
		"""M7: no se toma el adjunto de otro documento."""
		with mh() as falso:
			si, nombre = self.informado(falso)
			frappe.db.set_value(CT, nombre, {"estado": rc.ESPERANDO_INFORME, "informe_requerido": 1})
			ajeno = frappe.get_doc({"doctype": "File", "file_name": "ajeno.txt", "content": b"x", "is_private": 1,
				"attached_to_doctype": "Sales Invoice", "attached_to_name": si.name}).insert(ignore_permissions=True)
			frappe.db.commit()
			with como(self.administrador), self.assertRaises(frappe.ValidationError):
				contingencia.confirmar_informe(nombre, bitacora.ahora_sv().date(), ajeno.file_url)
		self.assertEqual(frappe.db.get_value("File", ajeno.name, "attached_to_name"), si.name)


class TestContingenciaManual(PruebaContingencia):
	def test_iniciar_emitir_sin_transmitir_y_terminar(self):
		with mh() as falso, como(self.administrador):
			with self.assertRaises(frappe.ValidationError):
				contingencia.iniciar_contingencia(EMPRESA, rc.TIPO_OTRO)  # «Otro» pide motivo
			nombre = contingencia.iniciar_contingencia(EMPRESA, 2, hasta=None)
			with self.assertRaises(frappe.ValidationError):
				contingencia.iniciar_contingencia(EMPRESA, 2)  # solo una Activa por emisor y ambiente
			c = frappe.get_doc(CT, nombre)
			self.assertEqual((c.como, c.iniciada_por, c.tipo_contingencia), ("Manual", self.administrador,
				"2 · " + rc.TIPOS[2]))
		with mh() as falso:
			si = self.validada()
			emision.emitir(si.dte)
			self.assertNotIn(emision.RUTA_RECEPCION, falso.rutas)
			self.assertEqual(_firmado(si.dte, f"{si.dte}.jws")["identificacion"]["tipoContingencia"], 2)
			# El MH responde, pero una contingencia manual sin «Hasta» no termina sola: solo recuerda (DTE-CONT-08).
			contingencia.revisar()
			self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ACTIVA)
			self.assertTrue(avisos("DTE-CONT-08"))
			with como(self.administrador):
				contingencia.terminar_contingencia(nombre)
		self.assertEqual(frappe.db.get_value(CT, nombre, "estado"), rc.ENVIANDO)

	def test_quien_no_es_administrador_no_inicia(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				contingencia.iniciar_contingencia(EMPRESA, 2)
		finally:
			frappe.set_user("Administrator")


class TestEntregaSinSello(PruebaContingencia):
	def test_sin_sello_y_luego_con_sello(self):
		with mh() as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			entrega.generar_y_entregar(si.dte)
			archivos = {a.nombre for a in frappe.get_doc("DTE", si.dte).archivos}
			self.assertTrue({f"{si.dte}-sin-sello.json", f"{si.dte}-sin-sello.pdf"} <= archivos)
			cola = frappe.get_doc("Email Queue", _dte(si.dte, "correo_cola").correo_cola)
			self.assertIn(f'filename="{si.dte}.pdf"', cola.message)
			self.assertIn("contingencia", cola.message.lower())
			sin_sello = json.loads(conservacion.leer(si.dte, f"{si.dte}-sin-sello.json"))
			self.assertIsNone(sin_sello["selloRecibido"])
