"""Reglas del cliente (Customer): dónde está y documentos repetidos (ESP-010)."""

import re

from erpnext_dte_sv.reglas.formatos import NOMBRES, solo_digitos

EL_SALVADOR = "El Salvador"


def esta_en_el_salvador(pais):
	"""Si un cliente o un proveedor vive o tiene su negocio en El Salvador, por el país de su dirección principal. Sin
	dirección se toma que sí."""
	return not pais or pais == EL_SALVADOR


def documento_comparable(tipo, numero):
	"""El número como se compara: solo dígitos en NIT y DUI (o sin tipo, si solo lleva números y guiones); en los demás
	documentos, el texto sin espacios y en mayúsculas."""
	texto = "".join((numero or "").split()).upper()
	if tipo in NOMBRES or (not tipo and re.fullmatch(r"[\d-]+", texto)):
		return solo_digitos(texto)
	return texto


def aviso_duplicado(tipo, numero, otros):
	"""DTE-CLIENTE-01, o None si nadie más usa el documento. otros: [(cliente, deshabilitado)]."""
	if not otros:
		return None
	nombres = [f"{cliente} (deshabilitado)" if deshabilitado else cliente for cliente, deshabilitado in otros]
	if len(nombres) == 1:
		tienen, registros = f"tiene el cliente {nombres[0]}", "dos"
	else:
		tienen, registros = f"tienen los clientes {', '.join(nombres[:-1])} y {nombres[-1]}", "varios"
	return (
		f"DTE-CLIENTE-01: El {NOMBRES.get(tipo, 'número de documento')} {numero} ya lo {tienen}. Revisa si es el mismo "
		f"cliente antes de facturarle con {registros} registros."
	)


ASUNTO_REVISAR_RETENCION = "Revisa los clientes que retienen el 1 % de IVA"


def aviso_revisar_retencion(nombres):
	"""Al actualizar: los clientes con la casilla anterior quedaron como gran contribuyente."""
	return (
		"El cliente ahora tiene dos casillas: «Gran contribuyente» y «Agente de retención designado por el MH». Estos "
		"clientes tenían marcada «Agente de retención de IVA (1 %)» y quedaron como gran contribuyente. Si alguno es un "
		"agente designado por el MH, como una alcaldía, un ministerio o una institución autónoma, cambia sus casillas: "
		f"{', '.join(nombres)}."
	)
