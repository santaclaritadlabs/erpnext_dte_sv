import base64
import json

import pytest

from erpnext_dte_sv.reglas import autenticacion as a

OK = {"status": "OK", "body": {"user": "06140101901011", "token": "Bearer x.y.z", "tokenType": "Bearer"}}


def rechazo(codigo, mensaje="ERROR"):
	return {
		"status": "ERROR",
		"body": {"estado": "RECHAZADO", "codigoMsg": codigo, "descripcionMsg": mensaje},
	}


def jwt(**contenido):
	parte = base64.urlsafe_b64encode(json.dumps(contenido).encode()).rstrip(b"=").decode()
	return f"Bearer eyJhbGciOiJIUzUxMiJ9.{parte}.firma"


def test_urls_fijas_por_ambiente():
	assert a.url("Pruebas") == "https://apitest.dtes.mh.gob.sv/seguridad/auth"
	assert a.url("Producción") == "https://api.dtes.mh.gob.sv/seguridad/auth"


def test_vencimiento_sale_del_token():
	assert a.vencimiento(jwt(iat=1000, exp=87400), 5) == 87400
	for relleno in ("", "a", "ab", "abc"):  # contenidos que piden 0, 1 o 2 «=» al decodificar
		assert a.vencimiento(jwt(exp=87400, sub=relleno), 5) == 87400
	assert a.vencimiento(jwt(iat=1000), 5) == 5 + 24 * 3600
	assert a.vencimiento("Bearer sinpuntos", 5) == 5 + 24 * 3600
	assert a.vencimiento("Bearer a.%%%.c", 5) == 5 + 24 * 3600
	assert a.vencimiento(jwt(exp="no"), 5) == 5 + 24 * 3600
	assert a.vencimiento(jwt(exp=None), 5) == 5 + 24 * 3600
	assert a.vencimiento(jwt(exp=float("inf")), 5) == 5 + 24 * 3600


def test_vigente_con_margen_de_10_minutos():
	assert a.vigente(1600, 1000)
	assert a.vigente(1600 + 1, 1000)
	assert not a.vigente(1599, 1000)
	assert not a.vigente(None, 1000)
	assert not a.vigente(0, 0)


@pytest.mark.parametrize(
	"http, cuerpo, salida",
	[
		(200, OK, a.TOKEN),
		(200, {"status": "Ok", "body": {"token": "Bearer t"}}, a.TOKEN),
		(200, {"status": "OK", "body": {"token": ""}}, a.RECHAZADAS),
		(200, {"status": "OK", "body": "texto"}, a.RECHAZADAS),
		(200, rechazo("101", "ERROR CONTACTAR CON SOPORTE TÉCNICO"), a.RECHAZADAS),
		(401, {"status": 401, "error": "Unauthorized", "message": "x"}, a.RECHAZADAS),
		(403, {}, a.RECHAZADAS),
		*[(200, rechazo(str(c)), a.RECHAZADAS) for c in range(100, 107)],
		(200, rechazo("109"), a.SIN_RESPUESTA),
		(200, rechazo("110"), a.PETICION_INVALIDA),
		(200, rechazo("111"), a.PETICION_INVALIDA),
		(400, rechazo("111"), a.PETICION_INVALIDA),
		(400, {"status": "ERROR"}, a.PETICION_INVALIDA),
		(None, None, a.SIN_RESPUESTA),
		(500, rechazo("100"), a.SIN_RESPUESTA),
		(502, {}, a.SIN_RESPUESTA),
		(404, {}, a.SIN_RESPUESTA),
		(429, {}, a.SIN_RESPUESTA),
		(200, None, a.SIN_RESPUESTA),
		(200, ["lista"], a.SIN_RESPUESTA),
		(499, {}, a.RECHAZADAS),
		(200, {"status": "OK", "body": {"token": True}}, a.RECHAZADAS),
	],
)
def test_clasificar(http, cuerpo, salida):
	assert a.clasificar(http, cuerpo)[0] == salida


def test_clasificar_devuelve_token_codigo_y_mensaje():
	assert a.clasificar(None, None) == (a.SIN_RESPUESTA, None, "", "")
	assert a.clasificar(200, OK) == (a.TOKEN, "Bearer x.y.z", "", "")
	assert a.clasificar(200, rechazo("101", "ERROR CONTACTAR")) == (
		a.RECHAZADAS,
		None,
		"101",
		"ERROR CONTACTAR",
	)
	# como en el ejemplo del MT: código y mensaje en la raíz
	assert a.clasificar(401, {"error": "Unauthorized", "message": "Bad credentials"})[2:] == (
		"Unauthorized",
		"Bad credentials",
	)
	assert a.clasificar(200, {"status": "ERROR", "body": {"codigoMsg": 102}})[2] == "102"


@pytest.mark.parametrize(
	"http, codigo, status, esperado",
	[
		(200, "100", "ERROR", a.MH_01),
		(200, "102", "ERROR", a.MH_01),
		(200, "106", "ERROR", a.MH_01),
		(200, "103", "ERROR", a.MH_03),
		(200, "101", "ERROR", a.MH_04),
		(200, "104", "ERROR", a.MH_04),
		(200, "105", "ERROR", a.MH_04),
		(401, "", None, a.MH_01),
		(403, "Forbidden", None, a.MH_01),
		(200, "", "ERROR", a.MH_01),
		(200, "", "error", a.MH_01),
		(200, "", "OK", a.MH_04),
		(200, "999", "ERROR", a.MH_04),
	],
)
def test_codigo_de_rechazo(http, codigo, status, esperado):
	assert a.codigo_de_rechazo(http, codigo, status) == esperado


