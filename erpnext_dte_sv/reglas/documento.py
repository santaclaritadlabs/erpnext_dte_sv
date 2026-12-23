"""Lo que comparten los tipos de DTE: cálculo de líneas y resumen, pagos, receptor, total en letras, formatos, JSON y
revisiones al validar que no dependen del tipo.

Todo en Decimal, redondeo mitad hacia arriba (RNF-006). Los datos llegan ya leídos de ERPNext, en moneda de
la empresa; aquí no se consulta la base de datos.
"""

import datetime
import json
import re
from decimal import ROUND_HALF_UP, Decimal

from erpnext_dte_sv.reglas.configuracion import RETENCION
from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT, solo_digitos

TRIBUTO_IVA = "20"
NOMBRE_IVA = "Impuesto al Valor Agregado 13%"  # CAT-015
TASA_IVA = Decimal(13)
UMBRAL_RETENCION = Decimal(100)  # Código Tributario art. 162, inciso 2
TASA_RETENCION = Decimal("0.01")
MAX_ITEMS = 2000
GENERACION_ELECTRONICA = 2  # CAT-007
# Valores fijos de todos los DTE. Cada tipo les suma los suyos en su módulo; «Formato del MH» muestra esos mismos
# diccionarios (RNF-097).
FIJOS = {
	"tipoModelo": (1, "Modelo de facturación previo."),
	"tipoOperacion": (1, "Transmisión normal; en contingencia el conector lo cambia a 2."),
	"tipoContingencia": (None, "Sin contingencia; con ella, el tipo que eligió quien la inició."),
	"motivoContin": (None, "Sin contingencia; con ella, el motivo que escribió quien la inició."),
	"tipoMoneda": ("USD", "El esquema solo acepta USD."),
	"documentoRelacionado": (
		None,
		"Sin documentos relacionados. Una factura o un crédito fiscal con «Liquidación que se cobra» lleva ese comprobante.",
	),
	"codDomiciliado": (
		1,
		"Venta por cuenta de terceros: mandante domiciliado (CAT-032). En una venta propia, la sección va vacía (null).",
	),
	"apendice": (None, "Sin apéndice."),
	"numeroDocumento": (None, "Por ítem: sin documento relacionado; con él, su código."),
	"psv": (0, "Por ítem: sin precio sugerido de venta."),
	"noGravado": (0, "Por ítem: sin cargos que no afectan la base."),
	"totalNoGravado": (0, "Resumen: sin cargos que no afectan la base."),
	"saldoFavor": (0, "Resumen: sin saldo a favor."),
	"numPagoElectronico": (None, "Resumen."),
	"observaciones": (None, "Resumen."),
}
TICKET = "Ticket 80 mm"
TOPE_TICKET = 300  # ítems por venta en un punto de venta con ticket, si el técnico no pone otro
TOPE_TICKET_MAXIMO = 1000
MAX_DIAS = 999
MAX_DESCRIPCION = 1500
MAX_REFERENCIA = 50
SERVICIO, OTROS_TRIBUTOS = 2, 4  # CAT-011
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


def factor(*, iva_incluido, con_iva):
	"""Por cuánto se multiplica un monto gravado para pasarlo de como viene (con el IVA incluido o no) a como va."""
	if iva_incluido == con_iva:
		return Decimal(1)
	con = 1 + TASA_IVA / 100
	return con if con_iva else 1 / con


def linea(l, *, iva_incluido, con_iva):
	"""l: {codigo, descripcion, cantidad, unidad, tipo, precio, descuento, importe, tasa, no_sujeta}.
	precio: precio unitario antes del descuento; descuento: el de la línea, total; importe: el de ERPNext a
	2 decimales. iva_incluido: si esos tres ya traen el IVA; con_iva: si el DTE los lleva con IVA (la factura) o sin él (el
	crédito fiscal). La venta conserva sus decimales (Manual Funcional: solo el resumen va a 2 decimales).
	Ejemplo: 2.50 + IVA = 2.825."""
	gravada = l["tasa"] == TASA_IVA
	por = factor(iva_incluido=iva_incluido, con_iva=con_iva) if gravada else Decimal(1)
	venta = r(l["importe"] * por, OCHO)
	no_sujeta = not gravada and bool(l.get("no_sujeta"))
	codigo = l.get("codigo") or None
	item = {
		"numItem": l["num"],
		"tipoItem": l["tipo"],
		"numeroDocumento": None,
		"cantidad": r(l["cantidad"], OCHO),
		"codigo": codigo if codigo and len(codigo) <= 25 else None,
		"codTributo": None,
		"uniMedida": UNIDAD_SERVICIO if l["tipo"] == SERVICIO else l["unidad"],
		"descripcion": texto(l["descripcion"], MAX_DESCRIPCION),
		"precioUni": r(l["precio"] * por, OCHO),
		"montoDescu": r(l["descuento"] * por, OCHO),
		"ventaNoSuj": venta if no_sujeta else CERO,
		"ventaExenta": CERO if gravada or no_sujeta else venta,
		"ventaGravada": venta if gravada else CERO,
		# Una línea gravada de 0.00, como un artículo gratis, no lleva el tributo (Anexo IV, campo 96, regla 4).
		"tributos": [TRIBUTO_IVA] if gravada and venta and not con_iva else None,
		"psv": CERO,
		"noGravado": CERO,
	}
	if con_iva:
		item["ivaItem"] = r(venta * TASA_IVA / (100 + TASA_IVA), OCHO) if gravada else CERO
	return item


