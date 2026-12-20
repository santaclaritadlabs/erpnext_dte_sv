"""Protección adicional de las credenciales (RNF-058) y sitio autorizado (RNF-036)."""

import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken

NINGUNA, VARIABLE = "Ninguna", "Variable de entorno"
AWS, GOOGLE, ORACLE, OPENBAO = "AWS KMS", "Google Cloud KMS", "Oracle Cloud Vault", "OpenBao"
SERVICIOS = (AWS, GOOGLE, ORACLE, OPENBAO)
VARIABLE_DE_ENTORNO = "ERPNEXT_DTE_SV_LLAVE"
TEXTO_HUELLA = b"erpnext_dte_sv: huella de la llave de datos"

# Campos del Emisor DTE de cada servicio: (obligatorios, credenciales que puede dejar vacías el servidor).
CAMPOS_SERVICIO = {
	AWS: (("aws_llave", "aws_region"), ("aws_id_llave_acceso", "aws_clave_secreta")),
	GOOGLE: (("google_llave",), ("google_cuenta_servicio",)),
	ORACLE: (
		(
			"oracle_llave",
			"oracle_direccion",
			"oracle_usuario",
			"oracle_tenancy",
			"oracle_huella",
			"oracle_llave_privada",
		),
		(),
	),
	OPENBAO: (
		("openbao_direccion", "openbao_llave", "openbao_role_id", "openbao_secret_id"),
		("openbao_ca",),
	),
}
CAMPOS_PROTECCION = (
	"proteccion",
	"acepto_riesgo",
	*(c for obligatorios, opcionales in CAMPOS_SERVICIO.values() for c in obligatorios + opcionales),
)


LLAVE_01, LLAVE_02, LLAVE_03, SITIO_01 = "DTE-LLAVE-01", "DTE-LLAVE-02", "DTE-LLAVE-03", "DTE-SITIO-01"


class LlaveNoDisponible(Exception):
	"""Lleva el texto exacto de DTE-LLAVE-01 o 03, y el código en `codigo`."""

	def __init__(self, codigo, texto):
		super().__init__(texto)
		self.codigo = codigo


def nueva_llave():
	return Fernet.generate_key()


def huella(llave):
	return hmac.new(llave, TEXTO_HUELLA, hashlib.sha256).hexdigest()[:16]


def llave_de_variable(valor, huella_guardada, empresa):
	"""La llave de la variable de entorno, si existe, es una llave Fernet y es la que cifró (huella)."""
	try:
		llave = valor.strip().encode()
		Fernet(llave)
	except AttributeError, ValueError:
		raise LlaveNoDisponible(LLAVE_01, msg_llave_01(empresa))
	if huella_guardada and not hmac.compare_digest(huella(llave), huella_guardada):
		raise LlaveNoDisponible(LLAVE_01, msg_llave_01(empresa))
	return llave


def cifrar(llave, texto):
	"""Primera capa: sin llave (Ninguna) el texto queda como está; Frappe aplica después la suya."""
	return Fernet(llave).encrypt(texto.encode()).decode() if llave else texto


def descifrar(llave, texto, empresa):
	if not llave:
		return texto
	try:
		return Fernet(llave).decrypt(texto.encode()).decode()
	except InvalidToken:
		raise LlaveNoDisponible(LLAVE_01, msg_llave_01(empresa))


def error_riesgo(proteccion, antes, aceptado):
	"""DTE-LLAVE-02 al guardar: solo cuando el guardado cambia la protección a «Ninguna» sin aceptar."""
	if proteccion != NINGUNA or antes == NINGUNA or aceptado:
		return None
	return MSG_LLAVE_02


DIRECCIONES = {ORACLE: "oracle_direccion", OPENBAO: "openbao_direccion"}


def error_direccion(proteccion, direccion):
	"""Oracle Cloud Vault y OpenBao solo por HTTPS: por esa conexión viajan la llave de datos y las credenciales."""
	if proteccion not in DIRECCIONES or not direccion or direccion.strip().lower().startswith("https://"):
		return None
	return (
		f"La dirección de {proteccion} debe empezar con https://. Por esa conexión viajan la llave de datos "
		"y las credenciales del servicio, y sin HTTPS irían sin cifrar."
	)


