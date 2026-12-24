"""«Conciliación» (ESP-017): los documentos de ERPNext cuyo DTE falta, fue rechazado o no coincide, y las cifras del período."""

from erpnext_dte_sv import conciliacion
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.reglas import conciliacion as reglas
from erpnext_dte_sv.reglas import panel


def _columna(campo, etiqueta, tipo="Data", ancho=150, **resto):
	return {"fieldname": campo, "label": etiqueta, "fieldtype": tipo, "width": ancho, **resto}


COLUMNAS = [
	_columna("situacion", "Situación", ancho=125),
	_columna("documento", "Documento", "Dynamic Link", 200, options="doctype"),
	_columna("contraparte", "Cliente o proveedor", ancho=165),
	_columna("total", "Total", "Currency", 95, options="USD"),
	_columna("motivo", "Motivo", ancho=205),
	_columna("fecha", "Fecha", "Date", 110, hidden=1),
	_columna("fecha_dte", "DTE de otra fecha", "Date", 140, hidden=1),
	_columna("clase", "Tipo de documento", ancho=170, hidden=1),
	_columna("tipo_dte", "Tipo de DTE", ancho=220, hidden=1),
	_columna("dte", "DTE", "Link", 290, options="DTE", hidden=1),
	_columna("validado_por", "Validado por", "Link", 200, options="User", hidden=1),
]
ACCION = _columna("accion", "Acción", ancho=115)  # siempre al final: no se quita ni se mueve


def execute(filters=None):
	filters = filters or {}
	if not all(filters.get(campo) for campo in ("empresa", "desde", "hasta")):
		return [], []
	periodo = Periodo(filters)
	filas, saldos = conciliacion.conciliar(periodo, filters.get("documento"))
	cifras = [
		{"label": etiqueta, "value": cuantos, "datatype": "Int", "indicator": color}
		for etiqueta, cuantos, color in reglas.cifras([f["situacion"] for f in filas], saldos)
	]
	mostrar = bool(filters.get("sin_dte"))
	visibles = [f for f in filas if reglas.se_muestra(f["situacion"], tambien_sin_dte=mostrar)]
	avisos = [a for a in (panel.letrero(periodo.ambiente), panel.msg_filas(len(visibles))) if a]
	elegidas = [c for c in (filters.get("columnas") or "").split(",") if c]
	return (
		[*panel.elegir(COLUMNAS, elegidas), ACCION],
		[
			{**f, "situacion": f["situacion"].texto, "color": f["situacion"].color}
			for f in visibles[: panel.MAX_FILAS]
		],
		"<br>".join(avisos) or None,
		None,
		cifras,
	)
