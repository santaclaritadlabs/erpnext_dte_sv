"""Comprobante de Crédito Fiscal (ESP-010): cálculo con el IVA aparte, retención, percepción, armado y revisiones."""

import json
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import (
	ccf,
	cde,
	cle,
	cre,
	fe,
	fex,
	fse,
	nde,
	nota_retencion,
	notas,
	nre,
	retorno,
	tipos,
	validacion,
)
from erpnext_dte_sv.reglas import documento as rd
from tests_reglas.erpnext import con_total
from tests_reglas.test_fe import EMISOR, IDENT, calcular, l, linea
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

CLIENTE = {
	"nombre": "Distribuidora El Sol, S.A. de C.V.",
	"tipo_documento": "36",
	"numero": "0614-010190-101-3",
	"nrc": "98765-4",
	"cod_actividad": "62010",
	"desc_actividad": "Programación informática",
	"direccion": {"departamento": "06", "municipio": "20", "distrito": "01", "complemento": "Bulevar 1"},
	"correo": "compras@example.com",
}
SILLAS = dict(importe=200, cantidad=10, precio=20)


def receptor(**kw):
	return rd.receptor({**CLIENTE, **kw})[0]


def documento_ccf(lineas=None, **kw):
	return ccf.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-03-M001P001-000000000000210"},
			"emisor": EMISOR,
			"receptor": receptor(),
			"condicion": "2",
			"saldo": D(224),
			"dias": 30,
			**con_total({"lineas": lineas or [l(**SILLAS)], "iva_incluido": False, **kw}),
		}
	)


def test_diez_sillas_con_retencion():
	"""El ejemplo de la especificación: 200.00 + 26.00 de IVA = 226.00, menos 2.00 retenidos."""
	d = documento_ccf(agente_retencion=True)
	r, (silla,) = d["resumen"], d["cuerpoDocumento"]
	assert (silla["precioUni"], silla["ventaGravada"], silla["tributos"]) == (D(20), D(200), ["20"])
	assert "ivaItem" not in silla and "totalIva" not in r
	assert r["tributos"] == [{"codigo": "20", "descripcion": rd.NOMBRE_IVA, "valor": D("26.00")}]
	assert (r["subTotal"], r["montoTotalOperacion"]) == (D("200.00"), D("226.00"))
	assert (r["ivaRete"], r["ivaPerci"], r["totalPagar"]) == (D("2.00"), 0, D("224.00"))
	assert r["totalLetras"] == "DOSCIENTOS VEINTICUATRO 00/100 USD"
	assert d["identificacion"]["version"] == 4 and d["identificacion"]["tipoDte"] == "03"
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_diez_sillas_con_percepcion():
	d = documento_ccf(percibe=True)
	r = d["resumen"]
	assert (r["ivaRete"], r["ivaPerci"], r["totalPagar"]) == (0, D("2.00"), D("228.00"))
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_precio_de_erpnext_con_iva_incluido():
	"""El precio sin IVA es el de ERPNext entre 1.13, con ocho decimales."""
	c = linea(l(226, cantidad=10, precio="22.60", descuento="11.30"), con_iva=False)
	assert (c["precioUni"], c["ventaGravada"], c["montoDescu"]) == (D(20), D(200), D(10))
	assert linea(l(10), con_iva=False)["ventaGravada"] == D("8.84955752")
	_, r = calcular([l(10)], con_iva=False)
	assert (r["totalGravada"], r["montoTotalOperacion"]) == (D("8.85"), D("10.00"))


def test_linea_exenta_no_lleva_tributos():
	c = linea(l(50, tasa=0), iva_incluido=False, con_iva=False)
	assert (c["ventaExenta"], c["ventaGravada"], c["tributos"]) == (D(50), 0, None)
	_, r = calcular([l(50, tasa=0)], iva_incluido=False, con_iva=False)
	assert r["tributos"] is None and r["ivaPerci"] == 0 and r["montoTotalOperacion"] == D("50.00")


def test_un_articulo_gratis_no_lleva_el_tributo():
	d = documento_ccf(lineas=[l(**SILLAS), l(0, cantidad=1, precio=0)])
	assert [c["tributos"] for c in d["cuerpoDocumento"]] == [["20"], None]
	assert d["resumen"]["tributos"][0]["valor"] == D("26.00")
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


