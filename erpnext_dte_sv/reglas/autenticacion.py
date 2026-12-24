"""Token del MH: vencimiento, clasificación de las respuestas y mensajes de credenciales (ESP-006)."""

import base64
import json

URLS = {"Pruebas": "https://apitest.dtes.mh.gob.sv", "Producción": "https://api.dtes.mh.gob.sv"}
MARGEN = 10 * 60  # segundos: no se usa un token al que le quedan menos de 10 minutos (RNF-013)
DURACION_SIN_EXP = 24 * 60 * 60

TOKEN, SIN_RESPUESTA, PETICION_INVALIDA, RECHAZADAS = (
	"token",
	"sin respuesta",
	"petición inválida",
	"rechazadas",
)
MH_01, MH_02, MH_03, MH_04, MH_05 = "DTE-MH-01", "DTE-MH-02", "DTE-MH-03", "DTE-MH-04", "DTE-MH-05"
CODIGOS_MH = {
	"100": MH_01,
	"102": MH_01,
	"106": MH_01,
	"103": MH_03,
	"101": MH_04,
	"104": MH_04,
	"105": MH_04,
}
# Lo que dice «Estado de la conexión» del Emisor DTE cuando va bien o todavía no se sabe.
CONECTADO, SIN_PROBAR = "Conectado", "Sin probar"
# Cómo termina el cambio de la contraseña de la API, que se comprueba con el MH antes de guardarla.
GUARDADA, NO_GUARDADA, SIN_COMPROBAR = "guardada", "no guardada", "sin comprobar"
MSG_CAMBIO_SIMULTANEO = (
	"La contraseña se estaba cambiando al mismo tiempo desde otra pantalla. Revisa el estado de la conexión antes de "
	"volver a cambiarla."
)
MSG_SIN_COMPROBAR = "El MH no respondió y no se sabe si la contraseña es correcta. ¿Guardarla de todos modos?"
GESTION = "el Sitio de Emisores DTE del MH (Gestión de Usuario API › Cambiar Password)"


def url(ambiente):
	return URLS[ambiente] + "/seguridad/auth"


def vencimiento(token, obtenido):
	"""exp del JWT, sin verificar su firma; si no lo trae, 24 horas desde obtenido (segundos desde 1970)."""
	try:
		contenido = token.split(".")[1]  # «Bearer <encabezado>.<contenido>.<firma>»
		exp = json.loads(base64.urlsafe_b64decode(contenido + "=="))["exp"]
		return int(exp)
	except IndexError, ValueError, KeyError, TypeError, OverflowError:
		return obtenido + DURACION_SIN_EXP


def vigente(vence, ahora):
	return bool(vence) and vence - ahora >= MARGEN


def _codigo_y_mensaje(cuerpo):
	interno = cuerpo.get("body") if isinstance(cuerpo.get("body"), dict) else {}
	codigo = interno.get("codigoMsg") or cuerpo.get("error") or ""
	mensaje = interno.get("descripcionMsg") or cuerpo.get("message") or ""
	return str(codigo).strip(), str(mensaje).strip()


def clasificar(http, cuerpo):
	"""http: código HTTP o None si no hubo respuesta (red, tiempo, TLS). cuerpo: el JSON o None.
	Devuelve (salida, token, código del MH, mensaje del MH). La primera fila que corresponde decide."""
	if http is None or not isinstance(cuerpo, dict):
		return SIN_RESPUESTA, None, "", ""
	codigo, mensaje = _codigo_y_mensaje(cuerpo)
	interno = cuerpo.get("body") if isinstance(cuerpo.get("body"), dict) else {}
	if (
		str(cuerpo.get("status")).upper() == "OK"
		and isinstance(interno.get("token"), str)
		and interno["token"]
	):
		return TOKEN, interno["token"], codigo, mensaje
	if http in (404, 429) or http >= 500 or codigo == "109":
		return SIN_RESPUESTA, None, codigo, mensaje
	if codigo in ("110", "111") or http == 400:
		return PETICION_INVALIDA, None, codigo, mensaje
	return RECHAZADAS, None, codigo, mensaje


