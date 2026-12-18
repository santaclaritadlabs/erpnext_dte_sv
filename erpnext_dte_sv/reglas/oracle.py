"""Firma de peticiones de la API de Oracle Cloud (firma HTTP con RSA-SHA256), sin el SDK oci."""

import base64
import hashlib
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

ENCABEZADOS_GET = ("date", "(request-target)", "host")
ENCABEZADOS_POST = (*ENCABEZADOS_GET, "content-length", "content-type", "x-content-sha256")


def encabezados(metodo, url, fecha, cuerpo, tenancy, usuario, huella, llave_pem):
	"""Encabezados de una petición firmada. fecha: texto RFC 7231, p. ej. «Thu, 05 Jan 2014 21:31:40 GMT»."""
	partes = urlsplit(url)
	ruta = partes.path + (f"?{partes.query}" if partes.query else "")
	valores = {"date": fecha, "(request-target)": f"{metodo.lower()} {ruta}", "host": partes.netloc}
	nombres = ENCABEZADOS_GET
	if metodo.upper() == "POST":
		nombres = ENCABEZADOS_POST
		valores |= {
			"content-length": str(len(cuerpo)),
			"content-type": "application/json",
			"x-content-sha256": base64.b64encode(hashlib.sha256(cuerpo).digest()).decode(),
		}
	texto = "\n".join(f"{n}: {valores[n]}" for n in nombres).encode()
	llave = serialization.load_pem_private_key(llave_pem.encode(), password=None)
	firma = base64.b64encode(llave.sign(texto, padding.PKCS1v15(), hashes.SHA256())).decode()
	autorizacion = (
		f'Signature version="1",headers="{" ".join(nombres)}",keyId="{tenancy}/{usuario}/{huella}",'
		f'algorithm="rsa-sha256",signature="{firma}"'
	)
	return {k: v for k, v in valores.items() if k != "(request-target)"} | {"authorization": autorizacion}
