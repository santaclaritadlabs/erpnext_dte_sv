"""«Deshacer» (ESP-026): qué registros recuperados se cancelan para cargarlos otra vez. Reglas puras."""

from erpnext_dte_sv.reglas.estados import PROCESADO

SIN_MOTIVO = "DTE-CARGA-14: Escribe por qué se deshace. Queda en la bitácora."


def orden(d):
	"""Una nota se cancela antes que su factura y, entre iguales, primero lo último que se registró: las existencias no quedan en negativo a
	medio camino. d: posting_date y creation, y is_return e is_debit_note si es una factura."""
	es_nota = bool(d.get("is_return") or d.get("is_debit_note"))
	return (not es_nota, -d["posting_date"].toordinal(), -d["creation"].timestamp())


def error_de(nombre, *, validado, recuperado, estados, invalidandose):
	"""Por qué un documento no se deshace, o None. recuperado: con «DTE recuperado» si emite DTE, o de una carga si no. estados: los de sus
	DTE."""
	if not validado:
		return f"DTE-CARGA-15: {nombre} no está validado."
	if not recuperado:
		return (
			f"DTE-CARGA-16: {nombre} no es un registro recuperado, y solo esos se deshacen. Una venta se invalida ante el MH o se corrige "
			"con una nota de crédito."
		)
	if invalidandose or any(estado != PROCESADO for estado in estados):
		return f"DTE-CARGA-17: El DTE de {nombre} se invalidó o se está invalidando. Ya no se carga otra vez."


def msg_nota_normal(nombre, nota):
	return f"DTE-CARGA-18: {nombre} tiene la nota o devolución {nota}, que no es recuperada, y ya no se puede deshacer."


def msg_no_se_deshizo(nombre, motivo):
	return f"DTE-CARGA-19: No se deshizo ninguno, porque {nombre} no se puede cancelar: {motivo}"
