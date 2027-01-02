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


def test_el_dte_de_retencion_de_un_no_inscrito_no_se_pide_aparte():
	def dte(tipo, receptor="Ana", fecha=HOY, ajusta=None):
		documento = {"documentoRelacionado": [{"tipoDocumento": ajusta}]}
		return {"tipo_dte": tipo, "receptor": receptor, "fecha_emision": fecha, "documento": documento}

	excluido, otra_persona, otro_dia = (
		dte("14"),
		dte("07", "Beto"),
		dte("07", fecha=datetime.date(2026, 12, 31)),
	)
	assert r.por_registrar([dte("07"), excluido, otra_persona, otro_dia]) == [
		excluido,
		otra_persona,
		otro_dia,
	]
	assert r.por_registrar([dte("01"), excluido]) == [dte("01"), excluido]
	# En su devolución, el retorno se pide y la nota que ajusta la retención no; la de una venta sí.
	retorno, de_la_venta = dte("18"), dte("05", ajusta="03")
	assert r.por_registrar([dte("05", ajusta="07"), retorno, de_la_venta]) == [retorno, de_la_venta]
	assert r.por_registrar([dte("05", ajusta="07"), excluido]) == [dte("05", ajusta="07"), excluido]


def test_que_documento_se_registra():
	def dte(tipo, titulo=None):
		return {"identificacion": {"tipoDte": tipo}, "receptor": {"bienTitulo": titulo}}

	assert r.REGISTRO == {
		"01": ("Sales Invoice", "su factura", "Registrar venta"),
		"03": ("Sales Invoice", "su factura", "Registrar venta"),
		"11": ("Sales Invoice", "su factura", "Registrar venta"),
		"14": ("Purchase Invoice", "su compra", "Registrar compra"),
		"07": ("Purchase Invoice", "su compra", "Registrar compra"),
		"04": ("Delivery Note", "su entrega", "Registrar entrega"),
		"08": ("Liquidacion a Mandante DTE", "su liquidación", "Registrar liquidación"),
		"15": ("Donacion recibida DTE", "su donación", "Registrar donación"),
		"05": (None, "su devolución", "Registrar devolución"),
		"18": (None, "su devolución", "Registrar devolución"),
		"06": (None, "su nota de débito", "Registrar nota de débito"),
	}
	assert r.doctype_que_registra(dte("01")) == "Sales Invoice"
	assert r.doctype_que_registra(dte("04", "02")) == "Delivery Note"
	assert r.doctype_que_registra(dte("04", "04")) == "Stock Entry"


def test_mensajes():
	assert r.msg_falta_la_factura("N") == (
		"DTE-NUM-03: El DTE recuperado N ajusta otra factura que no está en ERPNext. Registra primero esa factura."
	)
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
