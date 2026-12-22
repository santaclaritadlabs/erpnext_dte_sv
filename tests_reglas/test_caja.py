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
	assert caja.LOTE_O_SERIE_SIN_REGRESAR == (
		"El lote o la serie de esta venta no tiene otra existencia. En este sitio («POS Invoice» en POS Settings), ERPNext "
		"regresa una devolución al inventario hasta que se cierra la caja, y por eso no deja venderlo otra vez en el mismo "
		"turno. No se registró nada. Registra a mano la devolución en este turno y la venta corregida en el siguiente: "
		"llevará un DTE nuevo."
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
