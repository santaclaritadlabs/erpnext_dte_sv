import copy
import datetime
import json
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import fe

EMISOR = {
	"nit": "06140101901011",
	"nrc": "1234567",
	"nombre": "EMPRESA PRUEBA, S.A. DE C.V.",
	"codActividad": "62010",
	"descActividad": "Programación informática",
	"nombreComercial": None,
	"direccion": {"departamento": "06", "municipio": "20", "distrito": "01", "complemento": "Calle 1"},
	"telefono": "22220000",
	"correo": "facturas@example.com",
	"codEstable": None,
	"codPuntoVenta": None,
}
IDENT = {
	"ambiente": "00",
	"numeroControl": "DTE-01-M001P001-000000000000001",
	"codigoGeneracion": "8B51B3B1-F731-465F-B301-1F5709EA7495",
	"fecEmi": "2026-12-18",
	"horEmi": "10:00:00",
}


def l(importe, cantidad=1, precio=None, descuento=0, tasa=13, tipo=1, **kw):
	return {
		"codigo": "A1",
		"descripcion": "Artículo",
		"cantidad": D(cantidad),
		"unidad": 59,
		"tipo": tipo,
		"precio": D(str(precio if precio is not None else importe)),
		"descuento": D(str(descuento)),
		"importe": D(str(importe)),
		"tasa": D(tasa),
		**kw,
	}


def doc(lineas, condicion="1", **kw):
	receptor, _ = rd.receptor({"nombre": "Cliente", "correo": "cliente@example.com"})
	return fe.armar(
		{
			"identificacion": IDENT,
			"emisor": copy.deepcopy(EMISOR),
			"receptor": receptor,
			"lineas": lineas,
			"iva_incluido": True,
			"condicion": condicion,
			"cobros": [("01", D("113.00"), None)],
			**kw,
		}
	)


def linea(datos, iva_incluido=True, con_iva=True):
	return rd.linea({"num": 1, **datos}, iva_incluido=iva_incluido, con_iva=con_iva)


def calcular(lineas, iva_incluido=True, con_iva=True, **descuento):
	return rd.calcular({"lineas": lineas, "iva_incluido": iva_incluido, **descuento}, con_iva=con_iva)


def test_r_redondea_mitad_hacia_arriba():
	assert rd.r(D("0.005")) == D("0.01")
	assert rd.r(D("0.004")) == D("0.00")
	assert rd.r(D("1.123456785"), rd.OCHO) == D("1.12345679")


def test_texto_quita_control_y_espacios():
	assert rd.texto("  a\tb\n c\x7f ") == "a b c"
	assert rd.texto(None) == ""
	assert rd.texto("abcdef ", 4) == "abcd"
	assert rd.texto("ab cd", 3) == "ab"


def test_linea_gravada_con_iva_incluido():
	c = linea(l(113, precio=113))
	assert (c["ventaGravada"], c["ventaExenta"], c["ventaNoSuj"]) == (D("113.00"), 0, 0)
	assert c["ivaItem"] == D("13.00000000")
	assert c["precioUni"] == D("113.00000000")
	assert c["numItem"] == 1
	assert c["uniMedida"] == 59
	assert (c["tributos"], c["codTributo"], c["numeroDocumento"]) == (None, None, None)
	assert (c["psv"], c["noGravado"]) == (0, 0)


def test_linea_sin_iva_incluido_suma_el_iva():
	c = linea(l(100, precio=50, cantidad=2, descuento=10), False)
	assert c["ventaGravada"] == D("113.00")
	assert c["precioUni"] == D("56.50000000")
	assert c["montoDescu"] == D("11.30000000")
	assert c["cantidad"] == D("2.00000000")


