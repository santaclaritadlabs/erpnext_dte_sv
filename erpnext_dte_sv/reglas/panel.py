"""Los límites de las consultas de «Administración DTE» (ESP-017) y sus mensajes."""

from erpnext_dte_sv.reglas import plazos
from erpnext_dte_sv.reglas.configuracion import PRUEBAS

MAX_MESES = 12
RANGO = f"DTE-PANEL-02: Elige un rango de {MAX_MESES} meses como máximo."
EN_PRUEBAS = "Ambiente de pruebas: sin validez tributaria"
AL_REVES = "La fecha «Hasta» es anterior a la fecha «Desde»."


def error_de_rango(desde, hasta):
	if hasta < desde:
		return AL_REVES
	return RANGO if hasta >= plazos.mas_meses(desde, MAX_MESES) else None


def letrero(ambiente):
	"""Lo que dice un reporte con DTE de Pruebas, para que nadie los tome por los de verdad."""
	return EN_PRUEBAS if ambiente == PRUEBAS else None
