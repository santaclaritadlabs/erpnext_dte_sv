"""Factura de Sujeto Excluido (ESP-012): cálculo sin IVA, renta retenida, armado, revisiones y representación gráfica."""

from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import fse, proveedores, validacion
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_ccf import CLIENTE
from tests_reglas.test_fe import EMISOR, IDENT
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

JUAN = {
	**CLIENTE,
	"nombre": "Juan Pérez",
	"tipo_documento": "13",
	"numero": "01234567-8",
	"nrc": "",
	"cod_actividad": "",
	"desc_actividad": "",
}
CAFE = dict(cantidad=100, precio=3, importe=300)


def compra(cantidad, precio, importe, tipo=1):
	"""Una línea como la da lectura.compra, sin tasa de IVA."""
	return {
		"codigo": "A1",
		"descripcion": "Café en grano",
		"cantidad": D(cantidad),
		"unidad": 59,
		"tipo": tipo,
		"precio": D(str(precio)),
		"descuento": D(cantidad) * D(str(precio)) - D(str(importe)),
		"importe": D(str(importe)),
		"tasa": D(0),
	}


def receptor(**kw):
	return rd.receptor({**JUAN, **kw})[0]


def documento_fse(lineas=None, **kw):
	return fse.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-14-M001P001-000000000000009"},
			"emisor": EMISOR,
			"receptor": receptor(),
			"lineas": lineas or [compra(**CAFE)],
			"iva_incluido": False,
			"renta": D(0),
			"cobros": [("01", D(300), None)],
			"saldo": D(0),
			"dias": 0,
			"condicion": "1",
			**kw,
		}
	)


def test_compra_de_cafe_pagada_en_efectivo():
	d = documento_fse()
	(cafe,), r = d["cuerpoDocumento"], d["resumen"]
	assert (cafe["cantidad"], cafe["precioUni"], cafe["compra"], cafe["montoDescu"]) == (100, 3, 300, 0)
	assert set(cafe) == {*fse.ITEM, "compra"}
	assert (r["totalCompra"], r["descu"], r["totalDescu"], r["subTotal"]) == (300, 0, 0, 300)
	assert (r["reteRenta"], r["totalPagar"]) == (0, 300)
	assert r["totalLetras"] == "TRESCIENTOS 00/100 USD"
	assert [(p["codigo"], p["montoPago"]) for p in r["pagos"]] == [("01", 300)]
	assert "nombreComercial" not in d["emisor"] and "nrc" not in d["receptor"]
	assert d["receptor"]["codActividad"] is None
	assert (d["identificacion"]["tipoDte"], d["identificacion"]["version"]) == ("14", 2)
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_servicio_con_renta_y_anticipo():
	"""USD 300.00 de servicios con un anticipo de 100.00: la renta es 30.00 de toda la operación y se pagan 270.00."""
	d = documento_fse(
		[compra(1, 300, 300, tipo=2)],
		renta=D(30),
		cobros=[("13", D(90), None)],
		saldo=D(180),
		dias=30,
		condicion="3",
	)
	r = d["resumen"]
	assert (r["subTotal"], r["reteRenta"], r["totalPagar"]) == (300, 30, 270)
	assert [p["montoPago"] for p in r["pagos"]] == [90, 180]
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_descuentos_de_linea_y_de_la_compra():
	d = documento_fse([compra(2, 50, 90), compra(1, 10, 10)], descuento=D(20), cobros=[("01", D(80), None)])
	r = d["resumen"]
	assert [c["compra"] for c in d["cuerpoDocumento"]] == [90, 10]
	assert (r["totalCompra"], r["descu"], r["totalDescu"], r["subTotal"]) == (100, 20, 30, 80)
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


@pytest.mark.parametrize(
	("campo", "problema"),
	[
		("totalCompra", "no es la suma de las líneas"),
		("totalDescu", "no suma los descuentos de las líneas y el de la compra"),
		("subTotal", "no es el total de compras menos el descuento de la compra"),
		("totalPagar", "no es el subtotal menos la retención de renta"),
	],
)
def test_revision_de_los_totales(campo, problema):
	d = documento_fse([compra(2, 50, 90, tipo=2)], descuento=D(10), renta=D(8), cobros=[("01", D(72), None)])
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS) == []
	d["resumen"][campo] += D("0.05")
	assert (f"resumen.{campo}", problema) in validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)