def _repartir_descuento(d, ventas, *, con_iva):
	"""(no sujeta, exenta, gravada) del descuento adicional de la factura, en proporción a las ventas y como las reparte
	ERPNext: con el IVA si el descuento es sobre el total, sin él si es sobre el neto. ventas: sumas sin redondear."""
	descuento, incluye = Decimal(d.get("descuento") or 0), d.get("descuento_con_iva", True)
	gravada = ventas["ventaGravada"]
	total = (
		ventas["ventaNoSuj"] + ventas["ventaExenta"] + gravada * factor(iva_incluido=con_iva, con_iva=incluye)
	)
	if not (total and descuento):
		return CERO, CERO, CERO
	no_suj = r(descuento * ventas["ventaNoSuj"] / total)
	exenta = min(r(descuento * ventas["ventaExenta"] / total), descuento - no_suj)
	resto = (descuento - no_suj - exenta) * factor(iva_incluido=incluye, con_iva=con_iva)
	# Se redondea la venta ya descontada, no el descuento, para que el total no se aleje más de un centavo.
	return no_suj, exenta, r(gravada) - r(gravada - resto)


def calcular(d, *, con_iva):
	"""Cuerpo y resumen sin pagos, retención ni percepción. d: lineas, iva_incluido, y el descuento adicional de la
	factura: descuento, descuento_con_iva (si es sobre el total) y porcentaje. con_iva: ver linea()."""
	cuerpo = [
		linea({**l, "num": i}, iva_incluido=d["iva_incluido"], con_iva=con_iva)
		for i, l in enumerate(d["lineas"], 1)
	]
	ventas = {k: sum(c[k] for c in cuerpo) for k in ("ventaNoSuj", "ventaExenta", "ventaGravada")}
	tot = {k: r(v) for k, v in ventas.items()}
	no_suj, exenta, gravada = _repartir_descuento(d, ventas, con_iva=con_iva)
	globales = no_suj + exenta + gravada
	sub_ventas = sum(tot.values())
	sub_total = sub_ventas - globales
	resumen = {
		"totalNoSuj": tot["ventaNoSuj"],
		"totalExenta": tot["ventaExenta"],
		"totalGravada": tot["ventaGravada"],
		"subTotalVentas": sub_ventas,
		"descuNoSuj": no_suj,
		"descuExenta": exenta,
		"descuGravada": gravada,
		"porcentajeDescuento": r(d.get("porcentaje") or 0),
		"totalDescu": r(sum(c["montoDescu"] for c in cuerpo) + globales),
		"tributos": None,
		"subTotal": sub_total,
		"ivaRete": CERO,
		"montoTotalOperacion": sub_total,
		"totalNoGravado": CERO,
		"totalPagar": sub_total,
		"totalLetras": None,
		"saldoFavor": CERO,
		"condicionOperacion": None,
		"pagos": None,
		"numPagoElectronico": None,
		"observaciones": None,
	}
	if con_iva:
		resumen["totalIva"] = r(sum(c["ivaItem"] for c in cuerpo) - gravada * TASA_IVA / (100 + TASA_IVA))
	else:
		resumen["ivaPerci"] = CERO
		if any(c["tributos"] for c in cuerpo):
			iva = r((tot["ventaGravada"] - gravada) * TASA_IVA / 100)
			resumen["tributos"] = [{"codigo": TRIBUTO_IVA, "descripcion": NOMBRE_IVA, "valor": iva}]
			resumen["montoTotalOperacion"] += iva
	return cuerpo, resumen


