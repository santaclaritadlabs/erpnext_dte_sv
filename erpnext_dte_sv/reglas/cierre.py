"""Lo que no se puede registrar ni cambiar cuando el período contable está cerrado, ni en uno que no ha llegado."""

from erpnext_dte_sv.reglas import documento, plazos


def error_cambiar_cuenta(fecha, cerrado):
	"""DTE-CIERRE-01."""
	if cerrado:
		return (
			f"DTE-CIERRE-01: {plazos.periodo(fecha).capitalize()} está cerrado y la contabilidad no cambiaría. Abre el período "
			"antes de cambiar la cuenta."
		)


def error_de_compra(fecha, hoy, *, cerrado, recuperada):
	"""DTE-FECHA-03 y DTE-CIERRE-02, al validar una compra. recuperada: si ya estaba registrada antes de perder los datos."""
	if fecha > hoy:
		return f"DTE-FECHA-03: La fecha contable {documento.fecha_sv(fecha)} es futura. Escribe la de hoy o una anterior."
	if cerrado and not recuperada:
		return (
			f"DTE-CIERRE-02: {plazos.periodo(fecha).capitalize()} está cerrado y solo admite compras recuperadas. Usa una fecha de un mes "
			"abierto o pide al contador que lo abra."
		)
