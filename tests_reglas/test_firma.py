import base64
import hashlib
import json
import time
from dataclasses import replace

import pytest

from erpnext_dte_sv.reglas import firma
from erpnext_dte_sv.tests import sintetico as s

AHORA = 1800000000  # 15/01/2027, dentro de la vigencia del certificado sintético
DOCUMENTO = {
	"identificacion": {
		"version": 1,
		"ambiente": "00",
		"tipoDte": "01",
		"numeroControl": "DTE-01-M001P001-000000000000001",
	},
	"emisor": {"nit": s.NIT, "nombre": "Compañía de Prueba, S.A. de C.V."},
	"resumen": {"totalPagar": 11.3},
}
# Firma de referencia: si cambia un solo byte, el MH ya no aceptaría lo que antes aceptó.
REFERENCIA = "eyJhbGciOiJSUzUxMiJ9.eyJpZGVudGlmaWNhY2lvbiI6eyJ2ZXJzaW9uIjoxLCJhbWJpZW50ZSI6IjAwIiwidGlwb0R0ZSI6IjAxIiwibnVtZXJvQ29udHJvbCI6IkRURS0wMS1NMDAxUDAwMS0wMDAwMDAwMDAwMDAwMDEifSwiZW1pc29yIjp7Im5pdCI6IjA2MTQwMTAxOTAxMDExIiwibm9tYnJlIjoiQ29tcGHDscOtYSBkZSBQcnVlYmEsIFMuQS4gZGUgQy5WLiJ9LCJyZXN1bWVuIjp7InRvdGFsUGFnYXIiOjExLjN9fQ.nFnl1pTM4T9f79i465r2CfvhQ0itJT5G92WnUH4C3Ds8dD8Zn9nNVouOHEbp8f5Z1Lwi2Fm05UOi8Li239UZ1WOsUf_qZXkC3FnjAWCYBCT1RSQC-mQrp0pWNW-wsfT1I78eDQ8gySlu3O8WC24rdCg-qpGqV780-sPTVPjcoI0oYYtLAU2ul0WEhVLu4Iqyx2N78Oz0BCRAV9gIwBShKGli_ZNePAV8uv3ZICIyzVXEF2Fwqf1qzfAnfZDlo9clQKME45wejHvYAqUqhn8RgJqmJaplyfam6wvphQLNhVGqE1_f6RcWaF_D8zR89VAuvwUsFZDpKocfx232XaWbrA"


def contenido():
	return json.dumps(DOCUMENTO, ensure_ascii=False, separators=(",", ":")).encode()


def falla(codigo, cert, nit=s.NIT, contrasena=s.CONTRASENA, ahora=AHORA):
	with pytest.raises(firma.ErrorDeCertificado) as e:
		firma.validar(
			firma.leer(cert) if isinstance(cert, bytes) else cert, "Empresa X", nit, contrasena, ahora
		)
	assert str(e.value).startswith(f"[{codigo}]")
	assert e.value.codigo == codigo  # el código viaja como valor, no se saca del texto
	return str(e.value)


def test_firma_de_referencia():
	privada = firma.validar(firma.leer(s.certificado()), "X", "0614-010190-101-1", s.CONTRASENA, AHORA)
	jws = firma.firmar(privada, contenido())
	assert jws == REFERENCIA
	encabezado, cuerpo, _ = jws.split(".")
	assert base64.urlsafe_b64decode(encabezado + "==") == b'{"alg":"RS512"}'
	assert base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)) == contenido()
	assert "=" not in jws
	assert firma.verificar(privada.public_key(), jws)


def test_caracteres_no_ascii_sin_escapes():
	privada = s.llave_privada()
	jws = firma.firmar(privada, '{"nombre":"Peña Ñandú"}'.encode())
	cuerpo = jws.split(".")[1]
	assert base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)) == '{"nombre":"Peña Ñandú"}'.encode()
	assert firma.verificar(privada.public_key(), jws)


def test_verificar_rechaza_otra_llave_otro_encabezado_y_basura():
	jws = firma.firmar(s.llave_privada(), b"{}")
	assert not firma.verificar(s.llave_privada(s.OTRA_LLAVE).public_key(), jws)
	assert not firma.verificar(s.llave_privada().public_key(), "x.y")
	assert not firma.verificar(s.llave_privada().public_key(), jws[:-4] + "AAAA")
	otro = s.llave_privada().sign  # mismo contenido firmado con otro encabezado: no es del MH
	from cryptography.hazmat.primitives import hashes
	from cryptography.hazmat.primitives.asymmetric import padding

	entrada = firma._b64url(b'{"alg":"RS512","x":1}') + b"." + firma._b64url(b"{}")
	falso = (entrada + b"." + firma._b64url(otro(entrada, padding.PKCS1v15(), hashes.SHA512()))).decode()
	assert not firma.verificar(s.llave_privada().public_key(), falso)