def codigo_de_rechazo(http, codigo, cuerpo_status):
	"""Qué mensaje de credenciales corresponde: 01 contraseña, 03 expirada, 04 cualquier otro."""
	if codigo in CODIGOS_MH:
		return CODIGOS_MH[codigo]
	if http in (401, 403) or (not codigo and str(cuerpo_status).upper() == "ERROR"):
		return MH_01
	return MH_04


def mensaje_de_rechazo(codigo_dte, empresa, ambiente, fecha_hora, mensaje_mh, usuarios):
	donde = f"la escribe en Emisor DTE › Credenciales de {ambiente.lower()} y pulsa Probar conexión."
	quien = f"un administrador DTE o el técnico ({usuarios or 'nadie con esos roles'})"
	if codigo_dte == MH_01:
		return (
			f"[DTE-MH-01] Problema con las credenciales del MH: el MH rechazó la contraseña de la API de {empresa} "
			f"en el ambiente {ambiente} el {fecha_hora} (respuesta del MH: «{mensaje_mh}»). Las facturas se siguen "
			f"registrando y sus DTE esperan; no se enviará nada hasta corregirlo. Qué hacer: {quien} confirma en "
			f"{GESTION}, o con quien tenga acceso a él en la empresa, la contraseña del usuario de la API (no es la "
			f"contraseña del portal ni la del certificado), {donde}"
		)
	if codigo_dte == MH_03:
		return (
			f"[DTE-MH-03] Problema con las credenciales del MH: el MH dice que la contraseña de la API de {empresa} "
			f"en el ambiente {ambiente} expiró. Las facturas se siguen registrando y sus DTE esperan. Qué hacer: "
			f"{quien} crea una contraseña nueva en {GESTION}, {donde}"
		)
	return (
		f"[DTE-MH-04] Problema con las credenciales del MH: el MH no acepta el usuario de la API de {empresa} en "
		f"el ambiente {ambiente} (respuesta del MH: «{mensaje_mh}»). El MH usa esta respuesta para varios "
		"rechazos: a un usuario que no existe también respondió así, y podría darla ante una contraseña "
		f"equivocada. Las facturas se siguen registrando y sus DTE esperan. Qué hacer: {quien} confirma en "
		f"{GESTION} la contraseña del usuario de la API, {donde} Si la contraseña es correcta y el error sigue, "
		"contacta al soporte del MH con este mensaje y, cuando el MH lo resuelva, pulsa Probar conexión."
	)


def mensaje_no_guardada(codigo_dte, ambiente, mensaje_mh):
	"""La contraseña nueva que el MH rechazó: la anterior sigue en uso."""
	return (
		f"[{codigo_dte}] El MH rechazó la contraseña nueva de la API de {ambiente} (respuesta del MH: «{mensaje_mh}»). "
		f"Se conserva la anterior. El MH bloquea al usuario con más de 3 errores: confírmala en {GESTION} antes de "
		"volver a escribirla."
	)


def mensaje_sin_respuesta(empresa):
	return (
		f"[DTE-MH-02] El MH no respondió a la autenticación de {empresa}. "
		"Se intentará de nuevo según la política de reintentos."
	)


def mensaje_peticion_invalida(codigo, mensaje_mh):
	return (
		f"[DTE-MH-05] El MH rechazó la forma de la petición de autenticación (código {codigo or 'sin código'}: "
		f"«{mensaje_mh}»). Es un error del conector, no de las credenciales: avisa a quien mantiene el conector."
	)


def es_error_de_token(http, codigo):
	"""Respuesta de otro servicio del MH que pide descartar el token y pedir uno nuevo, una sola vez."""
	return http == 401 or str(codigo) in ("107", "108")
