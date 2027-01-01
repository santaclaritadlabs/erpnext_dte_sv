"""Certificado del MH (DTE-CERT-01 a 05) y firma JWS RS512 (ESP-006)."""

import base64
import datetime
import hashlib
import hmac
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from erpnext_dte_sv.reglas.formatos import solo_digitos

ZONA_SV = ZoneInfo("America/El_Salvador")
TAMANO_MAXIMO = 32 * 1024
ENCABEZADO = b'{"alg":"RS512"}'

CERT_01, CERT_02, CERT_03, CERT_04, CERT_05 = (
	"DTE-CERT-01",
	"DTE-CERT-02",
	"DTE-CERT-03",
	"DTE-CERT-04",
	"DTE-CERT-05",
)
MSG_CERT_01 = (
	"[DTE-CERT-01] Este archivo no parece un certificado del MH. Descarga el archivo .crt del portal del MH "
	"para este NIT y vuelve a cargarlo."
)
MSG_CERT_03 = (
	"[DTE-CERT-03] La llave privada de este certificado no se puede leer o no corresponde a su llave pública. "
	"Descarga el certificado de nuevo del portal del MH."
)
MSG_CERT_04 = (
	"[DTE-CERT-04] La contraseña de la llave privada no corresponde a este certificado. Es la que pusiste al "
	"generar el certificado en el portal del MH, distinta de la contraseña de la API."
)
MSG_CERT_05_BAJA = (
	"[DTE-CERT-05] El MH dio de baja este certificado. Genera uno nuevo en el portal del MH y cárgalo aquí."
)


class ErrorDeCertificado(Exception):
	"""Lleva el texto exacto del código DTE-CERT que falló, y el código en `codigo`."""

	def __init__(self, codigo, texto):
		super().__init__(texto)
		self.codigo = codigo


@dataclass(frozen=True)
class Certificado:
	nit: str
	llave_privada: bytes  # DER PKCS#8
	llave_publica: bytes  # DER SubjectPublicKeyInfo
	clave: str  # SHA-512 en hexadecimal de la contraseña de la llave
	inicio: int  # segundos desde 1970
	fin: int
	activo: bool
	dado_de_baja: bool


def _texto(raiz, ruta):
	nodo = raiz.find(ruta)
	return (nodo.text or "").strip() if nodo is not None else ""


def leer(contenido):
	"""Lee el XML CertificadoMH. DTE-CERT-01 si no tiene la forma esperada."""
	if len(contenido) > TAMANO_MAXIMO or b"<!DOCTYPE" in contenido.upper():
		raise ErrorDeCertificado(CERT_01, MSG_CERT_01)
	try:
		raiz = ET.fromstring(contenido)
		validez = raiz.find("certificado/basicEstructure/validity")
		cert = Certificado(
			nit=_texto(raiz, "nit"),
			# Sin validate: el Base64 puede venir partido en líneas.
			llave_privada=base64.b64decode(_texto(raiz, "privateKey/encodied")),
			llave_publica=base64.b64decode(_texto(raiz, "publicKey/encodied")),
			clave=_texto(raiz, "privateKey/clave").lower(),
			inicio=int(float(_texto(validez, "notBefore"))),  # el MH escribe decimales: 1782651728.22
			fin=int(float(_texto(validez, "notAfter"))),
			activo=_texto(raiz, "activo").lower() != "false",
			dado_de_baja=bool(_texto(raiz, "fechaDebaja")),
		)
	except ET.ParseError, ValueError, TypeError, AttributeError, OverflowError:
		raise ErrorDeCertificado(CERT_01, MSG_CERT_01)
	if raiz.tag != "CertificadoMH" or not (cert.nit and cert.llave_privada and cert.clave):
		raise ErrorDeCertificado(CERT_01, MSG_CERT_01)
	return cert


def llave(cert):
	"""La llave privada RSA. DTE-CERT-03 si no se lee, es menor de 2048 bits o no es la del archivo."""
	try:
		privada = serialization.load_der_private_key(cert.llave_privada, password=None)
	except ValueError, TypeError:
		raise ErrorDeCertificado(CERT_03, MSG_CERT_03)
	if not isinstance(privada, rsa.RSAPrivateKey) or privada.key_size < 2048:
		raise ErrorDeCertificado(CERT_03, MSG_CERT_03)
	publica = privada.public_key().public_bytes(
		serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
	)
	if cert.llave_publica and publica != cert.llave_publica:
		raise ErrorDeCertificado(CERT_03, MSG_CERT_03)
	return privada


def fecha(segundos):
	return datetime.datetime.fromtimestamp(segundos, ZONA_SV).strftime("%d/%m/%Y")


