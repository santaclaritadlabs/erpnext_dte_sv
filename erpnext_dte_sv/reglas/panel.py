"""Los límites de las consultas de «Administración DTE» (ESP-017) y sus mensajes."""

from itertools import pairwise

from erpnext_dte_sv.reglas import plazos
from erpnext_dte_sv.reglas.configuracion import PRUEBAS

MAX_MESES = 12
MAX_FILAS = 10_000
RANGO = f"DTE-PANEL-02: Elige un rango de {MAX_MESES} meses como máximo."
EN_PRUEBAS = "Ambiente de pruebas: sin validez tributaria"
AL_REVES = "La fecha «Hasta» es anterior a la fecha «Desde»."

BARRA = "Administración DTE"
TITULO = "Section Break"
# La fila que la abre desde los menús de ERPNext, y la opción de cada menú tras la que va.
ENTRADA = {
	"type": "Link",
	"link_type": "Page",
	"link_to": "inicio-dte",
	"label": BARRA,
	"icon": "stamp",
	"child": 0,
}
MENUS = {
	"Setup": "Home",
	"Accounts": "Purchase Invoice",
	"Selling": "Sales Invoice",
	"Buying": "Purchase Invoice",
}


def error_de_rango(desde, hasta):
	if hasta < desde:
		return AL_REVES
	return RANGO if hasta >= plazos.mas_meses(desde, MAX_MESES) else None


def letrero(ambiente):
	"""Lo que dice un reporte con DTE de Pruebas, para que nadie los tome por los de verdad."""
	return EN_PRUEBAS if ambiente == PRUEBAS else None


def msg_filas(total):
	"""DTE-PANEL-01, o None si se muestran todas."""
	if total <= MAX_FILAS:
		return None
	return (
		f"DTE-PANEL-01: Hay {total:,} filas y se muestran las primeras {MAX_FILAS:,}. Elige un período más corto. Los totales sí "
		f"cuentan las {total:,}."
	)


def elegir(columnas, elegidas):
	"""Las columnas de un reporte en el orden que eligió la persona; las demás quedan ocultas, al final, para que las pueda agregar.
	Una que ya no existe se ignora. elegidas: sus nombres; vacío si no ha elegido."""
	por_nombre = {c["fieldname"]: c for c in columnas}
	visibles = [por_nombre.pop(nombre) for nombre in dict.fromkeys(elegidas) if nombre in por_nombre]
	if not visibles:
		return [dict(c) for c in columnas]
	return [{**c, "hidden": 0} for c in visibles] + [{**c, "hidden": 1} for c in por_nombre.values()]


def con_entrada(menu, opciones):
	"""Las opciones de un menú de ERPNext con la fila «Administración DTE»; al final, si la persona no ve la opción tras la que va."""
	lugar = next((n for n, o in enumerate(opciones, 1) if o.get("link_to") == MENUS[menu]), len(opciones))
	return [*opciones[:lugar], dict(ENTRADA), *opciones[lugar:]]


def sin_titulos_vacios(opciones):
	"""Las opciones sin el título de un grupo cuyas listas la persona no puede abrir."""
	return [
		opcion
		for opcion, sigue in pairwise([*opciones, {"type": TITULO}])
		if not opcion.get("type") == sigue.get("type") == TITULO
	]