@pytest.mark.parametrize("sobre_el_total", [True, False])
@pytest.mark.parametrize("iva_incluido", [True, False])
def test_el_total_cuadra_con_erpnext(iva_incluido, sobre_el_total):
	"""Con el descuento de la factura sobre el total o sobre el neto, factura y crédito fiscal quedan a un centavo o menos
	del total de ERPNext."""
	for precio in ("0.99", "1.13", "3.33", "7.77", "19.95", "104.37"):
		for descuento in ("0", "0.01", "0.37", "0.90"):
			lineas = [l(precio), l(precio, cantidad=3), l("5.55", tasa=0)]
			gravada = D(precio) * 2
			con_iva = gravada if iva_incluido else gravada * D("1.13")
			neto = gravada / D("1.13") if iva_incluido else gravada
			exenta = D("5.55")
			if sobre_el_total:
				esperado = con_iva + exenta - D(descuento)
			else:
				parte = D(descuento) * neto / (neto + exenta)
				esperado = (neto - parte) * D("1.13") + exenta - (D(descuento) - parte)
			for con in (True, False):
				_, r = calcular(
					lineas,
					iva_incluido,
					con_iva=con,
					descuento=D(descuento),
					descuento_con_iva=sobre_el_total,
				)
				assert abs(r["montoTotalOperacion"] - rd.r(esperado)) <= D("0.01"), (precio, descuento, con)


def test_percepcion_solo_sobre_bienes_y_desde_100():
	percibir = lambda lineas, percibe=True, **kw: ccf.calcular(  # noqa: E731
		{"lineas": lineas, "iva_incluido": False, "percibe": percibe, **kw}
	)[1]["ivaPerci"]
	servicio = l(500, tipo=rd.SERVICIO)
	assert percibir([l(100)]) == D("1.00")
	assert percibir([l("99.99")]) == 0
	assert percibir([l(100)], False) == 0
	assert percibir([servicio]) == 0
	assert percibir([servicio, l(100)]) == D("1.00")
	assert percibir([servicio, l(99)]) == 0
	assert percibir([l(100, tasa=0)]) == 0
	# El descuento de la factura baja la base de los bienes en su proporción: la mitad de 100.
	assert percibir([l(200, tipo=rd.SERVICIO), l(200)], descuento=D(100), descuento_con_iva=False) == D(
		"1.50"
	)


def test_aviso_de_bienes_y_servicios_en_una_linea():
	"""Avisa solo si, con los bienes de la línea aparte, la percepción podría cambiar."""

	def aviso(*lineas, percibe=True):
		cuerpo, resumen = ccf.calcular({"lineas": lineas, "iva_incluido": False, "percibe": percibe})
		return ccf.aviso_ambos(cuerpo, resumen, percibe)

	ambos = l(100, tipo=ccf.AMBOS)
	assert aviso(l(50), ambos) == (
		"DTE-CCF-04: Estas líneas son de tipo «Ambos (Bienes y Servicios)» y no llevan la percepción del 1 % de IVA, que "
		"solo va sobre los bienes: 2 (A1). Si los bienes y el servicio tienen cada uno su precio, divide la línea en dos: "
		"una con un artículo de tipo «Bienes» y otra con uno de tipo «Servicios»."
	)
	assert ": 1 (A1), 3 (A1). Si" in aviso(ambos, l(200), ambos)
	assert aviso(ambos, percibe=False) is None
	assert aviso(l(99, tipo=ccf.AMBOS)) is None  # ni con todo en bienes llega a USD 100
	assert aviso(l(200), l(500, tipo=rd.SERVICIO)) is None


@pytest.mark.parametrize(
	"emisor,cliente,percibe", [(1, 0, True), (1, 1, False), (0, 0, False), (0, 1, False)]
)
def test_empresa_percibe(emisor, cliente, percibe):
	assert ccf.empresa_percibe(emisor_gran_contribuyente=emisor, gran_contribuyente=cliente) is percibe


def test_receptor():
	assert ccf.receptor(receptor()) == {
		"nit": "06140101901013",
		"nrc": "987654",
		"nombre": CLIENTE["nombre"],
		"codActividad": "62010",
		"descActividad": "Programación informática",
		"nombreComercial": None,
		"direccion": CLIENTE["direccion"],
		"telefono": None,
		"correo": "compras@example.com",
	}
	assert ccf.receptor(receptor(tipo_documento="13", numero="01234567-8"))["nit"] == "012345678"
	assert ccf.receptor(receptor(tipo_documento="03", numero="P1"))["nit"] is None


def error(nit_emisor="06140101901011", **kw):
	return ccf.error_cliente({"receptor": receptor(**kw), "cliente": "El Sol", "nit_emisor": nit_emisor})


