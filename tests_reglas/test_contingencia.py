import datetime as dt

import pytest

from erpnext_dte_sv.reglas import contingencia as c
from erpnext_dte_sv.reglas import documento as rd
from tests_reglas.test_fe import doc, l

T = dt.datetime(2026, 12, 18, 10, 0, 0)


def test_tiempo_hasta_contingencia_con_8_y_60_segundos():
	assert c.tiempo_hasta_contingencia(8) == 70
	assert c.tiempo_hasta_contingencia(60) == 330
	assert c.tiempo_hasta_contingencia(60) + 0 < c.TIEMPO_DEL_TRABAJO


def test_campos_de_contingencia_y_motivo_solo_con_tipo_5():
	assert c.campos(1, "ignorado") == {
		"tipoModelo": 2,
		"tipoOperacion": 2,
		"tipoContingencia": 1,
		"motivoContin": None,
	}
	assert c.campos("5", "Se cayó la red")["motivoContin"] == "Se cayó la red"
	assert c.campos(5, "x")["tipoContingencia"] == 5


def test_regenerado_solo_cambia_cuatro_campos_y_el_original_no_se_toca():
	original = doc([l(113)])
	antes = rd.compacto(original)
	nuevo = c.regenerado(rd.leer(antes), 1, None)
	assert rd.compacto(original) == antes
	a, b = rd.leer(antes), rd.leer(rd.compacto(nuevo))
	assert {k for k in a["identificacion"] if a["identificacion"][k] != b["identificacion"][k]} <= {
		"tipoModelo",
		"tipoOperacion",
		"tipoContingencia",
	}
	cambiados = {k for k in b["identificacion"] if a["identificacion"].get(k) != b["identificacion"][k]}
	assert cambiados == {"tipoModelo", "tipoOperacion", "tipoContingencia"}
	assert (
		b["identificacion"]["codigoGeneracion"],
		b["identificacion"]["numeroControl"],
		b["identificacion"]["fecEmi"],
		b["identificacion"]["horEmi"],
	) == (
		a["identificacion"]["codigoGeneracion"],
		a["identificacion"]["numeroControl"],
		a["identificacion"]["fecEmi"],
		a["identificacion"]["horEmi"],
	)
	del a["identificacion"], b["identificacion"]
	assert a == b
	# Byte a byte: fuera de la identificación, el JSON regenerado es el mismo.
	s_a, s_b = antes.decode(), rd.compacto(nuevo).decode()
	assert s_a.split('"emisor"', 1)[1] == s_b.split('"emisor"', 1)[1]


def test_regenerado_con_tipo_5_lleva_motivo():
	b = c.regenerado(rd.leer(rd.compacto(doc([l(113)]))), 5, "Mantenimiento")
	assert (b["identificacion"]["tipoContingencia"], b["identificacion"]["motivoContin"]) == (
		5,
		"Mantenimiento",
	)


@pytest.mark.parametrize(
	("tipo", "motivo", "hasta", "error"),
	[
		(None, None, None, "Elige el tipo"),
		("x", None, None, "Elige el tipo"),
		(6, None, None, "Elige el tipo"),
		(0, None, None, "Elige el tipo"),
		(5, " ", None, "escribe el motivo"),
		(5, "a" * 501, None, "501 caracteres"),
		(1, None, T, "posterior"),
		(1, None, T - dt.timedelta(seconds=1), "posterior"),
	],
)
def test_errores_del_cuadro_iniciar_contingencia(tipo, motivo, hasta, error):
	assert error in c.error_contingencia_manual(tipo, motivo, hasta, T)


@pytest.mark.parametrize(
	("tipo", "motivo", "hasta"),
	[(1, None, None), (5, "a" * 500, None), ("4", "", None), (1, None, T + dt.timedelta(seconds=1))],
)
def test_contingencia_manual_valida(tipo, motivo, hasta):
	assert c.error_contingencia_manual(tipo, motivo, hasta, T) is None


