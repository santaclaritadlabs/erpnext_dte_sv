"""La contribución de turismo del 5 % (ESP-020)."""

from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import calculo, cargos, nde, notas, resumenes, retorno, turismo, validacion
from erpnext_dte_sv.reglas import documento as rd
from tests_reglas import test_ccf, test_fe, test_notas, test_retorno
from tests_reglas.test_fe import l

A_CREDITO = {"condicion": "2", "saldo": D(1), "dias": 30}
HABITACION, CENA = l(200, cantidad=2, precio=100, tipo=2, turismo=True), l(30)
PROPINA = {"descripcion": "Propina", "monto": D(3)}
FILA = {"codigo": "59", "descripcion": "Turismo: por alojamiento (5%)"}


def factura(lineas, **kw):
	return test_fe.doc(lineas, iva_incluido=False, receptor=test_ccf.receptor(), **A_CREDITO, **kw)


def credito_fiscal(lineas, **kw):
	return test_ccf.documento_ccf(lineas, **A_CREDITO, **kw)


def revisar(d):
	return validacion.revisar(rd.compacto(d), test_ccf.CATALOGOS)


def montos(d):
	return tuple(d["resumen"][c] for c in ("montoTotalOperacion", "totalNoGravado", "totalPagar"))


def test_el_ejemplo_en_una_factura():
	d = factura([HABITACION, CENA], cargos=[PROPINA], total=D("269.90"))
	assert [(c["ventaGravada"], c["tributos"]) for c in d["cuerpoDocumento"]] == [
		(226, ["59"]),
		(D("33.90"), None),
		(0, None),
	]
	assert d["resumen"]["tributos"] == [{**FILA, "valor": D("10.00")}]
	assert (d["resumen"]["totalIva"], montos(d)) == (D("29.90"), (D("269.90"), 3, D("272.90")))
	assert revisar(d) == []


def test_el_ejemplo_en_un_credito_fiscal():
	d = credito_fiscal([HABITACION, CENA], cargos=[PROPINA], total=D("269.90"))
	assert [(c["ventaGravada"], c["tributos"]) for c in d["cuerpoDocumento"]] == [
		(200, ["20", "59"]),
		(30, ["20"]),
		(0, None),
	]
	iva = {"codigo": "20", "descripcion": rd.NOMBRE_IVA, "valor": D("29.90")}
	assert d["resumen"]["tributos"] == [iva, {**FILA, "valor": D("10.00")}]
	assert montos(d) == (D("269.90"), 3, D("272.90"))
	assert revisar(d) == []


@pytest.mark.parametrize("armar", [factura, credito_fiscal])
def test_no_entra_en_la_retencion(armar):
	d = armar([l(99, turismo=True)], agente_retencion=True, total=D("116.82"))
	assert (d["resumen"]["ivaRete"], d["resumen"]["tributos"][-1]["valor"]) == (0, D("4.95"))


def valor(lineas, total, **kw):
	"""El turismo de una venta por la que ERPNext cobró ese total."""
	d = {"lineas": lineas, "iva_incluido": False, "total": D(total), **kw}
	resumen = calculo.calcular(d, con_iva=True)[1]
	assert resumen["montoTotalOperacion"] == D(total)
	return resumen["tributos"][0]["valor"]


def test_la_base_es_el_alojamiento_sin_iva_y_con_su_descuento():
	assert valor([l(226, turismo=True)], 236, iva_incluido=True) == D("10.00")
	assert valor([l(100, tasa=0, turismo=True)], 105) == D("5.00")
	assert valor([l(100, tasa=0, turismo=True)], 105, iva_incluido=True) == D("5.00")
	sobre_el_neto = {"descuento": D(23), "descuento_con_iva": False}
	assert valor([HABITACION, CENA], "242.91", **sobre_el_neto) == D("9.00")
	# ERPNext reparte el descuento sobre el total también al turismo: 26.99 es el 10 % de 269.90.
	sobre_el_total = {"descuento": D("26.99"), "descuento_con_iva": True}
	assert valor([HABITACION, CENA], "242.91", **sobre_el_total) == D("9.00")


def test_el_turismo_lleva_lo_que_falta_para_el_total_que_se_cobro():
	"""El medio centavo de 3.525 baja o sube según el redondeo del sitio."""
	estadia = [l("70.50", turismo=True), l("12.50")]
	assert valor(estadia, "97.31") == D("3.52")
	assert valor(estadia, "97.32") == D("3.53")
	assert valor([l("92.70", turismo=True)], "109.38") == D("4.63")  # de 4.635


