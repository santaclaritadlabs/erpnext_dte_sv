"""A qué DTE se une cada PDF de un proveedor (ESP-017)."""

import pytest

from erpnext_dte_sv.reglas import union_pdf as u

A, B, C = (f"{letra * 8}-1111-4222-8333-{letra * 12}" for letra in "ABC")
NA, NB = "DTE-03-M001P001-000000000000123", "DTE-05-M001P001-000000000000007"
DTES = [
	{"codigo": A, "numero": NA, "archivo": "compra.json"},
	{"codigo": B, "numero": NB, "archivo": "Nota 7.json"},
]
NADA = u.DelPdf()


@pytest.mark.parametrize(
	"texto",
	[
		f"Código de generación: {A}\nNúmero de control: {NA} ",
		f"Código de generación:\n{A[:24]}\n{A[24:]}\nNúmero de control:\n{NA[:16]}\n{NA[16:]}\nSello",
		f"código: {A.lower()} control {NA}".replace("-", "\u00ad"),
		f"{A} {NA} otra vez {A} {NA}".replace("-", "\u2013"),
	],
)
def test_lee_el_codigo_como_lo_imprima_el_proveedor(texto):
	assert u.del_texto(texto) == ((A,), (NA,))


def test_lee_varios_en_su_orden():
	assert u.del_texto(f"{B} {NB} modifica a {A}") == ((B, A), (NB,))
	assert u.del_texto("Recibo 15 por $20.00") == u.del_texto("") == ((), ())


def test_es_de_otro():
	assert not u.es_de_otro(NADA, A, NA)
	assert not u.es_de_otro(u.DelPdf((B, A), (NA,)), A, NA)
	assert not u.es_de_otro(u.DelPdf((A,), (NA,)), A, None)
	assert not u.es_de_otro(u.DelPdf((), (NA,)), A, NA)
	assert u.es_de_otro(u.DelPdf((B,), ()), A, NA) is True
	assert u.es_de_otro(u.DelPdf((B, A), ()), A, NA)
	assert u.es_de_otro(u.DelPdf((B,), (NA,)), A, NA)
	assert u.es_de_otro(u.DelPdf((), (NB,)), A, NA) is True
	# La nota cita el código de la factura, pero su número de control es otro.
	assert u.es_de_otro(u.DelPdf((B, A), (NB,)), A, NA)


def test_textos():
	assert u.msg_de_otro("x.pdf", u.DelPdf((A, B), (NB,)), A) == (
		f"DTE-REC-12: x.pdf dice ser del DTE {B}, no del {A}. ¿Guardarlo de todos modos?"
	)
	assert u.msg_de_otro("x.pdf", u.DelPdf((A,), (NB,)), A).startswith(
		f"DTE-REC-12: x.pdf dice ser del DTE {NB},"
	)
	assert u.msg_intercambiar(NA) == f"El DTE {NA} ya tiene un PDF. ¿Intercambiar los PDF de los dos DTE?"


@pytest.mark.parametrize(
	("archivo", "del_pdf", "esperado"),
	[
		(f"factura {A.lower()} (1).pdf", NADA, (A, "El nombre trae su código")),
		(f"{A}.pdf", u.DelPdf((A,), (NA,)), (A, "El nombre trae su código")),
		(f"{A}.pdf", u.DelPdf((B,), (NB,)), (None, "El código de su nombre no es el del PDF")),
		("x.pdf", u.DelPdf((A,), (NA,)), (A, "El PDF trae su código")),
		("x.pdf", u.DelPdf((B, A), (NB,)), (B, "El PDF trae su código")),
		("x.pdf", u.DelPdf((A,), ()), (A, "El PDF trae su código")),
		# Cita a A, pero no es A.
		("x.pdf", u.DelPdf((C, A), ()), (None, "Falta el JSON de este DTE")),
		("x.pdf", u.DelPdf((A,), (NB,)), (None, "Falta el JSON de este DTE")),
		(f"{C}.pdf", NADA, (None, "Falta el JSON de este DTE")),
		("COMPRA.PDF", NADA, (A, "Se llama igual que su JSON")),
		("nota 7.pdf", NADA, (B, "Se llama igual que su JSON")),
		("compra.pdf", u.DelPdf((C,), ()), (None, "Falta el JSON de este DTE")),
		("compra.pdf", u.DelPdf((B,), (NB,)), (B, "El PDF trae su código")),
		("recibo.pdf", NADA, (None, "No se encontró su código")),
	],
)
def test_proponer(archivo, del_pdf, esperado):
	assert u.proponer([(archivo, del_pdf)], DTES) == [esperado]


def test_dos_json_con_el_mismo_nombre_no_deciden():
	dtes = [DTES[0], DTES[1] | {"archivo": "compra.json"}]
	assert u.proponer([("compra.pdf", NADA)], dtes) == [(None, "No se encontró su código")]


def test_uno_guardado_no_tiene_nombre_de_json():
	assert u.proponer([("compra.pdf", NADA)], [DTES[0] | {"archivo": None}]) == [
		(None, "No se encontró su código")
	]


def test_no_propone_el_mismo_dte_dos_veces():
	suyo = u.DelPdf((A,), (NA,))
	assert u.proponer([("1.pdf", suyo), ("2.pdf", suyo), ("3.pdf", NADA), ("4.pdf", NADA)], DTES) == [
		(A, "El PDF trae su código"),
		(None, "Otro PDF de la lista es de ese DTE"),
		(None, "No se encontró su código"),
		(None, "No se encontró su código"),
	]


def test_rotulo():
	dte = {"emisor": "El Clavo", "fecha": "12/01/2027", "total": "1113.5", "numero": NA, "tipo": "Evento"}
	assert u.rotulo(dte) == f"El Clavo · 12/01/2027 · $1,113.50 · {NA}"
	assert u.rotulo(dte | {"numero": None}).endswith(" · Evento")