def test_linea_exenta_y_no_sujeta_sin_iva():
	exenta = linea(l(50, tasa=0), False)
	assert (exenta["ventaExenta"], exenta["ventaGravada"], exenta["ivaItem"]) == (D("50.00"), 0, 0)
	assert exenta["precioUni"] == D("50.00000000")
	no_suj = linea(l(50, tasa=0, no_sujeta=1), True)
	assert (no_suj["ventaNoSuj"], no_suj["ventaExenta"]) == (D("50.00"), 0)


def test_linea_servicio_usa_unidad_99_y_codigo_largo_va_en_null():
	c = linea(l(10, tipo=rd.SERVICIO, codigo="X" * 26), True)
	assert c["uniMedida"] == 99
	assert c["codigo"] is None
	assert linea(l(10, codigo="X" * 25), True)["codigo"] == "X" * 25
	assert linea(l(10, codigo=""), True)["codigo"] is None


def test_calcular_sin_descuento():
	cuerpo, r = calcular([l(113), l(50, tasa=0), l(20, tasa=0, no_sujeta=1)], True)
	assert [c["numItem"] for c in cuerpo] == [1, 2, 3]
	assert (r["totalGravada"], r["totalExenta"], r["totalNoSuj"]) == (D("113.00"), D("50.00"), D("20.00"))
	assert r["subTotalVentas"] == r["subTotal"] == r["montoTotalOperacion"] == r["totalPagar"] == D("183.00")
	assert r["totalIva"] == D("13.00")
	assert r["totalDescu"] == 0
	assert (r["descuGravada"], r["descuExenta"], r["descuNoSuj"]) == (0, 0, 0)
	assert r["porcentajeDescuento"] == D("0.00")


def test_calcular_reparte_el_descuento_de_la_factura():
	_, r = calcular(
		[l(100), l(50, tasa=0), l(50, tasa=0, no_sujeta=1)], True, descuento=D("20"), porcentaje=10
	)
	assert (r["descuNoSuj"], r["descuExenta"], r["descuGravada"]) == (D("5.00"), D("5.00"), D("10.00"))
	assert r["subTotal"] == D("180.00")
	assert r["totalDescu"] == D("20.00")
	assert r["totalIva"] == rd.r(D("100") * 13 / 113 - D("10") * 13 / 113)
	assert r["porcentajeDescuento"] == D("10.00")


def test_un_descuento_de_un_centavo_entre_dos_mitades():
	"""Cada mitad redondea a un centavo: la segunda solo toma lo que queda, y nada sale negativo."""
	_, r = calcular([l("0.50", tasa=0, no_sujeta=1), l("0.50", tasa=0)], descuento=D("0.01"))
	assert (r["descuNoSuj"], r["descuExenta"], r["descuGravada"]) == (D("0.01"), 0, 0)
	assert r["subTotal"] == D("0.99")


def test_calcular_descuento_sin_iva_se_lleva_a_precio_con_iva():
	_, r = calcular([l(100, tasa=13)], False, descuento=D("10"), descuento_con_iva=False)
	assert r["descuGravada"] == D("11.30")
	assert r["subTotal"] == D("101.70")


def test_calcular_suma_descuentos_de_lineas():
	_, r = calcular([l(90, precio=100, descuento=10)], True)
	assert r["totalDescu"] == D("10.00")


def test_retencion_solo_agente_y_desde_100():
	_, r = calcular([l(113)], True)
	assert rd.base_de_retencion(r) == D("100.00")
	assert rd.retencion(r, True) == D("1.00")
	assert rd.retencion(r, False) == 0
	_, poco = calcular([l("112.99")], True)
	assert rd.retencion(poco, True) == 0


def test_condicion_propuesta():
	assert rd.condicion_propuesta(D(100), D(0)) == rd.CONTADO
	assert rd.condicion_propuesta(D(100), D(-1)) == rd.CONTADO
	assert rd.condicion_propuesta(D(100), D(100)) == rd.CREDITO
	assert rd.condicion_propuesta(D(100), D(40)) == rd.OTRO