def test_la_parte_del_descuento_sobre_el_total_cuenta_el_turismo():
	d = {"lineas": [l(200, turismo=True)], "iva_incluido": False, "descuento": D("23.60")}
	assert calculo.parte_del_descuento(d) == D("0.1")


@pytest.mark.parametrize("armar", [factura, credito_fiscal])
@pytest.mark.parametrize(
	("total", "turismo_"),
	[
		("109.14", "4.62"),  # ERPNext redondea al par 12.025 de IVA y 4.625 de turismo
		("109.16", "4.63"),
		("100.00", "4.62"),  # a no más de un centavo del 5 %, aunque no cuadre: error_cuadre no deja emitir
		("120.00", "4.63"),
	],
)
def test_nunca_se_aleja_del_5_por_ciento(armar, total, turismo_):
	d = armar([l("92.50", turismo=True)], total=D(total))
	assert d["resumen"]["tributos"][-1]["valor"] == D(turismo_)
	assert d["resumen"]["montoTotalOperacion"] == D("104.53") + D(turismo_)
	assert revisar(d) == []


def test_un_descuento_del_total_no_deja_turismo_negativo():
	d = {"lineas": [l(100, turismo=True)], "iva_incluido": False, "descuento": D(100), "total": D("-0.01")}
	_, resumen = calculo.calcular({**d, "descuento_con_iva": False}, con_iva=False)
	assert resumen["tributos"][-1]["valor"] == 0


def test_un_descuento_de_centavos_no_deja_un_descuento_negativo():
	lineas = [l("4.50", tasa=0, turismo=True), l("0.83")]
	d = {"lineas": lineas, "iva_incluido": True, "descuento": D("0.02"), "descuento_con_iva": True}
	_, resumen = calculo.calcular({**d, "total": D("5.53")}, con_iva=False)
	assert (resumen["descuExenta"], resumen["descuGravada"]) == (D("0.02"), 0)


def test_una_habitacion_gratis_no_lleva_el_tributo():
	cuerpo, resumen = calculo.calcular(
		{"lineas": [l(0, turismo=True), CENA], "iva_incluido": False}, con_iva=True
	)
	assert (cuerpo[0]["tributos"], resumen["tributos"]) == (None, None)


def test_la_propina_se_sugiere_sin_el_alojamiento():
	d = {"lineas": [HABITACION, CENA], "iva_incluido": False, "total": D("269.90")}
	assert cargos.sugerida(*calculo.calcular(d, con_iva=False), 10) == D("3.00")
	assert cargos.sugerida(*calculo.calcular({**d, "lineas": [HABITACION]}, con_iva=False), 10) == 0


def test_el_descuento_sobre_el_total_cuenta_el_turismo():
	venta = {
		"lineas": [l(226, turismo=True)],
		"iva_incluido": True,
		"descuento": D(20),
		"descuento_con_iva": False,
		"total": D("212.40"),
	}
	_, resumen = calculo.calcular(venta, con_iva=True)
	assert resumen["montoTotalOperacion"] == D("212.40")
	assert calculo.descuento_sobre_el_total(venta, resumen) == D("23.60")


@pytest.mark.parametrize("armar", [factura, credito_fiscal])
def test_la_revision_local_comprueba_el_valor(armar):
	d = armar(
		[HABITACION, CENA, l(50, tasa=0, turismo=True)],
		descuento=D(28),
		descuento_con_iva=False,
		total=D("290.16"),
	)
	assert d["resumen"]["tributos"][-1]["valor"] == D("11.25")
	assert revisar(d) == []
	d["resumen"]["tributos"][-1]["valor"] += D("0.02")
	assert revisar(d) == [
		("resumen.tributos", "el turismo no es el 5 % del alojamiento menos su descuento"),
		("resumen.montoTotalOperacion", "no es el subtotal más los tributos"),
	]


