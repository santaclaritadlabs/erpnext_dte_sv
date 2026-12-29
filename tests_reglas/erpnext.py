"""Lo que cobra ERPNext por una venta, calculado sin el código que se prueba."""

from decimal import ROUND_HALF_EVEN
from decimal import Decimal as D

from erpnext_dte_sv.reglas.documento import DOS, OCHO


def al_par(monto):
	"""El redondeo de un sitio nuevo de Frappe («Banker's Rounding»): 4.625 da 4.62."""
	return monto.quantize(DOS, ROUND_HALF_EVEN)


def como_en_erpnext(linea, incluido, *, con_iva):
	"""El importe de una línea con su IVA o sin él, sin usar el código que se prueba."""
	if linea["tasa"] == 0 or incluido == con_iva:
		return linea["importe"]
	return linea["importe"] * D("1.13") if con_iva else linea["importe"] / D("1.13")


def turismo(linea, incluido):
	"""El 5 % sobre el alojamiento sin IVA."""
	return como_en_erpnext(linea, incluido, con_iva=False) * D("0.05") if linea.get("turismo") else D(0)


def total_de_la_factura(venta):
	"""El total con IVA y turismo que cobra ERPNext, que redondea por aparte el neto y cada impuesto; con el IVA incluido, los precios
	ya traen el neto y el IVA."""
	incluido, filas = venta["iva_incluido"], venta["lineas"]
	neto = sum(como_en_erpnext(fila, incluido, con_iva=False) for fila in filas)
	con_iva = sum(como_en_erpnext(fila, incluido, con_iva=True) for fila in filas)
	de_turismo = sum(turismo(fila, incluido) for fila in filas)
	base = con_iva + de_turismo if venta.get("descuento_con_iva", True) else neto
	queda = 1 - venta.get("descuento", 0) / base if base else 1
	partes = (con_iva, de_turismo) if incluido else (neto, con_iva - neto, de_turismo)
	return sum(al_par((parte * queda).quantize(OCHO, ROUND_HALF_EVEN)) for parte in partes)


def con_total(venta):
	return {"total": abs(total_de_la_factura(venta)), **venta}
