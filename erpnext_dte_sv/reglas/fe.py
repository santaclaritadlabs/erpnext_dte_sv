"""Factura electrónica (FE, tipo 01, versión 2): cálculos, armado del JSON y revisiones al validar (ESP-007).

Todo en Decimal, redondeo mitad hacia arriba (RNF-006). Los datos llegan ya leídos de ERPNext, en moneda de
la empresa; aquí no se consulta la base de datos.
"""

import datetime
import json
import re
from decimal import ROUND_HALF_UP, Decimal

from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT, solo_digitos

# Valores fijos de la FE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (2, "Versión 2 del esquema fe-f-v2.json."),
	"tipoDte": ("01", "Factura."),
	"tipoModelo": (1, "Modelo de facturación previo."),
	"tipoOperacion": (1, "Transmisión normal. La contingencia llega en otra parte."),
	"tipoContingencia": (None, "Sin contingencia."),
	"motivoContin": (None, "Sin contingencia."),
	"tipoMoneda": ("USD", "El esquema solo acepta USD."),
	"documentoRelacionado": (None, "Fuera del alcance de esta versión."),
	"otrosDocumentos": (None, "Fuera del alcance de esta versión."),
	"ventaTercero": (None, "Fuera del alcance de esta versión."),
	"apendice": (None, "Fuera del alcance de esta versión."),
	"numeroDocumento": (None, "Por ítem: sin documento relacionado."),
	"codTributo": (None, "Por ítem: el IVA va incluido en el precio."),
	"tributos": (None, "Por ítem y en el resumen: el IVA va incluido en el precio."),
	"psv": (0, "Por ítem: sin precio sugerido de venta."),
	"noGravado": (0, "Por ítem: sin cargos que no afectan la base."),
	"totalNoGravado": (0, "Resumen: sin cargos que no afectan la base."),
	"saldoFavor": (0, "Resumen: sin saldo a favor."),
	"numPagoElectronico": (None, "Resumen."),
	"observaciones": (None, "Resumen."),
}
TRIBUTO_IVA = "20"
TASA_IVA = Decimal(13)
UMBRAL_IDENTIFICACION = Decimal(25000)  # Código Tributario art. 119-G, Decreto 94 de 2024
UMBRAL_RETENCION = Decimal(100)  # Código Tributario art. 162, inciso 2
TASA_RETENCION = Decimal("0.01")
MAX_ITEMS = 2000
TICKET = "Ticket 80 mm"
TOPE_TICKET = 300  # ítems por venta en un punto de venta con ticket, si el técnico no pone otro
TOPE_TICKET_MAXIMO = 1000
MAX_DIAS = 999
MAX_DESCRIPCION = 1500
MAX_REFERENCIA = 50
SERVICIO = 2
UNIDAD_SERVICIO = 99  # Anexo II, campo 85
CONTADO, CREDITO, OTRO = "1", "2", "3"
PLAZO_DIAS = "01"
CUENTAS_POR_PAGAR = "13"  # forma de pago del saldo en la condición «Otro»

DOS = Decimal("0.01")
OCHO = Decimal("0.00000001")
CERO = Decimal(0)


def r(valor, exp=DOS):
	return Decimal(valor).quantize(exp, rounding=ROUND_HALF_UP)


def texto(valor, maximo=None):
	"""Sin caracteres de control ni espacios al inicio o al final (MT 6.1)."""
	limpio = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", valor or "")).strip()
	return limpio[:maximo].rstrip()


# --- Cálculos ---


