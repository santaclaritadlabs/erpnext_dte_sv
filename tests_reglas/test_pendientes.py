"""Qué se atiende, cuándo vence y con qué botón (ESP-017, «Por atender»)."""

import datetime

import pytest

from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import pendientes as rp
from erpnext_dte_sv.reglas import plazos

T, F = datetime.datetime, datetime.date
AHORA = T(2027, 2, 2, 9)
FACTURA = ("Ana Pérez", "Sales Invoice", "SI-1")


def en(**falta):
	return AHORA + datetime.timedelta(**falta)


def asunto(vence):
	return rp.Asunto(vence, "", None, "", None, "")


def dte(estado, **kw):
	return {
		"estado": estado,
		"motivo_espera": None,
		"situacion": None,
		"corregir_hasta": None,
		"motivo": "número de documento no válido",
		"receptor": "Ana Pérez",
		"documento_tipo": "Sales Invoice",
		"documento": "SI-1",
		**kw,
	}


def test_primero_lo_que_vence_antes_y_al_final_lo_vencido_y_lo_que_no_tiene_fecha():
	sin_fecha, ayer, hace_un_mes = asunto(None), asunto(en(days=-1)), asunto(en(days=-30))
	ya, luego = asunto(AHORA), asunto(en(days=40))
	todos = [sin_fecha, hace_un_mes, luego, ayer, ya]
	assert rp.ordenar(todos, AHORA) == [ya, luego, ayer, hace_un_mes, sin_fecha]
	juntos = [asunto(AHORA)._replace(persona=p) for p in ("Zoila", None, "Ana")]
	assert rp.ordenar(juntos, AHORA) == juntos  # vencen a la vez: quedan como llegaron
	assert rp.por_vencer(todos, AHORA) == [luego, ya]
	assert rp.por_vencer([sin_fecha, ayer], AHORA) == [sin_fecha, ayer]


@pytest.mark.parametrize(
	("vence", "esperado"),
	[
		(None, ("Sin fecha", "gray")),
		(en(seconds=-1), ("Vencido", "gray")),
		(AHORA, ("Vence en menos de una hora", "red")),
		(en(minutes=59), ("Vence en menos de una hora", "red")),
		(en(hours=1), ("Vence en 1 hora", "red")),
		(en(hours=2), ("Vence en 2 horas", "red")),
		(en(hours=5, minutes=59), ("Vence en 5 horas", "red")),
		(en(hours=6), ("Vence en 6 horas", "orange")),
		(en(hours=23, minutes=59), ("Vence en 23 horas", "orange")),
		(en(hours=24), ("Vence mañana", "orange")),
		(T(2027, 2, 4, 0, 1), ("Vence en 2 días", "orange")),
	],
)
def test_cuanto_falta(vence, esperado):
	assert rp.cuanto_falta(vence, AHORA) == esperado


def test_un_rechazado_se_corrige_mientras_haya_plazo():
	problema = "DTE rechazado: número de documento no válido"
	assert rp.del_dte(dte("Rechazado", corregir_hasta=AHORA), AHORA) == rp.Asunto(
		AHORA, problema, *FACTURA, "Corregir factura"
	)
	for hasta in (en(seconds=-1), None):
		assert rp.del_dte(dte("Rechazado", corregir_hasta=hasta), AHORA) == rp.Asunto(
			hasta, problema, *FACTURA, "Abrir factura"
		)


def test_el_boton_nombra_el_documento_que_abre():
	entrega = {"documento_tipo": conf.ENTREGA, "corregir_hasta": AHORA}
	assert rp.del_dte(dte("Rechazado", **entrega), AHORA).accion == "Corregir entrega"
	assert rp.del_dte(dte("Rechazado", **entrega), en(hours=1)).accion == "Abrir entrega"
	assert (
		rp.del_dte(dte("Pendiente", motivo_espera="DTE-JSON-01", **entrega), AHORA).accion == "Abrir entrega"
	)
	invalidada = {**invalidacion("Rechazado"), "documento_tipo": conf.ENTREGA}
	assert rp.de_la_invalidacion(invalidada).accion == "Abrir entrega"