def test_revision_de_la_linea():
	d = documento_fse()
	d["cuerpoDocumento"][0]["precioUni"] = D(4)
	assert [ruta for ruta, _ in validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)] == [
		"cuerpoDocumento.0.precioUni"
	]


def test_fijos_coinciden_con_el_armado():
	d = documento_fse()
	partes = {**d["resumen"], **d, **d["identificacion"]}
	for campo, (valor, _) in fse.FIJOS.items():
		assert partes[campo] == valor, campo


def test_errores_del_proveedor():
	assert fse.error_proveedor(receptor(), "Juan Pérez") is None
	assert fse.error_proveedor(receptor(direccion=None), "Juan Pérez") == (
		"DTE-FSE-01: Para emitir la factura de sujeto excluido a Juan Pérez falta el distrito de su dirección. Llénalo en la "
		"dirección del proveedor."
	)
	assert fse.error_proveedor(receptor(tipo_documento="", numero="", direccion=None), "Juan Pérez") == (
		"DTE-FSE-01: Para emitir la factura de sujeto excluido a Juan Pérez faltan su tipo de documento de identificación, su "
		"número de documento (Tax ID) y el distrito de su dirección. Llénalos en el proveedor y en la dirección del proveedor."
	)
	assert fse.error_proveedor(receptor(nrc="1234-5"), "Juan Pérez") == (
		"DTE-FSE-01: El proveedor Juan Pérez tiene NRC: está inscrito en IVA y el MH no acepta una factura de sujeto excluido a "
		"su nombre. Desmarca «Sujeto excluido del IVA» en el proveedor o corrige su NRC."
	)


def test_iva_en_la_compra():
	assert fse.error_iva([]) is None
	assert fse.error_iva(["IVA 13 %"]) == (
		"DTE-FSE-02: Un sujeto excluido no cobra IVA. Quita la fila de IVA de la compra o revisa si el proveedor está inscrito "
		"en IVA."
	)


def test_cuenta_de_renta():
	assert fse.SIN_CUENTA_DE_RENTA == (
		"DTE-FSE-03: Esta compra lleva retención de renta y falta la «Cuenta de renta retenida por pagar» del Emisor DTE. Pide "
		"al técnico que la configure."
	)


def test_aviso_de_renta():
	def aviso(servicios, renta, persona="Individual"):
		return fse.aviso_renta("Juan Pérez", persona, D(servicios), D(renta))

	assert aviso(300, 0) == (
		"La compra a Juan Pérez tiene servicios por $300.00 y una retención de renta de $0.00. El Código Tributario, art. 156, "
		"pide 10 %: $30.00. Puede validar igual."
	)
	assert aviso(300, 30) is None and aviso(0, 0) is None
	assert aviso(300, "30.01") is None and aviso(300, "30.02")
	assert aviso(0, 5).startswith("La compra a Juan Pérez tiene servicios por $0.00")
	assert aviso(300, 0, "Company") is None


def test_tipos_de_la_compra():
	def tipos(domiciliado, sujeto_excluido):
		return proveedores.tipos_de_la_compra(domiciliado=domiciliado, sujeto_excluido=sujeto_excluido)

	assert tipos(1, 1) == ("14",)
	assert tipos(0, 1) == tipos(1, 0) == tipos(None, None) == ()


def test_representacion_grafica():
	d = documento_fse([compra(1, 300, 300, tipo=2)], renta=D(30), cobros=[("01", D(270), None)])
	m = rg.modelo({**rd._a_json(d), "selloRecibido": "SELLO"}, nombres)
	assert (m["tipo"], m["titulo_receptor"], m["sin_relacionados"]) == (
		"Factura de sujeto excluido",
		"Receptor (sujeto excluido)",
		True,
	)
	assert m["montos"] == ["Compras"] and m["items"][0]["montos"] == ["300.00"]
	assert m["resumen"] == [
		("Total de operaciones", "300.00"),
		("Descuento global al total de operaciones", "0.00"),
		("Sub total", "300.00"),
		("Retención renta", "30.00"),
	]
	assert ("Actividad económica", rg.GUION, True) in m["receptor"]
