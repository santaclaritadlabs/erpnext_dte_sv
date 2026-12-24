"""ESP-006: firma, token, bloqueo, protección adicional, sitio autorizado, permisos y avisos.

Ninguna prueba llama al MH: _pedir se sustituye por un simulador con las respuestas documentadas y observadas.
"""

import base64
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from unittest.mock import patch

import frappe
import requests
from cryptography.fernet import Fernet
from frappe.utils.password import get_decrypted_password

from erpnext_dte_sv import conexion, datos, llaves
from erpnext_dte_sv.reglas import firma
from erpnext_dte_sv.reglas import proteccion as prot
from erpnext_dte_sv.tests import sintetico
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, jwt, mh, rechazo
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	Prueba,
	administrador_dte,
	avisos,
	como,
	credenciales,
	direccion,
	emisor,
	error_dte,
	establecimiento,
	listo,
	punto_de_venta,
)

DT = "Emisor DTE"
ENVIAR = (
	requests.adapters.HTTPAdapter.send
)  # ERPNext bloquea la red en las pruebas; OpenBao real corre en local
CONTENIDO = '{"identificacion":{"tipoDte":"01"},"nombre":"Peña"}'.encode()


class TestFirma(Prueba):
	def test_firma_identica_y_verificable(self):
		listo()
		jws = conexion.firmar(EMPRESA, CONTENIDO)
		self.assertEqual(jws, firma.firmar(sintetico.llave_privada(), CONTENIDO))
		self.assertTrue(firma.verificar(sintetico.llave_privada().public_key(), jws))

	def test_antes_de_firmar(self):
		listo()
		# NIT cambiado por fuera del formulario (importación, consola): DTE-CERT-02
		frappe.db.set_value("Company", EMPRESA, "tax_id", "0614-010190-101-2")
		error_dte(self, "DTE-CERT-02", conexion.firmar, EMPRESA, CONTENIDO)
		frappe.db.set_value("Company", EMPRESA, "tax_id", "0614-010190-101-1")
		with patch.object(conexion.time, "time", return_value=sintetico.FIN + 1):
			error_dte(self, "DTE-CERT-05", conexion.firmar, EMPRESA, CONTENIDO)
		self.assertEqual(
			frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), "Certificado vencido el 27/06/2031"
		)

	def test_cargar_certificado_valida_y_muestra_nit_y_vencimiento(self):
		emisor()
		error_dte(self, "DTE-CERT-04", credenciales, llave="la-de-la-api")
		error_dte(self, "DTE-CERT-02", credenciales, certificado=sintetico.certificado(nit="06140101901019"))
		error_dte(
			self, "DTE-CERT-03", credenciales, certificado=sintetico.certificado(publica=sintetico.OTRA_LLAVE)
		)
		error_dte(self, "DTE-CERT-05", credenciales, certificado=sintetico.certificado(baja="2026-01-01"))
		error_dte(self, "DTE-CERT-01", credenciales, certificado=b"<x/>")
		em = credenciales()
		self.assertIn("· NIT 0614-010190-101-1 · vence el 27/06/2031", em.certificado_cargado)
		self.assertEqual(str(em.certificado_vence_pruebas), "2031-06-27")
		# cambiar solo la contraseña de la llave también se comprueba
		em.contrasena_llave = "otra"
		error_dte(self, "DTE-CERT-04", em.save)
		# un nombre de archivo largo se acorta en el resumen (campo de 140 caracteres)
		em = credenciales(
			nombre="certificado-de-firma-electronica-de-la-empresa-de-pruebas-renovado-2026.crt"
		)
		self.assertIn("(certificado-de-firma-electroni…", em.certificado_cargado)
		self.assertLessEqual(len(em.certificado_cargado), 140)


class TestNitFijo(Prueba):
	def test_nit_fijo_con_certificado(self):
		emisor()
		empresa = frappe.get_doc("Company", EMPRESA)
		empresa.tax_id = "0614-010190-101-2"  # sin certificado se puede corregir
		empresa.save()
		empresa.tax_id = "0614-010190-101-1"
		empresa.save()
		credenciales()
		empresa.reload()
		empresa.tax_id = "0614-010190-101-2"
		self.assertEqual(
			error_dte(self, "DTE-EMISOR-04", empresa.save),
			(
				f"[DTE-EMISOR-04] El NIT de {EMPRESA} no se puede cambiar: es el NIT con que el MH identifica a la "
				"empresa y el de su certificado. Si la empresa cambió de razón social, cambia solo el nombre de la compañía."
			),
		)
		error_dte(
			self, "DTE-EMISOR-04", frappe.client.set_value, "Company", EMPRESA, "tax_id", "0614-010190-101-2"
		)
		empresa.reload()
		empresa.default_currency = empresa.default_currency  # otros cambios sí se guardan
		empresa.save()
		empresa.tax_id = sintetico.NIT  # el mismo NIT sin guiones
		empresa.save()


