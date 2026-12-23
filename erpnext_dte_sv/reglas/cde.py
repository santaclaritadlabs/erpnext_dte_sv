"""Comprobante de Donación Electrónico (CDE, tipo 15, versión 2): las líneas por tipo de donación, los pagos del efectivo,
la resolución de donatario, el armado del JSON, sus revisiones al validar y las filas del asiento del efectivo (ESP-015).
"""

from erpnext_dte_sv.reglas import asociados, documento
from erpnext_dte_sv.reglas.configuracion import DONACION, VERSIONES
from erpnext_dte_sv.reglas.documento import CERO, OCHO, UNIDAD_SERVICIO, miles, msg_json_01, r, texto
from erpnext_dte_sv.reglas.formatos import TIPO_NIT

CDE_06 = "DTE-CDE-06"
EFECTIVO, BIEN, SERVICIO = 1, 2, 3  # CAT-026
# Las columnas que el tipo de donación fija (MF XX). El conector las llena y no se pueden cambiar.
COLUMNAS_FIJAS = {
	EFECTIVO: {"cantidad": 1, "unidad": UNIDAD_SERVICIO, "depreciacion": CERO},
	BIEN: {},
	SERVICIO: {"unidad": UNIDAD_SERVICIO, "depreciacion": CERO},
}
DOMICILIADO, NO_DOMICILIADO = 1, 2  # CAT-032
EL_SALVADOR = "SV"  # CAT-020
# La resolución de donatario ocupa el primer renglón de otrosDocumentos; los demás son del donante.
MAX_DEL_DONANTE = asociados.MAXIMO - 1
TABLA_DEL_DONANTE = "Documentos del donante"
# El Anexo IV pide la descripción de la resolución: va este texto si el Emisor DTE no tiene «Detalle de la resolución».
DETALLE_DE_LA_RESOLUCION = "Calificación como donataria, art. 6 LISR"
RESOLUCION = ("identificacion", "la «Resolución de donatario (art. 6 LISR)»", *asociados.DOCUMENTO[0][2:])
DETALLE = ("descripcion", "el «Detalle de la resolución»", *asociados.DOCUMENTO[1][2:])
# Valores fijos del CDE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[DONACION], "Versión 2 del esquema fe-cd-v2.json."),
	"tipoDte": (DONACION, "Comprobante de donación."),
	"tipoModelo": (1, "Modelo de facturación previo, siempre: el CDE no entra en contingencia."),
	"tipoOperacion": (1, "Transmisión normal, siempre."),
	"tipoMoneda": documento.FIJOS["tipoMoneda"],
	"tipoDocumento": (TIPO_NIT, "Emisor (donatario): se identifica con su NIT."),
	"referencia": (None, "Pagos: sin referencia."),
	"apendice": documento.FIJOS["apendice"],
}


# --- Líneas ---


def completar(linea):
	"""La línea con las columnas fijas de su tipo y su valor donado. linea: {tipo, cantidad, unidad, valor_unitario,
	depreciacion}; tipo None si todavía no se elige."""
	completa = {**linea, **COLUMNAS_FIJAS.get(linea["tipo"], {})}
	donado = completa["valor_unitario"] * completa["cantidad"] - completa["depreciacion"]
	return completa | {"valor": r(donado, OCHO)}


def efectivo(lineas):
	"""El total donado en efectivo."""
	return r(sum(l["valor"] for l in lineas if l["tipo"] == EFECTIVO))


def total(lineas):
	return r(sum(l["valor"] for l in lineas))


def error_lineas(lineas):
	"""DTE-CDE-04. lineas: las que da completar."""
	for n, l in enumerate(lineas, 1):
		if l["valor"] < 0:
			return (
				f"DTE-CDE-04: En la línea {n}, la depreciación (USD {miles(l['depreciacion'])}) es mayor que el valor del bien "
				f"(USD {miles(l['valor_unitario'] * l['cantidad'])}). Revisa el valor unitario o la depreciación."
			)
	return None


def error_pagos(en_efectivo, montos):
	"""DTE-CDE-03: las formas de pago describen solo el dinero recibido (Anexo IV, campos 160 a 162)."""
	suma = r(sum(montos))
	if montos and not en_efectivo:
		return (
			f"DTE-CDE-03: Esta donación no tiene líneas en efectivo y lleva formas de pago por USD {miles(suma)}. Quita las "
			"formas de pago o agrega la línea del efectivo."
		)
	if suma != en_efectivo:
		return (
			f"DTE-CDE-03: Las formas de pago suman USD {miles(suma)} y el efectivo donado es USD {miles(en_efectivo)}. Corrige "
			"la tabla «Formas de pago» para que sumen lo mismo."
		)
	return None


