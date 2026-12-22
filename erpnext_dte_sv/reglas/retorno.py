"""Evento de Retorno (ER, tipo 18, versión 1) sobre una factura (ESP-010), una factura de exportación (ESP-011) o una
factura de sujeto excluido (ESP-012): cuándo se emite y armado del JSON. Reporta los bienes que vuelven, los reembolsos y
los depósitos de envases; la factura sigue vigente (NCT 13.3)."""

import datetime

from erpnext_dte_sv.reglas import documento, estados, fex, notas
from erpnext_dte_sv.reglas.configuracion import EXPORTACION, RETORNO, SUJETO_EXCLUIDO, VERSIONES
from erpnext_dte_sv.reglas.documento import (
	CERO,
	CONTADO,
	DOS,
	TASA_RETENCION,
	fecha_sv,
	miles,
	monto_total,
	r,
)
from erpnext_dte_sv.reglas.fse import TASA_RENTA
from erpnext_dte_sv.reglas.plazos import FIN_DEL_DIA, MEDICAMENTOS, mas_meses

MESES = 3  # MF X: desde la emisión de la factura; NCT 13.3, cuadro 8: desde su sello
MESES_MEDICAMENTOS = 24  # MF X: desde la emisión, con una actividad de MEDICAMENTOS
# Valores fijos del retorno v1. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[RETORNO], "Versión 1 del esquema fe-eret-v1.json."),
	"tipoEvento": (RETORNO, "Evento de Retorno."),
	**{
		campo: documento.FIJOS[campo]
		for campo in (
			"tipoModelo",
			"tipoOperacion",
			"tipoContingencia",
			"motivoContin",
			"tipoMoneda",
			"codDomiciliado",
			"apendice",
			"psv",
			"noGravado",
			"totalNoGravado",
			"saldoFavor",
		)
	},
	"fusion": (None, "Sin fusión de empresas."),
	"compraTercero": (None, "Sin compras por cuenta de terceros."),
	"recintoFiscal, tipoRegimen, regimen, tipoItemExpor": (
		None,
		"Emisor: vacíos; en una exportación, los de su factura.",
	),
	"codPais, nombrePais": (None, "Cliente: vacíos; en una exportación, los de su factura."),
	"codTributo": (None, "Por ítem: sin tributos especiales."),
	"tributos": (
		None,
		f"Por ítem y en el resumen: vacío, porque el IVA va incluido en el precio; en una exportación, {fex.TRIBUTO_EXPORTACION} en "
		"0.00.",
	),
	"seguro, flete": (
		0,
		"Por ítem y en el resumen: en una exportación, lo que la devolución trae de esos cargos, repartido por el valor de "
		"cada ítem.",
	),
	"totalNoOnerosas": (0, "Resumen: sin operaciones no onerosas."),
}
EMISOR = ("nit", "nombre", "codEstableMH", "codEstable", "codPuntoVentaMH", "codPuntoVenta")
DE_EXPORTACION = ("recintoFiscal", "tipoRegimen", "regimen", "tipoItemExpor")
RECEPTOR = ("tipoDocumento", "numDocumento", "nombre", "codPais", "nombrePais", "telefono", "correo")
CARGOS = {"seguro": "totalSeguro", "flete": "totalFlete"}  # por ítem: en el resumen
RESUMEN = (
	"totalNoSuj",
	"totalExenta",
	"totalGravada",
	"totalCompraExcluidos",
	"subTotalVentas",
	"tributos",
	"montoTotalOperacion",
	"ivaRete",
	"reteRenta",
	"totalNoGravado",
	"totalPagar",
	"totalLetras",
	"totalIva",
	"saldoFavor",
	*CARGOS.values(),
)
EN_CERO = ("totalNoOnerosas",)


# --- Armado ---