class TestToken(Prueba):
	def test_reutiliza_renueva_y_vence(self):
		listo()
		with mh() as simulador:
			token = conexion.obtener_token(EMPRESA)
			self.assertEqual(conexion.obtener_token(EMPRESA), token)
			self.assertEqual(len(simulador.llamadas), 1)
			self.assertEqual(simulador.llamadas[0], ("Pruebas", sintetico.NIT, "clave-api"))
			self.assertTrue(
				frappe.db.get_value(DT, EMPRESA, "estado_pruebas").startswith(
					"Conectado: token vigente hasta"
				)
			)
			# le quedan 9 minutos: se renueva
			vence = frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=9)
			frappe.db.set_value(DT, EMPRESA, "token_vence_pruebas", vence)
			conexion.obtener_token(EMPRESA)
			self.assertEqual(len(simulador.llamadas), 2)
		# sin exp: 24 horas
		with mh(SimuladorMH(cuerpo={"status": "OK", "body": {"token": "Bearer sin-jwt"}})):
			conexion.borrar_token(EMPRESA, "Pruebas")
			conexion.obtener_token(EMPRESA)
		vence = frappe.db.get_value(DT, EMPRESA, "token_vence_pruebas")
		self.assertAlmostEqual((vence - frappe.utils.now_datetime()).total_seconds(), 24 * 3600, delta=120)

	def test_error_de_token_renueva_una_sola_vez(self):
		listo()
		vistos = []
		with mh() as simulador:
			http, codigo, _ = conexion.con_token(EMPRESA, lambda t: (vistos.append(t), (200, "107", None))[1])
			self.assertEqual((http, codigo, len(vistos), len(simulador.llamadas)), (200, "107", 2, 2))
			vistos.clear()
			conexion.con_token(EMPRESA, lambda t: (vistos.append(t), (200, "001", "sellado"))[1])
			self.assertEqual((len(vistos), len(simulador.llamadas)), (1, 2))

	def test_que_borra_el_token(self):
		listo()
		credenciales(ambiente="Producción")
		with mh():
			conexion.obtener_token(EMPRESA, "Pruebas")
			conexion.obtener_token(EMPRESA, "Producción")

		def guardado(a):
			return get_decrypted_password(DT, EMPRESA, f"token_{a}", raise_exception=False)

		# cambiar de ambiente no borra ninguno
		em = frappe.get_doc(DT, EMPRESA)
		em.update({"ambiente": "Producción", "confirmar_cambio": 1})
		em.save()
		self.assertTrue(guardado("pruebas") and guardado("produccion"))
		# contraseña de la API nueva: solo el de ese ambiente
		em.contrasena_api = "nueva"
		em.save()
		self.assertFalse(guardado("pruebas"))
		self.assertTrue(guardado("produccion"))
		# guardar sin escribir una contraseña nueva no borra nada
		with mh():
			conexion.obtener_token(EMPRESA, "Pruebas")
		em.reload()
		em.save()
		self.assertTrue(guardado("pruebas"))
		# cambiar la protección borra los dos
		with variable_de_entorno():
			em.reload()
			em.proteccion = prot.VARIABLE
			em.save()
		self.assertFalse(guardado("pruebas") or guardado("produccion"))

	def test_vaciar_la_contrasena_borra_el_token(self):
		listo()
		with mh():
			conexion.obtener_token(EMPRESA)
		em = credenciales(ambiente="Producción", guardar=False)  # pruebas deja de ser el ambiente activo
		em.update({"ambiente": "Producción", "confirmar_cambio": 1})
		em.save()
		em.contrasena_api = ""
		em.save()
		self.assertFalse(get_decrypted_password(DT, EMPRESA, "token_pruebas", raise_exception=False))
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), conexion.ESTADO_SIN_PROBAR)

	def test_concurrencia_una_sola_autenticacion(self):
		listo()
		frappe.db.commit()
		simulador, tokens, errores = SimuladorMH(espera=1), [], []
		sitio = frappe.local.site

		def trabajador():
			frappe.init(site=sitio)
			frappe.connect()
			try:
				frappe.set_user("Administrator")
				tokens.append(conexion.obtener_token(EMPRESA))
			except Exception as e:
				errores.append(e)
			finally:
				frappe.destroy()

		with mh(simulador):
			hilos = [threading.Thread(target=trabajador) for _ in range(2)]
			for h in hilos:
				h.start()
			for h in hilos:
				h.join()
		self.assertEqual(errores, [])
		self.assertEqual(len(simulador.llamadas), 1)
		self.assertEqual(len(set(tokens)), 1)