def base_de_retencion(resumen):
	"""Ventas gravadas sin IVA, después del descuento de la factura."""
	return resumen["totalGravada"] - resumen["descuGravada"] - resumen.get("totalIva", CERO)


def comprador_retiene(*, vendedor_gran_contribuyente, gran_contribuyente, agente_designado):
	"""Si quien compra retiene el 1 % de IVA a quien le vende (art. 162 CT): un gran contribuyente, cuando el vendedor no lo es
	(inciso 1), o un agente designado por el MH, sin importar la categoría del vendedor (incisos 3 y 4). En una venta compra el
	cliente; en una compra, la empresa."""
	return bool(agente_designado or (gran_contribuyente and not vendedor_gran_contribuyente))


def retencion(resumen, retiene):
	"""IVA retenido del 1 % (art. 162 CT): solo si el cliente retiene y la base llega a USD 100."""
	base = base_de_retencion(resumen)
	return r(base * TASA_RETENCION) if retiene and base >= UMBRAL_RETENCION else CERO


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


def datos_que_faltan(faltan):
	"""(«falta su NIT» o «faltan su NIT y su NRC», «Llénalo» o «Llénalos»), para el mensaje de cada tipo."""
	varios = len(faltan) > 1
	lista = " y ".join(filter(None, (", ".join(faltan[:-1]), faltan[-1])))
	return f"{'faltan' if varios else 'falta'} {lista}", "Llénalos" if varios else "Llénalo"


def faltan_del_proveedor(receptor, campos):
	"""«falta su NIT. Llénalo en el proveedor.», o None. campos: [(campo del receptor, cómo se nombra, dónde se llena)]."""
	faltan = [(nombre, donde) for campo, nombre, donde in campos if not receptor[campo]]
	if not faltan:
		return None
	falta, llenar = datos_que_faltan([nombre for nombre, _ in faltan])
	return f"{falta}. {llenar} en {' y en '.join(dict.fromkeys(donde for _, donde in faltan))}."


def receptor_con_documento(c):
	"""El receptor de un DTE con su tipo y número de documento. El del crédito fiscal lleva solo «nit», y quien tiene NRC
	se identifica con su NIT (NCT Anexo II, campo 38)."""
	return {**c, "tipoDocumento": TIPO_NIT, "numDocumento": c["nit"]} if c and "nit" in c else c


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


def enumerar(nombres):
	"""«a», «a y b» o «a, b y c»."""
	return " y ".join(filter(None, (", ".join(nombres[:-1]), nombres[-1])))


def miles(valor, decimales=2):
	return f"{r(valor, Decimal(1).scaleb(-decimales)):,.{decimales}f}"


def cifra(valor, minimo=0):
	"""Cantidad o precio con los decimales que trae, sin ceros de más y con al menos `minimo`."""
	v = Decimal(str(valor)).normalize()
	decimales = max(-v.as_tuple().exponent, minimo, 0)
	return f"{v:,.{decimales}f}"


def dui_con_guion(numero):
	return f"{numero[:8]}-{numero[8:]}" if numero and len(numero) == 9 and numero.isdigit() else numero


# --- JSON ---


def tipo(documento):
	"""El tipo del DTE; el Evento de Retorno lo llama tipoEvento. None si el JSON no tiene identificación."""
	ident = documento.get("identificacion") or {}
	return ident.get("tipoEvento") or ident.get("tipoDte")


def ajusta_retencion(documento):
	"""Si el JSON es el de una nota sobre un comprobante de retención."""
	return any(d["tipoDocumento"] == RETENCION for d in documento.get("documentoRelacionado") or [])


def receptor_de(documento):
	"""La sección del receptor: el Evento de Retorno la llama «documento»."""
	return documento["documento" if "documento" in documento else "receptor"]


def cerrar_resumen(d, resumen):
	"""Total en letras, condición y pagos de un resumen que ya tiene su totalPagar. d: condicion, cobros, saldo y dias."""
	resumen["totalLetras"] = total_en_letras(resumen["totalPagar"])
	resumen["condicionOperacion"] = int(d["condicion"])
	resumen["pagos"] = pagos(d["condicion"], d.get("cobros", []), d.get("saldo", CERO), d.get("dias"))


def total(resumen):
	"""El total de un DTE: lo que se paga, lo que se retiene en un comprobante de retención, el total de uno de liquidación, lo
	donado o, en una nota de remisión, el monto de la operación."""
	campos = ("totalPagar", "totalIvaRetenido", "total", "valorTotal", "montoTotalOperacion")
	return next(resumen[campo] for campo in campos if campo in resumen)