def test_mensajes():
	assert turismo.error_tasa("Habitación doble", D(0)) is turismo.error_tasa("Habitación doble", 5.0) is None
	assert turismo.error_tasa("Habitación doble", D("8.0")) == (
		"DTE-TUR-01: El artículo Habitación doble cobra 8 % de turismo. La ley fija 5 %. Corrige su plantilla de impuestos."
	)
	assert turismo.INCLUIDA == (
		"DTE-TUR-02: La fila de turismo está marcada como incluida en el precio. Quita la marca y escribe la tarifa sin el 5 %."
	)
	assert turismo.error_fila("Turismo por pagar") == (
		"DTE-TUR-04: La fila de turismo «Turismo por pagar» va una sola vez y como porcentaje del neto («On Net Total»). Corrige la "
		"tabla de impuestos."
	)
	assert turismo.error_exportacion("Habitación doble") == (
		"DTE-TUR-03: Habitación doble es alojamiento y se consume en El Salvador. No va en una factura de exportación. Cambia el tipo "
		"de DTE a Factura."
	)


def test_el_turismo_se_mueve_un_centavo_para_cuadrar_con_erpnext():
	"""Cada clase de venta y el IVA se redondean por aparte. Con el turismo en 0.24, el total sería 20.89 y el de ERPNext es 20.87."""
	lineas = [
		l("4.26", tipo=2, turismo=True),
		l("1.53", tasa=0, tipo=2, turismo=True),
		l("17.48", tasa=0, no_sujeta=True),
	]
	venta = {"iva_incluido": True, "descuento": D("2.66"), "descuento_con_iva": True, "total": D("20.87")}
	d = credito_fiscal(lineas, **venta)
	assert (d["resumen"]["tributos"][-1]["valor"], d["resumen"]["montoTotalOperacion"]) == (
		D("0.23"),
		D("20.88"),
	)
	assert revisar(d) == []


# --- Notas y retornos ---


def vuelve(noches=0, cenas=0):
	lineas = [
		l(-100 * noches, cantidad=-noches, precio=100, turismo=True, tipo=2),
		l(-30 * cenas, cantidad=-cenas, precio=30, tipo=2),
	]
	return {"lineas": [x for x in lineas if x["cantidad"]], "iva_incluido": False}


@pytest.mark.parametrize(
	("armar", "ajustar", "reglas"),
	[(credito_fiscal, test_notas.nota, notas), (factura, test_retorno.er, retorno)],
)
def test_se_revierte_en_proporcion_y_nunca_pasa(armar, ajustar, reglas):
	"""El ejemplo de la especificación en dos devoluciones: una noche, y después lo demás con la propina."""
	original = rd.leer(rd.compacto(armar([HABITACION, CENA], cargos=[PROPINA])))
	una = ajustar(original=original, previas=[], **vuelve(noches=1))
	assert una["resumen"]["tributos"][-1] == {**FILA, "valor": 5}
	assert montos(una) == (118, 0, 118) and revisar(una) == []
	quedan = reglas.por_acreditar(original["resumen"], [("05", "Procesado", una["resumen"])])
	resto = ajustar(original=original, previas=[una], cargos=[PROPINA], **vuelve(noches=1, cenas=1))
	assert resto["resumen"]["tributos"][-1]["valor"] == 5
	assert montos(resto) == (D("151.90"), 3, D("154.90")) and revisar(resto) == []
	assert {c.get("numeroDocumento", c.get("codigoGeneracion")) for c in resto["cuerpoDocumento"]} == {
		original["identificacion"]["codigoGeneracion"]
	}
	assert reglas.error_tope("F-1", resto["resumen"], quedan) is None
	de_mas = ajustar(original=original, previas=[una], **vuelve(noches=2))["resumen"]
	assert de_mas["tributos"][-1]["valor"] == 10  # sin ajustar, para que el mensaje diga lo que se intentó
	assert reglas.error_tope("F-1", de_mas, quedan)


def test_el_tope_del_turismo():
	nota = {"subTotalVentas": D(100), "tributos": [{"codigo": "20", "valor": D(13)}, {**FILA, "valor": D(5)}]}
	assert notas.error_tope("F-1", nota, (D(200), D(26), D(5))) is None
	assert notas.error_tope("F-1", nota, (D(200), D(26), D("4.99"))) == (
		"DTE-NOTA-04: Esta nota acredita USD 100.00 de ventas, USD 13.00 de IVA y USD 5.00 de turismo, y al crédito fiscal de la "
		"factura F-1 le quedan por acreditar USD 200.00 de ventas, USD 26.00 de IVA y USD 4.99 de turismo. Reduce las cantidades o "
		"los precios de la nota."
	)
	retornado = {"montoTotalOperacion": D(118), "tributos": [{**FILA, "valor": D(5)}]}
	assert retorno.error_tope("F-1", retornado, (D(200), D(0), D(5))) is None
	assert retorno.error_tope("F-1", retornado, (D(200), D(0), D("4.99"))) == (
		"DTE-RET-03: Este retorno lleva USD 5.00 de turismo y a la factura F-1 le quedan USD 4.99 por retornar. Reduce las "
		"cantidades o los precios del alojamiento."
	)
	assert "es por USD 118.00" in retorno.error_tope("F-1", retornado, (D(100), D(0), D("4.99")))


