"""Lo que no se puede cambiar cuando el período contable está cerrado."""

from erpnext_dte_sv.reglas import plazos


def error_cambiar_cuenta(fecha, cerrado):
	"""DTE-CIERRE-01."""
	if cerrado:
		return (
			f"DTE-CIERRE-01: {plazos.periodo(fecha).capitalize()} está cerrado y la contabilidad no cambiaría. Abre el período "
			"antes de cambiar la cuenta."
		)