@pytest.mark.parametrize(
	("consulta", "envios", "paso"),
	[
		("Procesado", 1, c.GUARDAR),
		("Rechazado", 3, c.GUARDAR),
		("Token", 1, c.DETENER),
		("Sin respuesta", 1, c.REENVIAR),
		("Sin respuesta", 2, c.REENVIAR),
		("Sin respuesta", 3, c.CONTINGENCIA),
		("Sin respuesta", 4, c.CONTINGENCIA),
	],
)
def test_siguiente_paso_de_los_reintentos(consulta, envios, paso):
	assert c.siguiente_paso(consulta, envios) == paso
	sin_contingencia = c.ESPERAR if paso == c.CONTINGENCIA else paso
	assert c.siguiente_paso(consulta, envios, admite=False) == sin_contingencia


def test_un_tipo_sin_contingencia_espera_al_mh():
	"""El comprobante de liquidación se queda en la cola y vuelve a salir cuando el MH contesta que no lo tiene."""
	assert c.siguiente_paso(None, c.MAX_ENVIOS - 1, admite=False) == c.REENVIAR
	assert c.siguiente_paso(None, c.MAX_ENVIOS, admite=False) == c.ESPERAR
	assert c.siguiente_paso(None, c.MAX_ENVIOS, admite=False, responde=True) == c.REENVIAR
	assert c.siguiente_paso(None, c.MAX_ENVIOS, responde=True) == c.CONTINGENCIA
	assert c.siguiente_paso("Procesado", c.MAX_ENVIOS, admite=False) == c.GUARDAR
	assert c.SIN_CONTINGENCIA == "El MH no responde; este documento no admite contingencia"


def test_nunca_mas_de_tres_envios():
	envios, pasos = 1, []
	while (p := c.siguiente_paso("Sin respuesta", envios)) == c.REENVIAR:
		envios += 1
		pasos.append(p)
	assert (len(pasos), envios, p) == (2, 3, c.CONTINGENCIA)


def test_no_lo_tiene_y_mh_responde():
	nada = {"estado": None, "codigoMsg": "999"}
	assert c.no_lo_tiene(nada) and c.no_lo_tiene({"codigoMsg": 999})
	assert not c.no_lo_tiene({"codigoMsg": "001"}) and not c.no_lo_tiene(None) and not c.no_lo_tiene("999")
	assert c.mh_responde(400, nada)
	assert c.mh_responde(202, {"estado": "procesado"}) and c.mh_responde(202, {"estado": "RECHAZADO"})
	assert not c.mh_responde(None, nada)
	assert not c.mh_responde(400, nada, token_rechazado=True)
	assert not c.mh_responde(500, "<html>")
	assert not c.mh_responde(200, {"estado": None, "codigoMsg": "001"})


@pytest.mark.parametrize(
	("consulta", "cuerpo", "decision"),
	[
		("Procesado", {}, "Procesado"),
		("Rechazado", {}, "Rechazado"),
		("Sin respuesta", {"codigoMsg": "999"}, "real"),
		("Sin respuesta", None, "por confirmar"),
		("Token", None, "por confirmar"),
	],
)
def test_decision_ante_un_004(consulta, cuerpo, decision):
	assert c.decision_004(consulta, cuerpo) == decision


def test_periodo_cubre_el_dte_mas_antiguo():
	inicio, fin = T + dt.timedelta(seconds=12), T + dt.timedelta(hours=4)
	assert c.periodo(inicio, fin, [T - dt.timedelta(seconds=10), T + dt.timedelta(minutes=5)]) == (
		T - dt.timedelta(seconds=10),
		fin,
	)
	assert c.periodo(inicio, fin, [T + dt.timedelta(minutes=5)]) == (inicio, fin)
	assert c.periodo(inicio, fin, []) == (inicio, fin)


def test_agrupar_por_punto_de_venta_en_orden_y_hasta_1000():
	dtes = [
		("P002", T + dt.timedelta(seconds=2), "B"),
		("P001", T + dt.timedelta(seconds=3), "C"),
		("P001", T, "A"),
	]
	assert c.agrupar(dtes) == [("P001", ["A", "C"]), ("P002", ["B"])]
	muchos = [("P001", T + dt.timedelta(seconds=i), f"{i:05d}") for i in range(1001)]
	grupos = c.agrupar(muchos)
	assert [(p, len(x)) for p, x in grupos] == [("P001", 1000), ("P001", 1)]
	assert grupos[0][1][0] == "00000" and grupos[1][1] == ["01000"]


