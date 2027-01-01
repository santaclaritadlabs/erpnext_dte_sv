"""Cuándo un documento coincide con su DTE recuperado (ESP-022)."""

import datetime
from decimal import Decimal as D

from erpnext_dte_sv.reglas import recuperacion as r

HOY = datetime.date(2027, 1, 1)

MONTOS_DEL_CREDITO = [
	("lo gravado", "$200.00"),
	("lo exento", "$5.00"),
	("lo no sujeto", "$0.00"),
	("lo exportado", "$0.00"),
	("el valor", "$0.00"),
	("el IVA", "$26.00"),
	("el turismo", "$0.00"),
	("la propina y otros cargos", "$0.00"),
	("el IVA percibido", "$0.00"),
	("el IVA retenido", "$0.00"),
	("la renta retenida", "$0.00"),
]


def credito(**receptor):
	resumen = {
		"totalNoSuj": D(0),
		"totalExenta": D(5),
		"totalGravada": D(200),
		"tributos": [{"codigo": "20", "valor": D(26)}],
	}
	return {
		"identificacion": {"tipoDte": "03"},
		"receptor": {"nit": "0614-010190-101-3", **receptor},
		"documentoRelacionado": None,
		"resumen": {
			**resumen,
			"ivaPerci": D(0),
			"ivaRete": D(0),
			"reteRenta": D(0),
			"montoTotalOperacion": D(231),
			"totalPagar": D(231),
		},
	}


def error(a, b):
	return r.error_distinto("DTE-03-X", r.lo_que_dice(a, HOY), r.lo_que_dice(b, HOY))


def test_coinciden_o_dice_la_primera_diferencia():
	assert error(credito(), credito(nit="06140101901013")) is None
	assert error(credito(), credito(nit=None)) is None  # el DTE no trae documento: no se compara
	assert error(credito(nit=None), credito()) == (
		"DTE-NUM-03: La factura no coincide con el DTE recuperado DTE-03-X: el documento del cliente o proveedor dice vacío y el DTE "
		"dice 06140101901013."
	)
	otro = credito()
	otro["resumen"]["tributos"][0]["valor"] = D("1026.5")
	assert error(otro, credito()).endswith(": el IVA dice $1,026.50 y el DTE dice $26.00.")


def test_todo_lo_que_se_compara():
	assert r.lo_que_dice(credito(), HOY) == [
		("el tipo de DTE", "Comprobante de crédito fiscal electrónico"),
		("el documento del cliente o proveedor", "06140101901013"),
		("la fecha", "01/01/2027"),
		("el total", "$231.00"),
		*MONTOS_DEL_CREDITO,
	]
	factura = credito(nit=None, numDocumento="01234567-8")
	assert r.lo_que_dice(factura, HOY)[1] == ("el documento del cliente o proveedor", "012345678")


def test_dice_vacio_lo_que_uno_de_los_dos_no_trae():
	assert r.error_distinto("N", [("el valor", "$1.00")], []) == (
		"DTE-NUM-03: La factura no coincide con el DTE recuperado N: el valor dice $1.00 y el DTE dice vacío."
	)
	# Aunque el DTE no traiga el documento del cliente, lo demás sí se compara.
	sin_cliente = [(r.CLIENTE, ""), ("el total", "$1.00")]
	assert r.error_distinto("N", [(r.CLIENTE, "1"), ("el total", "$2.00")], sin_cliente) is not None


def test_una_nota_compara_el_dte_que_ajusta():
	def nota(codigo):
		return {
			**credito(),
			"identificacion": {"tipoDte": "05"},
			"documentoRelacionado": [{"tipoDocumento": "03", "numeroDocumento": codigo}],
		}

	assert error(nota("A"), nota("A")) is None
	assert error(nota("A"), nota("B")).endswith(": el DTE que ajusta dice A y el DTE dice B.")
	retorno = {**nota("A"), "documentoRelacionado": [{"tipoDocumento": "01", "codigoGeneracion": "A"}]}
	assert ("el DTE que ajusta", "A") in r.lo_que_dice(retorno, HOY)
	dos = {
		**nota("A"),
		"documentoRelacionado": [*nota("B")["documentoRelacionado"], *nota("A")["documentoRelacionado"]],
	}
	assert r.lo_que_dice(dos, HOY)[-1] == ("el DTE que ajusta", "A, B")


def test_mensajes():
	assert r.error_no_sale_de_aqui("N", "05") == (
		"DTE-NUM-03: El DTE recuperado N es de tipo «Nota de crédito electrónica» y no puede salir de este documento."
	)
	assert r.error_no_disponible("N", "Invalidado", sirve=False, ocupado_por=None) == (
		"DTE-NUM-03: El DTE N no se puede unir: está Invalidado o es de otra empresa o ambiente."
	)
	assert r.error_no_disponible("N", "Procesado", sirve=True, ocupado_por="SINV-1") == (
		"DTE-NUM-03: El DTE recuperado N ya está unido a SINV-1."
	)
	assert r.error_no_disponible("N", "Procesado", sirve=True, ocupado_por=None) is None
	assert r.msg_falta_el_segundo("07") == (
		"DTE-NUM-03: Este documento lleva además otro DTE, de tipo «Comprobante de retención electrónico», y no hay uno recuperado "
		"que coincida. Recupera primero ese DTE."
	)
	assert (
		r.MSG_SOLO_RECUPERADOS
		== "DTE-NUM-03: Solo se suelta el DTE de un documento que tiene «DTE recuperado»."
	)
