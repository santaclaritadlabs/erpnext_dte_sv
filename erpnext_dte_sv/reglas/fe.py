"""Factura electrónica (FE, tipo 01, versión 2): lo propio de la factura, armado del JSON y sus revisiones al validar
(ESP-007). Lo que comparte con los demás tipos está en reglas/documento.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas.documento import (
	CERO,
	calcular,
	miles,
	pagos,
	retencion,
	total_en_letras,
)
from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT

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
UMBRAL_IDENTIFICACION = Decimal(25000)  # Código Tributario art. 119-G, Decreto 94 de 2024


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


# --- Revisiones al validar la factura (mensajes DTE-FE) ---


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


def error_retencion_sin_documento(retiene, receptor_, cliente):
	if not retiene or identificado(receptor_):
		return None
	return (
		f"DTE-FE-06: El cliente {cliente} le retiene el 1 % de IVA a esta empresa, pero no tiene NIT ni DUI. "
		"Complétalo en el cliente."
	)
