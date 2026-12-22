"""Decisiones que antes vivían en los módulos de Frappe: plazos de una contingencia, corrección con el mismo código,
efecto de una venta en el cierre de caja y destinatarios del resumen diario."""

import datetime

from erpnext_dte_sv.reglas import configuracion, factura, respuesta
from erpnext_dte_sv.reglas import contingencia as rc

AHORA = datetime.datetime(2026, 12, 18, 14, 5)
H = datetime.timedelta(hours=1)


def test_plazos_de_una_contingencia():
	eventos = [
		("EV-S", "Procesado", None, AHORA + 3 * H),
		("EV-R", "Rechazado", AHORA + H, None),
		("EV-T", "Transmitiendo", None, None),
	]
	evento_de = {"D1": "EV-S", "D2": "EV-R", "D3": "EV-T", "D4": None}
	assert rc.plazos(AHORA + 2 * H, eventos, evento_de) == [
		(
			"evento",
			"el evento",
			AHORA + 2 * H,
			["D3", "D4"],
		),  # sin evento, o con el evento todavía sin respuesta
		("lotes-EV-S", "los lotes del evento EV-S", AHORA + 3 * H, ["D1"]),
		("corregir-EV-R", "el evento corregido EV-R", AHORA + H, ["D2"]),
	]
	assert rc.plazos(None, [], {}) == [("evento", "el evento", None, [])]


def test_la_correccion_conserva_el_codigo():
	rechazado = {
		"tipo_dte": "01",
		"establecimiento": "M001",
		"punto_de_venta": "P001",
		"ano": 2026,
		"corregir_hasta": AHORA,
		"codigo_msg": "020",
		"descripcion_msg": "[resumen.totalPagar] CALCULO INCORRECTO",
	}
	correccion = {"tipo_dte": "01", "establecimiento": "M001", "punto_de_venta": "P001", "ano": 2026}
	assert respuesta.conserva_codigo(rechazado, correccion, AHORA)  # el límite cuenta
	assert not respuesta.conserva_codigo(rechazado, correccion, AHORA + datetime.timedelta(seconds=1))
	assert not respuesta.conserva_codigo({**rechazado, "corregir_hasta": None}, correccion, AHORA)
	for campo, otro in (
		("tipo_dte", "03"),
		("establecimiento", "M002"),
		("punto_de_venta", "P002"),
		("ano", 2027),
	):
		assert not respuesta.conserva_codigo(rechazado, {**correccion, campo: otro}, AHORA), campo
	assert not respuesta.conserva_codigo({**rechazado, "codigo_msg": "004"}, correccion, AHORA)
	ya_existe = {
		**rechazado,
		"descripcion_msg": "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR",
	}
	assert not respuesta.conserva_codigo(ya_existe, correccion, AHORA)


def test_estado_a_la_vista_con_dos_dte():
	assert factura.estado_a_la_vista("Procesado", []) == "Procesado"
	assert factura.estado_a_la_vista("Procesado", [("07", "Pendiente", "DTE-MH-02")]) == "Procesado"
	assert factura.estado_a_la_vista("Procesado", [("07", "Rechazado", None)]) == "Procesado · CRE rechazado"
	assert (
		factura.estado_a_la_vista("Procesado", [("05", "Pendiente", "DTE-FECHA-02")])
		== "Procesado · NCE fuera de fecha"
	)
	assert factura.SEGUNDO == {"14": "07", "18": "05"}


def test_efecto_de_una_venta_en_el_cierre_de_caja():
	assert factura.en_el_cierre_de_caja("Rechazado") == factura.BLOQUEA_EL_CIERRE
	assert factura.en_el_cierre_de_caja("Pendiente", "DTE-FECHA-02") == factura.BLOQUEA_EL_CIERRE
	assert factura.en_el_cierre_de_caja("Pendiente", "DTE-MH-02") == factura.ESPERA_AL_MH
	for estado in ("Pendiente", "Transmitiendo", "Contingencia"):
		assert factura.en_el_cierre_de_caja(estado) == factura.ESPERA_AL_MH
	for estado in ("Procesado", "Descartado"):
		assert factura.en_el_cierre_de_caja(estado, "DTE-FECHA-02") is None


def test_no_se_ajusta_una_factura_fuera_de_fecha():
	error = factura.error_original_fuera_de_fecha
	assert error("SINV-1", "Pendiente", "DTE-FECHA-02") == (
		"DTE-FECHA-02: El DTE de la factura SINV-1 no se envió al MH y ya no se puede enviar con su fecha, así que no hay un "
		"documento que ajustar. Corrige primero la factura."
	)
	assert error("SINV-1", "Pendiente", "DTE-MH-02") is None
	assert error("SINV-1", "Procesado", "DTE-FECHA-02") is None


def test_destinatarios_del_resumen():
	error = configuracion.error_destinatarios_del_resumen
	assert (
		error(1, [])
		== "Agrega al menos un destinatario con su correo para enviar el resumen diario de integridad."
	)
	assert error(1, [{"correo": ""}]) is not None
	assert error(1, [{"correo": "a@b.c"}]) is None
	assert error(0, []) is None
