"""Lo que comparten los pasos de una invalidación (ESP-009): leer el evento y el DTE que invalida, saber si hay otra en curso
o si el documento tiene otro DTE vigente, y ensayar la cancelación de la factura con los permisos de una persona."""

import contextlib

import frappe
from frappe import _dict

from erpnext_dte_sv import bitacora, datos, reemplazo
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DT,
	INVALIDACION,
	INVALIDADO,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
	de_documento,
	escribir,
)
from erpnext_dte_sv.reglas import correccion

ENSAYO = "dte_ensayo_cancelacion"
EN_CURSO = (PENDIENTE, TRANSMITIENDO, RECHAZADO)
CAMPOS_EVENTO = (
	"name",
	"estado",
	"empresa",
	"ambiente",
	"dte_invalidado",
	"motivo_invalidacion",
	"descripcion_invalidacion",
	"reemplazo_tipo",
	"factura_reemplazo",
	"dte_reemplazo",
	"solicita_nombre",
	"solicita_tipo",
	"solicita_numero",
	"realiza_nombre",
	"realiza_tipo",
	"realiza_numero",
	"fecha_emision",
	"hora_emision",
	"validado_por",
	"envios",
	"sin_respuesta_desde",
	"motivo_espera",
	"contingencia_espera",
	"transmitir_antes",
	"ultimo_envio",
)


def leer_evento(codigo, bloquear=False):
	return frappe.db.get_value(DT, codigo, CAMPOS_EVENTO, as_dict=True, for_update=bloquear)


def leer_dte(nombre):
	"""referencia: con qué se le nombra a una persona, su número de control o, si no tiene, su código de generación."""
	dte = frappe.db.get_value(
		DT,
		nombre,
		[
			"name",
			"estado",
			"empresa",
			"ambiente",
			"tipo_dte",
			"documento_tipo",
			"documento",
			"numero_control",
			"fecha_emision",
			"hora_emision",
			"receptor",
			"total_pagar",
			"sello",
			"invalidar_hasta",
			"fecha_evento_hasta",
			"transmitir_invalidacion_hasta",
			"invalidado_por",
			"contingencia",
			"correo_receptor",
			"retornar_hasta",
			"espera_a",
		],
		as_dict=True,
	)
	if dte:
		dte.referencia = dte.numero_control or dte.name
	return dte


def es_correccion(ev, a):
	"""Si la invalidación es la de «Corregir NRE»: el reemplazo sale del mismo documento, que no se cancela. a: el DTE que se
	invalida."""
	return bool(ev.factura_reemplazo) and (ev.reemplazo_tipo, ev.factura_reemplazo) == (
		a.documento_tipo,
		a.documento,
	)


def se_descarta(ev, a):
	"""Si una persona puede descartar esa invalidación: la de «Corregir NRE», solo sin una nota nueva en camino o con sello."""
	return not es_correccion(ev, a) or correccion.se_descarta(*de_la_nueva(ev.dte_reemplazo))


def de_la_nueva(nombre):
	"""(estado, motivo_espera) de la nota de remisión nueva, para las reglas de «Corregir NRE»."""
	return frappe.db.get_value(DT, nombre, ["estado", "motivo_espera"]) or (None, None)


def en_curso(nombre, *, bloquear=False):
	"""La invalidación Pendiente, Transmitiendo o Rechazada sin descartar del DTE, o None (un evento por DTE). Con
	bloquear, la lectura ve lo último confirmado aunque la transacción ya haya leído antes (REPEATABLE-READ)."""
	return frappe.db.get_value(
		DT,
		{"clase": INVALIDACION, "dte_invalidado": nombre, "estado": ["in", EN_CURSO]},
		"name",
		for_update=bloquear,
	)


def es_administrador(usuario=None):
	return bool(set(datos.ROLES_DE_GESTION) & set(frappe.get_roles(usuario)))


def quien_pidio_y(ev, usuarios):
	"""Quien pidió la invalidación (si sigue activo) más los usuarios dados."""
	activos = set(usuarios)
	if ev.validado_por and frappe.db.get_value("User", ev.validado_por, "enabled"):
		activos.add(ev.validado_por)
	return sorted(activos - {"Administrator", "Guest"})


@contextlib.contextmanager
def como(usuario):
	"""Corre el bloque con los permisos de usuario sin tocar la sesión web: frappe.set_user vacía session.data
	(csrf_token, session_expiry…) y Frappe la guardaría vacía al terminar la petición."""
	if usuario == frappe.session.user:
		yield
		return
	local = frappe.local
	guardado = (local.session, local.role_permissions, local.user_perms, local.cache)
	local.session = _dict(user=usuario, sid=usuario, data=_dict())
	local.role_permissions, local.user_perms, local.cache = {}, None, {}
	try:
		yield
	finally:
		local.session, local.role_permissions, local.user_perms, local.cache = guardado


@contextlib.contextmanager
def deshacer():
	"""Lo que el bloque escribe se deshace al salir, hasta un punto de guardado, y también los trabajos y avisos que dejó para
	después de confirmar: se usa sin nada pendiente en la transacción."""
	mensajes = len(frappe.local.message_log)
	punto = f"{ENSAYO}_{frappe.generate_hash(length=8)}"
	frappe.db.savepoint(punto)
	try:
		yield
	finally:
		frappe.db.rollback(save_point=punto)
		for callbacks in (
			frappe.db.before_commit,
			frappe.db.after_commit,
			frappe.db.before_rollback,
			frappe.db.after_rollback,
		):
			callbacks.reset()
		bitacora.olvidar()
		del frappe.local.message_log[mensajes:]


def ensayar_cancelacion(nombre, usuario):
	"""None si ERPNext deja cancelar la factura del DTE con ese usuario; si no, su mensaje. ERPNext cancela de verdad
	dentro de un punto de guardado que se deshace enseguida: no queda nada escrito."""
	doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"], as_dict=True)
	otros = otros_vigentes(nombre, doc)
	try:
		with deshacer(), como(usuario):
			# Como estarán al cancelar de verdad: con su sello, y el otro DTE del documento también invalidado.
			for codigo in (nombre, *(o.name for o in otros)):
				escribir(codigo, estado=INVALIDADO)
			reemplazo.cancelar(frappe.get_doc(doc.documento_tipo, doc.documento))
		return None
	except Exception as e:  # el mensaje de ERPNext es la respuesta del ensayo
		return frappe.utils.strip_html(str(e)).strip() or type(e).__name__
	finally:
		if frappe.db.get_value(doc.documento_tipo, doc.documento, "docstatus") != 1:
			frappe.log_error(
				"Ensayo de cancelación", f"{doc.documento} no volvió a quedar validada", DT, nombre
			)


def otros_vigentes(nombre, dte):
	"""Los demás DTE sellados o entregados en contingencia del documento de origen. dte: documento_tipo y documento."""
	return [
		d
		for d in de_documento(dte.documento_tipo, dte.documento)
		if d.name != nombre and d.estado in (PROCESADO, CONTINGENCIA)
	]