def test_un_detenido_por_un_dato_dice_cual():
	d = dte(
		"Pendiente",
		motivo_espera="DTE-JSON-01",
		situacion="En espera: DTE-JSON-01: Falta el distrito: Apaneca.",
	)
	assert rp.del_dte(d, AHORA) == rp.Asunto(
		None, "DTE detenido: Falta el distrito: Apaneca.", *FACTURA, "Abrir factura"
	)
	sin_codigo = rp.del_dte({**d, "situacion": "Falta el distrito: Apaneca."}, AHORA)
	assert sin_codigo.problema == "DTE detenido: Falta el distrito: Apaneca."
	assert rp.del_dte({**d, "situacion": None}, AHORA).problema == "DTE detenido: "
	assert rp.del_dte({**d, "situacion": "DTE-JSON-01"}, AHORA).problema == "DTE detenido: DTE-JSON-01"
	fuera = rp.del_dte({**d, "motivo_espera": "DTE-FECHA-02"}, AHORA)
	assert fuera == rp.Asunto(
		None, "DTE sin enviar: ya no se puede enviar con su fecha", *FACTURA, "Abrir factura"
	)


@pytest.mark.parametrize(
	("estado", "motivo"),
	[
		("Pendiente", None),
		("Pendiente", "Reintento"),
		("Pendiente", "DTE-MH-02"),  # el MH no responde: sale solo
		("Pendiente", "DTE-MH-01"),  # del emisor
		("Procesado", "DTE-JSON-01"),
	],
)
def test_lo_que_se_resuelve_solo_o_es_del_emisor_no_es_un_asunto_del_documento(estado, motivo):
	assert rp.del_dte(dte(estado, motivo_espera=motivo), AHORA) is None


def test_los_detenidos_por_el_emisor_son_un_solo_asunto():
	uno = {"motivo_espera": "DTE-MH-01", "situacion": "En espera: DTE-MH-01: Contraseña incorrecta."}
	otro = {"motivo_espera": "DTE-JSON-01", "situacion": "DTE-JSON-01: Falta el distrito."}
	assert rp.del_emisor("ACME", [otro]) is None
	assert rp.del_emisor("ACME", [otro, uno]) == rp.Asunto(
		None, "1 DTE detenido: Contraseña incorrecta.", None, "Emisor DTE", "ACME", "Abrir emisor"
	)
	dos = rp.del_emisor("ACME", [uno, {**uno, "situacion": "Otra"}])
	assert dos.problema == "2 DTE detenidos: Contraseña incorrecta."


def contingencia(estado, **kw):
	return {"name": "CT-1", "estado": estado, "evento_hasta": en(hours=20), "prorroga_hasta": None, **kw}


@pytest.mark.parametrize(
	("estado", "problema", "accion"),
	[
		(
			rc.ESPERANDO_INFORME,
			"Contingencia de más de tres días: falta el informe técnico",
			"Confirmar informe",
		),
		(rc.EVENTO_RECHAZADO, "Evento de Contingencia rechazado", "Corregir evento"),
		(rc.DETENIDA, "Contingencia detenida: venció un plazo", "Registrar prórroga"),
	],
)
def test_una_contingencia_que_espera_a_una_persona(estado, problema, accion):
	resto = (problema, None, "Contingencia DTE", "CT-1", accion)
	assert rp.de_la_contingencia(contingencia(estado), [], AHORA) == rp.Asunto(en(hours=20), *resto)
	limites = [en(hours=9), None, en(hours=3)]
	assert rp.de_la_contingencia(contingencia(estado), limites, AHORA).vence == en(hours=3)
	con_prorroga = contingencia(estado, prorroga_hasta=en(hours=5))
	assert rp.de_la_contingencia(con_prorroga, limites, AHORA).vence == en(hours=5)
	assert rp.de_la_contingencia(con_prorroga, limites[:1], AHORA).vence == en(hours=9)


