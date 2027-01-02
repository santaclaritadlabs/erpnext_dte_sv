"""La numeración que un respaldo restaurado deja atrás: sus mensajes y sus nombres en la copia externa."""

import datetime

import pytest

from erpnext_dte_sv.reglas import acciones, archivo, factura, pendientes, respuesta
from erpnext_dte_sv.reglas import correlativo as c

CODIGO = "0A1B2C3D-0000-4000-8000-000000000001"


def test_el_sello_de_otro_archivo():
	assert c.NUM_04 == "DTE-NUM-04"
	assert c.SITUACION_SIN_ORIGINAL == (
		"DTE-NUM-04: El MH ya lo selló con otro archivo. Falta el JSON original."
	)
	assert c.MH_LO_TIENE_Y_ESTA_DETENIDA == (
		"El MH ya lo selló. El sello se revisa al reanudar la numeración."
	)
	assert c.msg_sin_original(CODIGO, "SINV-1") == (
		f"DTE-NUM-04: El MH ya tiene sellado el DTE {CODIGO} de SINV-1, pero con un archivo distinto del que guarda ERPNext, como "
		"pasa al restaurar un respaldo. No se envía otra vez ni se guarda ese sello. Busca el JSON original en el correo que recibió "
		"el cliente o en el correo de respaldo de la empresa. No factures esa venta otra vez."
	)
	assert factura.error_al_cancelar("Pendiente", motivo_espera=c.NUM_04) == (
		"DTE-NUM-04: El MH ya tiene sellado el DTE de esta factura, pero falta su JSON original. No se cancela hasta tenerlo."
	)
	assert factura.error_al_cancelar("Pendiente", motivo_espera=c.NUM_01) is None
	assert acciones.del_dte("Pendiente", c.NUM_04, es_administrador=True) == []

	firmado, tolerancia = datetime.datetime(2027, 1, 1, 15), respuesta.DESFASE_RELOJ
	assert respuesta.sello_de_otro_archivo(firmado - tolerancia, firmado) is False
	assert respuesta.sello_de_otro_archivo(firmado - tolerancia - datetime.timedelta(seconds=1), firmado)
	assert not respuesta.sello_de_otro_archivo(None, firmado)
	assert not respuesta.sello_de_otro_archivo(firmado, None)

	repetido = {
		"codigoMsg": "004",
		"descripcionMsg": "[identificacion.codigoGeneracion] YA EXISTE UN REGISTRO",
	}
	assert respuesta.codigo_repetido(repetido)
	assert not respuesta.codigo_repetido({**repetido, "codigoMsg": "020"})
	assert not respuesta.codigo_repetido(
		{**repetido, "descripcionMsg": "[identificacion.numeroControl] YA EXISTE"}
	)


def test_mensajes_exactos():
	assert c.msg_detenida("ACME-2027") == (
		"DTE-NUM-01: La numeración ACME-2027 está detenida: puede que ERPNext no tenga los últimos DTE que emitió, "
		"como pasa al restaurar un respaldo. Para no repetir números, no sale ningún DTE de esta serie. El técnico abre el "
		"correlativo y pulsa «Reanudar numeración»."
	)
	assert c.NUM_01 == "DTE-NUM-01"
	assert c.SIN_NUBE == "La empresa no guarda sus DTE en la nube."
	assert c.msg_nube_sin_respuesta("Falta un permiso.") == (
		"No se pudo leer el último número de la nube. Falta un permiso."
	)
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


def test_el_numero_de_la_nube_es_un_minimo():
	error = "El último número usado debe estar entre 120 y 999 999 999 999 998."
	assert [c.error_al_reanudar(n, 120, 0) for n in (119, 120, 122, 130)] == [error, None, None, None]
	assert [c.error_al_reanudar(n, 120, 0) for n in (c.LIMITE - 1, c.LIMITE)] == [None, error]
	assert [c.error_al_reanudar(c.LIMITE - 11, 120, margen) for margen in (10, 11)] == [None, error]
	assert c.error_al_reanudar(120, 120, -1) == "El margen de seguridad no puede ser negativo."
	assert c.MARGEN == 10


def test_que_dte_se_recuperan_de_la_nube():
	numero = "DTE-01-M001P001-000000000000012"
	casos = {
		(None, None): (True, True),  # (sellado en la nube, sin sello)
		("Pendiente", None): (True, True),
		("Pendiente", numero): (True, False),
		("Transmitiendo", numero): (True, False),
		("Contingencia", numero): (True, False),
		("Rechazado", None): (True, False),
		("Procesado", numero): (False, False),
		("Invalidado", numero): (False, False),
	}
	for (estado, n), esperado in casos.items():
		assert tuple(c.falta_en_erpnext(estado, n, sellado=s) for s in (True, False)) == esperado, estado


def test_las_horas_del_respaldo_y_del_dano():
	antes, despues, ahora = (datetime.datetime(2027, 1, 5, h) for h in (1, 17, 18))
	assert c.error_horas(False, None, None, ahora) is None
	assert c.error_horas(True, antes, despues, ahora) is None
	assert c.error_horas(True, ahora, ahora, ahora) is None
	assert c.error_horas(None, None, None, ahora) == "Indica si se restauró un respaldo."
	assert c.error_horas(None, antes, despues, ahora) == "Indica si se restauró un respaldo."
	falta = "Escribe la hora del respaldo y la del daño."
	for horas in ((antes, None), (None, despues), (None, None)):
		assert c.error_horas(True, *horas, ahora) == falta
	orden = "La hora del respaldo va antes que la del daño, y ninguna puede ser futura."
	assert [c.error_horas(True, despues, antes, ahora), c.error_horas(True, antes, ahora, despues)] == [
		orden,
		orden,
	]


def test_por_comprobar():
	assert (c.NUM_05, c.NO_SE_ENVIA) == ("DTE-NUM-05", (c.NUM_04, c.NUM_05))
	assert c.SITUACION_POR_COMPROBAR == (
		"Por comprobar: el MH todavía no dice si tiene este DTE. El conector le vuelve a preguntar."
	)
	dte = {"estado": "Pendiente", "motivo_espera": c.NUM_05, "receptor": "Ana"}
	dte |= {"documento_tipo": "Sales Invoice", "documento": "SI-1"}
	assert pendientes.del_dte(dte, datetime.datetime(2027, 1, 1)) is None
	assert factura.error_al_cancelar("Pendiente", "factura", c.NUM_05) == (
		"DTE-NUM-05: El MH todavía no dice si tiene el DTE de esta factura. No se cancela hasta saberlo."
	)
	assert acciones.del_dte("Pendiente", c.NUM_05, es_administrador=True) == []
	assert acciones.del_dte("Transmitiendo", c.NUM_05, es_administrador=True) == []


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
