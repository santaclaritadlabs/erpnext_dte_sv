"""Fuzzing de lo que llega de fuera: cualquier respuesta del MH, certificado, firma o texto se clasifica o se rechaza con su
mensaje, y nunca lanza un error sin controlar."""

import datetime

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from erpnext_dte_sv.reglas import autenticacion, contingencia, cre, estados, firma, formatos, respuesta
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.tests import sintetico

# Todo lo que json.loads puede devolver, que incluye NaN e infinitos.
JSON = st.recursive(
	st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
	lambda hijos: st.lists(hijos, max_size=4) | st.dictionaries(st.text(), hijos, max_size=4),
	max_leaves=8,
)
# Una respuesta con los campos del MH, cada uno con el valor esperado o con cualquier otro.
RESPUESTA = JSON | st.fixed_dictionaries(
	{},
	optional={
		"estado": st.sampled_from(["PROCESADO", "RECHAZADO", "RECIBIDO", "procesado"]) | JSON,
		"status": st.sampled_from(["OK", "ERROR"]) | JSON,
		"selloRecibido": st.just("2026ABC") | JSON,
		"codigoGeneracion": st.sampled_from(["ABC", "OTRO"]) | JSON,
		"codigoMsg": st.sampled_from(["001", "004", "015", "999"]) | JSON,
		"body": st.fixed_dictionaries(
			{}, optional={"token": st.just("Bearer a.b.c") | JSON, "codigoMsg": JSON}
		)
		| JSON,
		**dict.fromkeys(
			(
				"observaciones",
				"descripcionMsg",
				"mensaje",
				"message",
				"error",
				"fhProcesamiento",
				"codigoLote",
				"procesados",
				"rechazados",
			),
			JSON,
		),
	},
)
HTTP = st.none() | st.sampled_from([200, 400, 401, 403, 404, 429, 500, 503])


@given(HTTP, RESPUESTA)
def test_solo_se_da_por_sellado_lo_que_trae_sello_y_no_es_de_otro(http, cuerpo):
	salida, _ = respuesta.clasificar(("ABC",), http, cuerpo)
	assert salida in (estados.PROCESADO, estados.RECHAZADO, respuesta.SIN_RESPUESTA)
	if salida == estados.PROCESADO:
		assert http is not None and cuerpo["selloRecibido"]
		assert cuerpo.get("codigoGeneracion") != "OTRO"


@given(HTTP, RESPUESTA, st.booleans(), st.booleans())
def test_la_respuesta_a_una_invalidacion_siempre_se_clasifica(http, cuerpo, token_rechazado, repetido):
	salida = rei.clasificar(("ABC",), (http, cuerpo, token_rechazado), hubo_sin_respuesta=repetido)
	if salida == rei.PROCESADO:
		assert cuerpo["selloRecibido"]


@given(HTTP, RESPUESTA)
@example(200, {"observaciones": True})
@example(200, {"procesados": True})
@example(200, {"rechazados": True})
def test_la_respuesta_a_una_contingencia_siempre_se_clasifica(http, cuerpo):
	if contingencia.clasificar_evento(http, cuerpo) == contingencia.RECIBIDO:
		assert cuerpo["selloRecibido"]
	contingencia.clasificar_lote(http, cuerpo)
	contingencia.mh_responde(http, cuerpo)
	contingencia.ya_lo_tenia(cuerpo, "ABC")
	assert all(isinstance(t, str) for t in contingencia.observaciones_evento(cuerpo))
	assert all(isinstance(r, dict) for r in contingencia.resultados_lote(cuerpo).values())


@given(RESPUESTA.filter(lambda c: isinstance(c, dict)))
@example({"observaciones": True})
def test_las_observaciones_de_un_rechazo_siempre_se_leen(cuerpo):
	filas = respuesta.observaciones(cuerpo, lambda ruta: None)
	assert all(texto and explicacion for texto, _, explicacion in filas)
	assert len(respuesta.situacion_rechazo(filas[0] if filas else None, None)) <= 140
	respuesta.fecha_procesamiento(cuerpo.get("fhProcesamiento"))


@given(HTTP, RESPUESTA)
@example(200, {"status": "OK", "body": {"token": True}})
def test_la_respuesta_a_la_autenticacion_siempre_se_clasifica(http, cuerpo):
	salida, token, codigo, _ = autenticacion.clasificar(http, cuerpo)
	assert (salida == autenticacion.TOKEN) == bool(token)
	if token:
		assert isinstance(autenticacion.vencimiento(token, 100), int)
	autenticacion.codigo_de_rechazo(http, codigo, None)