MSG_LLAVE_02 = (
	"[DTE-LLAVE-02] La protección de las credenciales es «Ninguna» y nadie aceptó el riesgo. El técnico "
	"(System Manager) marca «Acepto este riesgo» en el Emisor DTE o elige otra protección."
)


def msg_llave_01(empresa):
	return (
		f"[DTE-LLAVE-01] No se encuentra la llave de cifrado externa de {empresa} (variable {VARIABLE_DE_ENTORNO}), "
		"o no es la que cifró las credenciales. No se firma ni se envía nada hasta corregirlo. Qué hacer: el técnico "
		"(System Manager) define la variable con la llave correcta en los procesos web y en los trabajadores, los "
		"reinicia y pulsa Probar conexión."
	)


def msg_llave_03(servicio, empresa, error):
	return (
		f"[DTE-LLAVE-03] No se pudo usar la llave de {servicio} de {empresa} (error del servicio: {error}). No se "
		f"firma ni se envía nada hasta corregirlo. Qué hacer: el técnico revisa en {servicio} que la llave exista, "
		"esté habilitada y que el conector tenga permiso para cifrar y descifrar con ella; después pulsa Probar conexión."
	)


def msg_llave_04(antes, despues, error):
	"""Cambiar la protección necesita la llave anterior para pasar las credenciales a la nueva."""
	return (
		f"[DTE-LLAVE-04] No se cambió la protección de «{antes}» a «{despues}»: la llave anterior no respondió, y "
		f"sin ella las credenciales del MH no se pueden pasar a la llave nueva. Lo que respondió: {error} Qué hacer: "
		"el técnico corrige la causa (el servicio de llaves no responde, su credencial venció o se revocó, o falta "
		f"la variable {VARIABLE_DE_ENTORNO} en este proceso) y vuelve a guardar. Si la llave anterior se perdió para "
		"siempre (por ejemplo, la borraron del servicio), pulsa «Descartar credenciales guardadas», guarda la "
		"protección nueva y vuelve a cargar, en cada ambiente, la contraseña de la API, el certificado y la contraseña "
		"de la llave."
	)


def aviso_credenciales_descartadas(usuario, empresa):
	return (
		f"{usuario} descartó las credenciales del MH guardadas de {empresa} (contraseña de la API, certificado y "
		"contraseña de la llave, en los dos ambientes). No se firma ni se envía nada hasta que se vuelvan a cargar."
	)


def aviso_proteccion_cambiada(usuario, empresa, antes, despues):
	return (
		f"{usuario} cambió la protección adicional de las credenciales del MH de {empresa} de «{antes}» a "
		f"«{despues}». No tienes que hacer nada; si no esperabas este cambio, revísalo con él."
	)


def aviso_riesgo_aceptado(usuario, empresa):
	return (
		f"{usuario} marcó «Acepto este riesgo» para {empresa}: las credenciales del MH quedan protegidas solo con la "
		"llave del sitio, y una copia completa del sitio basta para descifrarlas. Esa aceptación debe estar "
		"respaldada por escrito por quien decide en la empresa. Si no esperabas este cambio, revísalo con él."
	)


# --- Sitio autorizado ---


def identidad(sitio, base_de_datos):
	return f"{sitio} · {base_de_datos}"


def msg_sitio_01(empresa):
	return f"[DTE-SITIO-01] Este sitio no está autorizado para conectarse con el MH en nombre de {empresa}."


def aviso_sitio_no_autorizado(sitio, empresa):
	return (
		f"Este sitio ({sitio}) no es donde se autorizó la conexión de {empresa} con el MH. No se envía nada desde "
		"aquí. Si es el sitio correcto, el técnico (System Manager) lo autoriza en el Emisor DTE con el botón "
		"«Autorizar este sitio»."
	)


def aviso_sitio_autorizado(usuario, sitio, empresa, ambiente):
	return (
		f"{usuario} autorizó el sitio {sitio} para conectarse con el MH en nombre de {empresa}, en el ambiente "
		f"{ambiente}. Si no esperabas este cambio, revísalo con él."
	)