def test_rendimiento_2000_items():
	items = [
		{"numItem": i, "descripcion": f"Artículo {i}", "cantidad": 1, "precioUni": 1.13} for i in range(2000)
	]
	datos = json.dumps({"cuerpoDocumento": items}, ensure_ascii=False, separators=(",", ":")).encode()
	inicio = time.perf_counter()
	privada = firma.validar(firma.leer(s.certificado()), "X", s.NIT, s.CONTRASENA, AHORA)
	firma.firmar(privada, datos)
	assert time.perf_counter() - inicio < 2


def test_certificado_valido_y_resumen():
	cert = firma.leer(s.certificado())
	assert (cert.nit, cert.inicio, cert.fin, cert.activo, cert.dado_de_baja) == (
		s.NIT,
		s.INICIO,
		s.FIN,
		True,
		False,
	)
	assert firma.resumen(cert, "17/12/2026", "Certificado.crt") == (
		"Certificado cargado el 17/12/2026 (Certificado.crt) · NIT 0614-010190-101-1 · vence el 27/06/2031"
	)
	assert str(firma.fecha_de_vencimiento(cert)) == "2031-06-27"
	assert firma.nit_con_guiones("123") == "123"


@pytest.mark.parametrize(
	"archivo",
	[
		b"",
		b"x" * (32 * 1024 + 1),
		b"no es xml",
		s.certificado(raiz="OtraCosa"),
		s.certificado(extra='<!DOCTYPE x [<!ENTITY a "b">]>'),
		s.certificado(extra="<!doctype x>"),
		s.certificado(nit=""),
		s.certificado().replace(b"<notAfter>", b"<notAfter>x"),
		s.certificado().replace(
			b"<clave>" + hashlib.sha512(s.CONTRASENA.encode()).hexdigest().encode(), b"<clave>"
		),
		s.certificado().replace(b"<notBefore>", b"<notBefore>nan"),
		s.certificado().replace(b"<validity>", b"<validez>").replace(b"</validity>", b"</validez>"),
	],
)
def test_cert_01_no_es_un_certificado(archivo):
	with pytest.raises(firma.ErrorDeCertificado) as e:
		firma.leer(archivo)
	assert str(e.value) == firma.MSG_CERT_01
	assert e.value.codigo == firma.CERT_01


def test_cert_01_tamano_limite():
	relleno = s.certificado()
	assert firma.leer(relleno + b" " * (32 * 1024 - len(relleno)))  # justo 32 KB


def test_cert_02_nit_de_otra_empresa():
	assert falla("DTE-CERT-02", s.certificado(nit="06140101901012"), nit="0614-010190-101-1") == (
		"[DTE-CERT-02] Este certificado es del NIT 06140101901012 y la empresa Empresa X tiene el NIT "
		"06140101901011. Carga el certificado de esta empresa."
	)
	assert "tiene el NIT vacío" in falla("DTE-CERT-02", s.certificado(), nit=None)


def test_cert_03_llave_ilegible_o_de_otro_certificado():
	assert falla("DTE-CERT-03", s.certificado(publica=s.OTRA_LLAVE)) == firma.MSG_CERT_03
	cert = firma.leer(s.certificado())

	falla("DTE-CERT-03", replace(cert, llave_privada=b"basura"))
	from cryptography.hazmat.primitives import serialization
	from cryptography.hazmat.primitives.asymmetric import ec, rsa

	corta = rsa.generate_private_key(public_exponent=65537, key_size=1024).private_bytes(
		serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
	)
	falla("DTE-CERT-03", replace(cert, llave_privada=corta, llave_publica=b""))
	curva = ec.generate_private_key(ec.SECP256R1()).private_bytes(
		serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
	)
	falla("DTE-CERT-03", replace(cert, llave_privada=curva, llave_publica=b""))
	# sin llave pública en el archivo, basta la privada
	assert firma.validar(replace(cert, llave_publica=b""), "X", s.NIT, s.CONTRASENA, AHORA)


def test_cert_04_contrasena_equivocada():
	assert falla("DTE-CERT-04", s.certificado(), contrasena="la de la API") == firma.MSG_CERT_04
	falla("DTE-CERT-04", s.certificado(), contrasena=None)
	falla("DTE-CERT-04", replace(firma.leer(s.certificado()), clave="contraseña"))