@given(st.text() | st.builds("Bearer e.{}.f".format, st.binary().map(lambda b: firma._b64url(b).decode())))
@example("Bearer e.eyJleHAiOkluZmluaXR5fQ.f")  # {"exp":Infinity}
def test_el_vencimiento_de_cualquier_token_es_un_numero(token):
	assert isinstance(autenticacion.vencimiento(token, 100), int)


CERTIFICADO = sintetico.certificado()


@st.composite
def certificados_danados(draw):
	"""El certificado sintético con un trozo cambiado por otros bytes."""
	desde = draw(st.integers(0, len(CERTIFICADO)))
	hasta = draw(st.integers(desde, min(desde + 40, len(CERTIFICADO))))
	return CERTIFICADO[:desde] + draw(st.binary(max_size=20)) + CERTIFICADO[hasta:]


@given(st.binary() | certificados_danados())
@example(CERTIFICADO.replace(b"<clave>", "<clave>ñ".encode()))
def test_un_certificado_danado_se_rechaza_con_su_codigo(contenido):
	try:
		firma.validar(firma.leer(contenido), "X", sintetico.NIT, sintetico.CONTRASENA, 1800000000)
	except firma.ErrorDeCertificado as e:
		assert str(e).startswith(f"[{e.codigo}]")


JWS = firma.firmar(sintetico.llave_privada(), b'{"total":11.3}')
FIRMADO = JWS.rindex(".")


@given(st.integers(0, FIRMADO - 1), st.characters())
def test_un_contenido_alterado_no_pasa_la_verificacion(donde, letra):
	assume(letra != JWS[donde])
	alterado = JWS[:donde] + letra + JWS[donde + 1 :]
	assert not firma.verificar(sintetico.llave_privada().public_key(), alterado)


@given(st.text())
def test_un_texto_cualquiera_no_es_una_firma(texto):
	assert not firma.verificar(sintetico.llave_privada().public_key(), texto)


@given(st.text())
def test_todo_texto_queda_limpio_y_del_largo_pedido(texto):
	limpio = rd.texto(texto, 20)
	assert len(limpio) <= 20 and limpio == limpio.strip() and rd.texto(limpio, 20) == limpio
	assert not any(ord(c) < 32 or ord(c) == 127 for c in limpio)


@pytest.mark.parametrize("tipo", ["36", "13"])
@given(st.text(alphabet="0123456789- ٣²\n", max_size=20))
@example(numero="00000000٣")
def test_un_nit_o_dui_aceptado_llega_al_mh_solo_con_digitos(tipo, numero):
	if formatos.error_documento_identificacion(tipo, numero) is None and numero:
		_, enviado = rd.documento_del_receptor(tipo, numero)
		assert enviado.isascii() and len(enviado) in (9, 14)


@given(st.text(alphabet="0123456789- ٣²\n", max_size=12))
@example("0٣")
def test_un_nrc_aceptado_llega_al_mh_solo_con_digitos(numero):
	if formatos.error_nrc(numero) is None:
		assert formatos.solo_digitos(numero).isascii()


@given(st.text(alphabet="MSBP0123456789٣\n", max_size=6))
@example("B00٣")
def test_un_codigo_aceptado_tiene_cuatro_caracteres_del_mh(codigo):
	for error in (formatos.error_codigo_establecimiento, formatos.error_codigo_punto_venta):
		assert error(codigo) or (len(codigo) == 4 and codigo.isascii())


@given(st.text(alphabet="0123456789ABCDEFabcdef- \n", max_size=40) | st.uuids().map(str))
def test_el_numero_del_proveedor_queda_limpio(texto):
	numero = cre.numero(texto)
	assert numero == numero.strip() and cre.tipo_de_generacion(numero) in (cre.EN_PAPEL, cre.ELECTRONICO)


@given(st.none() | st.text() | st.integers(), st.text() | st.none(), st.none() | st.datetimes())
def test_todo_inicio_de_contingencia_manual_se_revisa(tipo, motivo, hasta):
	error = contingencia.error_contingencia_manual(tipo, motivo, hasta, datetime.datetime(2026, 12, 22))
	assert error is None or isinstance(error, str)