class TestRespuestasYBloqueo(Prueba):
	def test_credenciales_rechazadas_bloquean_sin_llamar_al_mh(self):
		listo()
		usuario = administrador_dte()
		with mh(SimuladorMH(cuerpo=rechazo("101"))) as simulador:
			texto = error_dte(self, "DTE-MH-04", conexion.obtener_token, EMPRESA)
			self.assertIn("(respuesta del MH: «ERROR CONTACTAR CON SOPORTE TÉCNICO»)", texto)
			self.assertIn(usuario, texto)
			for _ in range(3):
				self.assertEqual(error_dte(self, "DTE-MH-04", conexion.obtener_token, EMPRESA), texto)
			self.assertEqual(len(simulador.llamadas), 1)
		self.assertEqual(len([u for u in avisos("[DTE-MH-04]") if u == usuario]), 1)
		self.assertIn(usuario, avisos("[DTE-MH-04]"))
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("[DTE-MH-04]")))
		self.assertTrue(
			frappe.db.get_value(DT, EMPRESA, "estado_pruebas").startswith("Credenciales rechazadas el")
		)

		# una contraseña nueva permite exactamente un intento
		em = frappe.get_doc(DT, EMPRESA)
		em.contrasena_api = "corregida"
		em.save()
		self.assertEqual(em.estado_pruebas, "Sin probar")
		with mh(SimuladorMH(cuerpo=rechazo("100", "USUARIO O CLAVE INVALIDA"))) as simulador:
			error_dte(self, "DTE-MH-01", conexion.obtener_token, EMPRESA)
			error_dte(self, "DTE-MH-01", conexion.obtener_token, EMPRESA)
			self.assertEqual(len(simulador.llamadas), 1)
		# «Probar conexión» con éxito desbloquea
		with mh():
			pasos = conexion.probar(EMPRESA, "Pruebas")
		self.assertTrue(all(p["ok"] for p in pasos), pasos)
		self.assertFalse(frappe.db.get_value(DT, EMPRESA, "bloqueo_pruebas"))
		with mh() as simulador:
			conexion.obtener_token(EMPRESA)
			self.assertEqual(len(simulador.llamadas), 0)

	def test_mensaje_largo_token_guardado_y_sin_respuesta(self):
		listo()
		largo = "<b>RECHAZO</b> " + "X" * 300
		with mh() as simulador:
			conexion.obtener_token(EMPRESA)  # queda un token vigente
			simulador.cuerpo = rechazo("101", largo)
			pasos = conexion.probar(EMPRESA, "Pruebas")  # el MH rechaza las credenciales
			self.assertFalse(pasos[-1]["ok"])
			for _ in range(2):  # ni el token guardado ni una llamada nueva
				texto = error_dte(self, "DTE-MH-04", conexion.obtener_token, EMPRESA)
			self.assertEqual(len(simulador.llamadas), 2)
			self.assertIn("&lt;b&gt;RECHAZO&lt;/b&gt; XXX", texto)
			self.assertNotIn("<b>", texto)
			self.assertEqual(frappe.db.get_value(DT, EMPRESA, "bloqueo_pruebas"), texto)
			self.assertTrue(avisos("[DTE-MH-04]"))
			estado = frappe.db.get_value(DT, EMPRESA, "estado_pruebas")
			self.assertTrue(estado.startswith("Credenciales rechazadas el") and len(estado) <= 140, estado)
			# «Probar conexión» sin respuesta no tapa el bloqueo
			simulador.http, simulador.cuerpo = None, None
			conexion.probar(EMPRESA, "Pruebas")
			self.assertEqual(frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), estado)

	def test_la_contrasena_nueva_se_comprueba_antes_de_guardarla(self):
		listo()
		administrador = administrador_dte()
		llave = conexion.llave_de_datos(frappe.get_doc(DT, EMPRESA))

		def guardada():
			return conexion.leer(EMPRESA, "contrasena_api", llave, EMPRESA)

		def cambiar(simulador, nueva):
			with mh(simulador), como(administrador):
				with patch.object(frappe, "enqueue") as cola:
					conexion.cambiar_contrasena_api(EMPRESA, "Pruebas", nueva)
				self.assertNotIn(nueva, str(cola.call_args))
				resultado = conexion.comprobar_contrasena_nueva(EMPRESA, "Pruebas")
			self.assertIsNone(conexion.leer(EMPRESA, conexion.CONTRASENA_NUEVA, llave, EMPRESA))
			self.assertEqual([c[2] for c in simulador.llamadas], [nueva] if simulador.http else [])
			return resultado

		with mh():
			conexion.obtener_token(EMPRESA)
		anterior, estado = guardada(), frappe.db.get_value(DT, EMPRESA, "estado_pruebas")
		for simulador, esperado in (
			(SimuladorMH(401, rechazo("100", "CLAVE INVALIDA")), "no guardada"),
			(SimuladorMH(500, {}), "sin comprobar"),
			(SimuladorMH(400, rechazo("111")), "sin comprobar"),
		):
			self.assertEqual(cambiar(simulador, "equivocada")[0], esperado)
			# La anterior, su token y su estado siguen como estaban.
			self.assertEqual(guardada(), anterior)
			self.assertEqual(frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), estado)
			with mh() as sin_uso:
				conexion.obtener_token(EMPRESA)
			self.assertEqual(sin_uso.llamadas, [])

		self.assertEqual(cambiar(SimuladorMH(), "la-buena"), ("guardada", None))
		self.assertEqual(guardada(), "la-buena")
		with mh() as simulador:  # el segundo de dos cambios seguidos: la contraseña en espera ya se usó
			resultado = conexion.comprobar_contrasena_nueva(EMPRESA, "Pruebas")
		self.assertEqual((resultado[0], simulador.llamadas, guardada()), ("no guardada", [], "la-buena"))
		with mh() as sin_uso:
			conexion.obtener_token(EMPRESA)  # el token de la comprobación ya sirve
		self.assertEqual(sin_uso.llamadas, [])

	def test_cambiar_la_contrasena_pide_el_rol_y_el_sitio_autorizado(self):
		listo()
		with como("Guest"), self.assertRaises(frappe.PermissionError):
			conexion.cambiar_contrasena_api(EMPRESA, "Pruebas", "x")
		frappe.db.set_value(DT, EMPRESA, "sitio_autorizado", "otro")
		conexion.guardar(
			EMPRESA, conexion.CONTRASENA_NUEVA, "x", conexion.llave_de_datos(frappe.get_doc(DT, EMPRESA))
		)
		frappe.db.commit()
		with mh() as simulador:
			resultado, texto = conexion.comprobar_contrasena_nueva(EMPRESA, "Pruebas")
		self.assertEqual((resultado, simulador.llamadas), ("no guardada", []))
		self.assertIn("DTE-SITIO-01", texto)

	def test_contrasena_expirada(self):
		listo()
		with mh(SimuladorMH(cuerpo=rechazo("103", "CONTRASEÑA EXPIRADA"))):
			error_dte(self, "DTE-MH-03", conexion.obtener_token, EMPRESA)

	def test_sin_respuesta_y_peticion_invalida_no_bloquean(self):
		listo()
		for simulador, codigo in (
			(SimuladorMH(None, None), "DTE-MH-02"),
			(SimuladorMH(500, {}), "DTE-MH-02"),
			(SimuladorMH(cuerpo=rechazo("109")), "DTE-MH-02"),
			(SimuladorMH(400, rechazo("111")), "DTE-MH-05"),
		):
			with mh(simulador):
				error_dte(self, codigo, conexion.obtener_token, EMPRESA)
			self.assertFalse(frappe.db.get_value(DT, EMPRESA, "bloqueo_pruebas"))
		with self.assertRaises(conexion.SinRespuestaMH), mh(SimuladorMH(None, None)):
			conexion.obtener_token(EMPRESA)
		self.assertTrue(
			frappe.db.get_value(DT, EMPRESA, "estado_pruebas").startswith("Petición rechazada por el MH")
			or frappe.db.get_value(DT, EMPRESA, "estado_pruebas").startswith("Sin respuesta del MH")
		)
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("[DTE-MH-05]")))

	def test_nada_secreto_en_registros(self):
		listo()
		token = jwt()
		with mh(SimuladorMH(cuerpo=rechazo("100"))):
			error_dte(self, "DTE-MH-01", conexion.obtener_token, EMPRESA)
		with mh(SimuladorMH(None, None)):
			conexion.probar(EMPRESA, "Pruebas")
		em = frappe.get_doc(DT, EMPRESA)
		em.contrasena_api = "otra-clave"
		em.save()
		with mh(SimuladorMH(cuerpo={"status": "OK", "body": {"token": token}})):
			conexion.obtener_token(EMPRESA)
		conexion.firmar(EMPRESA, CONTENIDO)
		textos = json.dumps(
			[
				frappe.get_all("Error Log", fields=["method", "error"]),
				frappe.get_all("Notification Log", fields=["subject", "email_content"]),
				frappe.get_all("Version", filters={"ref_doctype": DT}, pluck="data"),
				frappe.client.get(DT, EMPRESA),
			],
			default=str,
		)
		for secreto in (
			"clave-api",
			"otra-clave",
			sintetico.CONTRASENA,
			token,
			token.split(".")[1],
			"Authorization",
		):
			self.assertNotIn(secreto, textos)


