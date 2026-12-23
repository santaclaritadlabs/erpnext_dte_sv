"""La revisión periódica de las invalidaciones (ESP-009): encola las que esperan o quedaron sin respuesta, retoma
una cancelación interrumpida y manda los avisos de plazo. El envío está en invalidacion_envio.py."""

import datetime

import frappe
from frappe.utils import get_datetime, now_datetime

from erpnext_dte_sv import datos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.invalidacion_base import CAMPOS_EVENTO, leer_dte, quien_pidio_y
from erpnext_dte_sv.invalidacion_envio import cancelar_factura, encolar, transmision_vencida
from erpnext_dte_sv.registro import (
	DE_ORIGEN,
	DT,
	INVALIDACION,
	INVALIDADO,
	PENDIENTE,
	TRANSMITIENDO,
	encolar_entrega,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import invalidacion as ri


def revisar():
	"""Cada 5 minutos y después de cada sello o fin de contingencia: encola cada invalidación que espera o que quedó sin
	respuesta, y manda los avisos de plazo. Hace commit."""
	ahora = ahora_sv()
	for ev in frappe.get_all(
		DT,
		filters={"clase": INVALIDACION, "estado": ["in", (PENDIENTE, TRANSMITIENDO)]},
		fields=CAMPOS_EVENTO,
	):
		try:
			a = leer_dte(ev.dte_invalidado)
			_avisos_de_plazo(ev, a, ahora)
			frappe.db.commit()
			desde_el_envio = ev.ultimo_envio and now_datetime() - get_datetime(ev.ultimo_envio)
			if ri.toca_revisar(ev.estado, desde_el_envio, en_plazo=not transmision_vencida(a)):
				encolar(ev.name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(
				f"Revisión de la invalidación {ev.name}", reference_doctype=DT, reference_name=ev.name
			)
	_retomar_cancelaciones()


def _retomar_cancelaciones():
	"""DTE invalidados por el conector cuya factura sigue validada sin marca: el trabajo murió entre el sello y la
	cancelación. Se retoman pasados unos minutos, para no cruzarse con el trabajo que la está cancelando. Hace commit."""
	# shortcut: mira solo los DTE invalidados en el último día; si la revisión estuvo parada más tiempo, la factura se
	# cancela a mano. Ampliar si aparece un caso así.
	ahora = now_datetime()
	for d in frappe.get_all(
		DT,
		filters={
			"clase": ["in", DE_ORIGEN],
			"estado": INVALIDADO,
			"invalidado_fuera": 0,
			"factura_sin_cancelar": 0,
			"invalidado_por": ["is", "set"],
			"modified": ["between", (ahora - datetime.timedelta(days=1), ahora - ri.RETOMAR_DESPUES)],
		},
		fields=["documento_tipo", "documento", "invalidado_por"],
	):
		if frappe.db.get_value(d.documento_tipo, d.documento, "docstatus") == 1:
			cancelar_factura(d.invalidado_por)
			if not frappe.db.get_value(DT, d.invalidado_por, "estado_entrega"):
				encolar_entrega(d.invalidado_por)


def _avisos_de_plazo(ev, a, ahora):
	"""DTE-INV-05, 06, 07 (6 horas antes de «Invalidar hasta»), 09 y 11; una vez por causa, cada una con su asunto
	(datos.avisar no repite un asunto en 24 horas)."""
	numero = a.referencia
	pidio_y_admins = quien_pidio_y(ev, datos.administradores())
	transmitir = a.transmitir_invalidacion_hasta and get_datetime(a.transmitir_invalidacion_hasta)
	invalidar = a.invalidar_hasta and get_datetime(a.invalidar_hasta)
	antes = ev.transmitir_antes and get_datetime(ev.transmitir_antes)
	sin_respuesta = ev.sin_respuesta_desde and get_datetime(ev.sin_respuesta_desde)
	pendiente = ev.estado == PENDIENTE
	avisos = []
	if rc.toca_aviso(transmitir, ahora):
		avisos.append(
			(
				"DTE-INV-05",
				"plazo de transmisión",
				ri.msg_inv_05(numero, transmitir),
				quien_pidio_y(ev, datos.administradores_y_tecnicos()),
			)
		)
	if pendiente and antes and ahora > antes:
		avisos.append(
			("DTE-INV-06", "24 horas vencidas", ri.msg_inv_06(numero, antes, vencido=True), pidio_y_admins)
		)
	elif pendiente and rc.toca_aviso(antes, ahora):
		avisos.append(("DTE-INV-06", "24 horas", ri.msg_inv_06(numero, antes), pidio_y_admins))
	if (
		ev.estado == TRANSMITIENDO
		and sin_respuesta
		and now_datetime() - sin_respuesta >= ri.AVISO_SIN_RESPUESTA
	):
		avisos.append(("DTE-INV-09", "sin respuesta", ri.msg_inv_09(numero), pidio_y_admins))
	if ev.motivo_espera == ri.ESPERA_REEMPLAZO and rc.toca_aviso(invalidar, ahora):
		avisos.append(
			(
				"DTE-INV-11",
				"reemplazo en borrador",
				ri.msg_inv_11(ev.factura_reemplazo, a.documento, invalidar),
				pidio_y_admins,
			)
		)
	if ev.motivo_espera == ri.ESPERA_CANCELAR and rc.toca_aviso(invalidar, ahora):
		avisos.append(
			(
				"DTE-INV-07",
				"plazo por vencer",
				ri.msg_inv_07_por_vencer(a.documento, invalidar, a.documento_tipo),
				quien_pidio_y(ev, datos.administradores() + datos.contadores()),
			)
		)
	for codigo, asunto, texto, usuarios in avisos:
		datos.avisar(usuarios, f"[{codigo}] Invalidación {ev.name}: {asunto}", texto, DT, ev.name)
