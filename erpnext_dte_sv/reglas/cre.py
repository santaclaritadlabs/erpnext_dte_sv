"""Comprobante de Retención Electrónico (CRE, tipo 07, versión 2): lo que emite la empresa que le retiene a un proveedor el 1 %
de IVA (ESP-012; art. 162 CT). La empresa es el emisor y el proveedor, el receptor."""

import re

from erpnext_dte_sv.reglas import documento, plazos
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL, FACTURA, RETENCION, VERSIONES
from erpnext_dte_sv.reglas.documento import CERO, TASA_IVA, TASA_RETENCION, UMBRAL_RETENCION, miles, r

# Valores fijos del CRE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[RETENCION], "Versión 2 del esquema fe-cr-v2.json."),
	"tipoDte": (RETENCION, "Comprobante de retención."),
	**{
		campo: documento.FIJOS[campo]
		for campo in (
			"tipoModelo",
			"tipoOperacion",
			"tipoContingencia",
			"motivoContin",
			"tipoMoneda",
			"observaciones",
			"apendice",
		)
	},
	"fusion": (None, "Esta versión no documenta fusiones."),
	"nombreComercial": (None, "Receptor: ERPNext no guarda el nombre comercial del proveedor."),
	"codigoRetencionMH": ("22", "Retención de IVA del 1 % (CAT-006)."),
	"totalIva": (CERO, "El MH lo exige en 0.00 con el código 22."),
}
EMISOR = (
	"nit",
	"nrc",
	"nombre",
	"codActividad",
	"descActividad",
	"nombreComercial",
	"direccion",
	"codEstable",
	"codPuntoVenta",
	"telefono",
	"correo",
)

# --- Lo que el proveedor entregó ---

# «Documento del proveedor» de la compra, con su código de CAT-002. Con otro documento no se retiene.
CREDITO_DEL_PROVEEDOR, FACTURA_DEL_PROVEEDOR = "Comprobante de crédito fiscal", "Factura"
TIPOS = {CREDITO_DEL_PROVEEDOR: CREDITO_FISCAL, FACTURA_DEL_PROVEEDOR: FACTURA}
OTRO = "Otro"
DOCUMENTOS = (*TIPOS, OTRO)
EN_PAPEL, ELECTRONICO = 1, 2  # CAT-007, tipo de generación
CODIGO_DE_GENERACION = re.compile(r"[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}")


def numero(texto):
	"""«Supplier Invoice No» como va en el CRE: un código de generación, siempre en mayúsculas."""
	texto = (texto or "").strip()
	return texto.upper() if CODIGO_DE_GENERACION.fullmatch(texto.upper()) else texto


def tipo_de_generacion(numero_):
	"""Un código de generación es de un DTE; cualquier otro número, de un documento de papel."""
	return ELECTRONICO if CODIGO_DE_GENERACION.fullmatch(numero_) else EN_PAPEL


# --- Cuánto se retiene ---

NO_APLICA = "N/A"  # marca «no aplica» de ERPNext en la plantilla de impuestos del artículo


def tasa_de_linea(filas, del_articulo):
	"""La tasa de IVA de una línea, o None si la compra no lleva el IVA aparte y la plantilla del artículo no la hace exenta.
	filas: [(cuenta, tasa)] de IVA de la compra; del_articulo: {cuenta: tasa} de esa plantilla, que manda sobre la fila."""
	propias = {cuenta: 0 if tasa == NO_APLICA else tasa for cuenta, tasa in del_articulo.items()}
	if not filas:
		return CERO if propias and not any(propias.values()) else None
	return max(propias.get(cuenta, tasa) for cuenta, tasa in filas)


def base(documento_, lineas):
	"""La venta gravada neta del documento del proveedor. lineas: [(neto, tasa)], con el IVA que la compra lleva aparte, None si
	no tiene ninguna fila de IVA. Así se registra una factura, que trae el IVA dentro del precio; un crédito fiscal sin IVA no
	tiene venta gravada."""
	aparte = sum(neto for neto, tasa in lineas if tasa)
	dentro = sum(neto for neto, tasa in lineas if tasa is None)
	return r(aparte + (0 if documento_ == CREDITO_DEL_PROVEEDOR else dentro / (1 + TASA_IVA / 100)))


def retencion(documento_, lineas):
	"""(base, IVA retenido) de una compra a un proveedor al que la empresa le retiene; None si no se retiene: con otro documento o
	con una base menor que USD 100.00 (art. 162 CT, inciso 2)."""
	base_ = CERO if documento_ == OTRO else base(documento_, lineas)
	return (base_, r(base_ * TASA_RETENCION)) if base_ >= UMBRAL_RETENCION else None


# --- Armado ---


def fecha_de_emision(del_proveedor, de_la_compra):
	"""El CRE lleva una fecha del mismo mes que el documento del proveedor (NCT Anexo IV, campo 81, regla 2): la de la compra o, si
	ese documento es de un mes anterior, la del documento."""
	return del_proveedor if es_de_otro_mes(del_proveedor, de_la_compra) else de_la_compra


def es_de_otro_mes(del_proveedor, de_la_compra):
	return bool(del_proveedor) and plazos.mes_siguiente(del_proveedor) <= de_la_compra