def test_pagos():
	cobros = [("01", D("60"), " ref  1 "), ("02", D(0), None)]
	assert rd.pagos(rd.CONTADO, cobros, 0, 0) == [
		{"codigo": "01", "montoPago": D("60.00"), "referencia": "ref 1", "plazo": None, "periodo": None}
	]
	assert rd.pagos(rd.CONTADO, [], 0, 0) is None
	assert rd.pagos(rd.CONTADO, [("01", D(5), "")], 0, 0)[0]["referencia"] is None
	assert rd.pagos(rd.CREDITO, cobros, D(100), 30) == [
		{"codigo": None, "montoPago": 0, "referencia": None, "plazo": "01", "periodo": 30}
	]
	otro = rd.pagos(rd.OTRO, cobros, D("40"), 15)
	assert otro[1] == {
		"codigo": "13",
		"montoPago": D("40.00"),
		"referencia": None,
		"plazo": "01",
		"periodo": 15,
	}
	assert len(otro) == 2


def test_credito_en_palabras():
	assert rd.credito_en_palabras(rd.CREDITO, D(1112), 0, 30) == "A crédito: USD 1,112.00 a 30 días"
	assert rd.credito_en_palabras(rd.OTRO, D(100), D(40), 15) == "Saldo a crédito: USD 40.00 a 15 días"
	assert rd.credito_en_palabras(rd.CONTADO, D(100), 0, 0) is None


def test_documento_del_receptor():
	assert rd.documento_del_receptor("13", "01234567-8") == ("13", "012345678")
	assert rd.documento_del_receptor("36", "0614-010190-101-1") == ("36", "06140101901011")
	assert rd.documento_del_receptor("03", " P123 ") == ("03", "P123")
	assert rd.documento_del_receptor("03", "X" * 25)[1] == "X" * 20
	assert rd.documento_del_receptor(None, "1") == (None, None)
	assert rd.documento_del_receptor("13", "") == (None, None)


def test_receptor_quita_telefono_y_correo_invalidos_con_aviso():
	rec, avisos = rd.receptor(
		{
			"nombre": " Cliente ",
			"telefono": "123",
			"correo": "malo",
			"nrc": "123-4",
			"cod_actividad": "",
			"direccion": None,
		}
	)
	assert (rec["telefono"], rec["correo"], rec["nrc"], rec["nombre"]) == (None, None, "1234", "Cliente")
	assert (rec["codActividad"], rec["descActividad"], rec["direccion"]) == (None, None, None)
	assert len(avisos) == 2 and "123" in avisos[0] and "malo" in avisos[1]
	rec, avisos = rd.receptor(
		{
			"nombre": "C",
			"telefono": "2222-0000",
			"correo": "a@b.co",
			"cod_actividad": "1",
			"desc_actividad": "x",
			"direccion": {"a": 1},
		}
	)
	assert (rec["telefono"], rec["correo"], avisos) == ("2222-0000", "a@b.co", [])
	assert (rec["codActividad"], rec["descActividad"], rec["direccion"]) == ("1", "x", {"a": 1})


@pytest.mark.parametrize(
	"telefono,valido", [("1234567", False), ("12345678", True), ("1" * 30, True), ("1" * 31, False)]
)
def test_receptor_largo_del_telefono(telefono, valido):
	rec, _ = rd.receptor({"nombre": "C", "telefono": telefono})
	assert (rec["telefono"] is not None) == valido


@pytest.mark.parametrize(
	"correo,valido",
	[
		("a@b.c", False),
		("ab@c.de", True),
		("a" * 95 + "@b.co", True),
		("a" * 96 + "@b.co", False),
		("a b@c.de", False),
	],
)
def test_receptor_largo_del_correo(correo, valido):
	rec, _ = rd.receptor({"nombre": "C", "correo": correo})
	assert (rec["correo"] is not None) == valido


