import re

import pytest
from cryptography.fernet import Fernet

from erpnext_dte_sv.reglas import oracle
from erpnext_dte_sv.reglas import proteccion as p


def test_cifrar_y_descifrar():
	llave = p.nueva_llave()
	cifrado = p.cifrar(llave, "contraseña")
	assert cifrado != "contraseña"
	assert p.descifrar(llave, cifrado, "X") == "contraseña"
	assert p.cifrar(None, "contraseña") == "contraseña"  # «Ninguna»: solo el cifrado del sitio
	assert p.descifrar(None, "contraseña", "X") == "contraseña"
	with pytest.raises(p.LlaveNoDisponible) as e:
		p.descifrar(p.nueva_llave(), cifrado, "Empresa X")
	assert str(e.value) == p.msg_llave_01("Empresa X")
	assert e.value.codigo == p.LLAVE_01


def test_llave_de_variable_y_huella():
	llave = Fernet.generate_key()
	h = p.huella(llave)
	assert p.huella(b"0" * 44) == "217ede129562a340"  # fija: la misma llave da siempre la misma huella
	assert len(h) == 16 and re.fullmatch("[0-9a-f]+", h)
	assert h != p.huella(Fernet.generate_key())
	assert p.llave_de_variable(f" {llave.decode()}\n", h, "X") == llave
	assert (
		p.llave_de_variable(llave.decode(), None, "X") == llave
	)  # al elegir la opción todavía no hay huella
	for valor, huella in ((None, h), ("", h), ("no es llave", h), (Fernet.generate_key().decode(), h)):
		with pytest.raises(p.LlaveNoDisponible) as e:
			p.llave_de_variable(valor, huella, "Empresa X")
		assert str(e.value).startswith(
			"[DTE-LLAVE-01] No se encuentra la llave de cifrado externa de Empresa X"
		)
		assert e.value.codigo == p.LLAVE_01


def test_riesgo():
	assert p.error_riesgo(p.NINGUNA, None, 0) == p.MSG_LLAVE_02  # emisor nuevo
	assert p.error_riesgo(p.NINGUNA, p.VARIABLE, 0) == p.MSG_LLAVE_02
	assert p.error_riesgo(p.NINGUNA, p.VARIABLE, 1) is None
	assert p.error_riesgo(p.NINGUNA, p.NINGUNA, 0) is None  # actualizado de ESP-005: guarda, pero no firma
	assert p.error_riesgo(p.AWS, None, 0) is None


def test_direccion_solo_https():
	assert p.error_direccion(p.OPENBAO, "https://bao.empresa.com:8200") is None
	assert p.error_direccion(p.ORACLE, " HTTPS://x-crypto.kms.us-ashburn-1.oraclecloud.com") is None
	assert p.error_direccion(p.OPENBAO, None) is None  # el campo obligatorio lo pide Frappe
	assert p.error_direccion(p.AWS, "http://x") is None  # AWS y Google no tienen dirección
	assert p.error_direccion(p.OPENBAO, "http://127.0.0.1:8200") == (
		"La dirección de OpenBao debe empezar con https://. Por esa conexión viajan la llave de datos "
		"y las credenciales del servicio, y sin HTTPS irían sin cifrar."
	)
	assert p.error_direccion(p.ORACLE, "x-crypto.kms.oraclecloud.com").startswith(
		"La dirección de Oracle Cloud Vault"
	)


def test_llave_anterior_y_descarte():
	assert p.msg_llave_04("AWS KMS", "OpenBao", "[DTE-LLAVE-03] No se pudo usar la llave.") == (
		"[DTE-LLAVE-04] No se cambió la protección de «AWS KMS» a «OpenBao»: la llave anterior no respondió, y "
		"sin ella las credenciales del MH no se pueden pasar a la llave nueva. Lo que respondió: [DTE-LLAVE-03] No se "
		"pudo usar la llave. Qué hacer: el técnico corrige la causa (el servicio de llaves no responde, su credencial "
		"venció o se revocó, o falta la variable ERPNEXT_DTE_SV_LLAVE en este proceso) y vuelve a guardar. Si la llave "
		"anterior se perdió para siempre (por ejemplo, la borraron del servicio), pulsa «Descartar credenciales "
		"guardadas», guarda la protección nueva y vuelve a cargar, en cada ambiente, la contraseña de la API, el "
		"certificado y la contraseña de la llave."
	)
	assert p.aviso_credenciales_descartadas("Ana", "Empresa") == (
		"Ana descartó las credenciales del MH guardadas de Empresa (contraseña de la API, certificado y contraseña "
		"de la llave, en los dos ambientes). No se firma ni se envía nada hasta que se vuelvan a cargar."
	)


