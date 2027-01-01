"""Los límites de un usuario con el rol «Agente DTE» (ESP-018). Las decisiones están en reglas/agentes.py."""

import contextlib

import frappe
from frappe.core.doctype.sms_settings import sms_settings
from frappe.core.doctype.version.version import get_diff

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
	"""before_validate: el borrador que guarda un agente queda marcado, y el cliente, proveedor o artículo que crea, sin revisar. El agente
	no quita ninguna de las dos marcas."""
	if doc.doctype in reglas.MARCADOS:
		antes = not doc.is_new() and frappe.db.get_value(doc.doctype, doc.name, reglas.MARCA)
		doc.set(reglas.MARCA, 1 if antes or es_agente() else 0)
	elif doc.doctype in reglas.LIBRES and es_agente():
		doc.set(
			reglas.SIN_REVISAR,
			1 if doc.is_new() else frappe.db.get_value(doc.doctype, doc.name, reglas.SIN_REVISAR),
		)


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
			"pagada": bool(doc.doctype == "Purchase Invoice" and doc.is_paid),
			"proposito": doc.get("purpose"),
			"con_dte": bool(doc.get("dte")),
			"es_devolucion": bool(doc.get("is_return")),
			"publico": doc.doctype == reglas.ARCHIVO and not doc.is_private,
			"ajeno": doc.owner != frappe.session.user,
			"cuenta_activa": doc.doctype == reglas.CUENTA_BANCARIA and _activa(doc, antes),
			**(_ficha(doc, antes) if doc.doctype in reglas.FICHAS else {}),
			"campos_directos": method == "before_change"
			and validado
			and any(doc.has_value_changed(campo) for campo in reglas.CAMPOS_DIRECTOS),
		},
	)
	if mensaje:
		frappe.throw(mensaje)


def _ficha(doc, antes):
	if doc.doctype in reglas.DIRECCIONES:
		revisada = _es_de_alguien_revisado(doc, antes)
	else:
		guardado = antes or doc
		revisada = not guardado.is_new() and not guardado.get(reglas.SIN_REVISAR)
	return {"revisada": revisada, "cambios": _cambios(antes, doc) if antes else [reglas.SIN_REVISAR]}


def _cambios(antes, doc):
	"""Los campos que cambian. ERPNext vuelve a guardar el contacto principal, sin cambiarlo, cada vez que se guarda su cliente."""
	diferencia = get_diff(antes, doc) or {}
	return {
		fila[0]
		for tipo in ("changed", "added", "removed", "row_changed")
		for fila in diferencia.get(tipo, ())
	}


def _es_de_alguien_revisado(doc, antes):
	"""Si la dirección o el contacto es, o era, de un cliente o proveedor ya revisado, o de algo que no es una persona nueva."""
	duenos = {(fila.link_doctype, fila.link_name) for d in (doc, antes) if d for fila in d.links}
	for doctype in ("Customer", "Supplier"):
		principal = f"{doctype.lower()}_primary_{doc.doctype.lower()}"
		duenos |= {(doctype, n) for n in frappe.get_all(doctype, filters={principal: doc.name}, pluck="name")}
	return any(
		not frappe.db.get_value(doctype, nombre, reglas.SIN_REVISAR)
		if doctype in reglas.LIBRES
		else doctype not in reglas.SIN_REVISION
		for doctype, nombre in duenos
	)


def _activa(cuenta, antes):
	return not cuenta.disabled or bool(antes and not antes.disabled)


def puede_usar_herramienta(doc, ptype=None, user=None, debug=False):
	"""has_permission de las herramientas de ERPNext que no guardan un documento que se pueda revisar."""
	return not es_agente(user)


def revisar_roles(doc, method=None):
	"""validate de User: los roles que quitarían el límite no van con «Agente DTE». El asistente inicial de ERPNext le da todos los roles
	al primer usuario, que es una persona: ahí se retira el de agente."""
	if frappe.flags.in_setup_wizard:
		doc.set("roles", [fila for fila in doc.roles if fila.role != reglas.ROL])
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


def revisar_permiso(doc, method=None):
	"""validate de Custom DocPerm: un rol que ya tiene un agente no gana el permiso de cambiar precios. ERPNext, si puede hacerlo quien
	guarda un pedido, escribe el precio directo en la base."""
	if doc.parent not in reglas.PRECIOS_DE_LISTA or not (doc.write or doc.create):
		return
	con_ese_rol = frappe.get_all("Has Role", filters={"parenttype": "User", "role": doc.role}, pluck="parent")
	if any(es_agente(usuario) for usuario in con_ese_rol):
		frappe.throw(reglas.ROLES_QUE_NO_VAN_JUNTOS)


# --- Correos y mensajes ---


@contextlib.contextmanager
def enviando_un_dte():
	"""Los únicos correos que salen de la sesión de un agente hacia afuera: el DTE a su receptor y su copia al buzón de respaldo."""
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