@pytest.mark.parametrize(
	"n,letras",
	[
		(0, "CERO"),
		(1, "UNO"),
		(15, "QUINCE"),
		(21, "VEINTIUNO"),
		(29, "VEINTINUEVE"),
		(30, "TREINTA"),
		(31, "TREINTA Y UNO"),
		(100, "CIEN"),
		(101, "CIENTO UNO"),
		(999, "NOVECIENTOS NOVENTA Y NUEVE"),
		(1000, "MIL"),
		(1001, "MIL UNO"),
		(21000, "VEINTIUN MIL"),
		(31000, "TREINTA Y UN MIL"),
		(100000, "CIEN MIL"),
		(1_000_000, "UN MILLON"),
		(2_000_000, "DOS MILLONES"),
		(21_000_000, "VEINTIUN MILLONES"),
		(1_234_567, "UN MILLON DOSCIENTOS TREINTA Y CUATRO MIL QUINIENTOS SESENTA Y SIETE"),
	],
)
def test_en_letras(n, letras):
	assert rd.en_letras(n) == letras


def test_total_en_letras():
	assert rd.total_en_letras(D("11.30")) == "ONCE 30/100 USD"
	assert rd.total_en_letras(D("0.05")) == "CERO 05/100 USD"
	assert rd.total_en_letras(D("1000.999")) == "MIL UNO 00/100 USD"


def test_formatos_de_cifras():
	assert rd.miles(D("1234567.891")) == "1,234,567.89"
	assert rd.miles(D("2.5"), 0) == "3"
	assert rd.cifra(D("2.50000000")) == "2.5"
	assert rd.cifra(D("3.00000000")) == "3"
	assert rd.cifra(D("3"), 2) == "3.00"
	assert rd.cifra(D("1500.125")) == "1,500.125"
	assert rd.dui_con_guion("012345678") == "01234567-8"
	assert rd.dui_con_guion("01234567") == "01234567"
	assert rd.dui_con_guion("01234567X") == "01234567X"
	assert rd.dui_con_guion(None) is None


def test_armar_y_compacto():
	d = doc([l(113)], agente_retencion=True)
	assert d["identificacion"] == {
		**IDENT,
		"version": 2,
		"tipoDte": "01",
		"tipoModelo": 1,
		"tipoOperacion": 1,
		"tipoContingencia": None,
		"motivoContin": None,
		"tipoMoneda": "USD",
	}
	for k in ("documentoRelacionado", "otrosDocumentos", "ventaTercero", "apendice"):
		assert d[k] is None
	assert d["emisor"] == EMISOR
	r = d["resumen"]
	assert (r["ivaRete"], r["totalPagar"], r["condicionOperacion"]) == (D("1.00"), D("112.00"), 1)
	assert r["totalLetras"] == "CIENTO DOCE 00/100 USD"
	assert r["pagos"][0]["montoPago"] == D("113.00")
	bytes_ = rd.compacto(d)
	assert b'"ivaRete":1.0,' in bytes_ and b'"totalIva":13.0' in bytes_ and b'"numItem":1,' in bytes_
	assert b": " not in bytes_ and "Programación".encode() in bytes_
	assert rd.leer(bytes_)["resumen"]["totalPagar"] == D("112")


def test_armar_sin_opcionales():
	receptor, _ = rd.receptor({"nombre": "C"})
	d = fe.armar(
		{
			"identificacion": IDENT,
			"emisor": EMISOR,
			"receptor": receptor,
			"lineas": [l(10)],
			"iva_incluido": True,
			"condicion": "1",
		}
	)
	assert d["resumen"]["pagos"] is None
	assert d["resumen"]["ivaRete"] == 0


def test_numero_json():
	assert rd._numero(D("1.50")) == 1.5
	assert rd._numero(D("2")) == 2 and isinstance(rd._numero(D("2")), int)
	assert isinstance(rd._numero(D("2.00")), float)
	with pytest.raises(TypeError):
		rd._numero(1.5)
	assert rd._a_json({"a": [D("1"), "x", None]}) == {"a": [1, "x", None]}