@contextmanager
def variable_de_entorno(llave=None):
	llave = llave or Fernet.generate_key().decode()
	with patch.dict(os.environ, {prot.VARIABLE_DE_ENTORNO: llave}):
		yield llave


class TestProteccion(Prueba):
	def test_ninguna_pide_aceptar_el_riesgo(self):
		self.assertEqual(error_dte(self, "DTE-LLAVE-02", emisor, acepto_riesgo=0), prot.MSG_LLAVE_02)
		em = emisor()
		self.assertRegex(em.riesgo_aceptado, r"^Aceptado por .+ el ")
		self.assertTrue(avisos("marcó «Acepto este riesgo»"))
		# un emisor que quedó en «Ninguna» sin aceptar (actualizado de ESP-005) se guarda, pero no firma
		frappe.db.set_value(DT, EMPRESA, "acepto_riesgo", 0)
		credenciales()
		error_dte(self, "DTE-LLAVE-02", conexion.firmar, EMPRESA, CONTENIDO)
		with mh() as simulador:
			error_dte(self, "DTE-LLAVE-02", conexion.obtener_token, EMPRESA)
			self.assertEqual(simulador.llamadas, [])

	def test_variable_de_entorno(self):
		listo()
		credenciales(ambiente="Producción")
		with variable_de_entorno() as llave:
			em = frappe.get_doc(DT, EMPRESA)
			em.proteccion = prot.VARIABLE
			em.save()
			self.assertFalse(em.acepto_riesgo)
			self.assertEqual(em.huella_llave, prot.huella(llave.encode()))
			# lo guardado no se descifra con la sola llave del sitio
			self.assertNotEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api"), "clave-api")
			self.assertTrue(
				Fernet(llave.encode()).decrypt(get_decrypted_password(DT, EMPRESA, "contrasena_api").encode())
			)
			jws = conexion.firmar(EMPRESA, CONTENIDO)
			self.assertEqual(jws, firma.firmar(sintetico.llave_privada(), CONTENIDO))
			self.assertTrue(avisos("cambió la protección adicional"))
		# sin la variable o con otra llave: DTE-LLAVE-01, sin volver al cifrado del sitio
		with patch.dict(os.environ, {}, clear=True):
			error_dte(self, "DTE-LLAVE-01", conexion.firmar, EMPRESA, CONTENIDO)
		with variable_de_entorno():
			error_dte(self, "DTE-LLAVE-01", conexion.obtener_token, EMPRESA)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), "Llave externa no disponible")
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("[DTE-LLAVE-01]")))
		# de vuelta a «Ninguna» con la llave correcta: credenciales legibles
		with variable_de_entorno(llave):
			em.reload()
			em.update({"proteccion": prot.NINGUNA, "acepto_riesgo": 1})
			em.save()
		self.assertEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api_produccion"), "clave-api")
		self.assertEqual(conexion.firmar(EMPRESA, CONTENIDO, "Producción"), jws)

	def test_elegir_variable_sin_definirla_no_guarda(self):
		listo()
		em = frappe.get_doc(DT, EMPRESA)
		em.proteccion = prot.VARIABLE
		with patch.dict(os.environ, {}, clear=True):
			error_dte(self, "DTE-LLAVE-01", em.save)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "proteccion"), prot.NINGUNA)

	def test_llave_perdida_obliga_a_cargar_de_nuevo(self):
		listo()
		with variable_de_entorno():
			em = frappe.get_doc(DT, EMPRESA)
			em.proteccion = prot.VARIABLE
			em.save()
		with variable_de_entorno():  # otra llave: la anterior no está
			em.reload()
			em.update({"proteccion": prot.NINGUNA, "acepto_riesgo": 1})
			texto = error_dte(self, "DTE-LLAVE-04", em.save)
			self.assertIn("[DTE-LLAVE-01]", texto)  # la causa
			self.assertIn("pulsa «Descartar credenciales guardadas»", texto)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "proteccion"), prot.VARIABLE)  # nada cambió
		self.assertTrue(get_decrypted_password(DT, EMPRESA, "contrasena_api", raise_exception=False))
		# si se perdió para siempre: solo el técnico descarta las credenciales, y entonces el cambio se guarda
		with como(administrador_dte()), self.assertRaises(frappe.PermissionError):
			conexion.descartar_credenciales(EMPRESA)
		conexion.descartar_credenciales(EMPRESA)
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("descartó las credenciales del MH")))
		with variable_de_entorno():
			em.reload()
			em.update({"proteccion": prot.NINGUNA, "acepto_riesgo": 1})
			em.save()
		self.assertFalse(get_decrypted_password(DT, EMPRESA, "contrasena_api", raise_exception=False))
		self.assertFalse(em.certificado_cargado or em.contrasena_api)
		error_dte(self, "DTE-EMISOR-03", conexion.firmar, EMPRESA, CONTENIDO)