def test_lotes_de_100_100_y_50():
	partes = c.lotes([str(i) for i in range(250)])
	assert [len(p) for p in partes] == [100, 100, 50]
	assert partes[1][0] == "100" and partes[2][-1] == "249"
	assert c.lotes([]) == []


EMISOR = {
	"nit": "06140101001234",
	"nombre": "EMPRESA",
	"nombreResponsable": "Ana",
	"tipoDocResponsable": "13",
	"numeroDocResponsable": "012345678",
	"tipoEstablecimiento": "02",
	"codEstableMH": "M001",
	"codPuntoVentaMH": "P001",
	"telefono": "22223333",
	"correo": "a@b.com",
}


def test_evento_cumple_el_esquema_v4():
	ev = c.evento(
		"00",
		"C1C06C6E-4BF4-4614-A199-2FA05A96D826",
		T,
		EMISOR,
		[("01", "5A296208-6648-4E4E-80D8-646ABC77E1A1"), ("01", "05D3724E-3AE6-4A17-B56E-5353861D769C")],
		dt.datetime(2026, 12, 17, 23, 50),
		dt.datetime(2026, 12, 18, 0, 10),
		1,
		"ignorado",
	)
	assert c.problemas_evento(ev) == []
	assert ev["identificacion"] == {
		"version": 4,
		"ambiente": "00",
		"codigoGeneracion": "C1C06C6E-4BF4-4614-A199-2FA05A96D826",
		"fTransmision": "2026-12-18",
		"hTransmision": "10:00:00",
	}
	assert [d["noItem"] for d in ev["detalleDTE"]] == [1, 2]
	assert ev["motivo"] == {
		"fInicio": "2026-12-17",
		"fFin": "2026-12-18",
		"hInicio": "23:50:00",
		"hFin": "00:10:00",
		"tipoContingencia": 1,
		"motivoContingencia": None,
	}
	assert (
		c.evento(
			"00", "C1C06C6E-4BF4-4614-A199-2FA05A96D826", T, EMISOR, [("01", "X")], T, T, 5, "Otro motivo"
		)["motivo"]["motivoContingencia"]
		== "Otro motivo"
	)


def test_evento_sin_responsable_no_pasa_el_esquema():
	ev = c.evento(
		"00",
		"C1C06C6E-4BF4-4614-A199-2FA05A96D826",
		T,
		{**EMISOR, "nombreResponsable": ""},
		[("01", "X")],
		T,
		T,
		1,
		None,
	)
	assert [r for r, _ in c.problemas_evento(ev)] == ["emisor.nombreResponsable"]
	assert c.problemas_evento({**ev, "detalleDTE": []})


@pytest.mark.parametrize(
	("http", "cuerpo", "salida"),
	[
		(200, {"estado": "RECIBIDO", "selloRecibido": "S"}, c.RECIBIDO),
		(200, {"estado": "RECIBIDO", "selloRecibido": None}, c.SIN_RESPUESTA),
		(200, {"estado": "RECHAZADO", "selloRecibido": None}, c.RECHAZADO),
		(400, {"estado": "rechazado"}, c.RECHAZADO),
		(None, None, c.SIN_RESPUESTA),
		(502, "<html>", c.SIN_RESPUESTA),
		(200, {"estado": None}, c.SIN_RESPUESTA),
	],
)
def test_clasificar_evento_por_estado(http, cuerpo, salida):
	assert c.clasificar_evento(http, cuerpo) == salida