def test_una_contingencia_que_se_envia_sola_solo_sale_cuando_le_quedan_menos_de_seis_horas():
	c = contingencia(rc.ENVIANDO)
	assert rp.de_la_contingencia(c, [en(hours=7)], AHORA) is None
	assert rp.de_la_contingencia({**c, "evento_hasta": None}, [], AHORA) is None
	assert rp.de_la_contingencia(c, [en(hours=5)], AHORA) == rp.Asunto(
		en(hours=5),
		"Contingencia sin terminar de enviarse al MH",
		None,
		"Contingencia DTE",
		"CT-1",
		"Abrir contingencia",
	)
	assert rp.de_la_contingencia(contingencia(rc.ACTIVA), [en(hours=5)], AHORA) is None


def invalidacion(estado, motivo=None, sin_respuesta=None):
	return {
		"estado": estado,
		"motivo_espera": motivo,
		"sin_respuesta": sin_respuesta,
		"factura_reemplazo": "SI-2",
		"transmitir": en(days=1),
		"invalidar": en(days=2),
		"receptor": "Ana Pérez",
		"documento_tipo": "Sales Invoice",
		"documento": "SI-1",
	}


@pytest.mark.parametrize(
	("evento", "vence", "problema"),
	[
		(invalidacion("Rechazado"), en(days=1), "Invalidación rechazada"),
		(
			invalidacion("Transmitiendo", sin_respuesta=ri.AVISO_SIN_RESPUESTA),
			en(days=1),
			"Invalidación sin respuesta del MH",
		),
		(
			invalidacion("Pendiente", ri.ESPERA_REEMPLAZO),
			en(days=2),
			"Invalidación en espera: falta validar el reemplazo SI-2",
		),
		(
			invalidacion("Pendiente", ri.ESPERA_CANCELAR),
			en(days=2),
			"Invalidación en espera: ERPNext no deja cancelar el documento",
		),
	],
)
def test_una_invalidacion_que_no_sale_sola(evento, vence, problema):
	assert rp.de_la_invalidacion(evento) == rp.Asunto(vence, problema, *FACTURA, "Abrir factura")


@pytest.mark.parametrize(
	"evento",
	[
		invalidacion("Transmitiendo"),
		invalidacion("Transmitiendo", sin_respuesta=ri.AVISO_SIN_RESPUESTA - datetime.timedelta(seconds=1)),
		invalidacion("Pendiente"),
	],
)
def test_una_invalidacion_en_camino_no_es_un_asunto(evento):
	assert rp.de_la_invalidacion(evento) is None


def test_una_entrega_sin_facturar():
	assert rp.de_la_entrega("DN-1", "Ana Pérez", F(2027, 2, 3)) == rp.Asunto(
		T.combine(F(2027, 2, 3), plazos.FIN_DEL_DIA),
		"Entrega sin facturar",
		"Ana Pérez",
		conf.ENTREGA,
		"DN-1",
		"Facturar",
	)


def test_las_ventas_de_un_mandante_abren_su_liquidacion_ya_llena():
	mes = (F(2027, 1, 31), F(2027, 2, 12), True)
	assert rp.por_liquidar("ACME", "CLI-1", "Don Tito", mes) == rp.Asunto(
		T.combine(F(2027, 2, 12), plazos.FIN_DEL_DIA),
		"Ventas de enero por cuenta de un mandante, sin liquidar",
		"Don Tito",
		conf.LIQUIDACION_A_MANDANTE,
		None,
		"Liquidar",
		{"company": "ACME", "customer": "CLI-1", "mes_anterior": 1},
	)
	assert rp.por_liquidar("ACME", "CLI-1", "Don Tito", (*mes[:2], False)).valores["mes_anterior"] == 0


@pytest.mark.parametrize(
	("hoy", "meses"),
	[
		(F(2027, 2, 12), [(F(2027, 1, 31), F(2027, 2, 12), True)]),  # el décimo día hábil
		(F(2027, 2, 13), []),
		(F(2027, 2, 21), []),
		(F(2027, 2, 22), [(F(2027, 2, 22), F(2027, 2, 28), False)]),  # quedan cinco días hábiles
		(F(2027, 2, 28), [(F(2027, 2, 28), F(2027, 2, 28), False)]),
	],
)
def test_que_meses_se_liquidan_hoy(hoy, meses):
	assert rp.meses_por_liquidar(hoy, None) == meses