class ServicioSimulado:
	"""Google, Oracle y OpenBao por HTTP: cifra con una llave propia, como lo haría el servicio."""

	def __init__(self):
		self.llave, self.negar, self.llamadas = Fernet(Fernet.generate_key()), None, []

	def __call__(self, url, json=None, data=None, headers=None, verify=True, timeout=None):
		import json as js

		self.llamadas.append((url, headers))
		cuerpo = json or (js.loads(data) if data else {})
		if self.negar:
			return Respuesta(403, self.negar)
		if url.endswith("/approle/login"):
			return Respuesta(200, {"auth": {"client_token": "s.token"}})
		if "encrypt" in url and "decrypt" not in url:
			c = self.llave.encrypt(base64.b64decode(cuerpo["plaintext"])).decode()
			return Respuesta(200, {"ciphertext": c, "data": {"ciphertext": c}})
		p = base64.b64encode(self.llave.decrypt(cuerpo["ciphertext"].encode())).decode()
		return Respuesta(200, {"plaintext": p, "data": {"plaintext": p}})


class Respuesta:
	def __init__(self, status_code, cuerpo):
		self.status_code, self.cuerpo, self.ok = status_code, cuerpo, status_code < 400

	def json(self):
		return self.cuerpo


class CredencialGoogle:
	token = "ya29.prueba"

	def refresh(self, request):
		CredencialGoogle.pedir_token = request  # google-auth lo llama sin tiempo de espera


DATOS = {
	prot.GOOGLE: {
		"google_llave": "projects/p/locations/global/keyRings/r/cryptoKeys/k",
		"google_cuenta_servicio": '{"type": "service_account"}',
	},
	prot.ORACLE: {
		"oracle_llave": "ocid1.key.oc1..x",
		"oracle_direccion": "https://x-crypto.kms.us-ashburn-1.oraclecloud.com",
		"oracle_usuario": "ocid1.user.oc1..x",
		"oracle_tenancy": "ocid1.tenancy.oc1..x",
		"oracle_huella": "20:3b",
		"oracle_llave_privada": sintetico.LLAVE,
	},
	prot.OPENBAO: {
		"openbao_direccion": "https://bao.empresa.com:8200",
		"openbao_llave": "erpnext-dte",
		"openbao_role_id": "rol",
		"openbao_secret_id": "secreto",
	},
}