def linea(l, iva_incluido):
	"""l: {codigo, descripcion, cantidad, unidad, tipo, precio, descuento, importe, tasa, no_sujeta}.
	precio: precio unitario antes del descuento; descuento: el de la línea, total; importe: el de ERPNext a
	2 decimales. Sin IVA incluido en el precio, se suma el IVA de la línea a los tres y la venta conserva sus decimales
	(Manual Funcional: solo el resumen va a 2 decimales). Ejemplo: 2.50 + IVA = 2.825."""
	gravada = l["tasa"] == TASA_IVA
	factor = 1 + TASA_IVA / 100 if gravada and not iva_incluido else Decimal(1)
	venta = r(l["importe"] * factor, OCHO)
	no_sujeta = not gravada and bool(l.get("no_sujeta"))
	codigo = l.get("codigo") or None
	return {
		"numItem": l["num"],
		"tipoItem": l["tipo"],
		"numeroDocumento": None,
		"cantidad": r(l["cantidad"], OCHO),
		"codigo": codigo if codigo and len(codigo) <= 25 else None,
		"codTributo": None,
		"uniMedida": UNIDAD_SERVICIO if l["tipo"] == SERVICIO else l["unidad"],
		"descripcion": texto(l["descripcion"], MAX_DESCRIPCION),
		"precioUni": r(l["precio"] * factor, OCHO),
		"montoDescu": r(l["descuento"] * factor, OCHO),
		"ventaNoSuj": venta if no_sujeta else CERO,
		"ventaExenta": CERO if gravada or no_sujeta else venta,
		"ventaGravada": venta if gravada else CERO,
		"tributos": None,
		"psv": CERO,
		"noGravado": CERO,
		"ivaItem": r(venta * TASA_IVA / (100 + TASA_IVA), OCHO) if gravada else CERO,
	}


def calcular(lineas, iva_incluido, descuento=CERO, descuento_con_iva=True, porcentaje=CERO):
	"""Cuerpo y resumen sin pagos ni retención. descuento: el descuento adicional de la factura (sobre el
	total), que se reparte entre los tres tipos de venta en proporción."""
	cuerpo = [linea({**l, "num": i}, iva_incluido) for i, l in enumerate(lineas, 1)]
	tot = {k: r(sum(c[k] for c in cuerpo)) for k in ("ventaNoSuj", "ventaExenta", "ventaGravada")}
	sub_ventas = sum(tot.values())
	descuento = Decimal(descuento or 0)
	if sub_ventas and descuento:
		no_suj = r(descuento * tot["ventaNoSuj"] / sub_ventas)
		exenta = r(descuento * tot["ventaExenta"] / sub_ventas)
		gravada = descuento - no_suj - exenta
		gravada = r(gravada if descuento_con_iva else gravada * (1 + TASA_IVA / 100))
	else:
		no_suj = exenta = gravada = CERO
	globales = no_suj + exenta + gravada
	iva = r(sum(c["ivaItem"] for c in cuerpo) - gravada * TASA_IVA / (100 + TASA_IVA))
	sub_total = sub_ventas - globales
	return cuerpo, {
		"totalNoSuj": tot["ventaNoSuj"],
		"totalExenta": tot["ventaExenta"],
		"totalGravada": tot["ventaGravada"],
		"subTotalVentas": sub_ventas,
		"descuNoSuj": no_suj,
		"descuExenta": exenta,
		"descuGravada": gravada,
		"porcentajeDescuento": r(porcentaje or 0),
		"totalDescu": r(sum(c["montoDescu"] for c in cuerpo) + globales),
		"tributos": None,
		"subTotal": sub_total,
		"ivaRete": CERO,
		"montoTotalOperacion": sub_total,
		"totalNoGravado": CERO,
		"totalPagar": sub_total,
		"totalLetras": None,
		"totalIva": iva,
		"saldoFavor": CERO,
		"condicionOperacion": None,
		"pagos": None,
		"numPagoElectronico": None,
		"observaciones": None,
	}


def base_de_retencion(resumen):
	"""Ventas gravadas sin IVA, después del descuento de la factura."""
	return resumen["totalGravada"] - resumen["descuGravada"] - resumen["totalIva"]


def retencion(resumen, agente):
	"""IVA retenido del 1 % (art. 162 CT): solo si el cliente es agente y la base llega a USD 100."""
	base = base_de_retencion(resumen)
	return r(base * TASA_RETENCION) if agente and base >= UMBRAL_RETENCION else CERO


# --- Pagos ---


def condicion_propuesta(total, saldo):
	"""Por lo cobrado: sin saldo, contado; nada cobrado, crédito; en parte, otro."""
	if saldo <= 0:
		return CONTADO
	return CREDITO if saldo >= total else OTRO


