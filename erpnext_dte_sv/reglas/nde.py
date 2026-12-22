"""Nota de Débito Electrónica (NDE, tipo 06, versión 4): lo que cambia de la nota de crédito (reglas/notas.py)."""

from erpnext_dte_sv.reglas import documento, notas
from erpnext_dte_sv.reglas.configuracion import NOTA_DEBITO, VERSIONES

# Valores fijos de la nota de débito v4. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	**notas.FIJOS,
	"version": (VERSIONES[NOTA_DEBITO], "Versión 4 del esquema fe-nd-v4.json."),
	"tipoDte": (NOTA_DEBITO, "Nota de débito."),
	"numPagoElectronico": documento.FIJOS["numPagoElectronico"],
}
calcular = notas.calcular
error_cliente = notas.error_cliente


def armar(d):
	nota = notas.armar(d, FIJOS)
	nota["resumen"]["numPagoElectronico"], _ = FIJOS["numPagoElectronico"]
	return nota
