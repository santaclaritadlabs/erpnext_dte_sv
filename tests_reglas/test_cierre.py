import datetime

from erpnext_dte_sv.reglas import cierre


def test_cambiar_cuenta_con_el_periodo_cerrado():
	fecha = datetime.date(2026, 12, 31)
	assert cierre.error_cambiar_cuenta(fecha, True) == (
		"DTE-CIERRE-01: Diciembre de 2026 está cerrado y la contabilidad no cambiaría. Abre el período antes de cambiar la cuenta."
	)
	assert cierre.error_cambiar_cuenta(fecha, False) is None
