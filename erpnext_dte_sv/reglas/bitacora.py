"""Cadena de hash de la bitácora (RNF-052): cada línea lleva el SHA-256 de su contenido más el de la anterior."""

import hashlib
import json

CEROS = "0" * 64
CAMPOS = ("cadena", "numero", "fecha", "usuario", "empresa", "dte", "tipo", "resultado", "detalle")
SECRETOS = ("contrasena", "password", "token", "certificado", "secreto", "authorization", "clave", "llave_privada")


def canonico(linea):
	"""JSON canónico: los campos de la línea, claves ordenadas, UTF-8."""
	return json.dumps({c: linea.get(c) for c in CAMPOS}, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
		default=str).encode()


def calcular(linea, anterior):
	return hashlib.sha256(canonico(linea) + (anterior or CEROS).encode()).hexdigest()


def encadenar(lineas, numero, anterior):
	"""Pone número, hash anterior y hash a las líneas nuevas, en orden. Devuelve el último hash."""
	for linea in lineas:
		numero += 1
		linea["numero"] = numero
		linea["hash_anterior"] = anterior
		linea["hash"] = anterior = calcular(linea, anterior)
	return numero, anterior


def primera_rota(lineas, numero=0, anterior=CEROS):
	"""lineas en orden de número, desde la siguiente a (numero, anterior). Número de la primera línea cambiada,
	borrada o fuera de orden; None si la cadena está bien."""
	for linea in lineas:
		numero += 1
		if linea["numero"] != numero or linea["hash_anterior"] != anterior or calcular(linea, anterior) != linea["hash"]:
			return numero
		anterior = linea["hash"]
	return None


def sin_secretos(detalle):
	"""Un cambio de credencial se anota como «cambiada», nunca con su valor (RNF-050)."""
	if isinstance(detalle, dict):
		return {k: ("cambiada" if any(s in k.lower() for s in SECRETOS) else sin_secretos(v)) for k, v in detalle.items()}
	if isinstance(detalle, list):
		return [sin_secretos(v) for v in detalle]
	return detalle


def cambios(antes, despues, ocultos=()):
	"""{campo: [anterior, nuevo]} de los campos que cambiaron, sin los que escribe el conector."""
	claves = sorted(set(antes) | set(despues))
	return {
		k: [antes.get(k), despues.get(k)] for k in claves
		if k not in ocultos and (antes.get(k) or None) != (despues.get(k) or None)
	}


def roles_cambiados(antes, despues, vigilados):
	"""(asignados, retirados) de los roles vigilados."""
	antes, despues = set(antes) & set(vigilados), set(despues) & set(vigilados)
	return sorted(despues - antes), sorted(antes - despues)
