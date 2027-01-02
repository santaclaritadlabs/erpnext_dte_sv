"""Las filas de una venta, una nota o una devolución de la carga, desde su DTE recuperado (ESP-026)."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import carga_venta as reglas
from erpnext_dte_sv.reglas.carga_excel import FALTA

DIA = datetime.date(2026, 12, 31)
CONOCIDO = {
	"empresa": "E",
	"cliente": "C",
	"direccion": "C-Billing",
	"original": "FC-1",
	"mueve_existencias": 1,
	"tipo_del_original": None,
	"pos_profile": "Caja",
	"cuenta_de_iva": "IVA",
	"cuenta_de_turismo": "Turismo",
	"cuenta_de_propinas": "Propinas",
	"cuenta_de_cargos": "Cargos",
	"cuenta_de_seguro": "Seguro",
	"cuenta_de_flete": "Flete",
	"plantilla_exenta": "Exento",
	"plantilla_no_sujeta": "No sujeto",
	"unidades": {"A-1": [("Nos", "59"), ("Caja", "36")]},
	"modos_de_pago": {"01": ["Efectivo"], "03": ["Visa", "Mastercard"]},
}


def linea(**cambios):
	return {
		"tipoItem": 1,
		"codigo": "A-1",
		"descripcion": "Uno",
		"cantidad": D(2),
		"uniMedida": 59,
		"precioUni": D("11.3"),
		"montoDescu": D(0),
		"ventaNoSuj": D(0),
		"ventaExenta": D(0),
		"ventaGravada": D("22.6"),
		"tributos": None,
		"noGravado": D(0),
		**cambios,
	}


def json_(tipo="01", lineas=None, resumen=None, **partes):
	return {
		"identificacion": {"tipoDte": tipo, "horEmi": "10:00:00"},
		"emisor": {},
		"receptor": {"tipoDocumento": "36", "numDocumento": "06140101901011", "nombre": "C"},
		"cuerpoDocumento": lineas or [linea()],
		"resumen": resumen or {},
		**partes,
	}


def venta(documento, **conocido):
	tipo = documento["identificacion"]["tipoDte"]
	return reglas.venta(
		documento, {"name": "COD", "tipo_dte": tipo, "fecha_emision": DIA}, CONOCIDO | conocido
	)


def test_una_factura_a_credito():
	(fila,) = venta(json_(resumen={"pagos": [{"codigo": "13", "montoPago": D("22.6"), "periodo": 30}]}))
	assert fila == {
		"customer": "C",
		"customer_address": "C-Billing",
		"company": "E",
		"set_posting_time": 1,
		"posting_date": DIA,
		"posting_time": "10:00:00",
		"due_date": datetime.date(2027, 1, 30),
		"dte_recuperado": "COD",
		"update_stock": 1,
		"ignore_pricing_rule": 1,
		"is_pos": 0,
		"pos_profile": None,
		"items.item_code": "A-1",
		"items.description": "Uno",
		"items.qty": D(2),
		"items.uom": "Nos",
		"items.price_list_rate": D("11.3"),
		"items.rate": D("11.3"),
		"items.warehouse": None,
		"taxes.charge_type": "On Net Total",
		"taxes.account_head": "IVA",
		"taxes.rate": D(13),
		"taxes.included_in_print_rate": 1,
		"taxes.description": "IVA",
	}


@pytest.mark.parametrize(
	("tipo", "precio", "incluido", "escrito"),
	[
		("01", "11.30", 1, "11.3"),  # como lo lleva el DTE
		("01", "2.825", 0, "2.5"),  # 2.50 más IVA
		("01", "3.3333", 1, "3.3333"),  # no cabe en centavos de ninguna forma
		("03", "10.00", 0, "10"),
		("03", "8.84955752", 1, "10"),  # 10.00 con el IVA incluido
	],
)
def test_el_precio_como_se_escribio(tipo, precio, incluido, escrito):
	(fila,) = venta(json_(tipo, [linea(precioUni=D(precio))]))
	assert (fila["taxes.included_in_print_rate"], round(fila["items.rate"], 6)) == (incluido, D(escrito))


def test_las_lineas():
	"""Con descuento, regalada, exenta, no sujeta, de un servicio y sin código."""
	lineas = [
		linea(precioUni=D(10), montoDescu=D(4)),
		linea(montoDescu=D("22.6"), ventaGravada=D(0)),
		linea(ventaGravada=D(0), ventaExenta=D("22.6"), uniMedida=36),
		linea(ventaGravada=D(0), ventaNoSuj=D("22.6"), uniMedida=99),
		linea(tipoItem=2, uniMedida=99),
		linea(codigo=None),
	]
	filas = venta(json_(lineas=lineas))
	assert (filas[0]["items.price_list_rate"], filas[0]["items.rate"]) == (10, 8)
	assert "items.discount_percentage" not in filas[0]
	assert (filas[1]["items.rate"], filas[1]["items.discount_percentage"]) == (0, 100)
	assert [f.get("items.item_tax_template") for f in filas] == [
		None,
		None,
		"Exento",
		"No sujeto",
		None,
		None,
	]
	assert [f["items.uom"] for f in filas] == ["Nos", "Nos", "Caja", FALTA, None, None]
	assert filas[5]["items.item_code"] is FALTA


def test_los_impuestos_y_los_cargos():
	"""El turismo de todas las líneas, el seguro, el flete, la propina y otro cargo."""
	lineas = [
		linea(tributos=["59"]),
		linea(noGravado=D(3), ventaGravada=D(0), descripcion=reglas.PROPINA),
		linea(noGravado=D(2), ventaGravada=D(0), descripcion="Reembolso"),
	]
	filas = venta(json_(lineas=lineas, resumen={"seguro": D(1), "flete": D(4)}))
	assert [(f["taxes.account_head"], f.get("taxes.rate") or f["taxes.tax_amount"]) for f in filas] == [
		("IVA", 13),
		("Turismo", 5),
		("Seguro", 1),
		("Flete", 4),
		("Propinas", 3),
		("Cargos", 2),
	]
	assert [(f["taxes.charge_type"], f["taxes.description"]) for f in filas] == [
		("On Net Total", "IVA"),
		("On Net Total", "Turismo"),
		("Actual", "Seguro"),
		("Actual", "Flete"),
		("Actual", reglas.PROPINA),
		("Actual", "Reembolso"),
	]
	assert [f["items.item_code"] for f in filas if "items.item_code" in f] == ["A-1"]
	de_un_retorno = venta(json_("18", resumen={"totalSeguro": D(1), "totalFlete": D(4)}))
	assert [f["taxes.tax_amount"] for f in de_un_retorno[1:]] == [-1, -4]
	sin_cuentas = dict.fromkeys((c for c in CONOCIDO if c.startswith("cuenta_")), None)
	assert {f["taxes.account_head"] for f in venta(json_(lineas=lineas), **sin_cuentas)} == {FALTA}


@pytest.mark.parametrize(
	("tipo", "precio", "resumen", "sobre", "monto"),
	[
		("01", "11.30", {"descuGravada": D("1.13")}, "Grand Total", "1.13"),
		("01", "2.825", {"descuGravada": D("1.13")}, "Net Total", "1"),
		("03", "10", {"descuGravada": D(1), "descuExenta": D(2), "descuNoSuj": D(3)}, "Net Total", "6"),
		("03", "8.84955752", {"descuGravada": D(1)}, "Grand Total", "1.13"),
	],
)
def test_el_descuento_de_la_factura(tipo, precio, resumen, sobre, monto):
	(fila,) = venta(json_(tipo, [linea(precioUni=D(precio))], resumen))
	assert (fila["apply_discount_on"], fila["discount_amount"]) == (sobre, D(monto))


def test_los_pagos():
	"""Una parte en efectivo, otra con una tarjeta que no se sabe cuál es, y el resto a crédito."""
	pagos = [
		{"codigo": "01", "montoPago": D(5), "periodo": None},
		{"codigo": "03", "montoPago": D(6), "periodo": None},
		{"codigo": "13", "montoPago": D(7), "periodo": 15},
	]
	filas = venta(json_(resumen={"pagos": pagos}))
	assert (filas[0]["is_pos"], filas[0]["pos_profile"]) == (1, "Caja")
	assert filas[0]["due_date"] == datetime.date(2027, 1, 15)
	assert [(f["payments.mode_of_payment"], f["payments.amount"]) for f in filas] == [
		("Efectivo", 5),
		(FALTA, 6),
	]
	assert venta(json_(resumen={"pagos": pagos}), pos_profile=None)[0]["pos_profile"] is FALTA
	con_plazo = [
		{"codigo": "01", "montoPago": D(5), "periodo": 30},
		{"codigo": "99", "montoPago": D(1), "periodo": None},
	]
	una, otra = venta(json_(resumen={"pagos": con_plazo}))
	assert (una["due_date"], una["payments.mode_of_payment"]) == (datetime.date(2027, 1, 30), "Efectivo")
	assert otra["payments.mode_of_payment"] is FALTA
	assert venta(json_())[0]["due_date"] == DIA


def test_la_nota_la_devolucion_y_la_remitida():
	de = {"documentoRelacionado": [{"tipoDocumento": "03", "numeroDocumento": "ORIGINAL"}]}
	resumen = {"descuGravada": D(1), "pagos": [{"codigo": "01", "montoPago": D(5), "periodo": None}]}
	(credito,) = venta(json_("05", resumen=resumen, **de))
	assert (credito["is_return"], credito["return_against"], credito["update_stock"]) == (1, "FC-1", 1)
	assert credito["due_date"] == DIA
	assert (credito["items.qty"], credito["discount_amount"], credito["is_pos"]) == (-2, -1, 0)
	assert venta(json_("05", **de), mueve_existencias=0)[0]["update_stock"] == 0
	(debito,) = venta(json_("06", **de), original=None)
	assert (debito["is_debit_note"], debito["return_against"], debito["update_stock"]) == (1, FALTA, 0)
	assert debito["items.qty"] == 2
	remitida = {"documentoRelacionado": [{"tipoDocumento": "04", "numeroDocumento": "NR"}]}
	assert venta(json_("03", **remitida))[0]["update_stock"] == 0


def test_la_exportacion():
	de_bienes = json_("11", resumen={"codIncoterms": "09"})
	de_bienes["emisor"] = {"recintoFiscal": "02", "regimen": "1000.000"}
	(fila,) = venta(de_bienes)
	assert fila["customer"] == "C"
	assert (fila["dte_recinto_fiscal"], fila["dte_regimen"]) == ("02", "1000.000")
	assert reglas.fex.INCOTERMS[fila["incoterm"]][0] == "09"
	assert (fila["taxes.rate"], fila["taxes.included_in_print_rate"]) == (0, 0)
	assert venta(json_("11"))[0]["incoterm"] is None


def test_el_original():
	assert reglas.original({"documentoRelacionado": [{"numeroDocumento": "A"}]}) == "A"
	assert reglas.original({"documentoRelacionado": [{"codigoGeneracion": "B"}]}) == "B"


def test_el_cliente_que_falta():
	receptor = {
		"tipoDocumento": "36",
		"numDocumento": "06140101901011",
		"nombre": "C",
		"nrc": "1",
		"codActividad": "46900",
		"descActividad": "Comercio",
	}
	assert reglas.cliente(json_(receptor=receptor)) == {
		"customer_name": "C",
		"customer_type": FALTA,
		"customer_group": FALTA,
		"territory": FALTA,
		"dte_tipo_documento_identificacion": "36",
		"tax_id": "06140101901011",
		"dte_nrc": "1",
		"dte_actividad_economica": "46900",
		"dte_actividad_texto": None,
	}
	con_dui = reglas.cliente(
		json_(receptor={"tipoDocumento": "13", "numDocumento": "012345678", "nombre": "Ana"})
	)
	assert con_dui["customer_type"] == reglas.PERSONA_NATURAL
	del_exterior = reglas.cliente(json_(receptor=receptor | {"tipoPersona": 2}))
	assert del_exterior["dte_actividad_texto"] == "Comercio"
	assert del_exterior["customer_type"] == reglas.fex.PERSONA_JURIDICA