def test_error_cliente():
	assert error() is None
	assert error(nrc=None) == (
		"DTE-CCF-01: Para emitir un crédito fiscal a El Sol falta su NRC. Llénalo en el cliente, sección Facturación "
		"electrónica (MH), o cambia el tipo de DTE a Factura."
	)
	assert error(numero=None, nrc=None, cod_actividad=None, direccion=None) == (
		"DTE-CCF-01: Para emitir un crédito fiscal a El Sol faltan su NIT, su NRC, su actividad económica y su dirección "
		"con distrito. Llénalos en el cliente y en su dirección, sección Facturación electrónica (MH), o cambia el tipo de "
		"DTE a Factura."
	)
	assert "falta su NIT. " in error(tipo_documento="03", numero="P1")
	assert "faltan su NRC y su actividad económica. Llénalos en " in error(nrc=None, cod_actividad=None)
	assert "falta su actividad económica. " in error(cod_actividad=None)
	assert "falta su dirección con distrito. Llénalo en el cliente y en su dirección, " in error(
		direccion=None
	)
	assert error(nit_emisor="06140101901013") == (
		"DTE-CCF-03: El cliente El Sol tiene el mismo NIT que tu empresa. El MH no acepta un crédito fiscal a nombre de "
		"quien lo emite: elige otro cliente."
	)


def test_texto_sin_cuenta_de_percepcion():
	assert ccf.SIN_CUENTA_DE_PERCEPCION == (
		"DTE-CCF-02: Esta venta lleva la percepción del 1 % de IVA y falta la «Cuenta de IVA percibido a clientes» del "
		"Emisor DTE. Pide al técnico que la configure."
	)


def test_fijos_coinciden_con_el_armado():
	d = json.loads(rd.compacto(documento_ccf()))
	for campo in ("version", "tipoDte", "tipoModelo", "tipoOperacion", "tipoMoneda"):
		assert d["identificacion"][campo] == ccf.FIJOS[campo][0]
	for regla in tipos.REGLAS.values():
		assert {"FIJOS", "calcular", "armar"} <= set(dir(regla))
	assert tipos.REGLAS == {
		"01": fe,
		"03": ccf,
		"04": nre,
		"05": notas,
		"06": nde,
		"07": cre,
		"08": cle,
		"11": fex,
		"14": fse,
		"15": cde,
		"18": retorno,
	}
	assert tipos.DE_AJUSTE == {"01": retorno, "03": notas, "07": nota_retencion, "11": retorno, "14": retorno}


def test_revision_del_iva_aparte():
	"""Un problema de cada regla propia de los tipos con el IVA aparte."""
	d = documento_ccf(percibe=True)
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS) == []
	d["resumen"]["tributos"][0]["valor"] = D(25)
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS) == [
		("resumen.tributos", "el IVA no es el 13 % de las ventas gravadas menos su descuento"),
		("resumen.montoTotalOperacion", "no es el subtotal más los tributos"),
	]
	sin_tributo = ("solo una línea gravada lleva el tributo 20, y siempre lo lleva",)
	d = documento_ccf(
		[l("0.50"), l(10, tasa=0), l(100)], descuento=D(10), descuento_con_iva=False, saldo=D(0)
	)
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS) == []
	d["cuerpoDocumento"][0]["tributos"] = None
	d["cuerpoDocumento"][1]["tributos"] = ["20"]
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS) == [
		("cuerpoDocumento.0.tributos", *sin_tributo),
		("cuerpoDocumento.1.tributos", *sin_tributo),
	]
	d = documento_ccf(percibe=True)
	d["resumen"]["totalPagar"] = D(226)
	(problema,) = validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)
	assert problema == (
		"resumen.totalPagar",
		"no es el monto total más el IVA percibido y los cargos sin impuesto, menos el IVA y la renta retenidos",
	)


def test_error_de_tipo_de_item():
	assert rd.error_tipo_de_item("Tasa", 4) == (
		"DTE-JSON-01: El artículo Tasa es de tipo 4 (otros tributos por ítem), que el conector no emite. Cambia el «Tipo de "
		"ítem» del artículo o quítalo de la factura."
	)
	assert all(rd.error_tipo_de_item("A", tipo) is None for tipo in (1, 2, 3))


def test_el_descuento_con_iva_se_reparte_sobre_las_ventas_con_iva():
	"""Neto 100 gravado (113 con IVA) y 113 exento, con 22.60 de descuento sobre el total: la mitad a cada uno."""
	_, r = calcular(
		[l(100), l(113, tasa=0)],
		iva_incluido=False,
		con_iva=False,
		descuento=D("22.60"),
		descuento_con_iva=True,
	)
	assert (r["descuExenta"], r["descuGravada"]) == (D("11.30"), D("10.00"))