def test_cert_05_vigencia_y_baja():
	assert falla("DTE-CERT-05", s.certificado(), ahora=s.FIN + 1) == (
		"[DTE-CERT-05] Este certificado venció el 27/06/2031. Genera uno nuevo en el portal del MH y cárgalo aquí."
	)
	assert "empieza a valer el 28/06/2026" in falla("DTE-CERT-05", s.certificado(), ahora=s.INICIO - 1)
	assert firma.validar(
		firma.leer(s.certificado()), "X", s.NIT, s.CONTRASENA, s.FIN
	)  # el último segundo vale
	assert firma.validar(firma.leer(s.certificado()), "X", s.NIT, s.CONTRASENA, s.INICIO)
	assert falla("DTE-CERT-05", s.certificado(activo="false")) == firma.MSG_CERT_05_BAJA
	assert falla("DTE-CERT-05", s.certificado(baja="2026-12-01")) == firma.MSG_CERT_05_BAJA
	assert firma.leer(s.certificado(activo="")).activo  # sin la marca, no se da por inactivo


def test_orden_de_las_validaciones():
	# NIT antes que contraseña, contraseña antes que vigencia
	falla("DTE-CERT-02", s.certificado(nit="06140101901012"), contrasena="mala", ahora=s.FIN + 1)
	falla("DTE-CERT-04", s.certificado(activo="false"), contrasena="mala")


@pytest.mark.parametrize(
	"dias, ultimo, esperado",
	[
		(31, None, None),
		(30, None, "30"),
		(30, "30", None),
		(20, "30", None),
		(15, "30", "15"),
		(10, None, "15"),
		(7, "15", "7"),
		(2, "7", None),
		(1, "7", "1"),
		(0, "1", None),
		(0, None, "1"),
		(-1, "1", "vencido"),
		(-5, "vencido", None),
		(5, "vencido", None),
	],
)
def test_umbrales_de_aviso(dias, ultimo, esperado):
	assert firma.umbral_de_aviso(dias, ultimo) == esperado


def test_textos_de_vencimiento():
	import datetime

	vence, hoy = datetime.date(2031, 6, 27), datetime.date(2031, 5, 28)
	assert (
		firma.aviso_de_vencimiento("X", vence, hoy)
		== "El certificado de firma de X vence el 27/06/2031 (en 30 días)."
	)
	assert (
		firma.aviso_de_vencimiento("X", vence, vence)
		== "El certificado de firma de X vence el 27/06/2031 (en 0 días)."
	)
	assert firma.aviso_de_vencimiento("X", vence, datetime.date(2031, 6, 28)) == (
		"El certificado de firma de X venció el 27/06/2031. No se firman documentos hasta cargar uno nuevo."
	)
	assert firma.aviso_en_el_formulario(vence, hoy) == (
		"El certificado de firma vence el 27/06/2031 (en 30 días). Genera uno nuevo en el portal del MH y cárgalo "
		"aquí antes de esa fecha."
	)
	assert firma.aviso_en_el_formulario(vence, datetime.date(2031, 5, 27)) is None
	assert firma.aviso_en_el_formulario(vence, datetime.date(2031, 6, 28)) is None
	assert firma.aviso_en_el_formulario(None, hoy) is None
	assert firma.aviso_en_el_formulario(vence, vence)


def test_elementos_opcionales_y_base64_en_lineas():
	"""Sin publicKey, activo ni fechaDebaja el certificado vale; el Base64 puede venir partido en líneas."""
	import re

	archivo = s.certificado()
	for etiqueta in (b"publicKey", b"activo", b"fechaDebaja"):
		archivo = re.sub(rb"<%s>.*?</%s>" % (etiqueta, etiqueta), b"", archivo)
	cert = firma.leer(archivo)
	assert (cert.llave_publica, cert.activo, cert.dado_de_baja) == (b"", True, False)
	assert firma.validar(cert, "X", s.NIT, s.CONTRASENA, AHORA)
	partido = re.sub(rb"(<encodied>[^<]{76})", rb"\1\r\n", s.certificado())
	assert b"\r\n" in partido
	assert firma.leer(partido) == firma.leer(s.certificado())


def test_contrasena_vacia():
	assert firma.validar(firma.leer(s.certificado(contrasena="")), "X", s.NIT, None, AHORA)


def test_fechas_en_hora_de_el_salvador():

	noche = 1940382000  # 28/06/2031 03:00 UTC = 27/06/2031 21:00 en El Salvador
	assert firma.fecha(noche) == "27/06/2031"
	assert str(firma.fecha_de_vencimiento(replace(firma.leer(s.certificado()), fin=noche))) == "2031-06-27"


def test_base64url_sin_relleno():
	assert firma._b64url(b"\x00\x00\x17") == b"AAAX"
	assert firma._b64url(b"a") == b"YQ"