def validar(cert, empresa, nit_empresa, contrasena, ahora):
	"""DTE-CERT-02 a 05, en ese orden. ahora: segundos desde 1970. Devuelve la llave privada."""
	nit_empresa = solo_digitos(nit_empresa)
	if cert.nit != nit_empresa:
		raise ErrorDeCertificado(
			CERT_02,
			f"[DTE-CERT-02] Este certificado es del NIT {cert.nit} y la empresa {empresa} tiene el NIT "
			f"{nit_empresa or 'vacío'}. Carga el certificado de esta empresa.",
		)
	privada = llave(cert)
	resumen = hashlib.sha512((contrasena or "").encode()).hexdigest()
	if not hmac.compare_digest(resumen.encode(), cert.clave.encode()):
		raise ErrorDeCertificado(CERT_04, MSG_CERT_04)
	if not cert.activo or cert.dado_de_baja:
		raise ErrorDeCertificado(CERT_05, MSG_CERT_05_BAJA)
	if ahora > cert.fin:
		raise ErrorDeCertificado(
			CERT_05,
			f"[DTE-CERT-05] Este certificado venció el {fecha(cert.fin)}. Genera uno nuevo en el portal del MH "
			"y cárgalo aquí.",
		)
	if ahora < cert.inicio:
		raise ErrorDeCertificado(
			CERT_05,
			f"[DTE-CERT-05] Este certificado empieza a valer el {fecha(cert.inicio)}. Carga uno vigente.",
		)
	return privada


def nit_con_guiones(nit):
	return f"{nit[:4]}-{nit[4:10]}-{nit[10:13]}-{nit[13:]}" if len(nit) == 14 else nit


def resumen(cert, cargado_el, archivo):
	return f"Certificado cargado el {cargado_el} ({archivo}) · NIT {nit_con_guiones(cert.nit)} · vence el {fecha(cert.fin)}"


def _b64url(datos):
	return base64.urlsafe_b64encode(datos).rstrip(b"=")


def firmar(privada, contenido):
	"""JWS compacto de los bytes exactos del JSON, sin volver a serializarlos."""
	entrada = _b64url(ENCABEZADO) + b"." + _b64url(contenido)
	firma = privada.sign(entrada, padding.PKCS1v15(), hashes.SHA512())
	return (entrada + b"." + _b64url(firma)).decode()


def contenido(jws):
	"""El JSON que va dentro del documento firmado (la parte central del JWS)."""
	parte = jws.split(".")[1]
	return base64.urlsafe_b64decode(parte + "=" * (-len(parte) % 4))


def verificar(publica, jws):
	"""True si el JWS lo firmó la llave de esa llave pública, con el encabezado del MH."""
	try:
		encabezado, contenido, firma = jws.encode().split(b".")
		publica.verify(
			base64.urlsafe_b64decode(firma + b"=="),
			encabezado + b"." + contenido,
			padding.PKCS1v15(),
			hashes.SHA512(),
		)
	except ValueError, InvalidSignature:
		return False
	return encabezado == _b64url(ENCABEZADO)


# --- Vencimiento (RF-172) ---

UMBRALES = (1, 7, 15, 30)
VENCIDO = "vencido"


def umbral_de_aviso(dias, ultimo):
	"""Umbral que toca avisar hoy, o None. dias: hasta la fecha de vencimiento; ultimo: el ya avisado."""
	if dias < 0:
		return VENCIDO if ultimo != VENCIDO else None
	umbral = next((u for u in UMBRALES if dias <= u), None)
	if umbral is None or ultimo == VENCIDO or (ultimo and int(ultimo) <= umbral):
		return None
	return str(umbral)


def aviso_de_vencimiento(empresa, vence, hoy):
	"""vence y hoy: fechas en hora de El Salvador."""
	if hoy > vence:
		return (
			f"El certificado de firma de {empresa} venció el {vence:%d/%m/%Y}. "
			"No se firman documentos hasta cargar uno nuevo."
		)
	return f"El certificado de firma de {empresa} vence el {vence:%d/%m/%Y} (en {(vence - hoy).days} días)."


def aviso_en_el_formulario(vence, hoy):
	"""Desde los 30 días, arriba del Emisor DTE."""
	if not vence or (vence - hoy).days > 30 or hoy > vence:
		return None
	return (
		f"El certificado de firma vence el {vence:%d/%m/%Y} (en {(vence - hoy).days} días). "
		"Genera uno nuevo en el portal del MH y cárgalo aquí antes de esa fecha."
	)


def fecha_de_vencimiento(cert):
	return datetime.datetime.fromtimestamp(cert.fin, ZONA_SV).date()