def calcular(d):
	"""Cuerpo y resumen del retorno, con el IVA incluido como la factura. d: lo que pide documento.calcular, con los signos de
	ERPNext; original: el JSON del DTE que se retorna: una exportación va a tasa cero, con su seguro y su flete;
	agente_retencion: si la factura llevó retención (sin mínimo de USD 100, como en las notas); con_renta, en cada línea de
	una compra: si se le retuvo renta; y quedan: por_acreditar sin contar este retorno, None si no se revisa."""
	lineas, iva_incluido = notas.lineas_sin_signo(d), d["iva_incluido"]
	tipo = documento.tipo(d["original"])
	ventas = fex.a_tasa_cero if tipo == EXPORTACION else documento.calcular
	cargos = {campo: -r(d.get(campo) or 0) for campo in CARGOS}
	cuerpo, resumen = ventas({"lineas": lineas, "iva_incluido": iva_incluido}, con_iva=True)
	# La factura redondea su descuento en el resumen y el retorno lo reparte por línea: devolver todo puede dar un centavo
	# de más, la holgura del MH (NCT 7.3). Lo que pase de un centavo lo detiene error_tope.
	quedan = d.get("quedan")
	if quedan and resumen["montoTotalOperacion"] + sum(cargos.values()) - quedan[0] == DOS:
		lineas = notas.quitar_centavo(lineas, DOS, iva_incluido=iva_incluido, con_iva=True)
		cuerpo, resumen = ventas({"lineas": lineas, "iva_incluido": iva_incluido}, con_iva=True)
	resumen["montoTotalOperacion"] += sum(cargos.values())
	for campo, total in cargos.items():
		resumen[CARGOS[campo]] = total
		_repartir_cargo(cuerpo, campo, total)
	tasa = TASA_RETENCION if d.get("agente_retencion") else CERO
	resumen["ivaRete"] = r(documento.base_de_retencion(resumen) * tasa)
	_repartir(cuerpo, "ivaRete", resumen["ivaRete"], [c["ventaGravada"] for c in cuerpo])
	resumen["totalCompraExcluidos"] = resumen["reteRenta"] = CERO
	for c in cuerpo:
		c |= {"compra": CERO, "reteRenta": CERO}
	if tipo == SUJETO_EXCLUIDO:
		_pasar_a_compra(cuerpo, resumen, d)
	return cuerpo, resumen


def _repartir_cargo(cuerpo, campo, total):
	"""El seguro o el flete por línea, en proporción a su venta; la última lleva lo que falta para el total."""
	gravada, queda = sum(c["ventaGravada"] for c in cuerpo), total
	for c in cuerpo[:-1]:
		c[campo] = min(r(total * c["ventaGravada"] / gravada), queda) if gravada else CERO
		queda -= c[campo]
	cuerpo[-1][campo] = queda


def _pasar_a_compra(cuerpo, resumen, d):
	"""Una compra a un sujeto excluido no lleva IVA: se calcula como una venta exenta y va en su propia columna. La renta es la
	de las líneas a las que se les retuvo (Anexo V, campo 86), sin pasar de la que queda de la compra."""
	for c in cuerpo:
		c["compra"], c["ventaExenta"] = c["ventaExenta"], CERO
	resumen["totalCompraExcluidos"], resumen["totalExenta"] = resumen["totalExenta"], CERO
	con_renta = [c["compra"] if l["con_renta"] else CERO for c, l in zip(cuerpo, d["lineas"], strict=True)]
	queda = d["quedan"][1] if d.get("quedan") else d["original"]["resumen"]["reteRenta"]
	resumen["reteRenta"] = min(r(sum(con_renta) * TASA_RENTA), queda)
	_repartir(cuerpo, "reteRenta", resumen["reteRenta"], con_renta)


def _repartir(cuerpo, campo, total, bases):
	"""La retención de campo (total) se calcula una vez sobre el resumen, como en la factura, y el esquema solo admite centavos
	por línea: cada una, con lo que aporta en bases, lleva lo que falta para el acumulado hasta ella, y así suman el total."""
	suma = sum(bases)
	acumulada = puesta = CERO
	for c, base in zip(cuerpo, bases, strict=True):
		acumulada += base
		c[campo] = r(total * acumulada / suma) - puesta if suma else CERO
		puesta += c[campo]


def armar(d):
	"""El JSON del retorno. d: lo que pide calcular, identificacion, emisor (con los códigos del MH del establecimiento y del
	punto de venta) y original: el JSON de la factura."""
	original = d["original"]["identificacion"]
	cuerpo, resumen = calcular(d)
	for c in cuerpo:
		del c["numeroDocumento"]
		c["codigoGeneracion"] = original["codigoGeneracion"]
	retorno = documento.armar(
		{**d, "identificacion": {**d["identificacion"], "numeroControl": None}, "receptor": None}
		| {"condicion": CONTADO},
		{**FIJOS, "tipoDte": FIJOS["tipoEvento"]},
		cuerpo,
		resumen,
	)
	ident = retorno["identificacion"]
	del ident["numeroControl"], ident["tipoDte"]
	receptor = d["original"]["receptor"] or {}
	return {
		"identificacion": ident | {campo: FIJOS[campo][0] for campo in ("tipoEvento", "fusion")},
		"documentoRelacionado": [
			{
				"tipoDocumento": original["tipoDte"],
				"codigoGeneracion": original["codigoGeneracion"],
				"fechaEmision": original["fecEmi"],
			}
		],
		"emisor": {campo: d["emisor"][campo] for campo in EMISOR}
		# Los de la FEXE, aunque la factura de ERPNext haya cambiado (MF X, nota). Una factura no los tiene.
		| {campo: d["original"]["emisor"].get(campo) for campo in DE_EXPORTACION},
		"documento": {campo: receptor.get(campo) for campo in RECEPTOR},
		"ventaTercero": d["original"].get("ventaTercero"),
		"compraTercero": FIJOS["compraTercero"][0],
		"cuerpoDocumento": retorno["cuerpoDocumento"],
		"resumen": {campo: resumen[campo] for campo in RESUMEN} | dict.fromkeys(EN_CERO, CERO),
		"apendice": retorno["apendice"],
	}