def monto_total(resumen):
	"""El monto total de la operación de un DTE. La factura de sujeto excluido lo llama subTotal."""
	return resumen.get("montoTotalOperacion", resumen.get("subTotal"))


def identificacion(ident, fijo):
	"""La sección identificacion. ident: {ambiente, numeroControl, codigoGeneracion, fecEmi, horEmi}; fijo: {campo: valor}."""
	return {
		"version": fijo["version"],
		"ambiente": ident["ambiente"],
		"tipoDte": fijo["tipoDte"],
		"numeroControl": ident["numeroControl"],
		"codigoGeneracion": ident["codigoGeneracion"],
		"tipoModelo": fijo["tipoModelo"],
		"tipoOperacion": fijo["tipoOperacion"],
		"tipoContingencia": fijo["tipoContingencia"],
		"motivoContin": fijo["motivoContin"],
		"fecEmi": ident["fecEmi"],
		"horEmi": ident["horEmi"],
		"tipoMoneda": fijo["tipoMoneda"],
	}


def armar(d, fijos, cuerpo, resumen):
	"""El JSON de un DTE de venta: d trae identificacion, emisor, receptor, relacionado (tipo, código y fecha de un DTE, o
	None), asociados, tercero y lo que pide cerrar_resumen. fijos: los valores fijos del tipo. resumen llega con sus retenciones y su percepción. total_a_pagar, si el
	tipo no lo saca de ellas."""
	resumen["totalPagar"] = d.get(
		"total_a_pagar",
		resumen["montoTotalOperacion"]
		+ resumen.get("ivaPerci", CERO)
		- resumen.get("ivaRete", CERO)
		- resumen.get("reteRenta", CERO),
	)
	cerrar_resumen(d, resumen)
	fijo = {campo: valor for campo, (valor, _) in fijos.items()}
	relacionados = None
	if d.get("relacionado"):
		tipo_, codigo, fecha = d["relacionado"]
		relacionados = [
			{
				"tipoDocumento": tipo_,
				"tipoGeneracion": GENERACION_ELECTRONICA,
				"numeroDocumento": codigo,
				"fechaEmision": str(fecha),
			}
		]
		for c in cuerpo:  # cada relacionado se cita en el detalle (Anexo IV, campo 80, regla 2)
			c["numeroDocumento"] = codigo
	return {
		"identificacion": identificacion(d["identificacion"], fijo),
		"documentoRelacionado": relacionados,
		"emisor": d["emisor"],
		"receptor": d["receptor"],
		"otrosDocumentos": d.get("asociados") or None,
		"ventaTercero": d.get("tercero"),
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		"apendice": fijo["apendice"],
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


# Cómo se nombra lo que se paga: una venta se cobra y una compra se paga.
COBRO = {
	"nombre": "cobro",
	"pendiente": "por cobrar",
	"hecho": "cobraron",
	"todo": "cobró",
}
PAGO = {
	"nombre": "pago",
	"pendiente": "por pagar",
	"hecho": "pagaron",
	"todo": "pagó",
}


def fecha_sv(fecha):
	return fecha.strftime("%d/%m/%Y")


def error_fecha(fecha, hoy):
	"""DTE-FECHA-01: el DTE se emite con la fecha del día (RF-170)."""
	if fecha == hoy:
		return None
	return (
		f"DTE-FECHA-01: El documento tiene fecha {fecha_sv(fecha)}. Un DTE se emite con la fecha del día en que se "
		f"transmite (hoy, {fecha_sv(hoy)}). Cambia su fecha a hoy. Si la operación ocurrió otro día y no se "
		"documentó, consulta con tu contador cómo regularizarla."
	)


def error_moneda(empresa, moneda):
	if moneda == "USD":
		return None
	return f"DTE-FE-02: La empresa {empresa} lleva su contabilidad en {moneda}. El MH solo acepta documentos en dólares (USD)."


def error_ajuste(ajuste, palabras=COBRO):
	"""DTE-FE-07: el MH no tiene una forma de pago para lo que ERPNext da de baja (write-off)."""
	if not ajuste:
		return None
	return (
		f"DTE-FE-07: Esta factura tiene un ajuste (write-off) de USD {miles(ajuste)}. El MH no tiene una forma de "
		f"pago para ajustes: quita el ajuste y registra el {palabras['nombre']} completo, o deja ese monto "
		f"{palabras['pendiente']}."
	)


def error_pagos(condicion, total, saldo, dias, palabras=COBRO):
	"""DTE-FE-04, 05 y 08: la condición tiene que coincidir con lo cobrado o pagado y el plazo caber en el MH."""
	if condicion == CONTADO and saldo > 0:
		return (
			f"DTE-FE-05: La condición es Contado, pero quedan USD {miles(saldo)} {palabras['pendiente']}. Cámbiala a Otro "
			f"({palabras['nombre']} parcial) o registra el pago completo."
		)
	if condicion == CREDITO and saldo < total:
		return (
			f"DTE-FE-05: La condición es A crédito, pero ya se {palabras['hecho']} USD {miles(total - saldo)}. Cámbiala a "
			f"Otro ({palabras['nombre']} parcial) o a Contado si se {palabras['todo']} todo."
		)
	if condicion == OTRO and saldo <= 0:
		return f"DTE-FE-05: La condición es Otro, pero no queda nada {palabras['pendiente']}. Cámbiala a Contado."
	if saldo > 0 and dias <= 0:
		return (
			f"DTE-FE-04: Esta factura queda con USD {miles(saldo)} {palabras['pendiente']} y vence hoy. El MH pide el "
			"plazo del crédito en días: pon una fecha de vencimiento posterior a hoy o elige unos términos de pago."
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
			"DTE-JSON-01: El documento no tiene la fila de IVA 13 %. Elige la plantilla de impuestos de venta de la "
			"empresa."
			if not filas_iva
			else "DTE-JSON-01: El documento tiene más de una fila de IVA. Deja solo una."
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


# ERPNext toma por un redondeo una diferencia de hasta 0.05. Con el IVA incluido en el precio y el descuento sobre el neto, el
# IVA de un descuento pequeño cabe ahí y se queda sumado en el total.
DE_MAS_EN_ERPNEXT = Decimal("0.05")


def descuento_sobre_el_total(d, resumen):
	"""El descuento con IVA, y con el signo de ERPNext, que da el total del DTE; None si ERPNext no puede haber sumado de más. d:
	lo que pide calcular."""
	if not d.get("iva_incluido") or d["descuento_con_iva"] or not d["descuento"]:
		return None
	total = sum(l["importe"] for l in d["lineas"])
	return total - monto_total(resumen).copy_sign(total)


def _no_coincide(total_dte, total_factura):
	return (
		f"DTE-JSON-01: El total a pagar del DTE (USD {miles(total_dte)}) no coincide con el total del documento (USD "
		f"{miles(total_factura)})."
	)


def error_descuento_sobre_el_neto(total_dte, total_factura, descuento):
	"""descuento: el de descuento_sobre_el_total."""
	if not DOS < total_factura - total_dte <= DE_MAS_EN_ERPNEXT + DOS:
		return None
	return (
		f"{_no_coincide(total_dte, total_factura)} ERPNext suma centavos de más cuando el precio incluye el IVA y el descuento "
		"va sobre el total neto. En «Descuento adicional», elige «Total» en «Aplicar descuento adicional en» y pon "
		f"{miles(descuento)} en «Cantidad de descuento adicional»."
	)


def error_cuadre(total_dte, total_factura):
	if abs(total_dte - total_factura) <= DOS:
		return None
	return (
		f"{_no_coincide(total_dte, total_factura)} No se emite, para que el DTE no difiera de la contabilidad. Informa a "
		"soporte."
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


def msg_fecha_02(emision, documento="factura"):
	return (
		f"DTE-FECHA-02: El DTE se validó el {emision:%d/%m/%Y %H:%M} y ya no se puede transmitir con esa fecha (el MH "
		f"acepta hasta un día de diferencia). Cancela la {documento} y emítela de nuevo con la fecha de hoy."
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


def error_tipo_de_item(articulo, tipo):
	if tipo != OTROS_TRIBUTOS:
		return None
	return msg_json_01(
		f"El artículo {articulo} es de tipo 4 (otros tributos por ítem), que el conector no emite. Cambia el «Tipo de "
		"ítem» del artículo o quítalo de la factura."
	)


SIN_COPIA_AL_EMITIR = msg_json_01(
	"El DTE no tiene la copia de los datos tomada al validar el documento. Cancela el documento "
	"y corrígelo (amend) para que el conector tome una copia nueva."
)
SIN_COPIA_AL_VALIDAR = msg_json_01("No se tomó la copia de los datos del DTE al validar el documento.")
SIN_CUENTA_DE_RETENCION = msg_json_01(
	"El cliente retiene el 1 % de IVA a esta empresa y falta la «Cuenta de IVA retenido por "
	"clientes» del Emisor DTE. Pide al técnico que la configure."
)
IVA_SOBRE_EL_NETO = msg_json_01("La fila de IVA tiene que calcularse sobre el total neto (On Net Total).")