def test_textos():
	assert p.MSG_LLAVE_02 == (
		"[DTE-LLAVE-02] La protección de las credenciales es «Ninguna» y nadie aceptó el riesgo. El técnico "
		"(System Manager) marca «Acepto este riesgo» en el Emisor DTE o elige otra protección."
	)
	assert p.msg_llave_01("E") == (
		"[DTE-LLAVE-01] No se encuentra la llave de cifrado externa de E (variable ERPNEXT_DTE_SV_LLAVE), o no es la "
		"que cifró las credenciales. No se firma ni se envía nada hasta corregirlo. Qué hacer: el técnico (System "
		"Manager) define la variable con la llave correcta en los procesos web y en los trabajadores, los reinicia y "
		"pulsa Probar conexión."
	)
	assert p.msg_llave_03("AWS KMS", "E", "AccessDeniedException") == (
		"[DTE-LLAVE-03] No se pudo usar la llave de AWS KMS de E (error del servicio: AccessDeniedException). No se "
		"firma ni se envía nada hasta corregirlo. Qué hacer: el técnico revisa en AWS KMS que la llave exista, esté "
		"habilitada y que el conector tenga permiso para cifrar y descifrar con ella; después pulsa Probar conexión."
	)
	assert p.aviso_proteccion_cambiada("Ana", "E", "Ninguna", "AWS KMS") == (
		"Ana cambió la protección adicional de las credenciales del MH de E de «Ninguna» a «AWS KMS». No tienes que "
		"hacer nada; si no esperabas este cambio, revísalo con él."
	)
	assert p.aviso_riesgo_aceptado("Ana", "E") == (
		"Ana marcó «Acepto este riesgo» para E: las credenciales del MH quedan protegidas solo con la llave del "
		"sitio, y una copia completa del sitio basta para descifrarlas. Esa aceptación debe estar respaldada por "
		"escrito por quien decide en la empresa. Si no esperabas este cambio, revísalo con él."
	)


def test_sitio():
	assert p.identidad("erp.empresa.com", "_a1b2c3d4") == "erp.empresa.com · _a1b2c3d4"
	assert (
		p.msg_sitio_01("E")
		== "[DTE-SITIO-01] Este sitio no está autorizado para conectarse con el MH en nombre de E."
	)
	assert p.aviso_sitio_no_autorizado("pruebas.local", "E") == (
		"Este sitio (pruebas.local) no es donde se autorizó la conexión de E con el MH. No se envía nada desde aquí. "
		"Si es el sitio correcto, el técnico (System Manager) lo autoriza en el Emisor DTE con el botón «Autorizar "
		"este sitio»."
	)
	assert p.aviso_sitio_autorizado("Ana", "erp.x", "E", "Pruebas") == (
		"Ana autorizó el sitio erp.x para conectarse con el MH en nombre de E, en el ambiente Pruebas. Si no "
		"esperabas este cambio, revísalo con él."
	)


def test_campos_de_cada_servicio():
	assert set(p.CAMPOS_SERVICIO) == set(p.SERVICIOS)
	assert p.CAMPOS_PROTECCION[:2] == ("proteccion", "acepto_riesgo")
	assert "aws_clave_secreta" in p.CAMPOS_PROTECCION and "openbao_ca" in p.CAMPOS_PROTECCION


