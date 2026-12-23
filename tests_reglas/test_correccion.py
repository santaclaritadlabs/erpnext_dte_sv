"""ESP-013: «Corregir NRE», la nota nueva desde la misma entrega."""

import datetime

from erpnext_dte_sv.reglas import acciones, estados
from erpnext_dte_sv.reglas import correccion as rcn


def linea(ahora, antes=40, entera=False, **kw):
	return {"articulo": "Cemento", "antes": antes, "ahora": ahora, "entera": entera, **kw}


def test_las_cantidades_solo_bajan():
	for lineas in ([linea(38)], [linea(40)], [linea(0), linea(5, 5)], [linea(0, entera=True), linea(1)]):
		assert rcn.error_de_cantidades(lineas) is None
	for ahora in (41, -1):
		assert rcn.error_de_cantidades([linea(ahora)]) == (
			"DTE-NRE-10: Cemento: la cantidad solo puede bajar, de 40 hasta 0. Lo que salió de más va en otra nota de entrega, con su "
			"propia nota de remisión."
		)
	assert rcn.error_de_cantidades([linea(38, entera=True)]) == (
		"DTE-NRE-10: Cemento lleva lotes o números de serie, y el conector no sabe cuáles no salieron. Pon 0 para quitar la línea y haz "
		"una nota de entrega nueva con los correctos."
	)
	assert rcn.error_de_cantidades([linea(40, entera=True)]) is None
	assert rcn.error_de_cantidades([linea(0)]) == (
		"DTE-NRE-10: La nota corregida queda sin bienes. Si la entrega no se hizo, usa «Invalidar DTE» con el motivo 2."
	)


def test_textos():
	assert rcn.SIN_CAMBIOS == (
		"DTE-NRE-10: La nota corregida quedaría igual a la que tiene sello. Cambia una cantidad, el transporte, el título o la "
		"dirección, o corrige antes el dato en el cliente."
	)
	assert (
		rcn.DIRECCION_AJENA
		== "DTE-NRE-10: La dirección de entrega no es del cliente. Elige una de sus direcciones."
	)
	assert rcn.TITULO_AJENO == "DTE-NRE-10: Una nota de entrega solo va a título de «Propiedad» u «Otros»."
	assert rcn.SOLO_ENTREGAS == (
		"«Corregir NRE» es solo para la nota de remisión con sello de una nota de entrega."
	)
	assert rcn.msg_rechazada("C", "MAT-DN-1", "falta algo", datetime.datetime(2026, 12, 24, 9, 30)) == (
		"DTE-TX-02: El MH rechazó la nota de remisión corregida C de la entrega MAT-DN-1. Motivo: falta algo<br>La nota anterior sigue "
		"válida. Corrige el dato y usa otra vez «Corregir NRE» en la entrega antes del 24/12/2026 09:30, para conservar el mismo código."
	)
	assert rcn.msg_devolucion_cancelada("MAT-DN-1") == (
		"La nota de remisión de la entrega MAT-DN-1 se corrigió con las cantidades que descuenta esta devolución. Sin ella, la entrega "
		"y su nota ya no dicen lo mismo. Usa «Corregir NRE» en la entrega: con las cantidades de la nota se repone la devolución, y con "
		"otras sale una nota nueva."
	)
	assert rcn.DEVOLUCION_REPUESTA == (
		"La nota vigente ya dice estas cantidades: solo se hizo la devolución por la diferencia y no sale otra nota."
	)
	assert rcn.msg_fuera_de_tolerancia(datetime.datetime(2026, 12, 24, 9, 30), "MAT-DN-1") == (
		"DTE-FECHA-02: La nota de remisión corregida de la entrega MAT-DN-1 es del 24/12/2026 09:30 y ya no se puede transmitir con "
		"esa fecha (el MH acepta hasta un día de diferencia). Usa otra vez «Corregir NRE» en la entrega: sale con la fecha de hoy."
	)
	assert rcn.NUEVA_DESCARTADA == "Descartada: ya no se puede corregir con el mismo código."


def test_la_factura_que_cobro_de_mas():
	def avisos(ahora, cobrado):
		return rcn.cobrado_de_mas([linea(ahora, entregado=40, cobrado={"FV-1": cobrado})])

	assert avisos(38, 40) == [("FV-1", "Cemento", 40, 38)]
	assert avisos(38, 39) == [("FV-1", "Cemento", 39, 38)]
	assert avisos(38, 38) == avisos(38, 41) == []  # 41: lo cobrado va en varias entregas
	assert rcn.msg_cobrado_de_mas("FV-1", "Cemento", 40.0, 37.5) == (
		"La factura FV-1 cobró 40 de Cemento y la nota de remisión corregida dice 37.5. Si la diferencia se entregará después, la "
		"factura está bien. Si el cliente no la quiere, corrige la factura."
	)


def test_no_quedan_dos_notas_por_una_entrega():
	vencida = (estados.PENDIENTE, "DTE-FECHA-02")
	for nueva in ((None,), (estados.RECHAZADO,), (estados.DESCARTADO,), vencida):
		assert rcn.se_descarta(*nueva)
		assert rcn.no_saldra(*nueva) == (nueva in ((estados.RECHAZADO,), vencida))
	assert not rcn.no_saldra(estados.PENDIENTE, "DTE-CERT-01")
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.PROCESADO, estados.CONTINGENCIA):
		assert not rcn.se_descarta(estado)
	assert rcn.que_hacer_si_se_descarta("MAT-DN-1", "A", "C", dos_notas=True) == (
		"La entrega MAT-DN-1 queda con dos notas de remisión: A y la corregida C. Invalida la C para que quede una sola."
	)
	assert rcn.que_hacer_si_se_descarta("MAT-DN-1", "A", "C", dos_notas=False) == (
		"La nota de remisión A sigue vigente. Si falta corregirla, usa otra vez «Corregir NRE» en la entrega MAT-DN-1; la devolución "
		"por la diferencia, si la hubo, se conserva."
	)
	assert rcn.NO_SE_DESCARTA == (
		"La nota de remisión corregida ya va en camino o tiene sello. Si se descarta la invalidación de la anterior, la entrega queda "
		"con dos notas."
	)
	c = {"es_administrador": True, "puede_cancelar": True, "se_descarta": False}
	assert acciones.de_la_invalidacion(estados.PENDIENTE, c) == []
	assert acciones.de_la_invalidacion(estados.RECHAZADO, c) == [acciones.CORREGIR_INVALIDACION]
