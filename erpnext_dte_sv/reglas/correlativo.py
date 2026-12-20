"""Ejercicio, alcance y límite del correlativo, y formato del número de control."""

import datetime
from zoneinfo import ZoneInfo

from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO

ZONA_SV = ZoneInfo("America/El_Salvador")
LIMITE = 999_999_999_999_999
MSG_LIMITE = (
	"El correlativo DTE de {serie} llegó a su límite (999 999 999 999 999). No se puede asignar otro número."
)


def ejercicio(fecha_emision):
	"""El ejercicio fiscal es el año calendario de la fecha de emisión, en hora de El Salvador."""
	if isinstance(fecha_emision, datetime.datetime) and fecha_emision.tzinfo:
		fecha_emision = fecha_emision.astimezone(ZONA_SV)
	return fecha_emision.year


def establecimiento_de_la_serie(numeracion, establecimiento):
	"""Con numeración para toda la empresa, la serie no lleva establecimiento."""
	return "" if numeracion == CENTRALIZADO else establecimiento


def error_alcance(numeracion, establecimiento):
	if numeracion == CENTRALIZADO and establecimiento:
		return "La empresa numera sus DTE con una sola serie: deja vacío el establecimiento."
	if numeracion != CENTRALIZADO and not establecimiento:
		return "La empresa numera sus DTE por establecimiento: elige el establecimiento."
	return None


def error_punto_de_partida(ultimo_numero):
	if 0 <= ultimo_numero < LIMITE:
		return None
	return "El último número usado debe estar entre 0 y 999 999 999 999 998."


def error_correlativo_existente(serie, existe):
	if not existe:
		return None
	return (
		f"El correlativo {serie} ya existe. El punto de partida solo se fija antes de que el conector lo use."
	)


def dentro_del_limite(numero):
	return numero <= LIMITE


def numero_de_control(tipo, establecimiento, punto_de_venta, numero):
	return f"DTE-{tipo}-{establecimiento}{punto_de_venta}-{numero:015d}"


def nombre_tras_renombrar(nombre, anterior, nuevo):
	"""La serie centralizada se llama «<empresa>-<ejercicio>»."""
	return nuevo + nombre[len(anterior) :] if nombre.startswith(f"{anterior}-") else nombre


def error_correccion(en_uso):
	if not en_uso:
		return None
	return "Este correlativo ya asignó números: su punto de partida ya no se corrige."
