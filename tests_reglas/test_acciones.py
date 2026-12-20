from erpnext_dte_sv.reglas import acciones as a


def test_quien_lee_la_factura_solo_imprime_y_reenvia():
	assert a.del_dte("Procesado") == [a.IMPRIMIR, a.REENVIAR]
	assert a.del_dte("Contingencia") == [a.IMPRIMIR, a.REENVIAR]
	for estado in ("Pendiente", "Transmitiendo", "Rechazado", "Descartado"):
		assert a.del_dte(estado) == []


def test_administrador_por_estado():
	adm = lambda estado, motivo=None: a.del_dte(estado, motivo, es_administrador=True)  # noqa: E731
	assert adm("Pendiente") == [a.EMITIR_AHORA]
	assert adm("Pendiente", "DTE-MH-02") == [a.EMITIR_AHORA]
	assert adm("Pendiente", a.FUERA_DE_TOLERANCIA) == []  # se cancela la factura; el botón daría un error
	assert adm("Transmitiendo") == [a.CONSULTAR]
	assert adm("Contingencia") == [a.IMPRIMIR, a.REENVIAR, a.CONSULTAR]
	assert adm("Procesado") == [a.IMPRIMIR, a.REENVIAR, a.REGENERAR]
	assert adm("Rechazado") == []
	assert adm("Descartado") == []


def test_evento_de_contingencia():
	ev = lambda estado, admin=True: a.del_dte(estado, es_evento=True, es_administrador=admin)  # noqa: E731
	assert ev("Rechazado") == [a.ENVIAR_EVENTO]
	assert ev("Rechazado", admin=False) == []
	for estado in ("Pendiente", "Transmitiendo", "Procesado"):
		assert ev(estado) == ([a.EMITIR_AHORA] if estado == "Pendiente" else [])


def test_sin_pdf_todavia_no_imprime_ni_reenvia():
	assert a.del_dte("Procesado", con_pdf=False) == []
	assert a.del_dte("Contingencia", es_administrador=True, con_pdf=False) == [a.CONSULTAR]
	assert a.del_dte("Procesado", es_administrador=True, con_pdf=False) == [a.REGENERAR]