def pagos(condicion, cobros, saldo, dias):
	"""cobros: [(código de forma de pago, monto aplicado, referencia)]. Lista de pagos del resumen."""
	contado = [
		{
			"codigo": c,
			"montoPago": r(m),
			"referencia": texto(ref, MAX_REFERENCIA) or None,
			"plazo": None,
			"periodo": None,
		}
		for c, m, ref in cobros
		if m
	]
	if condicion == CREDITO:
		return [{"codigo": None, "montoPago": CERO, "referencia": None, "plazo": PLAZO_DIAS, "periodo": dias}]
	if condicion == OTRO:
		return [
			*contado,
			{
				"codigo": CUENTAS_POR_PAGAR,
				"montoPago": r(saldo),
				"referencia": None,
				"plazo": PLAZO_DIAS,
				"periodo": dias,
			},
		]
	return contado or None


def credito_en_palabras(condicion, total, saldo, dias):
	"""Lo que la representación gráfica agrega en una venta a crédito (NCT 11.3)."""
	if condicion == CREDITO:
		return f"A crédito: USD {miles(total)} a {dias} días"
	if condicion == OTRO:
		return f"Saldo a crédito: USD {miles(saldo)} a {dias} días"
	return None


# --- Receptor ---

CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def documento_del_receptor(tipo, numero):
	"""DUI de 9 dígitos sin guion y NIT solo dígitos: el MH rechaza el DUI con guion (096)."""
	if not tipo or not numero:
		return None, None
	if tipo in (TIPO_DUI, TIPO_NIT):
		return tipo, solo_digitos(numero)
	return tipo, texto(numero, 20)


def receptor(c):
	"""c: {nombre, tipo_documento, numero, nrc, cod_actividad, desc_actividad, direccion, telefono, correo}.
	Devuelve (receptor, avisos). Lo que el cliente no tiene va en null; nunca se inventa."""
	avisos = []
	telefono = texto(c.get("telefono")) or None
	if telefono and not 8 <= len(telefono) <= 30:
		avisos.append(
			f"El teléfono {telefono} del contacto no tiene el formato que pide el MH; el DTE se emite sin teléfono."
		)
		telefono = None
	correo = texto(c.get("correo")) or None
	if correo and not (6 <= len(correo) <= 100 and CORREO.match(correo)):
		avisos.append(
			f"El correo {correo} del contacto no tiene el formato que pide el MH; el DTE se emite sin correo."
		)
		correo = None
	tipo, numero = documento_del_receptor(c.get("tipo_documento"), c.get("numero"))
	return {
		"tipoDocumento": tipo,
		"numDocumento": numero,
		"nrc": solo_digitos(c.get("nrc")) or None,
		"nombre": texto(c.get("nombre")),
		"codActividad": c.get("cod_actividad") or None,
		"descActividad": c.get("desc_actividad") or None,
		"direccion": c.get("direccion") or None,
		"telefono": telefono,
		"correo": correo,
	}, avisos


# --- Total en letras ---

