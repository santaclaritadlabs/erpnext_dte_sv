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
NOMBRES = {TIPO_NIT: "NIT", TIPO_DUI: "DUI"}
DE_EXTRANJERO = ("02", "03", "37")  # CAT-022: carné de residente, pasaporte y otro
PERSONA_JURIDICA, PERSONA_NATURAL = "Company", "Individual"  # los valores de ERPNext


def solo_digitos(valor):
	return re.sub("[^0-9]", "", valor or "")


def _digitos_con_guiones(valor, cantidades):
	return bool(re.fullmatch("[0-9]+(-[0-9]+)*", valor)) and len(solo_digitos(valor)) in cantidades


def error_nit(valor):
	return None if _digitos_con_guiones(valor, (14, 9)) else MSG_NIT


def error_dui(valor):
	return None if _digitos_con_guiones(valor, (9,)) else MSG_DUI


def error_nrc(valor):
	"""El NRC no es obligatorio al guardar: vacío no es error."""
	if not valor:
		return None
	ok = re.fullmatch("[0-9]+(-[0-9])?", valor) and 2 <= len(solo_digitos(valor)) <= 8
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


QUIEN = {"Customer": "cliente", "Supplier": "proveedor"}


def error_tipo_de_persona(doctype, tipo_de_persona):
	"""Sale antes que el error de Frappe, que nombra los valores en inglés."""
	if tipo_de_persona in (None, "", PERSONA_JURIDICA, PERSONA_NATURAL):
		return None
	return f"El tipo de {QUIEN[doctype]} debe ser Persona natural o Persona jurídica."


def tras_un_cambio(actual, *, guardado, propuesto_antes, propuesto):
	"""El valor de un campo que el conector propone, cuando cambia el dato del que depende la propuesta: el propuesto nuevo
	si el campo seguía como se propuso; el actual si lo eligió una persona."""
	return propuesto if actual == guardado == propuesto_antes else actual


def tipo_de_documento(tipo_de_persona, nrc, *, en_el_salvador):
	"""El tipo de documento que el MH espera de una persona (NCT Anexo II, campo 38), para proponerlo: NIT si es jurídica o
	tiene NRC, DUI si es natural y no lo tiene. None si su dirección está fuera del país: lo elige quien la registra."""
	if not en_el_salvador:
		return None
	return TIPO_NIT if tipo_de_persona == PERSONA_JURIDICA or nrc else TIPO_DUI


def aviso_tipo_de_documento(p):
	"""Advertencia, sin código porque no detiene nada, si el tipo elegido no es el que el MH espera; None si está bien.
	p: nombre, tipo_de_persona, nrc, en_el_salvador, tipo. Una persona natural puede ser extranjera, y ERPNext no guarda la
	nacionalidad: con carné de residente, pasaporte u otro documento nunca hay advertencia."""
	esperado = tipo_de_documento(p["tipo_de_persona"], p["nrc"], en_el_salvador=p["en_el_salvador"])
	juridica = p["tipo_de_persona"] == PERSONA_JURIDICA
	if not p["tipo"] or esperado in (None, p["tipo"]) or (not juridica and p["tipo"] in DE_EXTRANJERO):
		return None
	es = "jurídica" if juridica else f"natural {'con' if p['nrc'] else 'sin'} NRC"
	return (
		f"{p['nombre']} es persona {es}: el MH espera {NOMBRES[esperado]}, no {NOMBRES.get(p['tipo'], 'otro documento')} "
		"(Normativa, Anexo II, campo 38). Puede guardar igual."
	)


def error_codigo_establecimiento(valor):
	return None if re.fullmatch("[MSBP][0-9]{3}", valor) else MSG_ESTABLECIMIENTO


def error_codigo_punto_venta(valor):
	return None if re.fullmatch("P[0-9]{3}", valor) else MSG_PUNTO_VENTA
