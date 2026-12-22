import datetime

from erpnext_dte_sv.reglas import configuracion, plazos

D = datetime.date


ENERO_1, DICIEMBRE_31 = D(2026, 1, 1), D(2026, 12, 31)


def lista(*dias, desde=ENERO_1, hasta=DICIEMBRE_31):
	return plazos.Asuetos("Asuetos MH", desde, hasta, frozenset(dias))


ABRIL = [D(2026, 4, d) for d in (1, 2, 3, 6)]


def test_ejemplos_del_mf():
	mayo = lista(D(2026, 5, 1))
	assert plazos.limite(D(2026, 4, 25), mayo) == (D(2026, 5, 15), True)
	assert plazos.limite(D(2026, 4, 15), mayo) == (D(2026, 5, 15), True)
	for sello in (D(2026, 3, 9), D(2026, 3, 19)):
		assert plazos.limite(sello, lista(*ABRIL)) == (D(2026, 4, 20), True)
		assert plazos.limite(sello, lista(*ABRIL[1:3])) == (D(2026, 4, 16), True)
		assert plazos.limite(sello, lista(*ABRIL[:3])) == (D(2026, 4, 17), True)


def test_cambio_de_ano():
	enero = lista(D(2027, 1, 1), hasta=D(2027, 12, 31))
	assert plazos.limite(D(2026, 12, 31), enero) == (D(2027, 1, 15), True)
	assert plazos.limite(D(2027, 1, 28), enero) == (D(2027, 2, 12), True)


def test_lista_que_no_cubre_el_conteo():
	# Sin cubrir todos los días, cuenta solo fines de semana, aunque la lista traiga alguno.
	corta = lista(D(2026, 5, 1), hasta=D(2026, 5, 14))
	assert plazos.limite(D(2026, 4, 25), corta) == (D(2026, 5, 14), False)
	tardia = lista(D(2026, 5, 4), desde=D(2026, 5, 2))
	assert plazos.limite(D(2026, 4, 25), tardia) == (D(2026, 5, 14), False)
	assert plazos.limite(D(2026, 4, 25), None) == (D(2026, 5, 14), False)
	# Los bordes cuentan: cubre del primer día al décimo hábil.
	justa = lista(D(2026, 5, 1), desde=D(2026, 5, 1), hasta=D(2026, 5, 15))
	assert plazos.limite(D(2026, 4, 25), justa) == (D(2026, 5, 15), True)


def test_periodo():
	assert plazos.periodo(datetime.datetime(2026, 12, 31, 23, 40)) == "diciembre de 2026"


def test_falta_el_ano():
	assert not plazos.falta_el_ano(lista(), 2026)
	assert plazos.falta_el_ano(lista(), 2027)
	assert plazos.falta_el_ano(lista(hasta=D(2026, 12, 30)), 2026)
	assert plazos.falta_el_ano(lista(desde=D(2026, 1, 2)), 2026)


def test_textos():
	assert plazos.texto_de_la_lista(None) == "sin elegir"
	assert plazos.texto_de_la_lista(lista(*ABRIL)) == (
		"Asuetos MH: del 01/01/2026 al 31/12/2026; días inhábiles: 4. Un medio día libre cuenta como hábil."
	)
	assert plazos.msg_habil_01("Muebles", lista(), D(2026, 12, 5), D(2027, 1, 14)) == (
		"DTE-HABIL-01: En Muebles, la «Lista de asuetos del MH» (Asuetos MH) cubre del 01/01/2026 al 31/12/2026, y el "
		"plazo para invalidar los DTE sellados en diciembre de 2026 se cuenta en enero de 2027. El conector contó como "
		"inhábiles solo los sábados y domingos: el plazo vence el 14/01/2027, igual o antes que la fecha real. Agrega a la "
		"lista los días inhábiles del calendario tributario del MH; al guardarla, el conector recalcula el plazo."
	)
	assert plazos.msg_habil_01("Muebles", None, D(2026, 12, 5), D(2027, 1, 14)).startswith(
		"DTE-HABIL-01: En Muebles, el Emisor DTE no tiene «Lista de asuetos del MH», y el plazo para invalidar"
	)
	assert plazos.msg_habil_02("Muebles", lista(), 2027) == (
		"DTE-HABIL-02: La «Lista de asuetos del MH» de Muebles (Asuetos MH) cubre del 01/01/2026 al 31/12/2026 y no cubre "
		"todo 2027. Agrega los días inhábiles de 2027 del calendario tributario del MH y extiende la lista hasta el "
		"31/12/2027: sin ellos, los plazos en días hábiles se cuentan solo con sábados y domingos."
	)


def test_tipos_que_piden_la_lista():
	assert configuracion.error_sin_asuetos(["01", "11"], None) is None
	assert configuracion.error_sin_asuetos(["01", "03"], "Asuetos MH") is None
	assert configuracion.error_sin_asuetos(["01", "03", "05"], None) == (
		"DTE-EMISOR-09: Para emitir comprobantes de crédito fiscal y notas de crédito elige la «Lista de asuetos del MH»: "
		"sus plazos de invalidación se cuentan en días hábiles."
	)


def test_fin_de_mes():
	assert plazos.fin_de_mes(datetime.date(2027, 2, 1)) == datetime.date(2027, 2, 28)
	assert plazos.fin_de_mes(datetime.date(2026, 12, 31)) == datetime.date(2026, 12, 31)


def test_dias_habiles_antes_de_fin_de_mes():
	"""Enero de 2027 termina un domingo."""
	hoy = datetime.date(2027, 1, 5)
	assert plazos.habiles_antes_de_fin_de_mes(hoy, 1, None) == datetime.date(2027, 1, 29)
	assert plazos.habiles_antes_de_fin_de_mes(hoy, 5, None) == datetime.date(2027, 1, 25)
