"""El Ministerio de Hacienda simulado para las pruebas: ninguna prueba sale a la red."""

import base64
import json
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

import frappe

from erpnext_dte_sv import archivos, bitacora, conexion, regularizacion, transmision
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei


def jwt(horas=24):
	ahora = int(time.time())
	contenido = base64.urlsafe_b64encode(json.dumps({"iat": ahora, "exp": ahora + horas * 3600}).encode())
	return f"Bearer eyJhbGciOiJIUzUxMiJ9.{contenido.rstrip(b'=').decode()}.x"


def rechazo(codigo, texto="ERROR CONTACTAR CON SOPORTE TÉCNICO"):
	return {"status": "ERROR", "body": {"estado": "RECHAZADO", "codigoMsg": codigo, "descripcionMsg": texto}}


def _identificacion(jws):
	return json.loads(archivos.contenido_firmado(jws))["identificacion"]


def codigo_de(jws):
	return _identificacion(jws)["codigoGeneracion"]


class SimuladorMH:
	"""El MH en memoria: autenticación, recepción, consulta, evento de contingencia y lotes.
	http, cuerpo y espera programan /seguridad/auth. caido: nada responde. perder: recibe pero la respuesta no llega
	(la del primer envío). rechazar_recepcion: toda recepción responde con ese rechazo."""

	def __init__(self, http=200, cuerpo=None, espera=0):
		self.http, self.espera, self.llamadas, self.candado = http, espera, [], threading.Lock()
		self.cuerpo = (
			cuerpo
			if cuerpo is not None
			else {"status": "OK", "body": {"token": jwt(), "tokenType": "Bearer"}}
		)
		self.rechazo_recepcion, self.recibidos, self.cola = None, [], []
		self.caido, self.perder, self.rechazar_evento, self.rechazar_lote = False, set(), None, False
		self.consulta_caida, self.duplicados_en_lote, self.invalidos_en_lote = False, set(), set()
		# El MH rechaza con 004 un número de control que ya usó otro DTE: {número: código que lo usó}.
		self.numeros, self.numero_repetido_en_lote = {}, set()
		self.sellados, self.eventos, self.lotes, self.rutas = {}, {}, {}, []
		self.horas = {}  # {código: cuándo lo selló}: la consulta la repite, también si pasan días
		# Invalidación: eventos sellados, DTE invalidados y un rechazo programado (código, texto).
		self.invalidaciones, self.invalidados, self.rechazar_invalidacion = {}, set(), None

	def _sello(self):
		return (uuid.uuid4().hex + uuid.uuid4().hex)[:40].upper()  # el sello del MH tiene 40 caracteres

	def _hora(self):
		return bitacora.ahora_sv().strftime("%d/%m/%Y %H:%M:%S")

	def _sellar(self, codigo):
		self.sellados.setdefault(codigo, self._sello())
		self.horas.setdefault(codigo, self._hora())

	def sellar(self, codigo):
		"""El MH lo recibió por otro lado."""
		self._sellar(codigo)

	def _procesado(self, codigo):
		return {
			"version": 2,
			"ambiente": "00",
			"versionApp": 2,
			"estado": "PROCESADO",
			"codigoGeneracion": codigo,
			"selloRecibido": self.sellados[codigo],
			"fhProcesamiento": self.horas.get(codigo) or self._hora(),
			"clasificaMsg": "10",
			"codigoMsg": "001",
			"descripcionMsg": "RECIBIDO",
			"observaciones": [],
		}

	def _usa_numero_de_otro(self, jws):
		ident = _identificacion(jws)
		numero, codigo = ident.get("numeroControl"), ident["codigoGeneracion"]  # el retorno no lleva número
		return bool(numero) and self.numeros.setdefault(numero, codigo) != codigo

	def _repetido(self, codigo, campo):
		return {
			"estado": "RECHAZADO",
			"codigoGeneracion": codigo,
			"codigoMsg": "004",
			"clasificaMsg": "11",
			"descripcionMsg": f"[identificacion.{campo}] YA EXISTE UN REGISTRO CON ESE VALOR",
			"observaciones": [],
			"selloRecibido": None,
			"fhProcesamiento": self._hora(),
		}

	def rechazar_recepcion(self, codigo, descripcion):
		self.rechazo_recepcion = (codigo, descripcion)
		return self

	def pedir_token(self, ambiente, usuario, contrasena):
		if self.caido:
			return None, None
		with self.candado:
			self.llamadas.append((ambiente, usuario, contrasena))
		time.sleep(self.espera)
		return self.http, self.cuerpo

	def post(self, url, cuerpo, token, espera):
		ruta = url.split(".gob.sv", 1)[-1]
		self.rutas.append(ruta)
		if self.caido:
			return None, None
		if ruta == transmision.RUTA_RECEPCION:
			codigo = cuerpo["codigoGeneracion"]
			self.recibidos.append(cuerpo)
			if self.rechazo_recepcion:
				return 200, {
					"version": 2,
					"ambiente": "00",
					"versionApp": 2,
					"estado": "RECHAZADO",
					"codigoGeneracion": codigo,
					"selloRecibido": None,
					"fhProcesamiento": self._hora(),
					"clasificaMsg": "10",
					"codigoMsg": self.rechazo_recepcion[0],
					"descripcionMsg": self.rechazo_recepcion[1],
					"observaciones": [],
				}
			if codigo in self.sellados:
				return 400, self._repetido(codigo, "codigoGeneracion")
			if self._usa_numero_de_otro(cuerpo["documento"]):
				return 400, self._repetido(codigo, "numeroControl")
			self._sellar(codigo)
			if ("recepcion", codigo) in self.perder:
				self.perder.discard(("recepcion", codigo))
				return None, None
			return 200, self._procesado(codigo)
		if ruta == transmision.RUTA_CONSULTA:
			if self.consulta_caida:
				return None, None
			codigo = cuerpo["codigoGeneracion"]
			if codigo in self.sellados:
				return 200, self._procesado(codigo)
			return 200, {"estado": None, "codigoMsg": "999", "descripcionMsg": "NO EXISTE"}
		if ruta == regularizacion.RUTA_EVENTO:
			codigo = codigo_de(cuerpo["documento"])
			if codigo in self.eventos:
				return 200, {
					"estado": "RECHAZADO",
					"fechaHora": self._hora(),
					"mensaje": "Error de validacion",
					"selloRecibido": None,
					"observaciones": [f"Ya existe envento de contingencia para codigo generacion: {codigo}"],
				}
			if self.rechazar_evento:
				texto, self.rechazar_evento = self.rechazar_evento, None
				return 200, {
					"estado": "RECHAZADO",
					"fechaHora": self._hora(),
					"mensaje": "Error de validacion",
					"selloRecibido": None,
					"observaciones": [texto],
				}
			self.eventos[codigo] = self._sello()
			if ("evento", codigo) in self.perder:
				self.perder.discard(("evento", codigo))
				return None, None
			return 200, {
				"estado": "RECIBIDO",
				"fechaHora": self._hora(),
				"mensaje": "Evento recibido",
				"selloRecibido": self.eventos[codigo],
				"observaciones": [],
			}
		if ruta == rei.RUTA:
			return self._invalidar(cuerpo)
		if ruta == regularizacion.RUTA_LOTE and self.rechazar_lote:
			self.rechazar_lote = False
			return 400, {
				"estado": "RECHAZADO",
				"idEnvio": cuerpo["idEnvio"],
				"codigoMsg": "020",
				"descripcionMsg": "NIT DEL EMISOR NO COINCIDE",
			}
		if ruta == regularizacion.RUTA_LOTE:
			codigo_lote = str(uuid.uuid4()).upper()
			self.lotes[codigo_lote] = [codigo_de(d) for d in cuerpo["documentos"]]
			self.numero_repetido_en_lote |= {
				codigo_de(d) for d in cuerpo["documentos"] if self._usa_numero_de_otro(d)
			}
			self.ultimo_lote = cuerpo
			if "lote" in self.perder:  # el MH lo procesa, la respuesta se pierde
				self.perder.discard("lote")
				for codigo in self.lotes[codigo_lote]:
					self._sellar(codigo)
				return None, None
			return 200, {
				"version": 2,
				"ambiente": "00",
				"estado": "RECIBIDO",
				"idEnvio": cuerpo["idEnvio"],
				"fhProcesamiento": self._hora(),
				"codigoLote": codigo_lote,
				"codigoMsg": "001",
				"descripcionMsg": "RECIBIDO",
			}
		raise AssertionError(f"ruta inesperada {ruta}")

	def _invalidar(self, cuerpo):
		"""Como el MH en PMH-29, 11, 11b y 32: 004 si el evento ya está, 015 si el DTE ya lo invalidó otro evento."""
		self.ultima_invalidacion = cuerpo
		evento = json.loads(archivos.contenido_firmado(cuerpo["documento"]))
		codigo, dte = evento["identificacion"]["codigoGeneracion"], evento["documento"]["codigoGeneracion"]
		base = {"version": 2, "ambiente": "00", "codigoGeneracion": codigo, "fhProcesamiento": self._hora()}
		if codigo in self.invalidaciones:
			return 400, {
				**base,
				"estado": "RECHAZADO",
				"codigoMsg": "004",
				"selloRecibido": None,
				"descripcionMsg": "[identificacion.codigoGeneracion] YA EXISTE UN REGISTRO CON ESE VALOR",
			}
		if dte in self.invalidados:
			return 400, {
				**base,
				"estado": "RECHAZADO",
				"codigoMsg": "015",
				"selloRecibido": None,
				"descripcionMsg": "DOCUMENTO YA INVALIDADO",
			}
		if self.rechazar_invalidacion:
			(codigo_msg, texto), self.rechazar_invalidacion = self.rechazar_invalidacion, None
			return 400, {
				**base,
				"estado": "RECHAZADO",
				"codigoMsg": codigo_msg,
				"selloRecibido": None,
				"descripcionMsg": texto,
				"observaciones": [],
			}
		self.invalidaciones[codigo] = self._sello()
		self.invalidados.add(dte)
		if ("invalidacion", codigo) in self.perder:
			self.perder.discard(("invalidacion", codigo))
			return None, None
		return 200, {
			**base,
			"estado": "PROCESADO",
			"selloRecibido": self.invalidaciones[codigo],
			"codigoMsg": "001",
			"clasificaMsg": "10",
			"descripcionMsg": "RECIBIDO",
			"observaciones": [],
		}

	def get(self, url, token, espera):
		ruta = url.split(".gob.sv", 1)[-1]
		self.rutas.append(ruta)
		if self.caido:
			return None, None
		codigo_lote = ruta.rsplit("/", 1)[-1]
		procesados, rechazados = [], []
		for codigo in self.lotes[codigo_lote]:
			if codigo in self.duplicados_en_lote:
				rechazados.append(self._repetido(codigo, "codigoGeneracion"))
				continue
			if codigo in self.numero_repetido_en_lote:
				rechazados.append(self._repetido(codigo, "numeroControl"))
				continue
			if codigo in self.invalidos_en_lote:
				rechazados.append(
					{
						"estado": "RECHAZADO",
						"codigoGeneracion": codigo,
						"codigoMsg": "096",
						"clasificaMsg": "20",
						"descripcionMsg": "DATO INVALIDO",
						"selloRecibido": None,
						"fhProcesamiento": self._hora(),
						"observaciones": [],
					}
				)
				continue
			self._sellar(codigo)
			procesados.append(self._procesado(codigo))
		return 200, {"procesados": procesados, "rechazados": rechazados}


@contextmanager
def mh(simulador=None, *, sin_esperas=False):
	"""Pone el simulador en lugar del MH. sin_esperas: las pausas no duermen y los trabajos encolados quedan en .cola."""
	simulador = simulador or SimuladorMH()
	with ExitStack() as pila:
		pila.enter_context(patch.object(conexion, "_pedir", simulador.pedir_token))
		pila.enter_context(patch.object(conexion, "_post", simulador.post))
		pila.enter_context(patch.object(conexion, "_get", simulador.get))
		if sin_esperas:
			pila.enter_context(patch.object(time, "sleep", lambda s: None))
			pila.enter_context(
				patch.object(frappe, "enqueue", lambda *a, **kw: simulador.cola.append((a, kw)))
			)
		yield simulador
