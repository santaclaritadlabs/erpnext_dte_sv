"""Certificado sintético con la forma del CertificadoMH, para las pruebas. Llaves generadas solo para esto:
no sirven para firmar nada ante el MH."""

import base64
import hashlib

from cryptography.hazmat.primitives import serialization

NIT = "06140101901011"
CONTRASENA = "clave de la llave"
INICIO, FIN = 1782651728, 1940331728  # 28/06/2026 a 27/06/2031, como el certificado de pruebas revisado

LLAVE = """-----BEGIN PRIVATE KEY-----
MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQC0u8MkcB+R5ouB
WcxB01gZ0cLe+9oZT5mcwhoM9IZgBnUkyYyt9MHfvWfxKpmG61x0qnqa0G3MN/Gy
/aw0ISD830+caOp8KvIxZm4qqnxLr7WSTAkh0V2g8gHyGt3SoxmQ0VdTPVvMBovu
iqr+23gATukV9GAncp5hT5SkdFhXG7u/XAIk/zrgwq0k1WssKnx1XyUg1Mbxthoq
EwF1KUC9K39ATXZxEggW0G2JwZffAuUSWh26KdRveQcMFUTyURxInJ+xBZAQN4z/
Bx41XCppx0fCEZrihtgfQ9MQx9p0QFr+5vdHKAgHBzLERN1iGDH4lIAsC2H4jzzT
U9momyQXAgMBAAECggEAAamfV8NZ73d8O8G95P3UyOHnDF+cJuWw2xFPsNyVWYSs
RxV5cw/7wUwnhSjXONWhy87V6CKQe03s6kdB1DmkYcATcXerBbkKeXGCqdDBrfX5
bKDP90g0bFm436790pRn/hhoURFNQYcq1JvR1oYAF5qEHRviOK2AfE7q7ap7JrzM
L6P/03LzV4BO9TFRTgRgTeymiLnNx9UD7yFKa/M6GTmKLeSOOC1CwH3LJLwgidsp
dpjUhY4B1ybYeNsjjXSa4G/M69cNrTUs8RTvPAk9zMQD+XYO1ck//II07MOml9pk
01S5AI9fcE6vseA9QUwAb9F9QRhGAWe8JgbbOIFU2QKBgQDtjcAcXp+KuUu5VJxG
ZKngY23uqUHo4wPVbC0ZBGWXR2neIxOYKua1olgk5et8SZDOWLtQaWsyEUOXYFum
+z6Cd9eP9h7mql0mTWaTLJnBacyvmo9JuEZROEfBz/LoUGhuD8lZB67BD2GBcQJq
8CdeqduH62+K5nNFH6aZYZe9EwKBgQDCxIBGBlZo/+xN3wsMO8+NutzpJm0pC9Xp
XD0FnMzIhAXF0rRJt+pI2AAk/yqEcuDbDhJGa58LSILgxfE+mKnm1IDxtZEEdPPj
5kIqqArKj6fz0jhhkSAgi3ulYqhO5PRJhQalkkQ/1aYkL3GsxBWbNVOHLbN6CgBu
cuGzJdUxbQKBgQDrhhwPxJ0nvDlgwYvDmzB2Qf6Pno6zaMi3RG6eHCbhSzOiw2I8
/2QId7Iuuyqz6nhArebhffODC2zZW/bi4r0CO/GkUSAoEIcUX68wggrboZsIDBS+
wY4uHr++X/9056vyW4KE28IetbI11SbRgdN23q/C3eGUdJGa2huifQklswKBgDnC
IjQh7wAmXQJe0ZzoI83pC1gM8DRK8T3J/8KpVEVmeXvH13VBGDZP8AMItKgglTQB
AURm5/xlnYJg0QD6LvBoNnD3ojDLKgR8pUSXHtQhM/Jndhbg/cEI/Dr4fecfmJ4w
197D+H9hsWprs29DmxCzCLk+wUnAq44VfX8uCgIlAoGBAJN7uK32knYkDkkvD4NB
WYaAwr5OVV6/nOtqf2tHVweZY1BPHE01G0U4Xv8wTr3JNs/roQmBpU9ielelSlIa
jYXSiQ5w+mFhfL0zj0FcS8mPHYH/rhLARwgavbaD8/WECKDqZZM5yloj3OAFQA2v
x7DoMMmbXdk3+L19433Jrte7
-----END PRIVATE KEY-----"""