def test_las_devoluciones_por_noche_suman_el_turismo_de_la_factura():
	"""El 5 % de 33.30 es 1.665: si cada nota lo redondeara por su cuenta, tres sumarían 5.01 y la factura cobró 5.00."""
	original = rd.leer(
		rd.compacto(credito_fiscal([l("99.90", cantidad=3, precio="33.30", turismo=True, tipo=2)]))
	)
	previas = []
	for _ in range(3):
		noche = l("-33.30", cantidad=-1, precio="33.30", turismo=True, tipo=2)
		previas.append(
			test_notas.nota(original=original, previas=previas, lineas=[noche], iva_incluido=False)
		)
	assert [notas.montos(p["resumen"])[2] for p in previas] == [D("1.67"), D("1.66"), D("1.67")]
	assert notas.montos(original["resumen"])[2] == D("5.00")
	assert [revisar(p) for p in previas] == [[], [], []]


def noche(precio, **kw):
	return l(-D(precio), cantidad=-1, precio=precio, turismo=True, tipo=2, **kw)


def test_el_turismo_que_vuelve_lleva_su_descuento():
	sobre_el_neto = {"descuento_con_iva": False, "porcentaje": D(10)}
	tres = l("99.90", cantidad=3, precio="33.30", turismo=True, tipo=2)
	original = rd.leer(rd.compacto(credito_fiscal([tres], descuento=D("9.99"), **sobre_el_neto)))
	una = test_notas.nota(
		[noche("33.30")], original=original, previas=[], descuento=D("-3.33"), **sobre_el_neto
	)
	assert notas.montos(una["resumen"])[2] == D("1.50")
	# Sobre el total, el descuento se reparte también al turismo: 23.60 es el 10 % de 236.00.
	d = test_notas.nota([noche(200)], descuento=D("-23.60"), descuento_con_iva=True)
	assert notas.montos(d["resumen"]) == (180, D("23.40"), 9)


def test_el_turismo_no_pasa_por_un_centavo():
	original = rd.leer(rd.compacto(credito_fiscal([l(100, tasa=0, turismo=True)])))
	una = test_notas.nota([noche(50, tasa=0)], original=original, previas=[])
	otra = test_notas.nota([noche("50.20", tasa=0)], original=original, previas=[una])
	assert [notas.montos(n["resumen"])[2] for n in (una, otra)] == [D("2.50"), D("2.50")]
	sin_turismo = rd.leer(rd.compacto(credito_fiscal([CENA])))
	assert notas.montos(test_notas.nota([noche("0.10")], original=sin_turismo, previas=[])["resumen"])[2] == 0


def test_el_turismo_que_vuelve_cede_un_centavo_al_total():
	"""A cinco de seis unidades les tocan 0.28, y con 0.28 el retorno sumaría 6.47 cuando ERPNext devolvió 6.45."""
	sobre_el_total = {"descuento_con_iva": True, "iva_incluido": False}
	seis = l("6.72", cantidad=6, precio="1.12", turismo=True)
	venta = test_fe.doc([l("0.28"), seis], descuento=D("0.18"), **sobre_el_total)
	cinco = l("-5.60", cantidad=-5, precio="1.12", turismo=True)
	d = test_retorno.er(
		[cinco], original=rd.leer(rd.compacto(venta)), previas=[], descuento=D("-0.15"), **sobre_el_total
	)
	assert (d["resumen"]["tributos"][-1]["valor"], d["resumen"]["montoTotalOperacion"]) == (
		D("0.27"),
		D("6.46"),
	)


def test_la_nota_de_debito_cobra_el_turismo():
	d = test_notas.nota([l(50, turismo=True)], nde)
	assert [t["valor"] for t in d["resumen"]["tributos"]] == [D("6.50"), D("2.50")]
	assert montos(d) == (59, 0, 59) and revisar(d) == []


def test_el_retorno_muestra_el_turismo():
	r = test_retorno.er([l(-113, turismo=True)])["resumen"]
	assert (turismo.NOMBRE, "5.00") in resumenes.resumen_del_retorno(r)
