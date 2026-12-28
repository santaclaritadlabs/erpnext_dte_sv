"""Contribución especial de turismo, el 5 % del alojamiento (ESP-020; Ley de Turismo, arts. 16 a 19): el tributo y los mensajes DTE-TUR.
El valor lo calcula reglas/calculo.py."""

TRIBUTO = "59"  # CAT-015
NOMBRE = "Turismo: por alojamiento (5%)"
TASA = 5


def error_tasa(articulo, tasa):
	"""DTE-TUR-01."""
	if tasa in (0, TASA):
		return None
	return f"DTE-TUR-01: El artículo {articulo} cobra {float(tasa):g} % de turismo. La ley fija {TASA} %. Corrige su plantilla de impuestos."


INCLUIDA = f"DTE-TUR-02: La fila de turismo está marcada como incluida en el precio. Quita la marca y escribe la tarifa sin el {TASA} %."


def error_exportacion(articulo):
	"""DTE-TUR-03."""
	return (
		f"DTE-TUR-03: {articulo} es alojamiento y se consume en El Salvador. No va en una factura de exportación. Cambia el tipo de DTE "
		"a Factura."
	)


def error_fila(descripcion):
	"""DTE-TUR-04."""
	return (
		f"DTE-TUR-04: La fila de turismo «{descripcion}» va una sola vez y como porcentaje del neto («On Net Total»). Corrige la tabla de "
		"impuestos."
	)


def base(cuerpo):
	"""El alojamiento de las líneas de un DTE, sin IVA y antes del descuento de la factura."""
	return sum(
		c["ventaNoSuj"] + c["ventaExenta"] + c["ventaGravada"] - (c.get("ivaItem") or 0)
		for c in cuerpo
		if TRIBUTO in (c["tributos"] or [])
	)
