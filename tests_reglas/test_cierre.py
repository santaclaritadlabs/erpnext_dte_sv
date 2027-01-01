import datetime

from erpnext_dte_sv.reglas import cierre


def test_cambiar_cuenta_con_el_periodo_cerrado():
	fecha = datetime.date(2026, 12, 31)
	assert cierre.error_cambiar_cuenta(fecha, True) == (
		"DTE-CIERRE-01: Diciembre de 2026 está cerrado y la contabilidad no cambiaría. Abre el período antes de cambiar la cuenta."
	)
	assert cierre.error_cambiar_cuenta(fecha, False) is None


def test_una_compra_en_un_mes_cerrado_o_que_no_ha_llegado():
	hoy = datetime.date(2027, 1, 5)
	mes_cerrado = datetime.date(2026, 12, 31)
	assert cierre.error_de_compra(mes_cerrado, hoy, cerrado=True, recuperada=False) == (
		"DTE-CIERRE-02: Diciembre de 2026 está cerrado y solo admite compras recuperadas. Usa una fecha de un mes abierto o pide al "
		"contador que lo abra."
	)
	assert cierre.error_de_compra(mes_cerrado, hoy, cerrado=True, recuperada=True) is None
	assert cierre.error_de_compra(hoy, hoy, cerrado=False, recuperada=False) is None
	futura = datetime.date(2027, 1, 6)
	assert cierre.error_de_compra(futura, hoy, cerrado=False, recuperada=True) == (
		"DTE-FECHA-03: La fecha contable 06/01/2027 es futura. Escribe la de hoy o una anterior."
	)