class TestServiciosDeLlaves(Prueba):
	def elegir(self, servicio, valores):
		em = frappe.get_doc(DT, EMPRESA)
		em.update({"proteccion": servicio, **valores})
		em.save()
		return em

	def comprobar_servicio(self, servicio, simulador, error):
		listo()
		em = self.elegir(servicio, DATOS[servicio])
		self.assertTrue(em.llave_de_datos_cifrada)
		self.assertNotEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api"), "clave-api")
		antes = len(simulador.llamadas)
		self.assertEqual(
			conexion.firmar(EMPRESA, CONTENIDO), firma.firmar(sintetico.llave_privada(), CONTENIDO)
		)
		self.assertGreater(len(simulador.llamadas), antes)  # cada firma pide descifrar la llave de datos
		simulador.negar = error
		texto = error_dte(self, "DTE-LLAVE-03", conexion.firmar, EMPRESA, CONTENIDO)
		self.assertIn(f"llave de {servicio} de {EMPRESA}", texto)
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("[DTE-LLAVE-03]")))
		simulador.negar = None
		return texto

	def test_google(self):
		simulador = ServicioSimulado()
		with (
			patch.object(llaves.requests, "post", simulador),
			patch(
				"google.oauth2.service_account.Credentials.from_service_account_info",
				return_value=CredencialGoogle(),
			),
			patch("google.auth.transport.requests.Request.__call__") as token_google,
		):
			texto = self.comprobar_servicio(
				prot.GOOGLE, simulador, {"error": {"code": 403, "status": "PERMISSION_DENIED"}}
			)
			CredencialGoogle.pedir_token(url="https://oauth2.googleapis.com/token", method="POST")
			self.assertEqual(token_google.call_args.kwargs["timeout"], llaves.ESPERA)
			self.assertIn("(error del servicio: PERMISSION_DENIED)", texto)
			url, encabezados = simulador.llamadas[0]
			self.assertEqual(
				url, f"https://cloudkms.googleapis.com/v1/{DATOS[prot.GOOGLE]['google_llave']}:encrypt"
			)
			self.assertEqual(encabezados["Authorization"], "Bearer ya29.prueba")
		# sin el JSON en el formulario, las credenciales de la máquina
		with (
			patch.object(llaves.requests, "post", simulador),
			patch("google.auth.default", return_value=(CredencialGoogle(), "p")) as maquina,
		):
			em = frappe.get_doc(DT, EMPRESA)
			em.google_cuenta_servicio = None
			em.save()
			conexion.firmar(EMPRESA, CONTENIDO)
			self.assertTrue(maquina.called)

	def test_oracle(self):
		simulador = ServicioSimulado()
		with patch.object(llaves.requests, "post", simulador):
			texto = self.comprobar_servicio(prot.ORACLE, simulador, {"code": "NotAuthorizedOrNotFound"})
		self.assertIn("(error del servicio: NotAuthorizedOrNotFound)", texto)
		url, encabezados = simulador.llamadas[0]
		self.assertEqual(url, "https://x-crypto.kms.us-ashburn-1.oraclecloud.com/20180608/encrypt")
		self.assertIn('keyId="ocid1.tenancy.oc1..x/ocid1.user.oc1..x/20:3b"', encabezados["authorization"])

	def test_openbao_simulado(self):
		simulador = ServicioSimulado()
		with patch.object(llaves.requests, "post", simulador):
			texto = self.comprobar_servicio(prot.OPENBAO, simulador, {"errors": ["permission denied"]})
		self.assertIn("(error del servicio: permission denied)", texto)
		# solo HTTPS: por esa conexión viajan la llave de datos y el Secret ID
		with self.assertRaisesRegex(frappe.ValidationError, "debe empezar con https://"):
			self.elegir(
				prot.OPENBAO, {**DATOS[prot.OPENBAO], "openbao_direccion": "http://bao.empresa.com:8200"}
			)
		# un inicio de sesión de AppRole por uso
		self.assertEqual(
			[u.rsplit("/v1/", 1)[1] for u, _ in simulador.llamadas[:2]],
			["auth/approle/login", "transit/encrypt/erpnext-dte"],
		)

	def test_credencial_del_servicio_rotada(self):
		simulador = ServicioSimulado()
		with patch.object(llaves.requests, "post", simulador):
			listo()
			em = self.elegir(prot.OPENBAO, DATOS[prot.OPENBAO])
			# el técnico revoca el Secret ID anterior y escribe el nuevo: el viejo ya no inicia sesión
			original = simulador.__call__

			def con_secret_id_nuevo(url, json=None, **kw):
				if url.endswith("auth/approle/login") and (json or {}).get("secret_id") == "secreto":
					return Respuesta(400, {"errors": ["invalid secret id"]})
				return original(url, json=json, **kw)

			with patch.object(llaves.requests, "post", con_secret_id_nuevo):
				em.reload()
				em.openbao_secret_id = "secreto-nuevo"
				em.save()
				self.assertTrue(get_decrypted_password(DT, EMPRESA, "contrasena_api", raise_exception=False))
				self.assertTrue(em.certificado_cargado)
				self.assertEqual(
					conexion.firmar(EMPRESA, CONTENIDO), firma.firmar(sintetico.llave_privada(), CONTENIDO)
				)

	def test_aws_y_paso_entre_servicios(self):
		from moto import mock_aws

		with mock_aws(), patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x"}):
			import boto3

			kms = boto3.client("kms", region_name="us-east-1")
			llave = kms.create_key()["KeyMetadata"]["KeyId"]
			listo()
			em = self.elegir(prot.AWS, {"aws_llave": llave, "aws_region": "us-east-1"})
			self.assertTrue(base64.b64decode(em.llave_de_datos_cifrada))
			jws = conexion.firmar(EMPRESA, CONTENIDO)
			kms.disable_key(KeyId=llave)
			texto = error_dte(self, "DTE-LLAVE-03", conexion.firmar, EMPRESA, CONTENIDO)
			self.assertIn("(error del servicio: DisabledException)", texto)
			kms.enable_key(KeyId=llave)
			# credenciales escritas en el formulario: se usan esas
			em.reload()
			em.update({"aws_id_llave_acceso": "AKIAFORMULARIO", "aws_clave_secreta": "secreta"})
			with patch("boto3.client", wraps=boto3.client) as cliente:
				em.save()
				self.assertIn(
					"AKIAFORMULARIO", [c.kwargs.get("aws_access_key_id") for c in cliente.call_args_list]
				)
			# de AWS a Google sin volver a escribir credenciales
			simulador = ServicioSimulado()
			with (
				patch.object(llaves.requests, "post", simulador),
				patch(
					"google.oauth2.service_account.Credentials.from_service_account_info",
					return_value=CredencialGoogle(),
				),
			):
				self.elegir(prot.GOOGLE, DATOS[prot.GOOGLE])
				self.assertEqual(conexion.firmar(EMPRESA, CONTENIDO), jws)

	def test_openbao_real(self):
		"""Contra bao server -dev con TLS (solo se acepta https://). Si el programa bao no está instalado, se omite."""
		if not shutil.which("bao"):
			self.skipTest("bao no está instalado: se omite la prueba contra OpenBao real")
		import requests

		puerto, raiz = "127.0.0.1:8299", "raiz-de-prueba"
		self.enterContext(patch("requests.adapters.HTTPAdapter.send", ENVIAR))
		certificados = self.enterContext(tempfile.TemporaryDirectory())
		servidor = subprocess.Popen(
			[
				"bao",
				"server",
				"-dev",
				"-dev-tls",
				f"-dev-tls-cert-dir={certificados}",
				f"-dev-root-token-id={raiz}",
				f"-dev-listen-address={puerto}",
			],
			stdout=subprocess.DEVNULL,
			stderr=subprocess.DEVNULL,
		)
		base = f"https://{puerto}/v1"
		ca = os.path.join(certificados, "vault-ca.pem")
		sesion = requests.Session()
		sesion.verify, sesion.headers["X-Vault-Token"], sesion.trust_env = ca, raiz, False
		try:
			for _ in range(100):
				try:
					if os.path.exists(ca) and sesion.get(f"{base}/sys/health", timeout=1).ok:
						break
				except requests.ConnectionError, OSError:
					pass
				time.sleep(0.2)
			sesion.post(f"{base}/sys/mounts/transit", json={"type": "transit"}).raise_for_status()
			sesion.post(f"{base}/transit/keys/erpnext-dte").raise_for_status()
			sesion.post(f"{base}/sys/auth/approle", json={"type": "approle"}).raise_for_status()
			politica = (
				'path "transit/encrypt/erpnext-dte" { capabilities = ["update"] }\n'
				'path "transit/decrypt/erpnext-dte" { capabilities = ["update"] }'
			)
			sesion.put(f"{base}/sys/policies/acl/conector", json={"policy": politica}).raise_for_status()
			sesion.post(f"{base}/auth/approle/role/conector", json={"token_policies": ["conector"]})
			rol = sesion.get(f"{base}/auth/approle/role/conector/role-id").json()["data"]["role_id"]
			secreto = sesion.post(f"{base}/auth/approle/role/conector/secret-id").json()["data"]["secret_id"]
			listo()
			self.elegir(
				prot.OPENBAO,
				{
					"openbao_direccion": f"https://{puerto}",
					"openbao_llave": "erpnext-dte",
					"openbao_role_id": rol,
					"openbao_secret_id": secreto,
					"openbao_ca": open(ca).read(),
				},
			)
			self.assertEqual(
				conexion.firmar(EMPRESA, CONTENIDO), firma.firmar(sintetico.llave_privada(), CONTENIDO)
			)
			sesion.put(f"{base}/sys/seal").raise_for_status()
			self.assertIn(
				"Vault is sealed", error_dte(self, "DTE-LLAVE-03", conexion.firmar, EMPRESA, CONTENIDO)
			)
		finally:
			servidor.terminate()
			servidor.wait()