# Ejemplo publicado por Oracle (documentación «Request Signatures»), con su llave de ejemplo.
LLAVE_ORACLE = """-----BEGIN RSA PRIVATE KEY-----
MIICXgIBAAKBgQDCFENGw33yGihy92pDjZQhl0C36rPJj+CvfSC8+q28hxA161QF
NUd13wuCTUcq0Qd2qsBe/2hFyc2DCJJg0h1L78+6Z4UMR7EOcpfdUE9Hf3m/hs+F
UR45uBJeDK1HSFHD8bHKD6kv8FPGfJTotc+2xjJwoYi+1hqp1fIekaxsyQIDAQAB
AoGBAJR8ZkCUvx5kzv+utdl7T5MnordT1TvoXXJGXK7ZZ+UuvMNUCdN2QPc4sBiA
QWvLw1cSKt5DsKZ8UETpYPy8pPYnnDEz2dDYiaew9+xEpubyeW2oH4Zx71wqBtOK
kqwrXa/pzdpiucRRjk6vE6YY7EBBs/g7uanVpGibOVAEsqH1AkEA7DkjVH28WDUg
f1nqvfn2Kj6CT7nIcE3jGJsZZ7zlZmBmHFDONMLUrXR/Zm3pR5m0tCmBqa5RK95u
412jt1dPIwJBANJT3v8pnkth48bQo/fKel6uEYyboRtA5/uHuHkZ6FQF7OUkGogc
mSJluOdc5t6hI1VsLn0QZEjQZMEOWr+wKSMCQQCC4kXJEsHAve77oP6HtG/IiEn7
kpyUXRNvFsDE0czpJJBvL/aRFUJxuRK91jhjC68sA7NsKMGg5OXb5I5Jj36xAkEA
gIT7aFOYBFwGgQAQkWNKLvySgKbAZRTeLBacpHMuQdl1DfdntvAyqpAZ0lY0RKmW
G6aFKaqQfOXKCyWoUiVknQJAXrlgySFci/2ueKlIE1QqIiLSZ8V8OlpFLRnb1pzI
7U1yQXnTAEFYM560yJlzUpOb1V4cScGd365tiSMvxLOvTA==
-----END RSA PRIVATE KEY-----"""
TENANCY = "ocid1.tenancy.oc1..aaaaaaaaba3pv6wkcr4jqae5f15p2b2m2yt2j6rx32uzr4h25vqstifsfdsq"
USUARIO = "ocid1.user.oc1..aaaaaaaat5nvwcna5j6aqzjcaty5eqbb6qt2jvpkanghtgdaqedqw3rynjq"
HUELLA = "20:3b:97:13:55:1c:5b:0d:d3:37:d8:50:4e:c5:3a:34"
FECHA = "Thu, 05 Jan 2014 21:31:40 GMT"
CUERPO = b"""{
    "compartmentId": "ocid1.compartment.oc1..aaaaaaaam3we6vgnherjq5q2idnccdflvjsnog7mlr6rtdb25gilchfeyjxa",
    "instanceId": "ocid1.instance.oc1.phx.abuw4ljrlsfiqw6vzzxb43vyypt4pkodawglp3wqxjqofakrwvou52gb6s5a",
    "volumeId": "ocid1.volume.oc1.phx.abyhqljrgvttnlx73nmrwfaux7kcvzfs3s66izvxf2h4lgvyndsdsnoiwr5q"
}"""


def test_firma_de_oracle_post_igual_al_ejemplo():
	e = oracle.encabezados(
		"POST",
		"https://iaas.us-phoenix-1.oraclecloud.com/20160918/volumeAttachments",
		FECHA,
		CUERPO,
		TENANCY,
		USUARIO,
		HUELLA,
		LLAVE_ORACLE,
	)
	assert e["authorization"] == (
		'Signature version="1",headers="date (request-target) host content-length content-type x-content-sha256",'
		f'keyId="{TENANCY}/{USUARIO}/{HUELLA}",algorithm="rsa-sha256",signature="Mje8vIDPlwIHmD/cTDwRxE7HaAvBg16J'
		"nVcsuqaNRim23fFPgQfLoOOxae6WqKb1uPjYEl0qIdazWaBy/Ml8DRhqlocMwoSXv0fbukP8J5N80LCmzT/FFBvIvTB91XuXI3hYfP9Zt1"
		'l7S6ieVadHUfqBedWH0itrtPJBgKmrWso="'
	)
	assert e["x-content-sha256"] == "V9Z20UJTvkvpJ50flBzKE32+6m2zJjweHpDMX/U4Uy0="
	assert (e["content-length"], e["content-type"], e["host"], e["date"]) == (
		"316",
		"application/json",
		"iaas.us-phoenix-1.oraclecloud.com",
		FECHA,
	)
	assert "(request-target)" not in e


def test_firma_de_oracle_get_igual_al_ejemplo():
	url = (
		"https://iaas.us-phoenix-1.oraclecloud.com/20160918/instances?availabilityDomain=Pjwf%3A%20PHX-AD-1"
		"&compartmentId=ocid1.compartment.oc1..aaaaaaaam3we6vgnherjq5q2idnccdflvjsnog7mlr6rtdb25gilchfeyjxa"
		"&displayName=TeamXInstances&volumeId=ocid1.volume.oc1.phx.abyhqljrgvttnlx73nmrwfaux7kcvzfs3s66izvxf2h4lgvyndsdsnoiwr5q"
	)
	e = oracle.encabezados("get", url, FECHA, b"", TENANCY, USUARIO, HUELLA, LLAVE_ORACLE)
	assert e["authorization"].endswith(
		'headers="date (request-target) host",keyId="'
		+ f'{TENANCY}/{USUARIO}/{HUELLA}",algorithm="rsa-sha256",'
		'signature="GBas7grhyrhSKHP6AVIj/h5/Vp8bd/peM79H9Wv8kjoaCivujVXlpbKLjMPeDUhxkFIWtTtLBj3sUzaFj34XE6YZAHc9r2Dm'
		'E4pMwOAy/kiITcZxa1oHPOeRheC0jP2dqbTll8fmTZVwKZOKHYPtrLJIJQHJjNvxFWeHQjMaR7M="'
	)
	assert set(e) == {"date", "host", "authorization"}