def test_reenvio_de_un_evento_que_el_mh_ya_tenia_pmh_20():
	codigo = "C1C06C6E-4BF4-4614-A199-2FA05A96D826"
	cuerpo = {
		"estado": "RECHAZADO",
		"mensaje": "Validaciones no superadas",
		"selloRecibido": None,
		"observaciones": [
			f"Ya existe envento de contingencia para codigo generacion: {codigo}.",
			"Error de validacion",
		],
	}
	assert c.ya_lo_tenia(cuerpo, codigo)
	assert c.ya_lo_tenia(cuerpo, codigo.lower())
	# El mismo texto con el código de un DTE (informado en otro evento) es un rechazo real (PMH-28).
	assert not c.ya_lo_tenia(cuerpo, "5A296208-6648-4E4E-80D8-646ABC77E1A1")
	assert not c.ya_lo_tenia({"observaciones": [f"Otro error {codigo}"]}, codigo)
	assert not c.ya_lo_tenia(None, codigo)
	assert c.observaciones_evento(cuerpo) == [
		cuerpo["observaciones"][0],
		"Error de validacion",
		"Validaciones no superadas",
	]
	assert c.observaciones_evento({"mensaje": " ", "observaciones": None}) == []
	for sin_forma in (True, "texto", {"a": 1}):  # el MH siempre ha enviado una lista
		assert c.observaciones_evento({"mensaje": "M", "observaciones": sin_forma}) == ["M"]
		assert not c.ya_lo_tenia({"mensaje": "M", "observaciones": sin_forma}, codigo)


def test_cuerpo_y_respuesta_del_lote():
	assert c.cuerpo_lote("00", "ID", "0614", ["a.b.c"]) == {
		"ambiente": "00",
		"idEnvio": "ID",
		"version": 2,
		"nitEmisor": "0614",
		"documentos": ["a.b.c"],
	}
	assert c.clasificar_lote(200, {"estado": "RECIBIDO", "codigoLote": "L1"}) == (c.RECIBIDO, "L1")
	assert c.clasificar_lote(200, {"estado": "RECIBIDO"}) == (c.SIN_RESPUESTA, None)
	assert c.clasificar_lote(400, {"estado": "RECHAZADO"}) == (c.RECHAZADO, None)
	assert c.clasificar_lote(None, None) == (c.SIN_RESPUESTA, None)
	assert c.clasificar_lote(200, []) == (c.SIN_RESPUESTA, None)


def test_resultados_del_lote():
	consulta = {
		"procesados": [{"codigoGeneracion": "a1", "estado": "PROCESADO"}],
		"rechazados": [
			{"codigoGeneracion": "B2", "estado": "RECHAZADO", "codigoMsg": "004"},
			{"sin": "codigo"},
			"basura",
		],
	}
	r = c.resultados_lote(consulta)
	assert set(r) == {"A1", "B2"} and r["B2"]["codigoMsg"] == "004"
	assert c.resultados_lote(None) == {} and c.resultados_lote({"procesados": None}) == {}
	assert c.resultados_lote({"procesados": True, "rechazados": "texto"}) == {}


def test_plazos_vencido_y_aviso_a_las_6_horas():
	plazo = T + c.PLAZO_EVENTO
	assert not c.vencido(plazo, plazo) and c.vencido(plazo, plazo + dt.timedelta(seconds=1))
	assert not c.vencido(None, T)
	assert not c.vencido(plazo, plazo + dt.timedelta(hours=1), prorroga=plazo + dt.timedelta(days=2))
	assert c.vencido(plazo, plazo + dt.timedelta(hours=1), prorroga=plazo - dt.timedelta(days=2))
	assert not c.toca_aviso(plazo, plazo - dt.timedelta(hours=6, seconds=1))
	assert c.toca_aviso(plazo, plazo - dt.timedelta(hours=6))
	assert c.toca_aviso(plazo, plazo)
	assert not c.toca_aviso(plazo, plazo + dt.timedelta(seconds=1))
	assert not c.toca_aviso(None, T)
	assert not c.toca_aviso(plazo, plazo, prorroga=plazo + dt.timedelta(days=1))


def test_informe_tecnico_despues_de_72_horas():
	assert not c.necesita_informe(T, T + dt.timedelta(hours=72))
	assert c.necesita_informe(T, T + dt.timedelta(hours=72, seconds=1))


def test_estado_resumen_muestra_el_mas_grave():
	assert c.estado_resumen(["Procesado", "Rechazado"], True) == c.DETENIDA
	assert c.estado_resumen(["Procesado", "Rechazado"], False) == c.EVENTO_RECHAZADO
	assert c.estado_resumen(["Procesado", "Transmitiendo"], False) == c.ENVIANDO
	assert c.estado_resumen([], False) == c.ENVIANDO