def test_mensajes_de_credenciales():
	assert a.mensaje_de_rechazo(
		a.MH_01, "Empresa X", "Producción", "18/12/2026 10:00", "USUARIO INVALIDO", "ana, beto"
	) == (
		"[DTE-MH-01] Problema con las credenciales del MH: el MH rechazó la contraseña de la API de Empresa X en el "
		"ambiente Producción el 18/12/2026 10:00 (respuesta del MH: «USUARIO INVALIDO»). Las facturas se siguen "
		"registrando y sus DTE esperan; no se enviará nada hasta corregirlo. Qué hacer: un administrador DTE o el "
		"técnico (ana, beto) confirma en el Sitio de Emisores DTE del MH (Gestión de Usuario API › Cambiar Password), "
		"o con quien tenga acceso a él en la empresa, la contraseña del usuario de la API (no es la contraseña del "
		"portal ni la del certificado), la escribe en Emisor DTE › Credenciales de producción y pulsa Probar conexión."
	)
	assert a.mensaje_de_rechazo(a.MH_03, "Empresa X", "Pruebas", "f", "m", "ana") == (
		"[DTE-MH-03] Problema con las credenciales del MH: el MH dice que la contraseña de la API de Empresa X en el "
		"ambiente Pruebas expiró. Las facturas se siguen registrando y sus DTE esperan. Qué hacer: un administrador "
		"DTE o el técnico (ana) crea una contraseña nueva en el Sitio de Emisores DTE del MH (Gestión de Usuario API › "
		"Cambiar Password), la escribe en Emisor DTE › Credenciales de pruebas y pulsa Probar conexión."
	)
	assert a.mensaje_de_rechazo(
		a.MH_04, "Empresa X", "Pruebas", "f", "ERROR CONTACTAR CON SOPORTE TÉCNICO", "ana"
	) == (
		"[DTE-MH-04] Problema con las credenciales del MH: el MH no acepta el usuario de la API de Empresa X en el "
		"ambiente Pruebas (respuesta del MH: «ERROR CONTACTAR CON SOPORTE TÉCNICO»). El MH usa esta respuesta para "
		"varios rechazos: a un usuario que no existe también respondió así, y podría darla ante una contraseña "
		"equivocada. Las facturas se siguen registrando y sus DTE esperan. Qué hacer: un administrador DTE o el "
		"técnico (ana) confirma en el Sitio de Emisores DTE del MH (Gestión de Usuario API › Cambiar Password) la "
		"contraseña del usuario de la API, la escribe en Emisor DTE › Credenciales de pruebas y pulsa Probar "
		"conexión. Si la contraseña es correcta y el error sigue, contacta al soporte del MH con este mensaje y, "
		"cuando el MH lo resuelva, pulsa Probar conexión."
	)
	assert "(nadie con esos roles)" in a.mensaje_de_rechazo(a.MH_04, "X", "Pruebas", "f", "m", "")


def test_otros_mensajes():
	assert a.mensaje_sin_respuesta("Empresa X") == (
		"[DTE-MH-02] El MH no respondió a la autenticación de Empresa X. Se intentará de nuevo según la política "
		"de reintentos."
	)
	assert a.mensaje_peticion_invalida("111", "ERROR EN PARAMETRO") == (
		"[DTE-MH-05] El MH rechazó la forma de la petición de autenticación (código 111: «ERROR EN PARAMETRO»). "
		"Es un error del conector, no de las credenciales: avisa a quien mantiene el conector."
	)
	assert a.mensaje_no_guardada(a.MH_01, "Producción", "CLAVE INVALIDA") == (
		"[DTE-MH-01] El MH rechazó la contraseña nueva de la API de Producción (respuesta del MH: «CLAVE INVALIDA»). "
		"Se conserva la anterior. El MH bloquea al usuario con más de 3 errores: confírmala en el Sitio de Emisores DTE "
		"del MH (Gestión de Usuario API › Cambiar Password) antes de volver a escribirla."
	)
	assert a.MSG_CAMBIO_SIMULTANEO == (
		"La contraseña se estaba cambiando al mismo tiempo desde otra pantalla. Revisa el estado de la conexión antes de "
		"volver a cambiarla."
	)
	assert a.MSG_SIN_COMPROBAR == (
		"El MH no respondió y no se sabe si la contraseña es correcta. ¿Guardarla de todos modos?"
	)
	assert "(código sin código:" in a.mensaje_peticion_invalida("", "")


@pytest.mark.parametrize(
	"http, codigo, esperado",
	[
		(401, "", True),
		(200, "107", True),
		(200, 108, True),
		(200, "001", False),
		(403, "", False),
		(200, "", False),
	],
)
def test_error_de_token_en_otro_servicio(http, codigo, esperado):
	assert a.es_error_de_token(http, codigo) is esperado