def test_los_asuetos_mueven_los_dos_plazos():
	asuetos = plazos.Asuetos(
		"MH", F(2027, 1, 1), F(2027, 12, 31), frozenset({F(2027, 2, 1), F(2027, 2, 22), F(2027, 2, 23)})
	)
	assert rp.meses_por_liquidar(F(2027, 2, 15), asuetos) == [(F(2027, 1, 31), F(2027, 2, 15), True)]
	assert rp.meses_por_liquidar(F(2027, 2, 18), asuetos) == [(F(2027, 2, 18), F(2027, 2, 28), False)]


def test_una_constancia_cuya_compra_se_deshizo():
	c = {
		"name": "RENTA-2027-00012",
		"nombre_del_proveedor": "Ana",
		"documento_tipo": "Purchase Invoice",
		"documento": "C-1",
	}
	assert rp.de_la_constancia(c) == rp.Asunto(
		None,
		"Constancia RENTA-2027-00012: su registro se deshizo y falta hacerlo otra vez con ese número",
		"Ana",
		"Purchase Invoice",
		"C-1",
		"Abrir documento",
	)


def test_un_dte_recibido_sin_sello():
	asunto = rp.del_recibido("REC-2027-00001", "Ferretería El Clavo")
	assert asunto == rp.Asunto(
		None,
		"DTE recibido sin sello",
		"Ferretería El Clavo",
		"Documento Recibido",
		"REC-2027-00001",
		"Subir archivo",
	)


def test_el_correo_de_respaldo_solo_pide_atencion_tras_tres_fallos_seguidos():
	assert rp.del_correo_de_respaldo("E", 5, 2, en_la_cola=False) is None
	assert rp.del_correo_de_respaldo("E", 0, 3, en_la_cola=False) is None
	assert rp.del_correo_de_respaldo("E", 1, 3, en_la_cola=False) == rp.Asunto(
		None, "1 DTE sin copia en el correo de respaldo", None, "Emisor DTE", "E", "Abrir emisor"
	)
	assert (
		rp.del_correo_de_respaldo("E", 5, 4, en_la_cola=False).problema
		== "5 DTE sin copia en el correo de respaldo"
	)
	assert (
		rp.del_correo_de_respaldo("E", 5, 0, en_la_cola=True).problema
		== "5 DTE sin copia en el correo de respaldo"
	)


def test_un_dte_recuperado_sin_su_documento():
	d = {
		"name": "COD",
		"tipo_dte": "01",
		"numero_control": "DTE-01-M001P001-000000000000101",
		"receptor": "Ana",
	}
	assert rp.del_recuperado(d) == rp.Asunto(
		None, "DTE 101 de Ana: falta su factura", None, "DTE", "COD", "Registrar venta", registrar=True
	)
	assert rp.del_recuperado(d, borrador=("Sales Invoice", "SINV-1")) == rp.Asunto(
		None,
		"DTE 101 de Ana: falta su factura, que está en borrador",
		None,
		"Sales Invoice",
		"SINV-1",
		"Abrir factura",
	)
	assert rp.del_recuperado(d, borrador=("Delivery Note", "DN-1")).accion == "Abrir entrega"
	assert rp.de_la_invalidacion_recuperada("E1", "Invalidación · 101 · Ana") == rp.Asunto(
		None, "Invalidación · 101 · Ana: falta recuperar su DTE", None, "DTE", "E1", "Abrir DTE"
	)
	retorno = {**d, "tipo_dte": "18", "numero_control": None, "receptor": None}
	assert rp.del_recuperado(retorno)[1] == "Evento de Retorno: falta su devolución"
	assert rp.del_recuperado(retorno, falta_el_original=True) == rp.Asunto(
		None, "Evento de Retorno: falta recuperar el DTE que ajusta", None, "DTE", "COD", "Abrir DTE"
	)
