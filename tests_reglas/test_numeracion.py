"""La numeración que un respaldo restaurado deja atrás: sus mensajes y sus nombres en la copia externa."""

import datetime

import pytest

from erpnext_dte_sv.reglas import archivo, pendientes, respuesta
from erpnext_dte_sv.reglas import correlativo as c

CODIGO = "0A1B2C3D-0000-4000-8000-000000000001"


def test_mensajes_exactos():
	assert c.msg_detenida("ACME-2027") == (
		"DTE-NUM-01: La numeración ACME-2027 está detenida: ERPNext no tiene los últimos DTE que emitió, como pasa al "
		"restaurar un respaldo. Para no repetir números, no sale ningún DTE de esta serie. El técnico abre el "
		"correlativo y pulsa «Reanudar numeración»."
	)
	assert c.msg_sin_comparar("ACME", "Falta un permiso.") == (
		"DTE-NUM-02: No se pudo comparar la numeración de ACME con su copia externa. Falta un permiso. Los DTE siguen "
		"saliendo, pero el conector no detecta si repite un número."
	)
	assert (c.NUM_01, c.NUM_02) == ("DTE-NUM-01", "DTE-NUM-02")
	assert c.SITUACION_DETENIDA == (
		"En espera: la numeración está detenida. Saldrá solo cuando un técnico la reanude."
	)
	assert pendientes.de_la_numeracion("ACME-2027") == pendientes.Asunto(
		None,
		"Numeración detenida: ACME-2027. No sale ningún DTE de esta serie",
		None,
		"Correlativo DTE",
		"ACME-2027",
		"Abrir correlativo",
	)


def test_el_dte_que_espera_la_numeracion_no_es_un_asunto_aparte():
	dte = {
		"estado": "Pendiente",
		"motivo_espera": c.NUM_01,
		"receptor": "Ana",
		"documento_tipo": "Sales Invoice",
		"documento": "SI-1",
	}
	assert pendientes.del_dte(dte, datetime.datetime(2027, 1, 1)) is None


def test_ultimo_numero_al_reanudar():
	error = "El último número usado debe estar entre 7 y 999 999 999 999 998."
	assert c.error_al_reanudar(6, 7, 0) == error
	assert c.error_al_reanudar(c.LIMITE, 7, 7) == error
	assert c.error_al_reanudar(7, 7, 7) is None
	assert c.error_al_reanudar(c.LIMITE - 1, 7, 0) is None
	# Si la copia externa conoce un número mayor, vale ese y ningún otro.
	de_la_copia = "El último número usado es el 9, según la copia externa."
	assert [c.error_al_reanudar(n, 7, 9) for n in (8, 9, 10)] == [de_la_copia, None, de_la_copia]
	assert [c.se_escribe_a_mano(7, n) for n in (6, 7, 8)] == [True, True, False]


def test_un_pendiente_que_ya_habia_salido():
	assert c.sin_emitir("Pendiente", None)
	assert not c.sin_emitir("Pendiente", "DTE-01-M001P001-000000000000012")
	assert not c.sin_emitir("Rechazado", None)
	assert c.msg_sin_firmado(12, CODIGO, "SI-1") == (
		f"No se puede reanudar: la copia externa no tiene el documento firmado del DTE {CODIGO} (SI-1), que ya usó el "
		"número 12. Recupera ese archivo en la copia externa y vuelve a intentarlo."
	)


def test_solo_detiene_un_numero_asignado_despues_de_reanudar():
	assert [c.toca_detener(n, 5) for n in (4, 5, 6)] == [False, False, True]
	assert c.consecutivo("DTE-01-M001P001-000000000000012") == 12


def test_nombres_en_la_copia_externa():
	assert archivo.ruta_numeros("0614", "01", 2027, "M001") == "0614/01/numeros/2027/M001/"
	assert archivo.ruta_numeros("0614", "01", 2027, None) == "0614/01/numeros/2027/empresa/"
	nombre = archivo.nombre_del_numero(12, 3, CODIGO)
	assert nombre == f"000000000000012-03-{CODIGO}"
	assert archivo.leer_numero(nombre) == (12, 3, CODIGO)
	for ajeno in ("leeme.txt", "", "12-03-A", f"{nombre}.txt", f"000000000000012-13-{CODIGO}"):
		assert archivo.leer_numero(ajeno) is None
	# «000000000000012» deja fuera el 11 e incluye el 12 cuando la lista empieza después de ese texto.
	assert archivo.nombre_del_numero(11, 12, CODIGO) < f"{12:015d}" < nombre


def test_el_firmado_que_vale_es_el_ultimo_que_el_mh_no_rechazo():
	ayer, hoy = datetime.datetime(2027, 1, 1), datetime.datetime(2027, 1, 2)
	claves = [
		(f"a/{CODIGO}.jws", ayer),
		(f"a/{CODIGO}-2.jws", hoy),
		(f"a/{CODIGO}-rechazado-1.jws", hoy),
		(f"a/{CODIGO}.json", hoy),
	]
	assert archivo.firmado_vigente(CODIGO, claves) == [f"a/{CODIGO}-2.jws", f"a/{CODIGO}.jws"]
	assert archivo.firmado_vigente(CODIGO, []) == []


@pytest.mark.parametrize(
	("codigo", "texto", "esperado"),
	[
		("004", "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR", True),
		("004", "[identificacion.codigoGeneracion] YA EXISTE UN REGISTRO CON ESE VALOR", False),
		("020", "[identificacion.numeroControl] NO CUMPLE EL FORMATO", False),
		("004", None, False),
	],
)
def test_numero_repetido(codigo, texto, esperado):
	assert respuesta.numero_repetido({"codigoMsg": codigo, "descripcionMsg": texto}) is esperado
