"""«Documentos asociados» de una venta (ESP-010)."""

import pytest

from erpnext_dte_sv.reglas import asociados as a
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from erpnext_dte_sv.reglas import validacion
from tests_reglas.test_ccf import documento_ccf
from tests_reglas.test_fe import doc, l

ORDEN = {
	"de_quien": a.RECEPTOR,
	"identificacion": " OC-2027-015 ",
	"descripcion": "Orden de compra de 10 sillas",
}
MEDICO = {
	"de_quien": a.MEDICO,
	"medico_nombre": "Ana Ruiz",
	"medico_nit": "0614-010190-101-3",
	"medico_documento": None,
	"servicio": "1",
}
SALUD, COMERCIO = "86201", "46491"


def test_opciones():
	assert a.opciones(SALUD) == ("1", "2", "3")
	assert a.opciones(COMERCIO) == a.opciones(None) == ("1", "2")


@pytest.mark.parametrize(
	"fila,problema",
	[
		(ORDEN, None),
		(MEDICO, None),
		({**MEDICO, "medico_nit": None, "medico_documento": "P1"}, None),
		({**ORDEN, "de_quien": "4"}, "elige de quién es el documento"),
		({**ORDEN, "identificacion": " "}, "falta la identificación del documento"),
		({**ORDEN, "identificacion": "OC1", "descripcion": "abc"}, None),
		({**ORDEN, "identificacion": "OC"}, "la identificación del documento lleva de 3 a 100 caracteres"),
		({**ORDEN, "identificacion": "x" * 100, "descripcion": "x" * 300}, None),
		(
			{**ORDEN, "identificacion": "x" * 101},
			"la identificación del documento lleva de 3 a 100 caracteres",
		),
		({**ORDEN, "descripcion": None}, "falta la descripción"),
		({**ORDEN, "descripcion": "x" * 301}, "la descripción lleva de 3 a 300 caracteres"),
		({**MEDICO, "medico_nombre": ""}, "falta el nombre del médico"),
		(
			{**MEDICO, "medico_nit": None},
			"escribe el NIT del médico o, si no está domiciliado en el país, su documento de identificación; solo uno",
		),
		(
			{**MEDICO, "medico_documento": "P1"},
			"escribe el NIT del médico o, si no está domiciliado en el país, su documento de identificación; solo uno",
		),
		({**MEDICO, "medico_nit": "012345678"}, "el NIT del médico lleva 14 números"),
		(
			{**MEDICO, "medico_nit": None, "medico_documento": "x" * 26},
			"el documento de identificación del médico lleva de 1 a 25 caracteres",
		),
		({**MEDICO, "servicio": None}, "elige el servicio realizado"),
	],
)
def test_error_de_una_fila(fila, problema):
	esperado = problema and f"DTE-JSON-01: En «Documentos asociados», fila 2: {problema}."
	assert a.error_asociados([ORDEN, fila], SALUD) == esperado


def test_medico_solo_en_una_empresa_de_salud_y_hasta_diez_filas():
	assert "elige de quién" in a.error_asociados([MEDICO], COMERCIO)
	assert a.error_asociados([ORDEN] * 10, COMERCIO) is None
	assert a.error_asociados([ORDEN] * 11, COMERCIO) == (
		"DTE-JSON-01: «Documentos asociados» admite hasta 10 filas."
	)


def test_armar():
	assert a.armar([]) is None
	orden, medico = a.armar([ORDEN, MEDICO])
	assert orden == {
		"codDocAsociado": 2,
		"descDocumento": "OC-2027-015",
		"detalleDocumento": "Orden de compra de 10 sillas",
		"medico": None,
	}
	assert medico == {
		"codDocAsociado": 3,
		"descDocumento": None,
		"detalleDocumento": None,
		"medico": {
			"nombre": "Ana Ruiz",
			"nit": "06140101901013",
			"docIdentificacion": None,
			"tipoServicio": 1,
		},
	}


@pytest.mark.parametrize("armar", [lambda **kw: doc([l(113)], **kw), documento_ccf])
def test_el_json_con_asociados_cumple_el_esquema(armar):
	d = armar(asociados=a.armar([ORDEN, MEDICO, {**MEDICO, "medico_nit": None, "medico_documento": "P1"}]))
	assert len(d["otrosDocumentos"]) == 3
	assert validacion.esquema(rd.leer(rd.compacto(d))) == []


def test_representacion_en_subtablas():
	nombres = {("documento_asociado", "2"): "Receptor", ("servicio_medico", "1"): "Cirugía"}
	modelo = lambda filas: rg.documentos_asociados(a.armar(filas), lambda *c: nombres.get(c))  # noqa: E731
	assert modelo([]) == []
	assert rg.documentos_asociados(None, lambda *_: None) == []
	sin_catalogo = rg.documentos_asociados(a.armar([ORDEN, MEDICO]), lambda *_: None)
	assert (sin_catalogo[0]["filas"][0][0], sin_catalogo[1]["filas"][0][2]) == ("2", "1")
	assert modelo([ORDEN]) == [
		{
			"titulo": None,
			"columnas": (
				"Documento asociado",
				"Identificación del documento asociado",
				"Descripción de documento asociado",
			),
			"filas": [("Receptor", "OC-2027-015", "Orden de compra de 10 sillas")],
		}
	]
	documentos, medicos = modelo([MEDICO, ORDEN, {**MEDICO, "medico_nit": None, "medico_documento": "P1"}])
	assert documentos["titulo"] is None
	assert medicos == {
		"titulo": "Servicios médicos",
		"columnas": (
			"Nombre del médico",
			"NIT o documento de identificación del médico",
			"Servicio realizado",
		),
		"filas": [("Ana Ruiz", "06140101901013", "Cirugía"), ("Ana Ruiz", "P1", "Cirugía")],
	}
