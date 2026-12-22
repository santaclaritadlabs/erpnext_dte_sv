"""Corrección de una venta de una caja ya cerrada que el MH no aceptó."""

import datetime

import pytest

from erpnext_dte_sv.reglas import caja, estados, factura

VENTA = {
	"estado": estados.RECHAZADO,
	"motivo_espera": None,
	"en_cierre": True,
	"devuelta": False,
	"es_encargado": True,
	"turnos": ["POS-OPE-1"],
	"mismo_modo": True,
}
EMISION = datetime.datetime(2026, 12, 30, 18, 0)
AHORA = datetime.datetime(2026, 12, 31, 9, 0)
RECHAZADO = {
	"estado": estados.RECHAZADO,
	"tipo_dte": "01",
	"establecimiento": "M001",
	"punto_de_venta": "P001",
	"ano": 2026,
	"corregir_hasta": datetime.datetime(2026, 12, 31, 18, 0),
	"codigo_msg": "020",
	"descripcion_msg": "",
}


def test_el_boton_aparece_con_un_dte_que_el_mh_no_acepto():
	assert caja.puede_corregir(VENTA) is True
	assert caja.puede_corregir(
		{**VENTA, "estado": estados.PENDIENTE, "motivo_espera": factura.FUERA_DE_TOLERANCIA}
	)


@pytest.mark.parametrize(
	"cambio",
	[
		{"estado": estados.PROCESADO},
		{"estado": estados.TRANSMITIENDO},
		{"estado": estados.PENDIENTE},
		{"estado": None},
		{"en_cierre": False},
		{"devuelta": True},
		{"es_encargado": False},
		{"turnos": []},
		{"mismo_modo": False},
	],
)
def test_el_boton_no_aparece(cambio):
	assert caja.puede_corregir({**VENTA, **cambio}) is False


A_MANO = {**VENTA, "devuelta": True}


@pytest.mark.parametrize(
	"cambio",
	[
		{},
		{"estado": estados.PENDIENTE, "motivo_espera": factura.FUERA_DE_TOLERANCIA},
		{"devuelta": False, "mismo_modo": False},
		{"es_encargado": False, "turnos": []},
	],
)
def test_devolucion_a_mano_sin_dte(cambio):
	assert caja.devolucion_sin_dte({**A_MANO, **cambio}) is True


@pytest.mark.parametrize(
	"cambio",
	[
		{"devuelta": False},  # la corrige el botón
		{"devuelta": False, "turnos": []},  # la corrige el botón, en el próximo turno
		{"en_cierre": False},  # se cancela y se corrige
		{"estado": estados.PENDIENTE},
		{"estado": estados.TRANSMITIENDO},
		{"estado": estados.CONTINGENCIA},
		{"estado": estados.PROCESADO},
		{"estado": estados.DESCARTADO},
	],
)
def test_devolucion_a_mano_con_su_dte(cambio):
	assert caja.devolucion_sin_dte({**A_MANO, **cambio}) is False


def test_aviso_de_la_devolucion_a_mano():
	assert caja.msg_devolucion_sin_dte("POS-0042") == (
		"Esta devolución no se envía al MH, porque el MH no aceptó la venta POS-0042. Falta registrar la venta con los datos "
		"correctos, que llevará un DTE nuevo. Si es de un artículo con lote o serie, regístrala después de cerrar esta caja."
	)


def test_el_cierre_muestra_la_correccion_que_no_toma():
	assert caja.msg_reemplazo_fuera_del_cierre("POS-0060", 1800, "POS-0058") == (
		"Fuera de este cierre: POS-0060, $1,800.00, reemplaza a POS-0058, que se consolidó al corregirla; se consolida cuando "
		"el MH confirme la invalidación."
	)
	assert caja.msg_correccion_fuera_del_cierre("POS-0042", ("POS-0057", -1800), ("POS-0058", 1800)) == (
		"Corrección de POS-0042: devolución POS-0057 por -$1,800.00 y venta POS-0058 por $1,800.00, consolidadas al corregir."
	)


