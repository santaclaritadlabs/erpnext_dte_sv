"""Un solo ambiente por sitio (ESP-025)."""

import pytest

from erpnext_dte_sv.reglas import ambiente as r
from erpnext_dte_sv.reglas.ambiente import Sitio

PRUEBAS, PRODUCCION = "Pruebas", "Producción"
DE_PRUEBAS = Sitio(PRUEBAS, de_pruebas=True)
MEZCLADO = Sitio(mezclado=True)
MSG_01 = (
	"DTE-AMBIENTE-01: Este sitio ya usó números de control en Producción y no puede cambiar de ambiente. "
	"Para trabajar en Pruebas, usa otro sitio."
)
MSG_02 = "DTE-AMBIENTE-02: Este sitio se creó para pruebas y no puede pasar a Producción."
MSG_03 = "DTE-AMBIENTE-03: Este sitio tiene DTE de Pruebas y de Producción, y ya no puede emitir. El técnico debe crear otro sitio."


@pytest.mark.parametrize(
	("con_numero", "de_los_emisores", "esperado"),
	[
		({PRODUCCION}, {PRODUCCION, PRUEBAS}, Sitio(PRODUCCION, usado=True)),
		({PRUEBAS}, {PRODUCCION}, Sitio(PRUEBAS, usado=True)),
		({PRUEBAS, PRODUCCION}, {PRODUCCION}, MEZCLADO),
		(set(), {PRODUCCION}, Sitio(PRODUCCION)),
		(set(), {PRUEBAS, PRODUCCION}, Sitio()),
		(set(), set(), Sitio()),
	],
)
def test_al_actualizar(con_numero, de_los_emisores, esperado):
	assert r.al_actualizar(con_numero, de_los_emisores) == esperado


def test_fijo():
	assert not Sitio(PRUEBAS).fijo
	assert Sitio(PRUEBAS, usado=True).fijo and DE_PRUEBAS.fijo and MEZCLADO.fijo


def test_el_otro():
	assert (r.el_otro(PRUEBAS), r.el_otro(PRODUCCION)) == (PRODUCCION, PRUEBAS)


@pytest.mark.parametrize(
	("sitio", "ambiente", "esperado"),
	[
		(Sitio(), PRODUCCION, (None, None)),
		(Sitio(PRUEBAS), PRODUCCION, (None, None)),
		(Sitio(PRODUCCION, usado=True), PRODUCCION, (None, None)),
		(Sitio(PRODUCCION, usado=True), PRUEBAS, ("DTE-AMBIENTE-01", MSG_01)),
		(DE_PRUEBAS, PRUEBAS, (None, None)),
		(DE_PRUEBAS._replace(usado=True), PRODUCCION, ("DTE-AMBIENTE-02", MSG_02)),
		(MEZCLADO, PRODUCCION, ("DTE-AMBIENTE-03", MSG_03)),
		(MEZCLADO, "", ("DTE-AMBIENTE-03", MSG_03)),
	],
)
def test_impedimento(sitio, ambiente, esperado):
	assert r.impedimento(sitio, ambiente) == esperado


def test_error_al_elegir():
	assert r.error_al_elegir(Sitio(PRODUCCION, usado=True), PRUEBAS, 0) == MSG_01
	assert r.error_al_elegir(Sitio(PRUEBAS), PRODUCCION, 0) is None
	for sitio in (Sitio(PRUEBAS), Sitio()):
		assert r.error_al_elegir(sitio, PRODUCCION, 3) == (
			"DTE-AMBIENTE-05: Hay 3 documentos en espera de envío en Pruebas. Cancélalos antes de cambiar el ambiente."
		)


def test_numerar_sin_ambiente_elegido():
	assert r.impedimento(Sitio(usado=True), PRUEBAS) == (
		"DTE-AMBIENTE-04",
		"DTE-AMBIENTE-04: El técnico debe elegir el ambiente del sitio en el Emisor DTE.",
	)


def test_al_activar():
	assert r.error_sin_elegir("ACME", PRUEBAS) is None
	assert r.error_sin_elegir("ACME", "") == (
		"DTE-AMBIENTE-04: Elige el ambiente en el Emisor DTE de ACME antes de activarlo."
	)
	assert r.msg_sin_respuesta("ACME", 2027) == (
		"DTE-AMBIENTE-06: Responde si ACME ya usó números de control en 2027 en otro sistema."
	)
