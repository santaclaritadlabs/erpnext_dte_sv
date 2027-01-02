"""Carga masiva (ESP-026): los textos, el orden y cuándo se puede validar."""

import datetime

from erpnext_dte_sv.reglas import carga

BIEN = {"modificado": "1", "error": None, "avisos": [], "comparado": True}


def test_los_textos():
	assert carga.MARCA == (
		"DTE-CARGA-01: Solo «Subir Excel», en «Por atender», marca un documento como parte de una carga."
	)
	assert carga.msg_valida_la_carga("FC-1", "Carga 1") == (
		"DTE-CARGA-02: FC-1 entró con la carga Carga 1 y se valida ahí, con «Validar carga»."
	)
	assert carga.NO_SE_BORRA == (
		"DTE-CARGA-03: Esta carga no se puede borrar, porque dice qué documentos se recuperaron con ella."
	)
	assert carga.msg_no_es_de_la_carga("a.xlsx") == (
		"DTE-CARGA-04: a.xlsx no es un Excel de «Por atender». Descárgalo ahí y complétalo sin cambiar el nombre de su hoja ni sus columnas."
	)
	assert carga.msg_nada_que_cargar("Proveedores") == "No hay nada que cargar en «Proveedores»."
	assert carga.msg_repetida("Un pago igual", "P-1") == "DTE-CARGA-05: Un pago igual ya está en P-1."
	assert carga.EMITE == (
		"DTE-CARGA-06: Este documento no tiene su DTE recuperado, y validarlo enviaría otro al MH."
	)
	assert carga.CON_RENTA == (
		"DTE-CARGA-07: Tiene renta retenida, y el proveedor ya recibió su constancia. Escribe su número en «Constancia de renta que ya "
		"tiene el proveedor»."
	)
	assert carga.NUEVA_CON_CONSTANCIA == (
		"DTE-CARGA-20: Una compra nueva todavía no tiene constancia de renta. Si ya estaba registrada, escribe R en «Recuperada»; si no, "
		"borra el número de la constancia."
	)
	assert carga.NOTA_CON_RENTA == (
		"DTE-CARGA-21: Esta devolución cambia la renta retenida, y el proveedor recibiría otra constancia. Bórrala de la carga y regístrala "
		"aparte, desde su compra."
	)
	assert carga.SIN_REVISION == (
		"DTE-CARGA-08: La carga tiene errores o cambió después de la última revisión. Pulsa «Revisar» otra vez."
	)
	assert carga.CHOQUE == (
		"DTE-CARGA-12: Otra persona guardaba lo mismo en ese momento, por ejemplo una venta nueva. Pulsa «Revisar» otra vez, mejor fuera "
		"del horario de venta."
	)
	assert carga.EN_CURSO == "DTE-CARGA-09: Esta carga ya se está revisando o validando."
	assert carga.msg_sin_numero("C-1") == (
		"Sin número, y C-1 es igual: del mismo día y por el mismo monto. Comprueba que sean dos compras."
	)
	assert carga.msg_sin_referencia("P-1") == (
		"Sin referencia, y P-1 es igual: del mismo día y por el mismo monto. Comprueba que sean dos pagos."
	)


def test_el_orden_es_por_fecha_hora_y_creacion():
	hora = datetime.timedelta(hours=9)
	filas = [
		{"n": 4, "posting_date": "2026-12-31", "posting_time": None, "creation": "1"},
		{"n": 3, "posting_date": "2026-12-30", "posting_time": hora * 1.1, "creation": "1"},
		{"n": 2, "posting_date": "2026-12-30", "posting_time": hora, "creation": "2"},
		{"n": 1, "posting_date": "2026-12-30", "posting_time": hora, "creation": "1"},
		{"n": 0, "posting_date": "2026-12-30", "creation": "9"},
	]
	assert [f["n"] for f in sorted(filas, key=carga.orden)] == [0, 1, 2, 3, 4]


def test_el_resultado_de_cada_documento():
	assert carga.resultado(1, None, "1") == ("Validado", "green")
	assert carga.resultado(2, None, "1") == ("Cancelado", "gray")
	assert carga.resultado(0, None, "1") == ("Por revisar", "gray")
	assert carga.resultado(0, BIEN, "2") == ("Por revisar", "gray")
	assert carga.resultado(0, BIEN, "1") == ("Lista", "green")
	assert carga.resultado(0, BIEN | {"comparado": False}, "1") == ("Lista, sin DTE para comparar", "green")
	assert carga.resultado(0, BIEN | {"error": "No"}, "1") == ("No", "red")
	assert carga.resultado(0, BIEN | {"avisos": ["Uno.", "Dos."]}, "1") == ("Uno. Dos.", "orange")


def test_se_valida_solo_lo_revisado_sin_errores():
	assert carga.se_puede_validar({"A": BIEN, "B": BIEN}, {"A": "1", "B": "1"})
	assert carga.se_puede_validar({"A": BIEN, "ya validada": BIEN}, {"A": "1"})
	assert not carga.se_puede_validar({"A": BIEN}, {})
	assert not carga.se_puede_validar({"A": BIEN}, {"A": "2"})
	assert not carga.se_puede_validar({"A": BIEN}, {"A": "1", "nuevo": "1"})
	assert not carga.se_puede_validar({"A": BIEN, "B": BIEN | {"error": "No"}}, {"A": "1", "B": "1"})


def test_primero_va_lo_que_hay_que_corregir():
	assert carga.PRIMERO == ("red", "orange", "gray", "green")


def test_los_textos_de_las_compras_sin_r():
	assert carga.SIN_LA_R == (
		"DTE-CARGA-13: El DTE de esta compra lo emitió la empresa cuando la registró, así que no es nueva. Escribe R en «Recuperada»."
	)
	assert carga.msg_sin_r(3, 2) == (
		"3 compras quedaron sin R, fuera de la carga; 2 son del día del daño o de antes."
	)
	assert (
		carga.msg_sin_r(1, 1) == "1 compra quedó sin R, fuera de la carga; 1 es del día del daño o de antes."
	)
	assert carga.msg_sin_r(1, 0) == "1 compra quedó sin R, fuera de la carga."
	assert carga.msg_fecha_anterior(datetime.date(2026, 11, 30), datetime.date(2026, 12, 1)) == (
		"La fecha contable, 30/11/2026, es anterior a la del documento, 01/12/2026."
	)


def test_la_fecha_contable_de_una_compra_nueva():
	hoy, ayer, otra = (datetime.date(2027, 1, d) for d in (3, 2, 1))
	assert carga.fecha_contable(ayer, ayer, hoy) == hoy
	assert carga.fecha_contable(otra, ayer, hoy) == otra
	assert carga.fecha_contable(otra, None, hoy) == otra


def test_los_meses_de_la_carga():
	d = datetime.date
	assert carga.meses({d(2027, 1, 5), d(2026, 12, 31), d(2026, 12, 1)}) == [
		(d(2026, 12, 1), d(2026, 12, 31), "diciembre de 2026"),
		(d(2027, 1, 1), d(2027, 1, 31), "enero de 2027"),
	]