def calcular(d):
	"""Cuerpo y resumen. d: retencion (base, IVA retenido), documento («Documento del proveedor»), numero y fecha de ese documento, y
	compra, el nombre de la compra en ERPNext."""
	base_, retenido = d["retencion"]
	linea = {
		"numItem": 1,
		"tipoDte": TIPOS[d["documento"]],
		"tipoGeneracion": tipo_de_generacion(d["numero"]),
		"numeroDocumento": d["numero"],
		"fechaEmision": str(d["fecha"]),
		"montoSujetoGrav": base_,
		"codigoRetencionMH": FIJOS["codigoRetencionMH"][0],
		"ivaRetenido": retenido,
		"descripcion": f"Compra {d['compra']}",
	}
	return [linea], {
		"totalSujetoRetencion": base_,
		"totalIva": FIJOS["totalIva"][0],
		"totalIvaRetenido": retenido,
		"totalLetras": documento.total_en_letras(retenido),
		"observaciones": FIJOS["observaciones"][0],
	}


def armar(d):
	"""El JSON del CRE v2. d: lo que pide calcular, identificacion, emisor y receptor."""
	cuerpo, resumen = calcular(d)
	fijo = {campo: valor for campo, (valor, _) in FIJOS.items()}
	return {
		"identificacion": documento.identificacion(d["identificacion"], fijo) | {"fusion": fijo["fusion"]},
		"emisor": {campo: d["emisor"][campo] for campo in EMISOR},
		"receptor": d["receptor"] | {"nombreComercial": fijo["nombreComercial"]},
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		"apendice": fijo["apendice"],
	}


# --- Revisiones al validar la compra (mensajes DTE-CRE) ---

CRE_03, CRE_04 = "DTE-CRE-03", "DTE-CRE-04"
SIN_CUENTA = (
	f"{CRE_03}: La empresa le retiene a este proveedor el 1 % de IVA y falta la «Cuenta de IVA retenido a proveedores» del Emisor "
	"DTE. Pide al técnico que la configure."
)
FILA_REPETIDA = "La retención del 1 % ya la agrega el conector; se quitó la fila repetida."
DATOS_DEL_DOCUMENTO = (
	("documento", "el «Documento del proveedor»"),
	("numero", "su número («Supplier Invoice No»)"),
	("fecha", "su fecha («Supplier Invoice Date»)"),
)
DATOS_DEL_PROVEEDOR = (
	("nombre", "su nombre", "el proveedor"),
	("tipoDocumento", "su tipo de documento de identificación", "el proveedor"),
	("numDocumento", "su NIT (Tax ID)", "el proveedor"),
	("codActividad", "su actividad económica", "el proveedor"),
	("direccion", "el distrito de su dirección", "la dirección del proveedor"),
)


def error_documento(d):
	"""DTE-CRE-01. d: documento, numero y fecha del documento del proveedor."""
	faltan = [nombre for campo, nombre in DATOS_DEL_DOCUMENTO if not d[campo]]
	if not faltan:
		return None
	falta, llenar = documento.datos_que_faltan(faltan)
	return (
		f"DTE-CRE-01: La empresa le retiene a este proveedor el 1 % de IVA, y para el comprobante de retención {falta}. {llenar} "
		"en la compra. Si el proveedor no dio un crédito fiscal ni una factura, elige «Otro» en «Documento del proveedor»."
	)


def error_proveedor(receptor, proveedor):
	"""DTE-CRE-02. receptor: el de documento.receptor; proveedor: su nombre."""
	faltan = documento.faltan_del_proveedor(receptor, DATOS_DEL_PROVEEDOR)
	return faltan and f"DTE-CRE-02: Para emitir el comprobante de retención a {proveedor} {faltan}"


def error_fila(en_la_compra, retenido):
	"""DTE-CRE-05: en_la_compra, lo que deduce la fila de retención."""
	if en_la_compra == retenido:
		return None
	return (
		f"DTE-CRE-05: La fila de retención de IVA de la compra deduce ${miles(en_la_compra)} y el conector calcula "
		f"${miles(retenido)}. Guarda la compra de nuevo y deja el monto del conector: el comprobante de retención debe "
		"coincidir con la compra."
	)


def error_repetido(proveedor, numero_, otra_compra):
	"""DTE-CRE-08: otra_compra, la que ya tiene un CRE vigente por el mismo documento."""
	if not otra_compra:
		return None
	return (
		f"DTE-CRE-08: La compra {otra_compra} ya tiene un comprobante de retención por el documento {numero_} de {proveedor}. "
		"Revisa si esta compra ya se registró."
	)


def aviso_otro_mes(d):
	"""DTE-CRE-04: lo que se confirma si el documento del proveedor es de un mes anterior. d: retencion, documento y fecha."""
	return (
		f"{CRE_04}: {_el_documento(d['documento'])} del proveedor es del {d['fecha']:%d/%m/%Y}. El comprobante de retención saldrá con "
		f"esa fecha, porque el MH lo exige en el mismo mes. La retención de ${miles(d['retencion'][1])} va en el F07 de "
		f"{plazos.periodo(d['fecha'])}; si ya se presentó, hay que presentar una modificatoria."
	)


def aviso_del_total(documento_, total):
	"""Lo que la compra muestra junto a su total."""
	return (
		f"Total a pagar al proveedor: ${miles(total)}. Debe coincidir con el total a pagar de su "
		f"{(documento_ or CREDITO_DEL_PROVEEDOR).lower()}."
	)


def _el_documento(documento_):
	return "La factura" if documento_ == FACTURA_DEL_PROVEEDOR else "El crédito fiscal"
