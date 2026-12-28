"""La contribución de turismo del 5 % (ESP-020)."""

from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import calculo, cargos, turismo, validacion
from erpnext_dte_sv.reglas import documento as rd
from tests_reglas import test_ccf, test_fe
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