def test_error_fecha():
	hoy = datetime.date(2026, 12, 18)
	assert rd.error_fecha(hoy, hoy) is None
	msg = rd.error_fecha(datetime.date(2026, 12, 17), hoy)
	assert msg.startswith("DTE-FECHA-01") and "17/12/2026" in msg and "18/12/2026" in msg


def test_error_moneda():
	assert rd.error_moneda("E", "USD") is None
	assert "DTE-FE-02" in rd.error_moneda("E", "INR") and "INR" in rd.error_moneda("E", "INR")


def test_identificado():
	assert fe.identificado({"tipoDocumento": "13", "numDocumento": "012345678"})
	assert fe.identificado({"tipoDocumento": "36", "numDocumento": "1"})
	assert not fe.identificado({"tipoDocumento": "03", "numDocumento": "P1"})
	assert not fe.identificado({"tipoDocumento": "13", "numDocumento": None})
	assert not fe.identificado({})


def test_error_receptor_desde_25000():
	anonimo = {"tipoDocumento": None}
	assert fe.error_receptor(D("24999.99"), anonimo, "C") is None
	assert fe.error_receptor(D("25000"), {"tipoDocumento": "13", "numDocumento": "1"}, "C") is None
	msg = fe.error_receptor(D("25000"), anonimo, "Cliente X")
	assert msg.startswith("DTE-FE-01") and "25,000.00" in msg and "Cliente X" in msg


def test_error_retencion_sin_documento():
	assert fe.error_retencion_sin_documento(False, {}, "C") is None
	assert fe.error_retencion_sin_documento(True, {"tipoDocumento": "36", "numDocumento": "1"}, "C") is None
	assert fe.error_retencion_sin_documento(True, {}, "Cliente X").startswith(
		"DTE-FE-06: El cliente Cliente X"
	)


def test_error_pagos():
	assert rd.error_ajuste(D("0.5")).startswith("DTE-FE-07") and "0.50" in rd.error_ajuste(D("0.5"))
	assert rd.error_ajuste(D(0)) is None
	assert rd.error_pagos("1", D(100), D(0), 0) is None
	assert rd.error_pagos("1", D(100), D("10"), 30).startswith(
		"DTE-FE-05: La condición es Contado, pero quedan USD 10"
	)
	assert rd.error_pagos("2", D(100), D(100), 30) is None
	assert rd.error_pagos("2", D(100), D(60), 30).startswith(
		"DTE-FE-05: La condición es A crédito, pero ya se cobraron USD 40.00"
	)
	assert rd.error_pagos("3", D(100), D(0), 30).startswith("DTE-FE-05: La condición es Otro")
	assert rd.error_pagos("3", D(100), D(40), 30) is None
	assert rd.error_pagos("2", D(100), D(100), 0).startswith("DTE-FE-04")
	assert rd.error_pagos("2", D(100), D(100), 999) is None
	assert rd.error_pagos("2", D(100), D(100), 1000).startswith("DTE-FE-08: El crédito vence en 1,000 días")
	assert rd.error_pagos("2", D(100), D(100), 1) is None


def test_pagos_de_una_compra():
	"""Los mismos códigos, con las palabras de quien paga."""
	assert rd.error_ajuste(D(1), rd.PAGO).endswith("registra el pago completo, o deja ese monto por pagar.")
	assert rd.error_pagos("1", D(100), D(10), 30, rd.PAGO) == (
		"DTE-FE-05: La condición es Contado, pero quedan USD 10.00 por pagar. Cámbiala a Otro (pago parcial) o registra el "
		"pago completo."
	)
	assert rd.error_pagos("2", D(100), D(60), 30, rd.PAGO) == (
		"DTE-FE-05: La condición es A crédito, pero ya se pagaron USD 40.00. Cámbiala a Otro (pago parcial) o a Contado si se "
		"pagó todo."
	)
	assert rd.error_pagos("3", D(100), D(0), 30, rd.PAGO) == (
		"DTE-FE-05: La condición es Otro, pero no queda nada por pagar. Cámbiala a Contado."
	)


