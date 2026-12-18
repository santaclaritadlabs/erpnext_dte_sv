"""Formatos de NIT, DUI, NRC y de los códigos que asigna el MH."""

import re

MSG_NIT = "El NIT lleva 14 números (o los 9 de tu DUI), por ejemplo 0614-010190-101-1."
MSG_DUI = "El DUI lleva 9 números, por ejemplo 01234567-8."
MSG_NRC = "El NRC lleva solo números y un guion opcional, por ejemplo 123456-7."
MSG_ESTABLECIMIENTO = "El código del MH es una letra (M, S, B o P) y tres números, por ejemplo M001."
MSG_PUNTO_VENTA = "El código del MH para el punto de venta es P y tres números, por ejemplo P001."
MSG_OTRO_DOCUMENTO = "El número de documento admite hasta 20 caracteres."

TIPO_NIT = "36"
TIPO_DUI = "13"


def solo_digitos(valor):
	return re.sub(r"\D", "", valor or "")


def _digitos_con_guiones(valor, cantidades):
	return bool(re.fullmatch(r"\d+(-\d+)*", valor)) and len(solo_digitos(valor)) in cantidades


def error_nit(valor):
	return None if _digitos_con_guiones(valor, (14, 9)) else MSG_NIT


def error_dui(valor):
	return None if _digitos_con_guiones(valor, (9,)) else MSG_DUI


def error_nrc(valor):
	"""El NRC no es obligatorio al guardar: vacío no es error."""
	if not valor:
		return None
	ok = re.fullmatch(r"\d+(-\d)?", valor) and 2 <= len(solo_digitos(valor)) <= 8
	return None if ok else MSG_NRC


def error_documento_identificacion(tipo, valor):
	if not tipo or not valor:
		return None
	if tipo == TIPO_NIT:
		return error_nit(valor)
	if tipo == TIPO_DUI:
		return error_dui(valor)
	return None if len(valor) <= 20 else MSG_OTRO_DOCUMENTO


def error_nit_de_emisor(nit, tiene_emisor):
	"""El formato del NIT de la empresa se exige cuando la empresa tiene Emisor DTE."""
	return error_nit(nit) if nit and tiene_emisor else None


def tipo_documento_propuesto(tipo_cliente):
	return TIPO_NIT if tipo_cliente == "Company" else TIPO_DUI


def error_codigo_establecimiento(valor):
	return None if re.fullmatch(r"[MSBP]\d{3}", valor) else MSG_ESTABLECIMIENTO


def error_codigo_punto_venta(valor):
	return None if re.fullmatch(r"P\d{3}", valor) else MSG_PUNTO_VENTA
