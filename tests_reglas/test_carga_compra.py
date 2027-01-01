"""Una compra de la carga frente al DTE de su proveedor (ESP-026): qué bloquea y qué solo avisa."""

import datetime
from decimal import Decimal

import pytest

from erpnext_dte_sv.reglas import carga_compra as reglas

FECHA = datetime.date(2026, 12, 30)
RECIBIDO = {
	"tipo_dte": "03",
	"tipo": "03 · Comprobante de crédito fiscal electrónico",
	"emisor_nit": "06140101901012",
	"fecha_emision": FECHA,
	"total": 133.0,
}
RESUMEN = {
	"totalGravada": 110,
	"descuGravada": 10,
	"totalExenta": 15,
	"totalNoSuj": 7,
	"descuExenta": 1,
	"descuNoSuj": 1,
	"tributos": [{"codigo": "20", "valor": 13}, {"codigo": "59", "valor": 5}],
}
COMPRA = {
	"documento": "Comprobante de crédito fiscal",
	"devolucion": False,
	"nit": "0614-010190-101-2",
	"fecha": FECHA,
	"totales": [Decimal(133), Decimal(134)],
	"retenido": Decimal(0),
	"otros_impuestos": [],
	"montos": (Decimal(13), Decimal(100), Decimal(20)),
}


def comparar(compra=None, resumen=None, **recibido):
	return reglas.comparar(RECIBIDO | recibido, RESUMEN | (resumen or {}), COMPRA | (compra or {}))


def test_una_compra_igual():
	assert comparar() == ([], [])
	assert comparar(total=134) == ([], [])  # el total sin la retención que la empresa le descuenta


@pytest.mark.parametrize(
	("compra", "error"),
	[
		(
			{"documento": "Factura"},
			f"El tipo de documento no coincide: la compra dice Factura y el DTE {RECIBIDO['tipo']}.",
		),
		(
			{"documento": None},
			f"El tipo de documento no coincide: la compra dice ninguno y el DTE {RECIBIDO['tipo']}.",
		),
		(
			{"devolucion": True},
			f"El tipo de documento no coincide: la compra dice devolución y el DTE {RECIBIDO['tipo']}.",
		),
		({"nit": "1"}, "El NIT del proveedor no coincide: la compra dice 1 y el DTE 06140101901012."),
		({"nit": None}, "El NIT del proveedor no coincide: la compra dice ninguno y el DTE 06140101901012."),
		(
			{"fecha": datetime.date(2026, 12, 31)},
			"La fecha del documento no coincide: la compra dice 31/12/2026 y el DTE 30/12/2026.",
		),
		({"fecha": None}, "La fecha del documento no coincide: la compra dice ninguna y el DTE 30/12/2026."),
		(
			{"totales": [Decimal("132.99"), Decimal(5)]},
			"El total no coincide: la compra dice $132.99 y el DTE $133.00.",
		),
	],
)
def test_lo_que_bloquea(compra, error):
	assert comparar(compra) == ([f"DTE-CARGA-10: {error}"], [])


def test_la_retencion_y_la_percepcion_solo_si_el_dte_las_trae():
	assert comparar({"retenido": Decimal(1)}) == ([], [])
	assert comparar({"retenido": Decimal(1)}, {"ivaRete1": 1}) == ([], [])
	assert comparar(None, {"ivaRete1": 1})[0] == [
		"DTE-CARGA-10: El IVA retenido no coincide: la compra dice $0.00 y el DTE $1.00."
	]
	assert comparar({"otros_impuestos": [Decimal(3), Decimal(1)]}, {"ivaPerci1": 1}) == ([], [])
	assert comparar({"otros_impuestos": [Decimal(3)]}, {"ivaPerci1": 1})[0] == [
		"DTE-CARGA-10: El IVA percibido no coincide: la compra dice $0.00 y el DTE $1.00."
	]


def test_los_montos_solo_avisan():
	assert comparar({"montos": (Decimal(0), Decimal(0), Decimal(120))}) == (
		[],
		[
			"DTE-CARGA-10: El crédito fiscal no coincide: la compra dice $0.00 y el DTE $13.00.",
			"DTE-CARGA-10: Lo gravado no coincide: la compra dice $0.00 y el DTE $100.00.",
			"DTE-CARGA-10: Lo exento y no sujeto no coincide: la compra dice $120.00 y el DTE $20.00.",
		],
	)


def test_una_factura_no_da_credito_fiscal():
	assert comparar({"documento": "Factura", "montos": (0, 0, 0)}, tipo_dte="01") == ([], [])


def test_una_nota_de_credito_es_una_devolucion_y_los_demas_tipos_son_otro():
	assert comparar({"devolucion": True, "documento": None}, tipo_dte="05") == ([], [])
	assert comparar({"documento": "Otro"}, tipo_dte="05")[0]
	assert comparar({"documento": "Otro"}, tipo_dte="11") == ([], [])
	assert comparar(tipo_dte="11")[0]


def test_el_dte_que_no_se_puede_usar():
	assert reglas.msg_dte_sin_usar("A", None) == (
		"DTE-CARGA-11: El DTE A no está en «Documentos recibidos». Sube primero su archivo JSON."
	)
	assert reglas.msg_dte_sin_usar("A", "Invalidado") == (
		"DTE-CARGA-11: El DTE A está «Invalidado», y solo se carga uno con sello y vigente."
	)
