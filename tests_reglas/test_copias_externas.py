"""Qué sale del servidor hacia la nube y hacia el correo de respaldo (ESP-021)."""

import datetime

import pytest

from erpnext_dte_sv.reglas import archivo, estados

TODO = {"copia_correo": 1, "respaldar_contingencia": 1, "respaldar_constancias": 1}
CONSTANCIA = "RENTA-2027-00001"


def test_solo_salen_los_sellados_y_los_de_contingencia():
	assert set(estados.ESTADOS) - set(archivo.SE_COPIAN) == {
		"Rechazado",
		"Transmitiendo",
		"Pendiente",
		"Descartado",
	}


@pytest.mark.parametrize(
	"nombre, guardado, casilla",
	[
		("COD", "COD.json", "copia_correo"),
		("COD", "COD-sin-sello.json", "respaldar_contingencia"),
		(CONSTANCIA, f"{CONSTANCIA}.pdf", "respaldar_constancias"),
	],
)
def test_que_va_por_correo(nombre, guardado, casilla):
	assert archivo.va_por_correo(nombre, guardado, TODO) is True
	assert archivo.va_por_correo(nombre, guardado, TODO | {casilla: 0}) is False
	assert archivo.va_por_correo(nombre, guardado, TODO | {"copia_correo": 0}) is False
	assert archivo.va_por_correo(nombre, guardado, {}) is False


@pytest.mark.parametrize("guardado", ["COD.jws", "COD.pdf", "COD-respuesta.json", "COD-rechazado-1.jws"])
def test_lo_demas_de_un_dte_no_va_por_correo(guardado):
	assert archivo.va_por_correo("COD", guardado, TODO) is False


def test_asunto():
	numero = "DTE-01-M001P001-000000000000101"
	assert archivo.asunto_del_respaldo(numero, con_sello=True) == f"Respaldo: {numero}"
	assert archivo.asunto_del_respaldo(numero, con_sello=False) == f"Respaldo SIN SELLO: {numero}"


def test_marca_de_un_invalidado():
	assert archivo.ruta_invalidado("0614", "01", "COD") == "0614/01/invalidados/COD"


@pytest.mark.parametrize(
	"error, empieza",
	[
		(
			"SMTPAuthenticationError: (535, b'5.7.8 Username and Password not accepted')",
			"El servidor de correo no aceptó",
		),
		("(534, b'5.7.9 Application-specific password required')", "El servidor de correo no aceptó"),
		("SMTPDataError: (552, b'5.2.2 Over quota')", "El buzón está lleno"),
		("(452, b'4.2.2 Mailbox full')", "El buzón está lleno"),
		("SMTPRecipientsRefused: (550, b'5.1.1 No such user')", "El buzón no recibió"),
		("TimeoutError: timed out", "El servidor de correo no respondió"),
		("ConnectionRefusedError: [Errno 111] Connection refused", "El servidor de correo no respondió"),
		("gaierror: [Errno -3] Temporary failure in name resolution", "El servidor de correo no respondió"),
		("algo raro", "El correo no salió. Revise la cuenta de correo de ERPNext y pulse «Probar correo»."),
	],
)
def test_errores_de_correo_en_palabras_claras(error, empieza):
	assert archivo.explicar_error_de_correo(error).startswith(empieza)


def test_el_buzon_de_respaldo_necesita_una_direccion():
	assert archivo.error_correo_de_respaldo(0, None) is None
	assert archivo.error_correo_de_respaldo(1, "b@x.com") is None
	for mala in (None, "", "sin arroba"):
		assert archivo.error_correo_de_respaldo(1, mala) == "Escribe la dirección del buzón de respaldo."


@pytest.mark.parametrize(
	"elegidas, probadas, acepta, pasa",
	[
		((0, 0), (False, False), 0, False),
		((0, 0), (False, False), 1, True),
		((1, 0), (True, False), 0, True),
		((1, 0), (False, True), 0, False),
		((0, 1), (False, True), 0, True),
		((0, 1), (True, False), 0, False),
		((1, 1), (True, False), 0, False),
		((1, 1), (True, True), 0, True),
	],
)
def test_para_pasar_a_produccion_cada_copia_esta_probada_o_se_acepta_el_riesgo(
	elegidas, probadas, acepta, pasa
):
	error = archivo.error_sin_probar(elegidas, probadas, acepta_el_riesgo=acepta)
	assert error == (None if pasa else archivo.MSG_EMISOR_07)


def test_cada_copia_elegida_trae_su_prueba():
	with pytest.raises(ValueError):
		archivo.error_sin_probar((1, 1), (True,), acepta_el_riesgo=0)


def test_el_error_de_correo_se_reconoce_en_mayusculas():
	assert archivo.explicar_error_de_correo("AUTHENTICATION FAILED") == archivo.ERRORES_DE_CORREO[0][1]


def test_meses():
	d = datetime.date
	assert archivo.meses(d(2026, 11, 30), d(2027, 1, 2)) == ["2026/11", "2026/12", "2027/01"]
	assert archivo.meses(d(2027, 1, 1), d(2027, 1, 2)) == ["2027/01"]


def test_es_dia_perdido():
	perdidos = [["2027-01-05", "2027-01-07"], ["2027-03-01", "2027-03-01"]]
	for dia, es in ((4, False), (5, True), (6, True), (7, True), (8, False)):
		assert archivo.es_dia_perdido(datetime.date(2027, 1, dia), perdidos) is es
	assert archivo.es_dia_perdido(datetime.date(2027, 3, 1), perdidos)
	assert not archivo.es_dia_perdido(datetime.date(2027, 1, 5), ())