def test_error_impuestos():
	assert rd.error_impuestos(1, D(13), None) is None
	assert rd.error_impuestos(1, D(13), 3).startswith("DTE-JSON-01: La línea 3")
	assert "no tiene la fila" in rd.error_impuestos(0, None, None)
	assert "más de una" in rd.error_impuestos(2, D(13), None)
	assert "tasa de 15" in rd.error_impuestos(1, D(15), None)


def test_error_tasa_de_linea():
	assert rd.error_tasa_de_linea("A", D(13)) is None
	assert rd.error_tasa_de_linea("A", D(0)) is None
	assert rd.error_tasa_de_linea("Art", D(5)).startswith(
		"DTE-JSON-01: El artículo Art queda con un IVA de 5 %"
	)


def test_error_cuadre():
	assert rd.error_cuadre(D("100.00"), D("100.01")) is None
	assert rd.error_cuadre(D("100.00"), D("99.99")) is None
	msg = rd.error_cuadre(D("100.00"), D("100.02"))
	assert msg.startswith("DTE-JSON-01") and "100.00" in msg and "100.02" in msg


def test_error_cuadre_por_un_descuento_sobre_el_neto():
	"""ERPNext suma al total el IVA del descuento: 0.05 y, con el redondeo del DTE, hasta 0.06."""
	soporte = rd.error_cuadre(D("4.64"), D("4.70"))
	assert "Informa a soporte." in soporte
	for total in ("4.66", "4.70"):
		assert rd.error_cuadre(D("4.64"), D(total), D("-0.36")) == (
			f"DTE-JSON-01: El total a pagar del DTE (USD 4.64) no coincide con el total del documento (USD {total}). ERPNext "
			"suma centavos de más cuando el precio incluye el IVA y el descuento va sobre el total neto. En «Descuento "
			"adicional», elige «Total» en «Aplicar descuento adicional en» y pon -0.36 en «Cantidad de descuento adicional»."
		)
	for total in ("4.71", "4.62"):
		assert "Informa a soporte." in rd.error_cuadre(D("4.64"), D(total), D("0.36"))
	assert rd.error_cuadre(D("4.64"), D("4.65"), D("0.36")) is None


def test_el_descuento_sobre_el_total_que_da_el_mismo_dte():
	"""El 7 % de 5.00 con IVA: sobre el neto son 0.31 y el DTE suma 4.64; sobre el total, 0.36 dan lo mismo."""
	venta = {"iva_incluido": True, "descuento": D("0.31"), "descuento_con_iva": False}
	venta["lineas"] = [l("3.00", precio="3.00"), l("2.00", precio="2.00")]
	resumen = {"montoTotalOperacion": D("4.64")}
	assert rd.descuento_sobre_el_total(venta, resumen) == D("0.36")
	devolucion = {"lineas": [l("-5.00", precio="5.00")], "descuento": D("-0.31")}
	assert rd.descuento_sobre_el_total(venta | devolucion, resumen) == D("-0.36")
	for otra in ({"iva_incluido": False}, {"descuento_con_iva": True}, {"descuento": D(0)}):
		assert rd.descuento_sobre_el_total(venta | otra, resumen) is None
	assert rd.descuento_sobre_el_total({}, resumen) is None


