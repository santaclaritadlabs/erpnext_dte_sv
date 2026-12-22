"""Notas de crédito (NCE, tipo 05) y de débito (NDE, tipo 06), versión 4: cuándo se emiten, armado del JSON, y el valor de
la factura con sus notas (ESP-010). La nota ajusta un crédito fiscal: su cliente, su retención y su percepción salen de él.
Lo propio de la nota de débito está en reglas/nde.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento, estados
from erpnext_dte_sv.reglas.ccf import BIEN, TASA_PERCEPCION
from erpnext_dte_sv.reglas.configuracion import (
	DEBITO,
	EXPORTACION,
	FACTURA,
	NOTA_CREDITO,
	NOTA_DEBITO,
	NOTAS,
	RETORNO,
	VERSIONES,
)
from erpnext_dte_sv.reglas.documento import CERO, DOS, OCHO, TASA_RETENCION, TRIBUTO_IVA, fecha_sv, miles, r
from erpnext_dte_sv.reglas.plazos import mas_meses

MESES = 3  # RF-050 y RF-060: desde la fecha de emisión del crédito fiscal
GENERACION_ELECTRONICA = 2  # CAT-007
# Valores fijos de la nota de crédito v4. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[NOTA_CREDITO], "Versión 4 del esquema fe-nc-v4.json."),
	"tipoDte": (NOTA_CREDITO, "Nota de crédito."),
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
			"noGravado",
			"totalNoGravado",
			"observaciones",
		)
	},
	"fusion": (None, "Sin fusión de empresas."),
	"tipoGeneracion": (GENERACION_ELECTRONICA, "Documento relacionado: un crédito fiscal electrónico."),
	"codTributo": (None, "Por ítem: solo lo lleva un ítem de tipo 4."),
	"tributos": (TRIBUTO_IVA, "Por ítem gravado y en el resumen: el IVA va aparte del precio."),
	"totalIva": (0, "Por ítem y en el resumen: el MH pide el IVA solo en tributos."),
	"codigoRetencionMH": (None, "Resumen."),
}
EMISOR = (
	"nit",
	"nrc",
	"nombre",
	"codActividad",
	"descActividad",
	"nombreComercial",
	"direccion",
	"telefono",
	"correo",
)
RECEPTOR = ("tipoDocumento", "numDocumento", *EMISOR[1:])
RESUMEN = (
	"totalNoSuj",
	"totalExenta",
	"totalGravada",
	"subTotalVentas",
	"totalDescu",
	"tributos",
	"montoTotalOperacion",
	"ivaPerci",
	"totalIva",
	"ivaRete",
	"totalNoGravado",
	"totalPagar",
	"totalLetras",
	"condicionOperacion",
	"observaciones",
	"codigoRetencionMH",
)


# --- Armado ---


def lineas_sin_signo(d):
	"""Las líneas del documento de ERPNext sin signo, con el precio de la línea y su parte del descuento de la factura: la nota no
	tiene descuentos globales. El descuento de ERPNext rebaja todas las líneas en la misma proporción."""
	con_iva = d.get("descuento_con_iva", True)

	def como_el_descuento(l):
		gravada = l["tasa"] == documento.TASA_IVA
		return l["importe"] * (
			documento.factor(iva_incluido=d["iva_incluido"], con_iva=con_iva) if gravada else 1
		)

	total = sum(como_el_descuento(l) for l in d["lineas"])
	parte = abs(Decimal(d.get("descuento") or 0) / total) if total else CERO
	return [
		{
			**l,
			"cantidad": _cantidad(l),
			"precio": abs(l["importe"]) / _cantidad(l),
			"importe": abs(l["importe"]) * (1 - parte),
			"descuento": abs(l["importe"]) * parte,
		}
		for l in d["lineas"]
	]


def _cantidad(l):
	"""La cantidad sin signo. ERPNext admite cantidad 0 para ajustar solo el precio, y la cobra como una unidad."""
	return abs(l["cantidad"]) or Decimal(1)


def quitar_centavo(lineas, sobra, *, iva_incluido, con_iva):
	"""Las líneas con lo que sobra rebajado de la línea mayor. sobra viene como las ventas del DTE, con_iva o sin él; las líneas,
	como las de ERPNext, con iva_incluido o no."""
	mayor = max(range(len(lineas)), key=lambda i: lineas[i]["importe"])
	l = lineas[mayor]
	gravada = l["tasa"] == documento.TASA_IVA
	sobra *= documento.factor(iva_incluido=con_iva, con_iva=iva_incluido) if gravada else 1
	rebajada = {**l, "importe": l["importe"] - sobra, "descuento": l["descuento"] + sobra}
	return [*lineas[:mayor], rebajada, *lineas[mayor + 1 :]]


def _sin_pasar(lineas, iva_incluido, quedan):
	"""Cuerpo y resumen sin el centavo con que la nota pasaría de lo que queda por acreditar. El crédito fiscal redondea su
	descuento en el resumen y la nota lo reparte por línea, así que la devolución completa puede dar un centavo de más, que
	es la holgura del MH (NCT 7.3). Lo que pase de un centavo no se toca: lo detiene error_tope."""
	cuerpo, resumen = documento.calcular({"lineas": lineas, "iva_incluido": iva_incluido}, con_iva=False)
	if not quedan:
		return cuerpo, resumen
	ventas, iva = quedan
	sobra = resumen["subTotalVentas"] - ventas
	if sobra == DOS:
		lineas = quitar_centavo(lineas, sobra, iva_incluido=iva_incluido, con_iva=False)
		cuerpo, resumen = documento.calcular({"lineas": lineas, "iva_incluido": iva_incluido}, con_iva=False)
	exacto = resumen["totalGravada"] * documento.TASA_IVA / 100
	for tributo in resumen["tributos"] or []:
		# Un centavo menos también está en la holgura, si el 13 % no se había redondeado hacia abajo.
		if tributo["valor"] - iva == DOS and exacto <= tributo["valor"]:
			resumen["montoTotalOperacion"] -= DOS
			tributo["valor"] = iva
	return cuerpo, resumen


def calcular(d):
	"""Cuerpo y resumen de la nota. d: lo que pide documento.calcular, con los signos de ERPNext; agente_retencion y
	percibe: si el crédito fiscal llevó retención o percepción; y quedan: por_acreditar sin contar esta nota, None si no tiene tope. Si las llevó,
	la nota aplica el 1 % sin mínimo de USD 100 (art. 162, inciso 11, y art. 163, inciso 8, del Código Tributario)."""
	cuerpo, resumen = _sin_pasar(lineas_sin_signo(d), d["iva_incluido"], d.get("quedan"))
	for c in cuerpo:
		del c["psv"]
		percibe = d.get("percibe") and c["tipoItem"] == BIEN
		c["ivaPerci"] = r(c["ventaGravada"] * TASA_PERCEPCION, OCHO) if percibe else CERO
		c["ivaRete"] = r(c["ventaGravada"] * TASA_RETENCION, OCHO) if d.get("agente_retencion") else CERO
		c["totalIva"] = FIJOS["totalIva"][0]
	for campo in ("ivaPerci", "ivaRete"):
		resumen[campo] = r(sum(c[campo] for c in cuerpo))
	resumen |= {campo: FIJOS[campo][0] for campo in ("totalIva", "codigoRetencionMH")}
	return cuerpo, resumen


def armar(d, fijos=FIJOS):
	"""El JSON de la nota. d: lo que piden calcular y documento.armar, más original: el JSON del crédito fiscal. fijos: los
	valores fijos del tipo de nota."""
	condicion = str(d["original"]["resumen"]["condicionOperacion"])
	return armar_con({**d, "condicion": condicion}, fijos, *calcular(d))


def armar_con(d, fijos, cuerpo, resumen):
	"""El JSON de una nota con su cuerpo y su resumen ya calculados. d: lo que pide armar, y condicion."""
	original = d["original"]["identificacion"]
	for c in cuerpo:
		c["numeroDocumento"] = original["codigoGeneracion"]
	receptor = documento.receptor_con_documento(d["original"]["receptor"])
	relacionado = {
		"tipoDocumento": original["tipoDte"],
		"tipoGeneracion": FIJOS["tipoGeneracion"][0],
		"numeroDocumento": original["codigoGeneracion"],
		"fechaEmision": original["fecEmi"],
	}
	nota = documento.armar(
		{
			**d,
			"emisor": {campo: d["emisor"][campo] for campo in EMISOR},
			"receptor": {campo: receptor[campo] for campo in RECEPTOR},
			"relacionados": [relacionado],
			"tercero": d["original"].get("ventaTercero"),
		},
		fijos,
		cuerpo,
		resumen,
	)
	nota["identificacion"] |= {"fusion": FIJOS["fusion"][0]}
	nota["resumen"] = {campo: resumen[campo] for campo in RESUMEN}
	del nota["otrosDocumentos"]
	return nota


# --- Cuándo se emite una nota (mensajes DTE-NOTA) ---


def _nota_02(texto):
	return f"DTE-NOTA-02: {texto}"


SIN_NOTA_DE_DEBITO = {FACTURA: "factura", EXPORTACION: "factura de exportación"}


def error_sin_nota_de_debito(condicion, factura, tipo):
	"""DTE-NOTA-01: el MH solo relaciona una nota de débito con un crédito fiscal (RF-024). tipo: el del DTE de la factura."""
	if condicion != DEBITO or tipo not in SIN_NOTA_DE_DEBITO:
		return None
	return (
		f"DTE-NOTA-01: La factura {factura} tiene un DTE de tipo {SIN_NOTA_DE_DEBITO[tipo]}, que no admite notas de débito. Si se cobró de menos, "
		"invalida esa factura con el motivo 3 y emite otra con el valor correcto."
	)


def error_original(o):
	"""DTE-NOTA-02. o: condicion (la del documento que ajusta), factura (la de «Return Against»), tipo y estado (los de su
	DTE, None si no tiene), mismo_cliente (y empresa) y mismo_ambiente."""
	factura, que = o["factura"], o["condicion"]
	if not factura:
		boton = "«Nota de débito»" if que == DEBITO else "«Nota de crédito» o «Retorno»"
		return _nota_02(
			f"Esta {que} no dice a qué factura corresponde. Créala desde la factura original, con el botón {boton}."
		)
	if o["estado"] in (None, estados.DESCARTADO):
		return _nota_02(
			f"La factura {factura} no tiene un DTE emitido por el conector, y una {que} solo ajusta uno. Documenta el "
			"ajuste desde el Sitio de Emisores del MH o consulta con tu contador."
		)
	if o["tipo"] in NOTAS:
		return _nota_02(
			f"La factura {factura} es una nota, y una nota solo ajusta un crédito fiscal. Haz el ajuste desde el crédito "
			"fiscal, o invalida esa nota."
		)
	if o["tipo"] == RETORNO:
		return _nota_02(
			f"La factura {factura} es un retorno, que no se ajusta. Si está mal, invalida ese retorno."
		)
	if not o["mismo_cliente"]:
		return _nota_02(
			f"La factura {factura} es de otro cliente o de otra empresa. Usa el cliente y la empresa de la factura original."
		)
	if not o["mismo_ambiente"]:
		return _nota_02(
			f"El DTE de la factura {factura} es de otro ambiente del MH: una nota se emite en el mismo ambiente."
		)
	return {
		estados.RECHAZADO: _nota_02(
			f"El MH rechazó el crédito fiscal de la factura {factura}. Corrige primero el crédito fiscal."
		),
		estados.INVALIDADO: _nota_02(
			f"El crédito fiscal de la factura {factura} está invalidado: ya no se ajusta con una nota."
		),
	}.get(o["estado"])


def limite(emision):
	"""El último día para emitir una nota sobre un crédito fiscal de esa fecha."""
	return mas_meses(emision, MESES)


def error_plazo(factura, emision, fecha, hasta):
	if fecha <= hasta:
		return None
	return (
		f"DTE-NOTA-03: El crédito fiscal de la factura {factura} es del {fecha_sv(emision)}, y una nota se emite como máximo "
		f"tres meses después: el plazo venció el {fecha_sv(hasta)}. Consulta con tu contador cómo documentar este "
		"ajuste."
	)


def montos(resumen):
	"""(ventas sin IVA ya con sus descuentos, IVA) del resumen de un crédito fiscal o de una nota."""
	return (
		Decimal(resumen.get("subTotal", resumen["subTotalVentas"])),
		Decimal(sum(t["valor"] for t in resumen["tributos"] or [])),
	)


def tiene_efecto(estado):
	"""Una nota cuenta desde que se valida, salvo que el MH la rechace, se descarte o se invalide."""
	return estado not in (estados.RECHAZADO, estados.DESCARTADO, estados.INVALIDADO)


def por_acreditar(credito_fiscal, notas):
	"""(ventas, IVA) que las notas de crédito vigentes dejan sin acreditar. credito_fiscal: su resumen; notas: [(tipo,
	estado, resumen)]."""
	return lo_que_queda(credito_fiscal, [n for n in notas if n[0] == NOTA_CREDITO], montos)


def lo_que_queda(original, ajustes, montos_):
	"""Los montos del DTE original menos los de sus ajustes con efecto. ajustes: [(tipo, estado, resumen)]; montos_: la función
	que da los montos de un resumen."""
	restan = [montos_(resumen) for _, estado, resumen in ajustes if tiene_efecto(estado)]
	return tuple(total - sum(ajuste[n] for ajuste in restan) for n, total in enumerate(montos_(original)))


def error_tope(factura, nota, quedan):
	"""DTE-NOTA-04: todas las notas de crédito juntas no pasan de lo que documentó el crédito fiscal (RF-052). nota: su
	resumen; quedan: por_acreditar sin contar esta nota."""
	ventas, iva = montos(nota)
	if ventas <= quedan[0] and iva <= quedan[1]:
		return None
	return (
		f"DTE-NOTA-04: Esta nota acredita USD {miles(ventas)} de ventas y USD {miles(iva)} de IVA, y al crédito fiscal de la "
		f"factura {factura} le quedan por acreditar USD {miles(quedan[0])} de ventas y USD {miles(quedan[1])} de IVA. Reduce "
		"las cantidades o los precios de la nota."
	)


def se_ofrecen(c):
	"""Los tipos de nota o el retorno con botón en la factura. c: estado (del DTE), habilitadas (los ajustes que el emisor
	emite sobre esa factura), puede_crear, en_invalidacion, limite, hoy y quedan (por_acreditar). Una nota de débito no tiene tope."""
	if (
		c["estado"] != estados.PROCESADO
		or not c["puede_crear"]
		or c["en_invalidacion"]
		or c["hoy"] > c["limite"]
	):
		return []
	return [t for t in c["habilitadas"] if t == NOTA_DEBITO or c["quedan"][0] > 0]


# --- La nota espera el sello de su original (NCT 9.2: primero el documento afectado) ---

ESPERA_ORIGINAL = "Esperando el sello del documento original"
NO_HABRA_SELLO = "El documento original no tendrá sello"
ORIGINAL_RECHAZADO = "DTE-NOTA-05"


def espera(estado_del_original):
	"""ESPERA_ORIGINAL mientras el original puede recibir su sello, NO_HABRA_SELLO si ya no, y None si lo tiene."""
	if estado_del_original == estados.PROCESADO:
		return None
	en_camino = (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA)
	return ESPERA_ORIGINAL if estado_del_original in en_camino else NO_HABRA_SELLO


def msg_original_rechazado(nota, factura, estado):
	"""DTE-NOTA-05. estado: el del crédito fiscal."""
	que_hacer = (
		"Cancela la nota, corrige el crédito fiscal y crea la nota de nuevo desde él."
		if estado == estados.RECHAZADO
		else "Cancela la nota: ese crédito fiscal ya no se ajusta."
	)
	return (
		f"{ORIGINAL_RECHAZADO}: La nota {nota} esperaba el sello del crédito fiscal de la factura {factura}, y ese crédito "
		f"fiscal quedó {estado}. {que_hacer}"
	)


# --- El valor de la factura con sus notas ---

# Lo que el crédito fiscal muestra de sus notas: el título de la sección, el texto sin filas y dos de sus columnas.
SECCION = {
	"titulo": "Notas sobre este crédito fiscal",
	"vacia": "Este crédito fiscal no tiene notas.",
	"referencia": "Número de control",
	"documento": "Nota",
}

SIGNO = {NOTA_CREDITO: -1, NOTA_DEBITO: 1, RETORNO: -1}


def valor_ajustado(total, notas):
	"""«Valor ajustado (MH)»: el monto total de la operación de la factura, menos sus notas de crédito o sus
	retornos y más sus notas de débito, solo las que tienen efecto.
	notas: [(tipo, estado, monto total de la operación)]."""
	return total + sum(SIGNO[tipo] * monto for tipo, estado, monto in notas if tiene_efecto(estado))