def test_contingencia_manual_con_y_sin_hasta():
	hasta = T + dt.timedelta(hours=4)
	assert c.manual_que_hacer(hasta, hasta - dt.timedelta(seconds=1), True, None) == c.NADA
	assert c.manual_que_hacer(hasta, hasta, True, None) == c.TERMINAR
	assert c.manual_que_hacer(hasta, hasta + dt.timedelta(hours=1), False, None) == c.NADA
	assert c.manual_que_hacer(None, T, True, None) == c.RECORDAR
	assert c.manual_que_hacer(None, T, True, T - dt.timedelta(minutes=59)) == c.NADA
	assert c.manual_que_hacer(None, T, True, T - dt.timedelta(hours=1)) == c.RECORDAR
	assert c.manual_que_hacer(None, T, False, None) == c.NADA


@pytest.mark.parametrize(
	("tipo", "numero", "error"),
	[
		("13", "", "Escribe el número"),
		("13", "01234567-8", "9 números"),
		("13", "12345678", "9 números"),
		("36", "0614-010100-123-4", "14 números"),
		("36", "0614010100123", "14 números"),
		("03", "A" * 26, "26 caracteres"),
	],
)
def test_documento_del_responsable_invalido(tipo, numero, error):
	assert error in c.error_responsable(tipo, numero)


@pytest.mark.parametrize(
	("tipo", "numero"), [("13", "012345678"), ("36", "06140101001234"), ("03", "A" * 25), ("02", " P123 ")]
)
def test_documento_del_responsable_valido(tipo, numero):
	assert c.error_responsable(tipo, numero) is None


def test_numero_del_responsable_como_va_al_mh():
	assert c.numero_responsable("012345678") == "012345678"
	assert c.numero_responsable(" A12 ") == "A12"


def test_textos_de_los_avisos():
	assert c.msg_cont_01("CONT-1", T, 1).startswith(
		"DTE-CONT-01: El MH no responde desde las 10:00 del 18/12/2026"
	)
	assert "«1 · No disponibilidad de sistema del MH»" in c.msg_cont_01("CONT-1", T, 1)
	assert c.msg_cont_01("CONT-1", T, 3, "Ana Pérez").startswith("DTE-CONT-01: Ana Pérez inició a las 10:00")
	assert "18/12/2026 10:00" in c.msg_cont_03("C", "E", ["uno", "dos"], T) and "uno; dos" in c.msg_cont_03(
		"C", "E", ["uno", "dos"], T
	)
	assert "18/12/2026 10:00" in c.msg_cont_04("C", "evento", T)
	for f in (c.msg_cont_02, c.msg_cont_08, c.msg_cont_11):
		assert "CONT-9" in f("CONT-9")
	assert c.msg_cont_05("C", "el evento").startswith(
		"DTE-CONT-05: Venció el plazo para transmitir el evento"
	)
	assert "DTE-1" in c.msg_cont_06("A", "DTE-1", "m") and "A" in c.msg_cont_06("A", None, "m")
	assert (
		"A" in c.msg_cont_07("A")
		and "E1, E2" in c.msg_cont_09(["E1", "E2"])
		and "L1: m" in c.msg_cont_10("L1", "m")
	)
	assert "desde el 18/12/2026 10:00" in c.msg_cont_12(T) and "nunca" in c.msg_cont_12(None)
	assert "18/12/2026" in c.nota_con_sello(T)
	assert c.situacion_contingencia(c.ACTIVA, T).startswith("Activa desde el 18/12/2026 10:00")
	assert "cada 5 minutos" in c.situacion_contingencia(c.ACTIVA, T)
	for estado in (c.ESPERANDO_INFORME, c.ENVIANDO, c.EVENTO_RECHAZADO, c.DETENIDA, c.CERRADA):
		assert c.situacion_contingencia(estado, T)


def test_situacion_cerrada_cuenta_rechazados():
	assert (
		c.situacion_contingencia(c.CERRADA, T)
		== "Todos los DTE de esta contingencia tienen resultado del MH."
	)
	assert c.situacion_contingencia(c.CERRADA, T, rechazados=1).endswith(
		" 1 fue rechazado: atiéndalo según el aviso DTE-CONT-06."
	)
	assert " 3 fueron rechazados: atiéndalos según" in c.situacion_contingencia(c.CERRADA, T, rechazados=3)
