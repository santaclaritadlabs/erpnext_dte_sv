"""«Resumen del período» (ESP-017): cuánto suman los DTE con sello, agrupados como los libros de IVA, y cuántos hay por tipo y
estado."""

from erpnext_dte_sv import resumen_periodo
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.reglas import montos, panel
from erpnext_dte_sv.reglas.estados import ESTADOS

CANTIDADES = "Cantidades"
ANCHOS = {"documento": 300, "cantidad": 85}
# Nombre de cada monto. Los del valor sin IVA van ocultos, para quien los exporte.
MONTOS = (
	("valor", "Valor sin IVA"),
	("monto_gravado", "Gravado"),
	("monto_exento", "Exento"),
	("monto_no_sujeto", "No sujeto"),
	("monto_exportacion", "Exportación"),
	("monto_otro", "Otro valor"),
	("monto_iva", "IVA"),
	("total", "Total"),
	("monto_turismo", "Turismo"),
	("monto_cargos", "Propina y otros cargos"),
	("monto_iva_percibido", "IVA percibido"),
	("monto_iva_retenido", "IVA retenido"),
	("monto_renta_retenida", "Renta retenida"),
)


def execute(filters=None):
	filters = filters or {}
	if not all(filters.get(campo) for campo in ("empresa", "desde", "hasta")):
		return [], []
	periodo = Periodo(filters)
	letrero = panel.letrero(periodo.ambiente)
	if filters.get("vista") == CANTIDADES:
		filas = resumen_periodo.cantidades(periodo)
		return _columnas_de_cantidades(filas), filas, letrero
	filas, cifras = resumen_periodo.con_sello(periodo)
	cifras = [{"label": e, "value": v, "datatype": "Currency", "currency": "USD"} for e, v in cifras]
	return _columnas_de_montos(filas), filas, letrero, None, cifras


def _columna(campo, etiqueta, tipo, ancho=125, **resto):
	return {"fieldname": campo, "label": etiqueta, "fieldtype": tipo, "width": ancho, **resto}


def _columnas_de_montos(filas):
	def oculta(campo):
		return campo in montos.VALORES or (campo in montos.APARTE and not any(f.get(campo) for f in filas))

	return [
		_columna("documento", "Documentos", "Data", ANCHOS["documento"]),
		_columna("cantidad", "Cantidad", "Int", ANCHOS["cantidad"]),
		*(_columna(c, e, "Currency", options="USD", hidden=int(oculta(c))) for c, e in MONTOS),
	]


def _columnas_de_cantidades(filas):
	return [
		_columna("documento", "Documentos", "Data", ANCHOS["documento"]),
		*(_columna(estado, estado, "Int") for estado in ESTADOS if any(estado in f for f in filas)),
		_columna("total", "Total", "Int"),
	]