# --- El donante ---


def receptor(c):
	"""(receptor, avisos). c: lo que pide documento.receptor, más cod_pais y en_el_salvador."""
	base, avisos = documento.receptor(c)
	return base | {
		"codDomiciliado": DOMICILIADO if c["en_el_salvador"] else NO_DOMICILIADO,
		"codPais": EL_SALVADOR if c["en_el_salvador"] else c["cod_pais"],
	}, avisos


def error_donante(cliente, datos):
	"""DTE-CDE-02. cliente: su nombre en ERPNext; datos: el receptor."""
	faltan = [
		nombre
		for campo, nombre in (
			("nombre", "su nombre"),
			("tipoDocumento", "su tipo de documento de identificación"),
			("numDocumento", "su número de documento («ID Fiscal»)"),
		)
		if not datos[campo]
	]
	if not faltan:
		return None
	return (
		f"DTE-CDE-02: Para emitir el comprobante de donación a {cliente} {'faltan' if len(faltan) > 1 else 'falta'} "
		f"{documento.enumerar(faltan)}. {'Complétalos' if len(faltan) > 1 else 'Complétalo'} en el cliente."
	)


def error_documentos(filas):
	"""DTE-JSON-01 con lo primero que falta en «Documentos del donante». filas: [{identificacion, descripcion}]."""
	if len(filas) > MAX_DEL_DONANTE:
		return msg_json_01(f"«{TABLA_DEL_DONANTE}» admite hasta {MAX_DEL_DONANTE} filas.")
	for n, fila in enumerate(filas, 1):
		for regla in asociados.DOCUMENTO:
			if error := asociados.error_de_largo(fila, regla):
				return msg_json_01(f"En «{TABLA_DEL_DONANTE}», fila {n}: {error}.")
	return None


# --- El emisor (donatario) ---


def error_emisor(tipos, resolucion, detalle, cuenta):
	"""DTE-CDE-01 y DTE-CDE-05: lo que el Emisor DTE necesita para habilitar el CDE."""
	if DONACION not in tipos:
		return None
	if not texto(resolucion):
		return (
			"DTE-CDE-01: Para emitir comprobantes de donación escribe la «Resolución de donatario (art. 6 LISR)», que va en cada "
			"uno. Pide al contador su número y su fecha."
		)
	if error := asociados.error_de_largo({"identificacion": resolucion}, RESOLUCION):
		return f"Revisa el Emisor DTE: {error}."
	if detalle and (error := asociados.error_de_largo({"descripcion": detalle}, DETALLE)):
		return f"Revisa el Emisor DTE: {error}."
	if not cuenta:
		return (
			"DTE-CDE-05: Para emitir comprobantes de donación elige la «Cuenta de ingresos por donaciones», donde el conector "
			"registra las donaciones en efectivo. Pregunta al contador cuál es."
		)
	return None


# --- Armado ---


def calcular(d):
	"""Cuerpo y resumen. d: lineas (las que da completar, más codigo y descripcion) y pagos: [(código de CAT-017, monto)]."""
	cuerpo = [
		{
			"numItem": n,
			"tipoDonacion": l["tipo"],
			"cantidad": r(l["cantidad"], OCHO),
			"codigo": l["codigo"] if l["codigo"] and len(l["codigo"]) <= 25 else None,
			"uniMedida": l["unidad"],
			"descripcion": texto(l["descripcion"], documento.MAX_DESCRIPCION),
			"tipoDepreciacion": r(l["depreciacion"], OCHO),
			"valorUni": r(l["valor_unitario"], OCHO),
			"valor": l["valor"],
		}
		for n, l in enumerate(d["lineas"], 1)
	]
	donado = total(d["lineas"])
	pagos = [
		{"codigo": codigo, "montoPago": r(monto), "referencia": FIJOS["referencia"][0]}
		for codigo, monto in d["pagos"]
	]
	return cuerpo, {
		"valorTotal": donado,
		"totalLetras": documento.total_en_letras(donado),
		"pagos": pagos or None,
	}