def test_dentro_de_tolerancia():
	e = datetime.datetime(2026, 12, 18, 10, 0)
	assert rd.dentro_de_tolerancia(e, e + datetime.timedelta(days=1))
	assert not rd.dentro_de_tolerancia(e, e + datetime.timedelta(days=1, seconds=1))
	assert rd.dentro_de_tolerancia(e, e - datetime.timedelta(minutes=30))
	assert not rd.dentro_de_tolerancia(e, e - datetime.timedelta(minutes=31))
	fin = datetime.datetime(2026, 12, 31, 23, 50)
	assert rd.dentro_de_tolerancia(fin, fin + datetime.timedelta(minutes=30))
	assert not rd.dentro_de_tolerancia(fin, fin + datetime.timedelta(minutes=31))
	fin_mes = datetime.datetime(2026, 11, 30, 23, 50)
	assert not rd.dentro_de_tolerancia(fin_mes, fin_mes + datetime.timedelta(hours=2))


def test_msg_fecha_02_y_plazo():
	assert rd.msg_fecha_02(datetime.datetime(2026, 12, 17, 9, 5)).startswith(
		"DTE-FECHA-02: El DTE se validó el 17/12/2026 09:05"
	)
	assert rd.dias_de_plazo(datetime.date(2026, 12, 18), datetime.date(2027, 1, 17)) == 30
	assert rd.dias_de_plazo(datetime.date(2026, 12, 18), None) == 0


def test_fijos_coinciden_con_el_armado():
	d = json.loads(rd.compacto(doc([l(113)])))
	for campo in ("version", "tipoDte", "tipoModelo", "tipoOperacion", "tipoMoneda"):
		assert d["identificacion"][campo] == fe.FIJOS[campo][0]


def test_precios_sin_iva_conservan_los_decimales_de_la_linea():
	"""Cuatro líneas de 2.50 sin IVA: 2.825 cada una y 11.30 en el resumen, como ERPNext (10.00 + 1.30)."""
	lineas = [l(precio="2.50", importe="2.50") for _ in range(4)]
	cuerpo, resumen = calcular(lineas, False)
	assert [c["ventaGravada"] for c in cuerpo] == [D("2.825")] * 4
	assert resumen["totalGravada"] == resumen["montoTotalOperacion"] == D("11.30")
	assert resumen["totalIva"] == D("1.30")
	assert rd.error_cuadre(resumen["montoTotalOperacion"], D("11.30")) is None


def test_tope_de_items_del_ticket():
	assert rd.tope_de_items("Ticket 80 mm", None) == 300
	assert rd.tope_de_items("Ticket 80 mm", 5) == 5
	assert rd.tope_de_items("Carta", 5) == 2000
	assert rd.error_tope_ticket("Ticket 80 mm", 3, 3) is None
	assert rd.error_tope_ticket("Ticket 80 mm", 3, 4) == (
		"DTE-FE-09: Esta venta llegó a 3 ítems. Cobra esta venta y continúa con una nueva."
	)
	assert rd.error_tope_ticket("Ticket 80 mm", None, 301).startswith("DTE-FE-09: Esta venta llegó a 300 ")
	assert rd.error_tope_ticket("Ticket 80 mm", None, 300) is None
	assert rd.error_tope_ticket("Carta", 3, 2000) is None
	assert rd.error_tope_ticket(None, 3, 4) is None


def test_tope_fuera_de_rango():
	for tope in (1, 1000):
		assert rd.error_tope_fuera_de_rango("Ticket 80 mm", tope) is None
	for tope in (0, 1001):
		assert (
			rd.error_tope_fuera_de_rango("Ticket 80 mm", tope)
			== "El máximo de ítems por venta va de 1 a 1000."
		)
	assert rd.error_tope_fuera_de_rango("Carta", 0) is None


def test_error_cliente_de_una_factura():
	v = {"total": D(100), "receptor": {}, "cliente": "Ana", "retiene": False}
	assert fe.error_cliente(v) is None
	assert fe.error_cliente({**v, "total": D(25000)}) == fe.error_receptor(D(25000), {}, "Ana")
	assert fe.error_cliente({**v, "retiene": True}) == fe.error_retencion_sin_documento(True, {}, "Ana")
