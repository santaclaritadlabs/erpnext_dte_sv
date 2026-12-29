"""Propina y otros cargos que no llevan impuestos (ESP-020; Manual Funcional, XII): cuándo se ofrece la propina, cuánto se sugiere y
los mensajes DTE-CARGO. El ítem de cada cargo lo arma reglas/calculo.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import turismo
from erpnext_dte_sv.reglas.configuracion import NOMBRES, NOTA_CREDITO, RETORNO, VENTAS_LOCALES
from erpnext_dte_sv.reglas.documento import CERO, MAX_DESCRIPCION, fecha_sv, miles, r, texto

PROPINA = "Propina"  # la descripción de su fila y de su ítem
LLEVAN_CARGOS = (*VENTAS_LOCALES, NOTA_CREDITO, RETORNO)
SIN_PROPINA, MANUAL, SUGERIDA = "Sin propina", "Manual", "Sugerida"  # «Propina» del punto de venta


def se_ofrece(modo, *, con_cuenta):
	"""Si un punto de venta cobra propina: hace falta además la cuenta de propinas de la empresa."""
	return bool(con_cuenta) and modo in (MANUAL, SUGERIDA)


def sugerida(cuerpo, resumen, porcentaje):
	"""La propina que se propone: el porcentaje del consumo, sin el alojamiento ni el IVA y con su parte del descuento de la factura. cuerpo y resumen: los
	de la venta con el IVA aparte."""
	vendido = resumen["subTotalVentas"]
	if not vendido:
		return CERO
	consumo = sum(
		c["ventaNoSuj"] + c["ventaExenta"] + c["ventaGravada"]
		for c in cuerpo
		if turismo.TRIBUTO not in (c["tributos"] or [])
	)
	return r(consumo * resumen["subTotal"] / vendido * Decimal(porcentaje or 0) / 100)


def quedo_escrita(*, es_nueva, escrita, propina, propuesta):
	"""Si el monto lo decidió una persona o un sistema, y ya no se vuelve a sugerir. Una venta que llega sin la propina que la pantalla
	habría sugerido viene de la API: quien la creó no la cobró."""
	return bool(escrita or (es_nueva and propuesta and not propina))


# --- Devoluciones ---


def por_descripcion(documentos):
	"""{descripción: monto} de los cargos sin impuesto de esos DTE."""
	montos = {}
	for documento in documentos:
		for c in documento["cuerpoDocumento"]:
			if c["noGravado"]:
				montos[c["descripcion"]] = montos.get(c["descripcion"], CERO) + c["noGravado"]
	return montos


def por_devolver(original, previas):
	"""{descripción: monto} de los cargos del DTE original que sus devoluciones vigentes no han reembolsado. Los dos son JSON."""
	devueltos = por_descripcion(previas)
	return {
		descripcion: monto - devueltos.get(descripcion, CERO)
		for descripcion, monto in por_descripcion([original]).items()
	}


def propina_que_vuelve(quedan, *, vuelve_todo):
	"""La que se propone en una devolución: completa si vuelve toda la venta de una vez, y ninguna si vuelve una parte."""
	return quedan.get(PROPINA, CERO) if vuelve_todo else CERO


def descuento_que_vuelve(descuento, vendido, vuelve):
	"""La parte del descuento de una venta que le toca a su devolución. vendido y vuelve: lo que suman las líneas de cada una antes del
	descuento."""
	return r(descuento * vuelve / vendido) if vendido else CERO


def rebajar(copiados, quedan):
	"""Los montos de las filas que ERPNext copió de la factura, sin pasar de lo que queda. copiados: [(descripción, monto)]."""
	restan, montos = dict(quedan), []
	for descripcion, monto in copiados:
		clave = texto(descripcion, MAX_DESCRIPCION)
		montos.append(min(monto, restan.get(clave, monto)))
		restan[clave] = restan.get(clave, monto) - montos[-1]
	return montos


# --- Revisiones (mensajes DTE-CARGO) ---


def error_porcentaje(modo, porcentaje):
	if modo == SUGERIDA and not 0 < Decimal(porcentaje or 0) <= 100:
		return "El porcentaje sugerido de propina va de 0.01 a 100."
	return None


def error_sin_cuenta(modo, empresa, *, con_cuenta):
	if modo in (MANUAL, SUGERIDA) and not con_cuenta:
		return f"Para cobrar propina, elige antes la «Cuenta de propinas por pagar» en el Emisor DTE de {empresa}."
	return None


def error_cuenta_en_uso(punto_de_venta):
	"""punto_de_venta: el título de uno que cobra propina, o None."""
	if not punto_de_venta:
		return None
	return f"El punto de venta {punto_de_venta} cobra propina y necesita la «Cuenta de propinas por pagar». Cámbialo antes a «{SIN_PROPINA}»."


def error_cuenta_de_propinas(cuenta, *, es_pasivo):
	if es_pasivo:
		return None
	return f"La «Cuenta de propinas por pagar» tiene que ser de pasivo, porque ese dinero es de los empleados. Cambia la cuenta {cuenta}."


def error_cuenta(tributo, cargo_sin_impuesto):
	"""De una cuenta contable: un impuesto y un cargo que no lo lleva van en partes distintas del DTE."""
	if not (tributo and cargo_sin_impuesto):
		return None
	return "Una cuenta con «Tributo del MH» no puede ser también «Cargo sin impuesto». Quita uno de los dos."


def error_sin_ventas(resumen):
	"""DTE-CARGO-01."""
	if not resumen.get("totalNoGravado") or resumen["subTotalVentas"]:
		return None
	return "DTE-CARGO-01: Esta factura solo tiene cargos sin impuesto. El MH pide al menos un artículo con precio mayor que cero."


def error_devolucion_sin_ventas(resumen, cargos, vencio):
	"""DTE-CARGO-04. cargos: las descripciones de los que devuelve; vencio: el día en que terminó el plazo para invalidar el documento
	original, o None si todavía se puede."""
	if not cargos or resumen["subTotalVentas"]:
		return None
	que, sin = (
		("propina", "la propina") if set(cargos) == {PROPINA} else ("cargos sin impuesto", "esos cargos")
	)
	inicio = f"DTE-CARGO-04: Esta devolución solo tiene {que}. El MH pide devolver al menos un artículo"
	if not vencio:
		return f"{inicio}. Usa «Invalidar DTE» en la factura original y emite otra sin {sin}."
	return (
		f"{inicio} y el plazo para invalidar la factura venció el {fecha_sv(vencio)}. Consulta con tu contador cómo registrar el "
		"reembolso."
	)


def error_tope(devueltos, quedan):
	"""DTE-CARGO-02. devueltos: los cargos de la devolución; quedan: por_devolver sin contarla."""
	for descripcion, monto in devueltos.items():
		queda = max(quedan.get(descripcion, CERO), CERO)
		if monto <= queda:
			continue
		que, resto = (
			("La propina", "la que") if descripcion == PROPINA else (f"El cargo «{descripcion}»", "lo que")
		)
		que_hacer = f"Escribe {miles(queda)} o menos" if queda else "Quita ese monto"
		return (
			f"DTE-CARGO-02: {que} que devuelves (USD {miles(monto)}) pasa de {resto} queda por devolver (USD {miles(queda)}). "
			f"{que_hacer}."
		)
	return None


def error_en_nota_de_debito(descripcion):
	"""DTE-CARGO-06."""
	return f"DTE-CARGO-06: Una nota de débito no lleva cargos sin impuesto. Quita el cargo «{descripcion}» y cóbralo en una factura nueva."


def error_monto_fijo(descripcion, monto, *, fijo, devolucion=False):
	"""DTE-CARGO-03. monto: sin el signo de una devolución."""
	if fijo and monto >= 0:
		return None
	if devolucion:
		return f"DTE-CARGO-03: En una devolución, el cargo «{descripcion}» tiene que ser un monto fijo menor que cero."
	return f"DTE-CARGO-03: El cargo «{descripcion}» tiene que ser un monto fijo mayor que cero."


def error_propina_no_ofrecida(tipo, punto_de_venta):
	"""DTE-CARGO-05: la pantalla no la ofrece; este mensaje es para lo que llega por la API o una importación. punto_de_venta: su
	nombre."""
	if tipo not in VENTAS_LOCALES:
		return f"DTE-CARGO-05: Un documento de tipo «{NOMBRES[tipo]}» no lleva propina. Quita la propina."
	return (
		f"DTE-CARGO-05: El punto de venta {punto_de_venta} no cobra propina. Quita la propina o pide al administrador DTE que la active "
		"en ese punto de venta."
	)


def error_fila_de_propina(propina, filas, otra):
	"""DTE-CARGO-07: para una factura cuyas filas cambiaron al validarla. propina: la del campo; filas: lo que suman las suyas; otra: la
	descripción de una fila distinta con la cuenta de propinas, o None."""
	if otra:
		return f"DTE-CARGO-07: La fila de impuestos «{otra}» usa la cuenta de propinas. Quítala y escribe el monto en «Propina»."
	if propina == filas:
		return None
	return (
		f"DTE-CARGO-07: El campo «Propina» dice USD {miles(propina)} y su fila de impuestos USD {miles(filas)}. Guarda la factura antes "
		"de validarla."
	)


def error_descuento_mayor(resumen):
	"""DTE-CARGO-08: ERPNext calcula un porcentaje sobre el total también sobre los cargos."""
	if not resumen.get("totalNoGravado") or resumen["subTotal"] >= 0:
		return None
	vendido = resumen["subTotalVentas"]
	descuento = vendido - resumen["subTotal"]
	return (
		f"DTE-CARGO-08: El descuento de la factura (USD {miles(descuento)}) pasa de lo vendido (USD {miles(vendido)}), porque se calculó "
		"también sobre los cargos sin impuesto. Baja el descuento."
	)