OTRA_LLAVE = """-----BEGIN PRIVATE KEY-----
MIIEvAIBADANBgkqhkiG9w0BAQEFAASCBKYwggSiAgEAAoIBAQCG3CTRkdrczQ5H
8ylJPFFthzrriiNFFRTEWyPa78PFufn6ip4N7x8mvydRSo6nAmV3C5BaCP+bhQ5v
X37eOwqk/VJZP02PV+xUguIbCkA5S8ZTO/f+ASQ+WPYyZKyBPw5fdk5GFBBvFHQH
0VRtIj+raOCaXcv+8j/ZT0V4Bhx/tyA7usNCO1VZBySY9QCA1WwLrV1FS4zERQxY
Se+zDml94Z4PVPGMef98FxE5W/5DP9dlQDzolB1LUV3/0EWOnz5do/xmHa/ceXIS
+DN2LzugDMWofPeg6c7sSmvVYgGmxzDIkV454D7mCCnommcIhNw88sZTsuu4o9/7
Ry96o8CfAgMBAAECggEAAgj+cT8vO1fI2GMeA2HqpKl+xSEviRJZXuE1OE+X97rn
v9Upr3IlWTNXR43Fe1W47EP7aLBsEw+9+QZK5tWjQnwkKv6ekAQ2p8vV16ye7X5s
PsNP6cBgqKQ1CuukAstNzzj802foG5UGbzvEd2Ul6tNJWGsD8hP7zK66kKYe9fpq
4WHyGTomHoJSag+y8hKf84iejj3jG9ciemNR6dkgBbRmsznD0gEIQprlWQeMnt6j
BJwM6jrrIKn+GJiXi/FBp0XR2x/P19Soy+CkCITOcl7o4dsbLOqQvW29mGTLPUc1
geu3A16ZnpfqqhbtPR/gcLY3k6XsHJi04nJTjhdYUQKBgQC7w9ZmMmBn8VVfwp08
hkowaR3Gb2LL6IE8hsT2nTgi+n6rN0Xj7ZOrEFNqhx4h5onlg400sefd1G3nztWB
wrtfzA2ZfyI1kPRFy1ZW3yN+BQwGpwjudYlaeuLuBgCwCR5H+NmXxKMx0jwv4RKm
fTdp/8h7hW4PDBy+uM+DsUMFWQKBgQC33nDLBv2F9GSm+Hs50DRBB59bE+r+BFdF
t6/dFhX8RKLHdEg/Hs73EimmMqgUKis7VJweJJi949UHQJdUnNSzuM9Mp+jZYm10
njuj3HVb+WPRtA+YTmNkIxukmjc4v3PmtP/Ae40JqYfVRYApGu7SHnN4qBbZbvgf
JjLRNh6etwKBgBgeJZHm8p8nTpIIS24Uyb7CIcL1V7ldWgxOO0p6E1Xa2x5e8Sk/
wPH+HNjYFjTAigHjDeYw29mQibV2ydHrE2pQqYaH3/sFbXrxjVuHOeXb/Bl2px0K
F+R5WGC+gKQb57nS6xAlf9jMalK0FFMyTkXdRwEmuGZSZfbRgkYmJLexAoGAUOHD
4juv+GYahKyXoEXrRpPw0KLBY35LWbrE3M9jWnZi2LRZN5L43gyaT6bG8x/dpprA
li3pFtcLFcafCzR2CJ0Ka6ENN9spZPxaJenLomrhMxUvKwOIizs6ZL0F/6uQc3M5
cdWnpBF0VCffibV0Su/kQbZHXtyGv0URY6CX9Z8CgYAhH/8sU2C0/T3uQPS1h/90
NUwCxtw5IzKURqF+xZLfoqb4oH6g/cN+BhfDB3RFDlsVmVOz/lIEZ6SWJEnvDgOb
7R1uX0RktHhDXkpMPEgUybAEnKrc2P/29WIAk96aY8hKWidawDK83HEtUUsjBs4j
XPHZTeW0ePTUIEsnNLWqzQ==
-----END PRIVATE KEY-----"""


def _der(pem, publica=False):
	llave = serialization.load_pem_private_key(pem.encode(), password=None)
	if publica:
		return llave.public_key().public_bytes(
			serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
		)
	return llave.private_bytes(
		serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
	)


def llave_privada(pem=LLAVE):
	return serialization.load_pem_private_key(pem.encode(), password=None)


def certificado(
	nit=NIT,
	contrasena=CONTRASENA,
	inicio=INICIO,
	fin=FIN,
	activo="true",
	baja="",
	privada=LLAVE,
	publica=LLAVE,
	raiz="CertificadoMH",
	extra="",
):
	"""Bytes del archivo .crt, como lo entrega el MH (sin declaración XML, fechas con decimales)."""

	def b64(datos):
		return base64.b64encode(datos).decode()

	return (
		f"{extra}<{raiz}><_id>abc</_id><nit>{nit}</nit>"
		f"<publicKey><keyType>PUBLIC</keyType><algorithm>RSA</algorithm><format>X.509</format>"
		f"<encodied>{b64(_der(publica, publica=True))}</encodied><clave>{'0' * 128}</clave></publicKey>"
		f"<privateKey><keyType>PRIVATE</keyType><algorithm>RSA</algorithm><format>PKCS#8</format>"
		f"<encodied>{b64(_der(privada))}</encodied><clave>{hashlib.sha512(contrasena.encode()).hexdigest()}</clave>"
		f"</privateKey><activo>{activo}</activo><verificado>true</verificado>"
		f"<certificado><basicEstructure><validity><notBefore>{inicio}.22</notBefore><notAfter>{fin}.22</notAfter>"
		f"</validity></basicEstructure></certificado><fechaDebaja>{baja}</fechaDebaja></{raiz}>"
	).encode()
