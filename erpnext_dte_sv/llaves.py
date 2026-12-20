"""Los cuatro servicios de llaves (RNF-058): solo cifran y descifran la llave de datos.

Cada función recibe cfg, los datos del servicio del Emisor DTE ya en claro, y lanza LlaveNoDisponible
(DTE-LLAVE-03) con el error del servicio si algo falla. Las bibliotecas se importan solo al usarse.
"""

import base64
import json
import os
import tempfile
from email.utils import formatdate

import requests

from erpnext_dte_sv.reglas import oracle
from erpnext_dte_sv.reglas.proteccion import (
	AWS,
	GOOGLE,
	LLAVE_03,
	OPENBAO,
	ORACLE,
	LlaveNoDisponible,
	msg_llave_03,
)

ESPERA = 10  # segundos


def cifrar(servicio, cfg, empresa, llave_de_datos):
	"""Devuelve el texto cifrado por el servicio, para guardarlo en el Emisor DTE."""
	return _usar(servicio, cfg, empresa, "cifrar", llave_de_datos)


def descifrar(servicio, cfg, empresa, cifrada):
	return _usar(servicio, cfg, empresa, "descifrar", cifrada)


def _usar(servicio, cfg, empresa, operacion, valor):
	try:
		return {AWS: _aws, GOOGLE: _google, ORACLE: _oracle, OPENBAO: _openbao}[servicio](
			cfg, operacion, valor
		)
	except Exception as e:  # cualquier falla del servicio detiene la firma igual: DTE-LLAVE-03
		raise LlaveNoDisponible(LLAVE_03, msg_llave_03(servicio, empresa, _error(e)))


def _error(e):
	respuesta = getattr(e, "response", None)
	if isinstance(respuesta, dict):  # botocore
		return respuesta.get("Error", {}).get("Code") or str(e)
	return str(e) or type(e).__name__


class ErrorDelServicio(Exception):
	pass


def _json(r, *ruta):
	try:
		cuerpo = r.json()
	except ValueError:
		cuerpo = {}
	if not r.ok:
		error = cuerpo.get("error") if isinstance(cuerpo, dict) else None
		detalle = (
			(
				(error.get("status") if isinstance(error, dict) else None)  # Google
				or cuerpo.get("code")  # Oracle
				or "; ".join(cuerpo.get("errors") or [])  # OpenBao
				or f"HTTP {r.status_code}"
			)
			if isinstance(cuerpo, dict)
			else f"HTTP {r.status_code}"
		)
		raise ErrorDelServicio(detalle)
	for clave in ruta:
		cuerpo = cuerpo[clave]
	return cuerpo


def _aws(cfg, operacion, valor):
	import boto3
	from botocore.config import Config

	kw = {
		"region_name": cfg["aws_region"],
		"config": Config(connect_timeout=ESPERA, read_timeout=ESPERA, retries={"max_attempts": 1}),
	}
	if cfg.get("aws_id_llave_acceso"):
		kw |= {
			"aws_access_key_id": cfg["aws_id_llave_acceso"],
			"aws_secret_access_key": cfg.get("aws_clave_secreta"),
		}
	kms = boto3.client("kms", **kw)
	if operacion == "cifrar":
		return base64.b64encode(
			kms.encrypt(KeyId=cfg["aws_llave"], Plaintext=valor)["CiphertextBlob"]
		).decode()
	return kms.decrypt(KeyId=cfg["aws_llave"], CiphertextBlob=base64.b64decode(valor))["Plaintext"]


def _google(cfg, operacion, valor):
	import google.auth
	from google.auth.transport.requests import Request
	from google.oauth2 import service_account

	alcance = ["https://www.googleapis.com/auth/cloudkms"]
	if cfg.get("google_cuenta_servicio"):
		cred = service_account.Credentials.from_service_account_info(
			json.loads(cfg["google_cuenta_servicio"]), scopes=alcance
		)
	else:
		cred = google.auth.default(scopes=alcance)[0]
	pedir = Request()
	cred.refresh(lambda *a, **k: pedir(*a, **{**k, "timeout": ESPERA}))  # la biblioteca espera 120 s
	accion, clave, respuesta = (
		("encrypt", "plaintext", "ciphertext")
		if operacion == "cifrar"
		else ("decrypt", "ciphertext", "plaintext")
	)
	r = requests.post(
		f"https://cloudkms.googleapis.com/v1/{cfg['google_llave']}:{accion}",
		json={clave: valor if operacion == "descifrar" else base64.b64encode(valor).decode()},
		headers={"Authorization": f"Bearer {cred.token}"},
		timeout=ESPERA,
	)
	resultado = _json(r, respuesta)
	return resultado if operacion == "cifrar" else base64.b64decode(resultado)


def _oracle(cfg, operacion, valor):
	accion, clave, respuesta = (
		("encrypt", "plaintext", "ciphertext")
		if operacion == "cifrar"
		else ("decrypt", "ciphertext", "plaintext")
	)
	url = f"{cfg['oracle_direccion'].rstrip('/')}/20180608/{accion}"
	cuerpo = json.dumps(
		{
			"keyId": cfg["oracle_llave"],
			clave: valor if operacion == "descifrar" else base64.b64encode(valor).decode(),
		}
	).encode()
	encabezados = oracle.encabezados(
		"POST",
		url,
		formatdate(usegmt=True),
		cuerpo,
		cfg["oracle_tenancy"],
		cfg["oracle_usuario"],
		cfg["oracle_huella"],
		cfg["oracle_llave_privada"],
	)
	resultado = _json(requests.post(url, data=cuerpo, headers=encabezados, timeout=ESPERA), respuesta)
	return resultado if operacion == "cifrar" else base64.b64decode(resultado)


def _openbao(cfg, operacion, valor):
	"""AppRole: un inicio de sesión por uso; el token se descarta al terminar."""
	base = cfg["openbao_direccion"].rstrip("/")
	ca = None
	try:
		if cfg.get("openbao_ca"):
			with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
				f.write(cfg["openbao_ca"])
			ca = f.name
		verificar = ca or True
		token = _json(
			requests.post(
				f"{base}/v1/auth/approle/login",
				json={"role_id": cfg["openbao_role_id"], "secret_id": cfg["openbao_secret_id"]},
				verify=verificar,
				timeout=ESPERA,
			),
			"auth",
			"client_token",
		)
		accion, clave, respuesta = (
			("encrypt", "plaintext", "ciphertext")
			if operacion == "cifrar"
			else ("decrypt", "ciphertext", "plaintext")
		)
		resultado = _json(
			requests.post(
				f"{base}/v1/transit/{accion}/{cfg['openbao_llave']}",
				json={clave: valor if operacion == "descifrar" else base64.b64encode(valor).decode()},
				headers={"X-Vault-Token": token},
				verify=verificar,
				timeout=ESPERA,
			),
			"data",
			respuesta,
		)
		return resultado if operacion == "cifrar" else base64.b64decode(resultado)
	finally:
		if ca:
			os.unlink(ca)
