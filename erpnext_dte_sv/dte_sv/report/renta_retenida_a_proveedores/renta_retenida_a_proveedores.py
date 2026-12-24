"""«Renta retenida a proveedores» (ESP-016): el detalle del mes o del año, y el resumen por fila del F14 para copiarlo."""

import calendar
import datetime

import erpnext
from frappe.utils import cint

from erpnext_dte_sv import renta_informe
from erpnext_dte_sv.reglas import renta

MONEDA = "Company:company:default_currency"
DETALLE = (
	("fecha", "Fecha", "Date", None, 100),
	("proveedor", "Proveedor", "Link", "Supplier", 140),
	("nombre", "Nombre", "Data", None, 180),
	("identificacion", "Identificación", "Data", None, 140),
	("pais", "País", "Data", None, 110),
	("tipo_de_renta", "Tipo de renta", "Data", None, 200),
	("grupo", "Grupo", "Data", None, 170),
	("articulo", "Base legal", "Data", None, 160),
	("base", "Monto sujeto", "Currency", MONEDA, 120),
	("tasa", "Tasa", "Percent", None, 70),
	("renta", "Renta retenida", "Currency", MONEDA, 120),
	("donde", "Fila del F14", "Data", None, 210),
	("constancia", "Constancia", "Link", "Constancia de retencion de renta", 160),
	("documento_tipo", "Tipo de documento", "Data", None, 130),
	("documento", "Documento", "Dynamic Link", "documento_tipo", 170),
	("cancelada", "Cancelada el", "Date", None, 110),
)
RESUMEN = (
	("fila", "Fila del F14", "Data", None, 210),
	("concepto", "Concepto", "Data", None, 480),
	("proveedores", "Proveedores", "Int", None, 100),
	("base", "Monto sujeto", "Currency", MONEDA, 130),
	("renta", "Impuesto retenido", "Currency", MONEDA, 130),
	("casillas", "Casillas", "Data", None, 130),
)


def execute(filters=None):
	filters = filters or {}
	desde, hasta = periodo(cint(filters.get("ano")), cint(filters.get("mes")))
	filas = renta_informe.retenciones(filters["company"], desde, hasta)
	total = sum(f["renta"] for f in filas if f["aparte"] != renta.CANCELADAS)
	if filters.get("vista") == "Detalle":
		for f in filas:
			f["donde"] = f["aparte"] or str(f["fila"] or renta.SIN_FILA)
		columnas, datos = DETALLE, filas
	else:
		columnas, datos = RESUMEN, renta.resumen_del_f14(filas)
	for fila in datos:
		fila["company"] = filters["company"]  # de aquí sale la moneda de los montos
	return (
		[
			{"fieldname": campo, "label": etiqueta, "fieldtype": tipo, "options": opciones, "width": ancho}
			for campo, etiqueta, tipo, opciones, ancho in columnas
		],
		datos,
		None,
		None,
		_comparacion(
			total,
			renta_informe.movimiento(filters["company"], desde, hasta),
			erpnext.get_company_currency(filters["company"]),
		),
	)


def periodo(ano, mes):
	"""El mes, o el año completo si mes es 0."""
	ultimo = mes or 12
	return (
		datetime.date(ano, mes or 1, 1),
		datetime.date(ano, ultimo, calendar.monthrange(ano, ultimo)[1]),
	)


def _comparacion(total, movimiento, moneda):
	diferencia = total - movimiento
	monto = {"datatype": "Currency", "currency": moneda}
	return [
		{"label": "Renta del informe", "value": total, **monto},
		{"label": "Compras y pagos en la cuenta contable", "value": movimiento, **monto},
		{
			"label": "Diferencia",
			"value": diferencia,
			**monto,
			"indicator": "Red" if diferencia else "Green",
		},
	]