# --- Cuándo se emite un retorno (mensajes DTE-RET) ---


def error_original(o):
	"""DTE-RET-01: la factura que se retorna. o: lo mismo que pide notas.error_original y contraparte, «cliente» o
	«proveedor»."""
	razones = (
		(
			not o["mismo_cliente"],
			f"es de otro {o['contraparte']} o de otra empresa. Usa el {o['contraparte']} y la empresa de la factura original",
		),
		(
			not o["mismo_ambiente"],
			"tiene su DTE en otro ambiente del MH, y un retorno se emite en el mismo ambiente",
		),
		(
			o["estado"] == estados.RECHAZADO,
			"tiene un DTE que el MH rechazó. Corrige primero la factura",
		),
		(o["estado"] == estados.INVALIDADO, "tiene el DTE invalidado: ya no admite un retorno"),
		(
			o["estado"] == estados.DESCARTADO,
			"no tiene un DTE emitido, y un retorno solo se hace sobre uno. Consulta con tu contador cómo documentar la "
			"devolución",
		),
	)
	razon = next((razon for falla, razon in razones if falla), None)
	return razon and f"DTE-RET-01: La factura {o['factura']} {razon}."


def limite(tipo, emision, sello, actividad):
	"""«Retornar hasta»: el fin del último día para emitir y transmitir un retorno sobre la factura, el más próximo de sus dos
	plazos. sello: su fecha, None si todavía no lo tiene. actividad: la del emisor en el JSON de la factura. Los medicamentos
	no alargan el de una factura de sujeto excluido (MF X)."""
	medicamentos = tipo != SUJETO_EXCLUIDO and actividad in MEDICAMENTOS
	desde_emision = mas_meses(emision, MESES_MEDICAMENTOS if medicamentos else MESES)
	ultimo = min(desde_emision, mas_meses(sello, MESES)) if sello else desde_emision
	return datetime.datetime.combine(ultimo, FIN_DEL_DIA)


def error_plazo(factura, emision, fecha, hasta):
	"""DTE-RET-02."""
	if fecha <= hasta:
		return None
	return (
		f"DTE-RET-02: La factura {factura} es del {fecha_sv(emision)} y admitía retornos hasta el {fecha_sv(hasta)}. Consulta "
		"con tu contador cómo documentar esta devolución."
	)


# Lo que la factura muestra de sus retornos: el título de la sección, el texto sin filas y dos de sus columnas.
SECCION = {
	"titulo": "Retornos sobre esta factura",
	"vacia": "Esta factura no tiene retornos.",
	"referencia": "Código de generación",
	"documento": "Devolución",
}


def montos(resumen):
	"""(monto total, renta retenida) de la factura o de uno de sus retornos."""
	return monto_total(resumen), resumen.get("reteRenta", CERO)


def por_acreditar(factura, retornos):
	"""(monto total, renta) que los retornos vigentes dejan por retornar. factura: su resumen; retornos: [(tipo, estado, resumen)]."""
	return notas.lo_que_queda(factura, retornos, montos)


def error_tope(factura, retorno, quedan):
	"""DTE-RET-03: todos los retornos juntos no pasan del monto total de la factura (MF X, condición 4). retorno: su resumen."""
	monto = retorno["montoTotalOperacion"]
	if monto <= quedan[0]:
		return None
	return (
		f"DTE-RET-03: Este retorno es por USD {miles(monto)} y a la factura {factura} le quedan USD {miles(quedan[0])} por "
		"retornar. Reduce las cantidades o los precios del retorno."
	)


ORIGINAL_RECHAZADO = "DTE-RET-04"


def msg_original_rechazado(retorno, factura, estado):
	"""DTE-RET-04. estado: el de la factura."""
	que_hacer = (
		"Cancela la devolución, corrige la factura y crea la devolución de nuevo desde ella."
		if estado == estados.RECHAZADO
		else "Cancela la devolución: esa factura ya no admite un retorno."
	)
	return (
		f"{ORIGINAL_RECHAZADO}: El retorno {retorno} esperaba el sello de la factura {factura}, y su DTE quedó {estado}. "
		f"{que_hacer}"
	)