def _otros_documentos(resolucion, del_donante):
	return [
		{
			"codDocAsociado": int(de_quien),
			"descDocumento": texto(fila["identificacion"]),
			"detalleDocumento": texto(fila["descripcion"]),
		}
		for de_quien, fila in (
			(
				asociados.EMISOR,
				resolucion | {"descripcion": resolucion["descripcion"] or DETALLE_DE_LA_RESOLUCION},
			),
			*((asociados.RECEPTOR, f) for f in del_donante),
		)
	]


def armar(d):
	"""El JSON del CDE v2. d: lo que pide calcular, más identificacion, emisor, receptor, resolucion y documentos (filas
	{identificacion, descripcion} del emisor y del donante)."""

	def fijos(*campos):
		return {campo: FIJOS[campo][0] for campo in campos}

	cuerpo, resumen = calcular(d)
	ident = d["identificacion"]
	emisor = {campo: valor for campo, valor in d["emisor"].items() if campo != "nit"}
	return {
		"identificacion": {
			"version": FIJOS["version"][0],
			"ambiente": ident["ambiente"],
			"tipoDte": FIJOS["tipoDte"][0],
			"numeroControl": ident["numeroControl"],
			"codigoGeneracion": ident["codigoGeneracion"],
			**fijos("tipoModelo", "tipoOperacion"),
			"fecEmi": ident["fecEmi"],
			"horEmi": ident["horEmi"],
			**fijos("tipoMoneda"),
		},
		"emisor": fijos("tipoDocumento")
		| {"numDocumento": d["emisor"]["nit"]}
		| emisor
		| {"nrc": emisor["nrc"] or None},
		"receptor": d["receptor"],
		"otrosDocumentos": _otros_documentos(d["resolucion"], d["documentos"]),
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		**fijos("apendice"),
	}


# --- Asiento del efectivo ---


def error_entrada_de_pago(pago, empresa, donante):
	"""Por qué el efectivo no puede salir de esa entrada de pago (Payment Entry). pago: name, docstatus, company, payment_type,
	party_type, party, mode_of_payment y total_allocated_amount."""
	motivos = (
		(pago["docstatus"] != 1, "no está validada"),
		(pago["company"] != empresa, "es de otra empresa"),
		(pago["payment_type"] != "Receive", "no es un cobro"),
		((pago["party_type"], pago["party"]) != ("Customer", donante), "no es de este donante"),
		(not pago["mode_of_payment"], "no tiene forma de pago"),
		(pago["total_allocated_amount"], "ya paga una factura o un pedido, y una donación no paga nada"),
	)
	return next(
		(f"La entrada de pago {pago['name']} {razon}. Elige otra." for falla, razon in motivos if falla), None
	)


def error_entrada_repetida(pago, donacion):
	"""DTE-CDE-07: el mismo dinero saldría en dos comprobantes. donacion: la que ya usa esa entrada de pago, o None."""
	if not donacion:
		return None
	return (
		f"DTE-CDE-07: La entrada de pago {pago} ya está en la donación {donacion}, y el mismo dinero no va en dos "
		"comprobantes. Elige otra entrada de pago, o cancela o invalida primero esa donación."
	)


def error_cuentas(empresa, sin_cuenta, tecnicos):
	"""DTE-CDE-06. sin_cuenta: las formas de pago (Mode of Payment) sin cuenta para la empresa; tecnicos: a quién pedirla."""
	if not sin_cuenta:
		return None
	nombres = documento.enumerar([f"«{modo}»" for modo in dict.fromkeys(sin_cuenta)])
	return (
		f"{CDE_06}: No se puede registrar el efectivo de la donación: falta la cuenta de {nombres} en la empresa "
		f"{empresa}. Pide al técnico (System Manager: {', '.join(tecnicos) or 'ninguno asignado'}) que la agregue en la "
		"tabla «Accounts» de la forma de pago (Mode of Payment)."
	)


def filas_del_asiento(pagos, cuentas, cuenta_de_ingresos):
	"""[(cuenta, debe, haber)]: un débito por forma de pago y un crédito por el total. pagos: [(forma de pago, monto)];
	cuentas: {forma de pago: cuenta}."""
	return [
		*((cuentas[modo], r(monto), CERO) for modo, monto in pagos),
		(cuenta_de_ingresos, CERO, r(sum(monto for _, monto in pagos))),
	]