def test_conserva_el_dte_dentro_de_las_24_horas():
	assert caja.conserva_dte(RECHAZADO, EMISION, AHORA)


@pytest.mark.parametrize(
	"cambio, ahora",
	[
		({"estado": estados.PENDIENTE}, AHORA),  # nunca se firmó: lleva su primer DTE
		({"corregir_hasta": AHORA - datetime.timedelta(minutes=1)}, AHORA),
		({"corregir_hasta": None}, AHORA),  # rechazado en un lote de contingencia
		({}, datetime.datetime(2026, 12, 31, 18, 1)),
		({"corregir_hasta": datetime.datetime(2027, 1, 3)}, datetime.datetime(2027, 1, 2)),  # fuera de fecha
	],
)
def test_lleva_un_dte_nuevo(cambio, ahora):
	assert not caja.conserva_dte({**RECHAZADO, **cambio}, EMISION, ahora)


def test_por_que_no_aparece_el_boton():
	assert caja.por_que_no(VENTA) is None
	assert caja.por_que_no({**VENTA, "devuelta": True, "turnos": []}) is None
	assert caja.por_que_no({**VENTA, "devuelta": True}) == (
		"El MH no aceptó esta venta y «Corregir venta de caja cerrada» no aplica: la venta ya tiene una devolución, y la "
		"corrección devuelve la venta entera. Registra a mano la devolución de lo que falta y una venta nueva con los datos "
		"correctos."
	)


def test_el_total_no_cambia():
	assert caja.error_total(20, 20) is None
	assert caja.error_total(1020, 25.5) == (
		"Con ese cambio la venta pasaría de $1,020.00 a $25.50 y la caja no cuadraría. Esta corrección solo cambia datos "
		"de la venta, no su total."
	)


def test_fecha_del_dte():
	ayer, hoy = datetime.date(2026, 12, 31), datetime.date(2027, 1, 1)
	assert caja.fecha_del_dte(ayer, hoy, reemplazo_de_caja=False) == ayer
	assert caja.fecha_del_dte(ayer, hoy, reemplazo_de_caja=True) == hoy


def test_aviso_de_cambio_de_mes():
	diciembre = datetime.date(2026, 12, 31)
	assert caja.msg_caja_07("POS-0042", diciembre, datetime.date(2026, 12, 1)) is None
	assert caja.msg_caja_07("POS-0042", diciembre, datetime.date(2027, 12, 31))
	assert caja.msg_caja_07("POS-0042", diciembre, datetime.date(2027, 1, 2)) == (
		"DTE-CAJA-07: La venta POS-0042 es de diciembre y su DTE nuevo es de enero. Según la Ley del IVA, "
		"art. 8, el IVA se causó en diciembre: inclúyala en el F07 de diciembre."
	)


def test_textos():
	assert caja.corregida_por("A-1") == "Corregida por A-1"
	assert caja.CAJA_08 == (
		"DTE-CAJA-08: La caja tuvo una corrección mientras se cerraba. Crea el cierre de nuevo."
	)
	assert caja.NO_SE_PUEDE_CORREGIR == (
		"Esta venta ya no se puede corregir con «Corregir venta de caja cerrada»: la corrigió otra persona, cambió el "
		"estado de su DTE o no tienes permiso. Recarga la página para ver cómo quedó."
	)
	assert caja.TURNO_CERRADO == (
		"Esa caja ya no tiene el turno abierto: la cerraron mientras corregías la venta. No se registró nada. Repite la "
		"corrección en otro turno abierto."
	)
	assert caja.msg_no_aceptada("POS-0042", rechazada=True) == (
		"El MH rechazó la venta POS-0042. Avisa a tu encargado para que la corrija."
	)
	assert caja.msg_no_aceptada("POS-0042", rechazada=False) == (
		"La venta POS-0042 ya no se puede enviar al MH con su fecha. Avisa a tu encargado para que la corrija."
	)
	assert caja.msg_esperan(1, 20, "A") == (
		"1 factura por $20.00 espera la confirmación del MH: A. El cierre las cuenta. Si el MH no acepta alguna después, "
		"el cierre no se rehace: se corrige en un turno abierto con «Corregir venta de caja cerrada»."
	)
	assert caja.msg_esperan(3, 1080, "A, B, C").startswith(
		"3 facturas por $1,080.00 esperan la confirmación del MH: A, B, C. "
	)


