"""Ventas al azar como las entrega ERPNext, para las pruebas de propiedades: precios y montos en centavos y cantidades con
hasta tres decimales. Hypothesis reduce cada fallo al ejemplo más pequeño que lo reproduce."""

from decimal import Decimal as D

from hypothesis import assume
from hypothesis import strategies as st

from erpnext_dte_sv.reglas.documento import r
from tests_reglas.test_fe import l


def decimales(minimo, maximo, lugares):
	return st.decimals(minimo, maximo, places=lugares, allow_nan=False, allow_infinity=False)


precios = st.one_of(decimales("0.25", 50, 2), decimales("0.25", 5000, 2))
cantidades = st.one_of(st.integers(1, 20).map(D), decimales("0.001", 500, 3))
porcentajes = st.one_of(st.just(D(0)), decimales(0, 100, 2))
descuentos_de_factura = st.one_of(st.just(D(0)), decimales(0, 90, 2))


@st.composite
def lineas(draw, tasas=(13, 0), tipos=(1, 2, 3), no_sujetas=True, cantidades=cantidades):
	"""Una línea: ERPNext redondea a centavos el precio ya rebajado y el importe."""
	precio, cantidad = draw(precios), draw(cantidades)
	rebajado = r(precio * (1 - draw(porcentajes) / 100))
	return l(
		r(rebajado * cantidad),
		cantidad=cantidad,
		precio=precio,
		descuento=(precio - rebajado) * cantidad,
		tasa=draw(st.sampled_from(tasas)),
		tipo=draw(st.sampled_from(tipos)),
		no_sujeta=no_sujetas and draw(st.booleans()),
	)


@st.composite
def ventas(draw, *, iva_incluido=None, **de_linea):
	"""Lo que calcular de una venta pide: sus líneas, si traen el IVA y el descuento adicional de la factura. Alguna línea puede
	ir gratis, pero la venta suma al menos un dólar."""
	venta = con_descuento(
		{
			"lineas": draw(st.lists(lineas(**de_linea), min_size=1, max_size=6)),
			"iva_incluido": draw(st.booleans()) if iva_incluido is None else iva_incluido,
			"descuento_con_iva": draw(st.booleans()),
			"porcentaje": draw(descuentos_de_factura),
		}
	)
	assume(sum(fila["importe"] for fila in venta["lineas"]) - venta["descuento"] >= 1)
	return venta


def con_cargos(venta):
	"""La venta con su propina y otros cargos sin impuesto."""
	cargos = st.lists(
		st.integers(1, 100000).map(lambda n: {"descripcion": "Propina", "monto": D(n) / 100}), max_size=3
	)
	return st.builds(lambda v, c: v | {"cargos": c}, venta, cargos)


def con_descuento(venta):
	"""La venta con el monto de su descuento adicional, que ERPNext calcula del porcentaje y redondea a centavos."""
	total = sum(
		como_en_erpnext(f, venta["iva_incluido"], con_iva=venta["descuento_con_iva"]) for f in venta["lineas"]
	)
	return venta | {"descuento": r(total * venta["porcentaje"] / 100)}


def como_en_erpnext(linea, incluido, *, con_iva):
	"""El importe de una línea con su IVA o sin él, sin usar el código que se prueba."""
	if linea["tasa"] == 0 or incluido == con_iva:
		return linea["importe"]
	return linea["importe"] * D("1.13") if con_iva else linea["importe"] / D("1.13")


def total_de_la_factura(venta):
	"""El total con IVA que da ERPNext, sin redondear: las líneas y el IVA, menos el descuento adicional."""
	con_iva = sum(como_en_erpnext(fila, venta["iva_incluido"], con_iva=True) for fila in venta["lineas"])
	if venta["descuento_con_iva"]:
		return con_iva - venta["descuento"]
	neto = sum(como_en_erpnext(fila, venta["iva_incluido"], con_iva=False) for fila in venta["lineas"])
	return con_iva * (1 - venta["descuento"] / neto) if neto else con_iva


def devolver(venta, unidades=None):
	"""La devolución en ERPNext: los mismos datos en negativo. unidades: cuántas vuelven de cada línea; None, todas."""
	unidades = unidades or [fila["cantidad"] for fila in venta["lineas"]]
	filas = [
		{
			**fila,
			"cantidad": -n,
			"descuento": -fila["descuento"] * n / fila["cantidad"],
			"importe": -r(fila["importe"] * n / fila["cantidad"]),
		}
		for fila, n in zip(venta["lineas"], unidades, strict=True)
		if n
	]
	return con_descuento(venta | {"lineas": filas})