UNIDADES = (
	"",
	"UNO",
	"DOS",
	"TRES",
	"CUATRO",
	"CINCO",
	"SEIS",
	"SIETE",
	"OCHO",
	"NUEVE",
	"DIEZ",
	"ONCE",
	"DOCE",
	"TRECE",
	"CATORCE",
	"QUINCE",
	"DIECISEIS",
	"DIECISIETE",
	"DIECIOCHO",
	"DIECINUEVE",
	"VEINTE",
	"VEINTIUNO",
	"VEINTIDOS",
	"VEINTITRES",
	"VEINTICUATRO",
	"VEINTICINCO",
	"VEINTISEIS",
	"VEINTISIETE",
	"VEINTIOCHO",
	"VEINTINUEVE",
)
DECENAS = ("", "", "", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA", "NOVENTA")
CENTENAS = (
	"",
	"CIENTO",
	"DOSCIENTOS",
	"TRESCIENTOS",
	"CUATROCIENTOS",
	"QUINIENTOS",
	"SEISCIENTOS",
	"SETECIENTOS",
	"OCHOCIENTOS",
	"NOVECIENTOS",
)


def _hasta_999(n):
	if n == 100:
		return "CIEN"
	c, resto = divmod(n, 100)
	if resto < 30:
		d = UNIDADES[resto]
	else:
		dec, u = divmod(resto, 10)
		d = DECENAS[dec] + (f" Y {UNIDADES[u]}" if u else "")
	return " ".join(p for p in (CENTENAS[c], d) if p)


def _apocope(palabras):
	"""«UNO» antes de MIL o MILLONES se escribe «UN»: VEINTIUN MIL, UN MILLON."""
	return re.sub(r"UNO$", "UN", palabras)


def en_letras(n):
	"""Entero en palabras, en mayúsculas y sin tildes."""
	if n == 0:
		return "CERO"
	partes = []
	millones, resto = divmod(n, 1_000_000)
	miles_, unidades = divmod(resto, 1000)
	if millones:
		partes.append("UN MILLON" if millones == 1 else f"{_apocope(en_letras(millones))} MILLONES")
	if miles_:
		partes.append("MIL" if miles_ == 1 else f"{_apocope(_hasta_999(miles_))} MIL")
	if unidades:
		partes.append(_hasta_999(unidades))
	return " ".join(partes)


def total_en_letras(total):
	"""«ONCE 30/100 USD», la forma que el MH aceptó en las pruebas."""
	total = r(total)
	entero = int(total)
	return f"{en_letras(entero)} {int((total - entero) * 100):02d}/100 USD"


# --- Formatos para la representación gráfica ---


def miles(valor, decimales=2):
	return f"{r(valor, Decimal(1).scaleb(-decimales)):,.{decimales}f}"


def cifra(valor, minimo=0):
	"""Cantidad o precio con los decimales que trae, sin ceros de más y con al menos `minimo`."""
	v = Decimal(str(valor)).normalize()
	decimales = max(-v.as_tuple().exponent, minimo, 0)
	return f"{v:,.{decimales}f}"


def dui_con_guion(numero):
	return f"{numero[:8]}-{numero[8:]}" if numero and len(numero) == 9 and numero.isdigit() else numero


# --- Armado ---


def armar(d):
	"""d: {identificacion: {ambiente, numeroControl, codigoGeneracion, fecEmi, horEmi}, emisor, receptor,
	lineas, iva_incluido, descuento, descuento_con_iva, porcentaje, agente_retencion, condicion, cobros,
	saldo, dias}. Devuelve el documento de la FE v2 como diccionario."""
	cuerpo, resumen = calcular(
		d["lineas"],
		d["iva_incluido"],
		d.get("descuento"),
		d.get("descuento_con_iva", True),
		d.get("porcentaje"),
	)
	resumen["ivaRete"] = retencion(resumen, d.get("agente_retencion"))
	resumen["totalPagar"] = resumen["montoTotalOperacion"] - resumen["ivaRete"]
	resumen["totalLetras"] = total_en_letras(resumen["totalPagar"])
	resumen["condicionOperacion"] = int(d["condicion"])
	resumen["pagos"] = pagos(d["condicion"], d.get("cobros", []), d.get("saldo", CERO), d.get("dias"))
	ident = d["identificacion"]
	return {
		"identificacion": {
			"version": FIJOS["version"][0],
			"ambiente": ident["ambiente"],
			"tipoDte": FIJOS["tipoDte"][0],
			"numeroControl": ident["numeroControl"],
			"codigoGeneracion": ident["codigoGeneracion"],
			"tipoModelo": FIJOS["tipoModelo"][0],
			"tipoOperacion": FIJOS["tipoOperacion"][0],
			"tipoContingencia": None,
			"motivoContin": None,
			"fecEmi": ident["fecEmi"],
			"horEmi": ident["horEmi"],
			"tipoMoneda": FIJOS["tipoMoneda"][0],
		},
		"documentoRelacionado": None,
		"emisor": d["emisor"],
		"receptor": d["receptor"],
		"otrosDocumentos": None,
		"ventaTercero": None,
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		"apendice": None,
	}


def _numero(valor):
	"""Decimal a número JSON. Con a lo sumo 8 decimales y menos de 1e11, el float conserva el valor exacto."""
	if isinstance(valor, Decimal):
		return (
			int(valor)
			if valor == valor.to_integral_value() and valor.as_tuple().exponent >= 0
			else float(valor)
		)
	raise TypeError(type(valor))


def _a_json(obj):
	if isinstance(obj, dict):
		return {k: _a_json(v) for k, v in obj.items()}
	if isinstance(obj, list):
		return [_a_json(v) for v in obj]
	if isinstance(obj, Decimal):
		return _numero(obj)
	return obj


def compacto(documento):
	"""Los bytes exactos que se firman: JSON compacto en UTF-8 (ESP-006)."""
	return json.dumps(_a_json(documento), ensure_ascii=False, separators=(",", ":")).encode()


def leer(contenido):
	"""JSON con los números como Decimal, para revisarlo sin errores de coma flotante."""
	return json.loads(contenido, parse_float=Decimal)


# --- Revisiones al validar la factura (mensajes DTE-FE, DTE-FECHA y DTE-JSON) ---


def fecha_sv(fecha):
	return fecha.strftime("%d/%m/%Y")


def error_fecha(fecha, hoy):
	"""DTE-FECHA-01: el DTE se emite con la fecha del día (RF-170)."""
	if fecha == hoy:
		return None
	return (
		f"DTE-FECHA-01: La factura tiene fecha {fecha_sv(fecha)}. Un DTE se emite con la fecha del día en que se "
		f"transmite (hoy, {fecha_sv(hoy)}). Cambia la fecha de la factura a hoy. Si la venta ocurrió otro día y no se "
		"documentó, consulta con tu contador cómo regularizarla."
	)


def error_moneda(empresa, moneda):
	if moneda == "USD":
		return None
	return f"DTE-FE-02: La empresa {empresa} lleva su contabilidad en {moneda}. El MH solo acepta documentos en dólares (USD)."


def error_tipo(tipo, nombre):
	if tipo == FIJOS["tipoDte"][0]:
		return None
	return (
		f"DTE-FE-03: Esta versión del conector todavía no emite {nombre}. Cambia el tipo de DTE a Factura o espera "
		"la actualización."
	)


def identificado(receptor_):
	return receptor_.get("tipoDocumento") in (TIPO_NIT, TIPO_DUI) and bool(receptor_.get("numDocumento"))


def error_receptor(total, receptor_, cliente):
	"""DTE-FE-01: desde USD 25,000 la ley exige nombre y NIT o DUI."""
	if total < UMBRAL_IDENTIFICACION or identificado(receptor_):
		return None
	return (
		f"DTE-FE-01: Esta factura es de USD {miles(total)}. Desde USD 25,000 la ley exige el nombre y el NIT o DUI "
		f"del cliente. Elige un cliente con esos datos o complétalos en el cliente {cliente}."
	)


def error_agente_sin_documento(agente, receptor_, cliente):
	if not agente or identificado(receptor_):
		return None
	return (
		f"DTE-FE-06: El cliente {cliente} está marcado como agente de retención de IVA, pero no tiene NIT ni DUI. "
		"Complétalo en el cliente."
	)


def error_pagos(condicion, total, saldo, dias, ajuste):
	"""DTE-FE-04, 05, 07 y 08: la condición tiene que coincidir con lo cobrado y el plazo caber en el MH."""
	if ajuste:
		return (
			f"DTE-FE-07: Esta factura tiene un ajuste (write-off) de USD {miles(ajuste)}. El MH no tiene una forma de "
			"pago para ajustes: quita el ajuste y registra el cobro completo, o deja ese monto por cobrar."
		)
	if condicion == CONTADO and saldo > 0:
		return (
			f"DTE-FE-05: La condición es Contado, pero quedan USD {miles(saldo)} por cobrar. Cámbiala a Otro (cobro "
			"parcial) o registra el pago completo."
		)
	if condicion == CREDITO and saldo < total:
		return (
			f"DTE-FE-05: La condición es A crédito, pero ya se cobraron USD {miles(total - saldo)}. Cámbiala a Otro "
			"(cobro parcial) o a Contado si se cobró todo."
		)
	if condicion == OTRO and saldo <= 0:
		return "DTE-FE-05: La condición es Otro, pero no queda nada por cobrar. Cámbiala a Contado."
	if saldo > 0 and dias <= 0:
		return (
			f"DTE-FE-04: Esta factura queda con USD {miles(saldo)} por cobrar y vence hoy. El MH pide el plazo del "
			"crédito en días: pon una fecha de vencimiento posterior a hoy o elige unos términos de pago."
		)
	if saldo > 0 and dias > MAX_DIAS:
		return (
			f"DTE-FE-08: El crédito vence en {dias:,} días. El MH acepta como máximo {MAX_DIAS} días: pon una fecha "
			"de vencimiento más cercana."
		)
	return None


def error_impuestos(filas_iva, tasa, no_aplica):
	"""Exactamente una fila de IVA 13 % sobre el total neto; ninguna línea con «no aplica»."""
	if no_aplica:
		return (
			f"DTE-JSON-01: La línea {no_aplica} tiene el IVA marcado como «no aplica». Usa una plantilla de impuestos "
			"del artículo con el IVA al 13 % o al 0 %."
		)
	if filas_iva != 1:
		return (
			"DTE-JSON-01: La factura no tiene la fila de IVA 13 %. Elige la plantilla de impuestos de venta de la "
			"empresa."
			if not filas_iva
			else "DTE-JSON-01: La factura tiene más de una fila de IVA. Deja solo una."
		)
	if tasa != TASA_IVA:
		return f"DTE-JSON-01: La fila de IVA de la factura tiene una tasa de {tasa} %. El IVA es del 13 %."
	return None


def error_tasa_de_linea(articulo, tasa):
	if tasa in (TASA_IVA, CERO):
		return None
	return (
		f"DTE-JSON-01: El artículo {articulo} queda con un IVA de {tasa} %. Cada línea va al 13 % o al 0 % por su "
		"plantilla de impuestos del artículo."
	)


def error_cuadre(total_dte, total_factura):
	if abs(total_dte - total_factura) <= DOS:
		return None
	return (
		f"DTE-JSON-01: El total a pagar del DTE (USD {miles(total_dte)}) no coincide con el total de la factura (USD "
		f"{miles(total_factura)}). No se emite, para que el DTE no difiera de la contabilidad. Informa a soporte."
	)


# --- Fecha y hora de emisión ---

TOLERANCIA = datetime.timedelta(days=1)
TOLERANCIA_FIN_DE_PERIODO = datetime.timedelta(minutes=30)


def dentro_de_tolerancia(emision, ahora):
	"""MT 3.1: hasta un día después de la emisión; si ya pasó al período siguiente, solo 30 minutos.
	Ambas en hora de El Salvador, sin zona."""
	diferencia = ahora - emision
	if diferencia < -TOLERANCIA_FIN_DE_PERIODO:
		return False
	if (ahora.year, ahora.month) != (emision.year, emision.month):
		return diferencia <= TOLERANCIA_FIN_DE_PERIODO
	return diferencia <= TOLERANCIA


def msg_fecha_02(emision):
	return (
		f"DTE-FECHA-02: El DTE se validó el {emision:%d/%m/%Y %H:%M} y ya no se puede transmitir con esa fecha (el MH "
		"acepta hasta un día de diferencia). Cancela la factura y emítela de nuevo con la fecha de hoy."
	)


def dias_de_plazo(fecha, vencimiento):
	return (vencimiento - fecha).days if vencimiento else 0


def tope_de_items(impresion, tope):
	"""Ítems que acepta una venta del punto de venta: su tope con ticket (300 si no tiene) o el máximo del MH."""
	return (tope or TOPE_TICKET) if impresion == TICKET else MAX_ITEMS


def error_tope_ticket(impresion, tope, items):
	"""DTE-FE-09: el ticket de 80 mm es para la caja; una venta con más ítems que su tope no se acepta."""
	tope = tope_de_items(impresion, tope)
	if impresion == TICKET and items > tope:
		return f"DTE-FE-09: Esta venta llegó a {tope} ítems. Cobra esta venta y continúa con una nueva."
	return None


def error_tope_fuera_de_rango(impresion, tope):
	if impresion == TICKET and not 1 <= tope <= TOPE_TICKET_MAXIMO:
		return f"El máximo de ítems por venta va de 1 a {TOPE_TICKET_MAXIMO}."
	return None


JSON_01 = "DTE-JSON-01"


def msg_json_01(texto):
	"""DTE-JSON-01: a la factura le falta un dato o tiene uno que el DTE no admite."""
	return f"DTE-JSON-01: {texto}"


SIN_COPIA_AL_EMITIR = msg_json_01(
	"El DTE no tiene la copia de los datos tomada al validar la factura. Cancela la factura "
	"y corrígela (amend) para que el conector tome una copia nueva."
)
SIN_COPIA_AL_VALIDAR = msg_json_01("No se tomó la copia de los datos del DTE al validar la factura.")
SIN_CUENTA_DE_RETENCION = msg_json_01(
	"El cliente es agente de retención de IVA y falta la «Cuenta de IVA retenido por "
	"clientes» del Emisor DTE. Pide al técnico que la configure."
)
IVA_SOBRE_EL_NETO = msg_json_01("La fila de IVA tiene que calcularse sobre el total neto (On Net Total).")
