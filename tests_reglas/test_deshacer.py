"""«Deshacer» (ESP-026): qué se cancela, en qué orden y por qué no."""

import datetime

from erpnext_dte_sv.reglas import deshacer

BIEN = {"validado": True, "recuperado": True, "estados": ["Procesado"], "invalidandose": False}


def test_que_se_deshace():
	assert deshacer.error_de("F-1", **BIEN) is None
	assert deshacer.error_de("F-1", **{**BIEN, "estados": []}) is None
	assert deshacer.error_de("F-1", **{**BIEN, "validado": False}) == "DTE-CARGA-15: F-1 no está validado."
	assert deshacer.error_de("F-1", **{**BIEN, "recuperado": False}) == (
		"DTE-CARGA-16: F-1 no es un registro recuperado, y solo esos se deshacen. Una venta se invalida ante el MH o se corrige con una "
		"nota de crédito."
	)
	for cambio in ({"estados": ["Procesado", "Invalidado"]}, {"invalidandose": True}):
		assert deshacer.error_de("F-1", **{**BIEN, **cambio}) == (
			"DTE-CARGA-17: El DTE de F-1 se invalidó o se está invalidando. Ya no se carga otra vez."
		)


def test_los_textos():
	assert deshacer.SIN_MOTIVO == "DTE-CARGA-14: Escribe por qué se deshace. Queda en la bitácora."
	assert deshacer.msg_nota_normal("F-1", "N-1") == (
		"DTE-CARGA-18: F-1 tiene la nota o devolución N-1, que no es recuperada, y ya no se puede deshacer."
	)
	assert deshacer.msg_no_se_deshizo("F-1", "No hay existencias.") == (
		"DTE-CARGA-19: No se deshizo ninguno, porque F-1 no se puede cancelar: No hay existencias."
	)


def test_el_orden_en_que_se_cancelan():
	"""Una nota antes que su factura y, entre iguales, primero lo último que se registró."""

	def d(nombre, dia=1, hora=0, **kw):
		return {
			"name": nombre,
			"posting_date": datetime.date(2027, 1, dia),
			"creation": datetime.datetime(2027, 1, 5, hora),
			**kw,
		}

	documentos = [
		d("venta", 2),
		d("venta posterior", 3),
		d("venta del mismo día", 2, 1),
		d("devolución", is_return=1),
		d("nota de débito", hora=1, is_debit_note=1),
	]
	assert [x["name"] for x in sorted(documentos, key=deshacer.orden)] == [
		"nota de débito",
		"devolución",
		"venta posterior",
		"venta del mismo día",
		"venta",
	]
