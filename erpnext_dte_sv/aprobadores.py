"""Quién aprueba lo que hace un agente, según la tabla «Quién aprueba» del Emisor DTE (ESP-018)."""

import frappe

from erpnext_dte_sv import agentes, datos
from erpnext_dte_sv.reglas import aprobacion as reglas

TABLA = "Quien Aprueba DTE"


def _filas(emisor):
	return frappe.get_all(
		TABLA,
		filters={"parenttype": "Emisor DTE", "parent": emisor},
		fields=["que", "tipo_de_quien", "quien"],
		order_by="idx",
	)


def _usuarios(fila):
	"""Los de esa fila que están activos y no son agentes."""
	if fila["tipo_de_quien"] == reglas.ROL:
		usuarios = datos.con_rol(fila["quien"])
	else:
		usuarios = frappe.get_all("User", filters={"name": fila["quien"], "enabled": 1}, pluck="name")
	return [u for u in usuarios if not agentes.es_agente(u)]


def de(clase, empresa):
	"""Los usuarios que aprueban esa clase. empresa: None en lo que no es de una empresa: vale el emisor de cualquiera."""
	emisores = [empresa] if empresa else frappe.get_all("Emisor DTE", pluck="name")
	return list(
		dict.fromkeys(
			usuario
			for emisor in emisores
			for fila in reglas.filas_que_aplican(_filas(emisor), clase)
			for usuario in _usuarios(fila)
		)
	)


def _tiene_permiso(usuario, clase):
	if clase == reglas.INVALIDACIONES and not set(datos.ROLES_DE_GESTION) & set(frappe.get_roles(usuario)):
		return False
	pedidos = reglas.permisos(clase)
	return not pedidos or any(
		frappe.has_permission(doctype, permiso, user=usuario) for doctype, permiso in pedidos
	)


def revisar_tabla(emisor):
	"""Al guardar el Emisor DTE: cada persona, o al menos un usuario del rol, puede aprobar lo de su fila."""
	for fila in emisor.quien_aprueba:
		if not any(_tiene_permiso(usuario, fila.que) for usuario in _usuarios(fila.as_dict())):
			datos.error(reglas.msg_no_puede_aprobar(fila.quien, fila.que))
