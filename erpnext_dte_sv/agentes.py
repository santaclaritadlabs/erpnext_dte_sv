"""Los límites de un usuario con el rol «Agente DTE» (ESP-018). Las decisiones están en reglas/agentes.py."""

import contextlib

import frappe
from frappe.core.doctype.sms_settings import sms_settings

from erpnext_dte_sv.reglas import agentes as reglas


def es_agente(usuario=None):
	"""Administrator tiene todos los roles del sitio: no es un agente."""
	usuario = usuario or frappe.session.user
	return usuario != "Administrator" and reglas.ROL in frappe.get_roles(usuario)


def solo_personas():
	"""Al inicio de un método que un agente no puede usar."""
	if es_agente():
		frappe.throw(reglas.NO_PUEDE)


def pide_aprobacion():
	"""Al inicio de lo que se transmite al MH: el agente lo pide y una persona lo aprueba."""
	if es_agente():
		frappe.throw(reglas.PIDE_APROBACION)


@contextlib.contextmanager
def ensayando():
	"""Las revisiones de antes de validar, sin validar: las corre el conector cuando un agente pide la aprobación."""
	frappe.flags.dte_ensayo = True
	try:
		yield
	finally:
		frappe.flags.dte_ensayo = False


def marcar(doc, method=None):
	"""before_validate: el borrador que guarda un agente queda marcado, y la marca no se quita."""
	if doc.doctype in reglas.MARCADOS:
		antes = not doc.is_new() and frappe.db.get_value(doc.doctype, doc.name, reglas.MARCA)
		doc.set(reglas.MARCA, 1 if antes or es_agente() else 0)


def revisar_documento(doc, method=None, *args):
	"""En cada evento de cualquier documento: detiene lo que un agente no puede hacer, sin importar por dónde lo intente."""
	if not es_agente() or (method == "before_submit" and frappe.flags.dte_ensayo):
		return
	antes = doc.get_doc_before_save()
	# db_set ya cambió el documento, pero no su docstatus.
	validado = not (doc if method == "before_change" else antes or doc).docstatus.is_draft()
	mensaje = reglas.error(
		method,
		{
			"doctype": doc.doctype,
			"sin_permisos": bool(doc.flags.ignore_permissions),
			"validado": validado,
			"en_caja": bool(doc.doctype == "Sales Invoice" and doc.is_pos),
			"proposito": doc.get("purpose"),
			"con_dte": bool(doc.get("dte")),
			"publico": doc.doctype == reglas.ARCHIVO and not doc.is_private,
			"cuenta_activa": doc.doctype == reglas.CUENTA_BANCARIA and _activa(doc, antes),
			"campos_directos": method == "before_change"
			and validado
			and any(doc.has_value_changed(campo) for campo in reglas.CAMPOS_DIRECTOS),
		},
	)
	if mensaje:
		frappe.throw(mensaje)


def _activa(cuenta, antes):
	return not cuenta.disabled or bool(antes and not antes.disabled)


def puede_usar_herramienta(doc, ptype=None, user=None, debug=False):
	"""has_permission de las herramientas de ERPNext que no guardan un documento que se pueda revisar."""
	return not es_agente(user)


def revisar_roles(doc, method=None):
	"""validate de User: los roles que quitarían el límite no van con «Agente DTE»."""
	roles = [fila.role for fila in doc.roles]
	if reglas.ROL not in roles:
		return
	cambian_precios = {
		p.role
		for doctype in reglas.PRECIOS_DE_LISTA
		for p in frappe.get_meta(doctype).permissions
		if p.write or p.create
	}
	if mensaje := reglas.error_de_roles(doc.name, roles, cambian_precios):
		frappe.throw(mensaje)


# --- Correos y mensajes ---


@contextlib.contextmanager
def reenviando_un_dte():
	"""El único correo que sale de la sesión de un agente hacia afuera."""
	frappe.flags.dte_reenvio = True
	try:
		yield
	finally:
		frappe.flags.dte_reenvio = False


def revisar_correo(doc, method=None):
	"""before_insert de Email Queue: el correo de un agente a quien no es usuario del escritorio queda sin enviar, y la acción que lo
	originó sigue."""
	if not es_agente() or frappe.flags.dte_reenvio:
		return
	destinatarios = {fila.recipient.lower() for fila in doc.recipients}
	del_escritorio = frappe.get_all(
		"User",
		filters={"email": ["in", destinatarios], "enabled": 1, "user_type": "System User"},
		pluck="email",
	)
	if destinatarios - {correo.lower() for correo in del_escritorio}:
		doc.status = "Error"
		doc.error = reglas.CORREO_SIN_ENVIAR


@frappe.whitelist()
def send_sms(receiver_list, msg, sender_name="", success_msg=True):
	"""Sustituye al de Frappe: un agente no manda mensajes de texto."""
	solo_personas()
	return sms_settings.send_sms(receiver_list, msg, sender_name, success_msg)
