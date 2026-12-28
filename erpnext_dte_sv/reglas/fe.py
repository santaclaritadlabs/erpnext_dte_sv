"""Factura electrónica (FE, tipo 01, versión 2): lo propio de la factura, armado del JSON y sus revisiones al validar
(ESP-007). Lo que comparte con los demás tipos está en reglas/documento.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import calculo, documento, turismo
from erpnext_dte_sv.reglas.configuracion import FACTURA, VERSIONES
from erpnext_dte_sv.reglas.documento import miles
from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT

# Valores fijos de la FE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[FACTURA], "Versión 2 del esquema fe-f-v2.json."),
	"tipoDte": (FACTURA, "Factura."),
	**documento.FIJOS,
	"codTributo": (None, "Por ítem: el IVA va incluido en el precio."),
	"tributos": (
		None,
		f"Por ítem y en el resumen: el IVA va incluido en el precio. El alojamiento lleva el {turismo.TRIBUTO}, turismo {turismo.TASA} %.",
	),
}
UMBRAL_IDENTIFICACION = Decimal(25000)  # Código Tributario art. 119-G, Decreto 94 de 2024


def calcular(d):
	"""Cuerpo y resumen con el IVA incluido y con su retención. d: lo que pide calculo.calcular, más agente_retencion."""
	cuerpo, resumen = calculo.calcular(d, con_iva=True)
	resumen["ivaRete"] = calculo.retencion(resumen, d.get("agente_retencion"))
	return cuerpo, resumen


def armar(d):
	"""El JSON de la FE v2. d: lo que piden calcular y documento.armar."""
	return documento.armar(d, FIJOS, *calcular(d))


# --- Revisiones al validar la factura (mensajes DTE-FE) ---


def error_cliente(v):
	"""DTE-FE-01 y DTE-FE-06. v: total (antes de la retención), receptor, retiene (el cliente) y cliente (su nombre)."""
	return error_receptor(v["total"], v["receptor"], v["cliente"]) or error_retencion_sin_documento(
		v["retiene"], v["receptor"], v["cliente"]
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