class TestSitioAutorizado(Prueba):
	def test_copia_no_firma_ni_pide_token(self):
		listo()
		with mh():
			conexion.obtener_token(EMPRESA)
		frappe.db.set_value(
			DT, EMPRESA, "sitio_autorizado", "erp.empresa.com · _a1b2c3d4"
		)  # como en una copia
		error_dte(self, "DTE-SITIO-01", conexion.firmar, EMPRESA, CONTENIDO)
		with mh() as simulador:
			error_dte(self, "DTE-SITIO-01", conexion.obtener_token, EMPRESA)  # aunque haya un token vigente
			self.assertEqual(simulador.llamadas, [])
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "estado_pruebas"), "Sitio no autorizado")
		self.assertTrue(set(datos.tecnicos()) <= set(avisos("no es donde se autorizó")))
		administrador = administrador_dte()
		with como(administrador), self.assertRaises(frappe.PermissionError):
			conexion.autorizar_sitio(EMPRESA)
		conexion.autorizar_sitio(EMPRESA)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "sitio_autorizado"), conexion.identidad_actual())
		self.assertFalse(get_decrypted_password(DT, EMPRESA, "token_pruebas", raise_exception=False))
		self.assertIn(administrador, avisos("autorizó el sitio"))
		conexion.firmar(EMPRESA, CONTENIDO)
		with mh() as simulador:
			conexion.obtener_token(EMPRESA)
			self.assertEqual(len(simulador.llamadas), 1)


class TestAmbientes(Prueba):
	def test_credenciales_por_ambiente(self):
		listo()
		em = frappe.get_doc(DT, EMPRESA)
		em.update({"ambiente": "Producción", "confirmar_cambio": 1})
		error_dte(self, "DTE-EMISOR-03", em.save)
		credenciales(ambiente="Producción", api="clave-produccion")
		em.reload()
		em.update({"ambiente": "Producción", "confirmar_cambio": 1})
		em.save()
		self.assertEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api"), "clave-api")
		with mh() as simulador:
			conexion.obtener_token(EMPRESA)
			conexion.obtener_token(EMPRESA, "Pruebas")
		self.assertEqual(
			[(a, c) for a, _, c in simulador.llamadas],
			[("Producción", "clave-produccion"), ("Pruebas", "clave-api")],
		)

	def test_probar_produccion_sin_cambiar_el_ambiente(self):
		listo()
		pasos = conexion.probar(EMPRESA, "Producción")
		self.assertEqual(
			pasos,
			[
				{"paso": "Sitio autorizado", "ok": True},
				{
					"paso": "Credenciales de producción completas",
					"ok": False,
					"texto": frappe.utils.strip_html(conexion.error_ambiente_sin_credenciales("Producción")),
				},
			],
		)
		credenciales(ambiente="Producción", api="clave-produccion")
		with mh() as simulador:
			conexion.obtener_token(EMPRESA, "Pruebas")
			token_pruebas = get_decrypted_password(DT, EMPRESA, "token_pruebas")
			pasos = conexion.probar(EMPRESA, "Producción")
		self.assertEqual(
			[p["paso"] for p in pasos if p["ok"]],
			[
				"Sitio autorizado",
				"Credenciales de producción completas",
				"Aceptación del riesgo",
				"Llave externa",
				"Certificado",
				"Firma de un documento de prueba",
				"Autenticación con el MH",
			],
		)
		self.assertEqual(simulador.llamadas[-1][::2], ("Producción", "clave-produccion"))
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "ambiente"), "Pruebas")
		self.assertEqual(get_decrypted_password(DT, EMPRESA, "token_pruebas"), token_pruebas)
		self.assertTrue(frappe.db.get_value(DT, EMPRESA, "estado_produccion").startswith("Conectado"))