REEMPLAZADA = {
	"evento": estados.PENDIENTE,
	"motivo": 1,
	"reemplazo_validado": True,
	"estado_reemplazo": estados.PROCESADO,
	"tipo_dte": "01",
}


@pytest.mark.parametrize(
	"cambio",
	[
		{},
		{"evento": estados.TRANSMITIENDO, "motivo": 3},
		{"evento": estados.RECHAZADO},  # se corrige y se envía de nuevo
		{"evento": estados.PROCESADO},  # sellada: falta que ERPNext la cancele
		{"estado_reemplazo": estados.TRANSMITIENDO},
		{"estado_reemplazo": estados.CONTINGENCIA},
	],
)
def test_la_reemplazada_queda_fuera_del_cierre(cambio):
	assert caja.fuera_del_cierre({**REEMPLAZADA, **cambio}) is True


@pytest.mark.parametrize(
	"cambio",
	[
		{"evento": estados.DESCARTADO},
		{"motivo": 2},
		{"tipo_dte": "03", "motivo": 3},  # un crédito fiscal no se invalida con ese motivo
		{"reemplazo_validado": False},
		{"estado_reemplazo": None},
		{"estado_reemplazo": estados.PENDIENTE},
		{"estado_reemplazo": estados.RECHAZADO},
	],
)
def test_si_no_la_reemplaza_nadie_entra_en_el_cierre(cambio):
	assert caja.fuera_del_cierre({**REEMPLAZADA, **cambio}) is False


def test_aviso_al_encargado():
	assert caja.msg_al_encargado("POS-0042", rechazada=True) == (
		"El MH rechazó la venta POS-0042. Es de una caja ya cerrada: con un turno abierto, abre la venta y pulsa "
		"«Corregir venta de caja cerrada»."
	)
	assert caja.msg_al_encargado("POS-0042", rechazada=False) == (
		"La venta POS-0042 ya no se puede enviar al MH con su fecha. Es de una caja ya cerrada: con un turno abierto, "
		"abre la venta y pulsa «Corregir venta de caja cerrada»."
	)


def test_textos_del_reemplazo():
	assert caja.msg_fuera_del_cierre("POS-0041", 1020, "POS-0042") == (
		"Fuera de este cierre: POS-0041, $1,020.00, reemplazada por POS-0042; se cancela cuando el MH confirme su "
		"invalidación."
	)
	assert caja.msg_sobra_en_el_cierre(["POS-0041", "POS-0043"]) == (
		"Este cierre cuenta dos veces una venta: la original (POS-0041, POS-0043) y su factura de reemplazo. Crea el "
		"cierre de nuevo."
	)
	assert caja.error_cierre_grande("POS-CLO-1", 9) is None
	assert caja.error_cierre_grande("POS-CLO-1", 10) == (
		"El cierre POS-CLO-1 tiene 10 ventas y ERPNext lo deshace en segundo plano. Cancélalo; cuando termine, se cancela "
		"esta factura, y después crea de nuevo el cierre con la fecha del anterior."
	)
	assert caja.msg_turno_del_reemplazo("POS-0041") == (
		"La venta POS-0041 es de una caja que ya cerró: su reemplazo tenía que entrar en ese mismo cierre. Para "
		"reemplazarla, primero cancela el cierre de esa caja."
	)