class TestPermisos(Prueba):
	def test_administrador_dte(self):
		listo()
		usuario = self.administrador
		d = direccion()  # la dirección es un dato de ERPNext: la crea quien administra la empresa
		with como(usuario):
			self.assertRaises(frappe.PermissionError, emisor, empresa="_Test Company 1")
			em = frappe.get_doc(DT, EMPRESA)
			em.contrasena_api = "renovada"
			em.save()
			credenciales(certificado=sintetico.certificado(), api=None)  # renovar el certificado
			for cambio in (
				{"ambiente": "Producción", "confirmar_cambio": 1},
				{"proteccion": prot.VARIABLE},
				{"acepto_riesgo": 0},
				{"numeracion": "Uno por establecimiento"},
				{"activo": 0, "confirmar_cambio": 1},
			):
				em = frappe.get_doc(DT, EMPRESA)
				em.update(cambio)
				texto = error_dte(self, "DTE-EMISOR-05", em.save)
				self.assertIn("Solo el técnico (System Manager) puede cambiar «", texto)
				# también por la API
				error_dte(
					self,
					"DTE-EMISOR-05",
					frappe.client.save,
					{**frappe.get_doc(DT, EMPRESA).as_dict(), **cambio},
				)
			em = frappe.get_doc(DT, EMPRESA)
			em.tipos_dte = []
			error_dte(self, "DTE-EMISOR-05", em.save)
			with patch.object(frappe, "enqueue") as cola:
				conexion.probar_conexion(EMPRESA, "Pruebas")
				self.assertTrue(cola.called)
			self.assertRaises(frappe.PermissionError, conexion.autorizar_sitio, EMPRESA)
			self.assertRaises(frappe.PermissionError, conexion.get_password, DT, EMPRESA, "contrasena_api")
			est = establecimiento(codigo="M002", direccion=d.name)
			pdv = punto_de_venta(est, "P002")
			pdv.delete()
			est.delete()
			self.assertRaises(
				frappe.PermissionError,
				frappe.get_doc(
					{"doctype": "Correlativo DTE", "empresa": EMPRESA, "ejercicio": 2030, "ultimo_numero": 5}
				).insert,
			)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "ambiente"), "Pruebas")
		self.assertEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api"), "renovada")

	def test_system_manager_sin_administrador_dte(self):
		correo = "tecnico.dte@example.com"
		if not frappe.db.exists("User", correo):
			frappe.get_doc(
				{"doctype": "User", "email": correo, "first_name": "Técnico", "send_welcome_email": 0}
			).insert()
		usuario = frappe.get_doc("User", correo)
		usuario.set("roles", [{"role": "System Manager"}])
		usuario.save()
		with como(correo):
			emisor()
			credenciales()
			credenciales(ambiente="Producción")
			em = frappe.get_doc(DT, EMPRESA)
			em.update(
				{"ambiente": "Producción", "confirmar_cambio": 1, "numeracion": "Uno por establecimiento"}
			)
			em.save()
			frappe.db.set_value(DT, EMPRESA, "sitio_autorizado", "otro")
			conexion.autorizar_sitio(EMPRESA)
			establecimiento(codigo="M003")
			frappe.get_doc(
				{
					"doctype": "Correlativo DTE",
					"empresa": EMPRESA,
					"establecimiento": "_TC-M003",
					"ejercicio": 2030,
					"ultimo_numero": 5,
				}
			).insert()
			self.assertRaises(frappe.PermissionError, conexion.get_password, DT, EMPRESA, "contrasena_api")

	def test_proteccion_pide_el_rol_aunque_tenga_el_nivel(self):
		from frappe.permissions import add_permission, update_permission_property

		listo()
		add_permission(DT, datos.ROL, 1)
		update_permission_property(DT, datos.ROL, 1, "write", 1)
		try:
			with como(administrador_dte()):
				for cambio in (
					{"proteccion": prot.VARIABLE},
					{"acepto_riesgo": 0},
					{"aws_region": "us-east-1"},
				):
					em = frappe.get_doc(DT, EMPRESA)
					em.update(cambio)
					error_dte(self, "DTE-EMISOR-05", em.save)
				em = frappe.get_doc(DT, EMPRESA)
				em.numeracion = "Uno por establecimiento"  # los demás campos de nivel 1, sí
				em.save()
		finally:
			frappe.db.delete("Custom DocPerm", {"parent": DT})
			frappe.clear_cache(doctype=DT)
		self.assertEqual(frappe.db.get_value(DT, EMPRESA, "proteccion"), prot.NINGUNA)

	def test_nadie_lee_credenciales(self):
		listo()
		self.assertEqual(
			frappe.override_whitelisted_method("frappe.client.get_password"),
			"erpnext_dte_sv.conexion.get_password",
		)
		for campo in (
			"contrasena_api",
			"contrasena_llave",
			"certificado",
			"contrasena_api_produccion",
			"token_pruebas",
			"aws_clave_secreta",
			"google_cuenta_servicio",
			"oracle_llave_privada",
			"openbao_secret_id",
		):
			self.assertRaises(frappe.PermissionError, conexion.get_password, DT, EMPRESA, campo)
		todo = frappe.get_doc({"doctype": "ToDo", "description": "x"}).insert()
		frappe.utils.password.set_encrypted_password("ToDo", todo.name, "otro", "password")
		self.assertEqual(conexion.get_password("ToDo", todo.name, "password"), "otro")


class TestAvisos(Prueba):
	def test_destinatarios_y_usuarios_deshabilitados(self):
		activo = administrador_dte()
		inactivo = administrador_dte("inactivo.dte@example.com")
		frappe.db.set_value("User", inactivo, "enabled", 0)
		self.assertIn(activo, datos.administradores())
		self.assertNotIn(inactivo, datos.administradores())
		self.assertNotIn("Administrator", datos.tecnicos())
		listo()
		with variable_de_entorno():
			em = frappe.get_doc(DT, EMPRESA)
			em.proteccion = prot.VARIABLE
			em.save()
		cambio = avisos("cambió la protección adicional")
		self.assertIn(activo, cambio)
		self.assertNotIn(inactivo, cambio)
		self.assertTrue(set(cambio) <= set(datos.administradores()))  # solo informa a los administradores DTE

	def test_aviso_de_vencimiento(self):
		listo()
		vence = datetime.date(2031, 6, 27)
		dias = {}
		for hoy in (vence - datetime.timedelta(days=d) for d in (40, 30, 29, 15, 7, 1, 0, -1, -2)):
			with patch.object(conexion, "today", return_value=str(hoy)):
				antes = len(avisos("certificado de firma de"))
				conexion.revisar_certificados()
				dias[(vence - hoy).days] = len(avisos("certificado de firma de")) > antes
		self.assertEqual([d for d, aviso in dias.items() if aviso], [30, 15, 7, 1, -1])
		self.assertTrue(avisos("venció el 27/06/2031"))


class TestActualizacion(Prueba):
	def test_parche_desde_la_entrega_de_configuracion(self):
		from frappe.utils.password import set_encrypted_password

		from erpnext_dte_sv.patches import credenciales_por_ambiente

		listo()
		# como quedaba un emisor de ESP-005 en Producción
		frappe.db.set_value(
			DT,
			EMPRESA,
			{
				"ambiente": "Producción",
				"sitio_autorizado": None,
				"acepto_riesgo": 1,
				"certificado_vence_pruebas": None,
			},
		)
		set_encrypted_password(DT, EMPRESA, "clave-vieja", "contrasena_api")
		credenciales_por_ambiente.execute()
		em = frappe.get_doc(DT, EMPRESA)
		self.assertEqual(em.sitio_autorizado, conexion.identidad_actual())
		self.assertEqual((em.proteccion, em.acepto_riesgo), (prot.NINGUNA, 0))
		self.assertEqual(get_decrypted_password(DT, EMPRESA, "contrasena_api_produccion"), "clave-vieja")
		self.assertFalse(get_decrypted_password(DT, EMPRESA, "contrasena_api", raise_exception=False))
		self.assertFalse(em.certificado_cargado)
		self.assertTrue(em.certificado_cargado_produccion)
		self.assertEqual(str(em.certificado_vence_produccion), "2031-06-27")
		error_dte(self, "DTE-LLAVE-02", conexion.firmar, EMPRESA, CONTENIDO)
