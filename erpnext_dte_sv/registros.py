"""Los clientes, proveedores y artículos que crea un agente (ESP-018): nacen «Sin revisar» y una persona los revisa una vez."""

import frappe
from erpnext.selling.page.point_of_sale.point_of_sale import get_items

from erpnext_dte_sv import agentes
from erpnext_dte_sv.reglas import agentes as reglas


def sin_revisar(doc):
	"""[(doctype, nombre)] de los que usa el documento, en sus campos o en sus líneas."""
	usados = {}
	for fila in (doc, *doc.get_all_children()):
		for campo in fila.meta.get_link_fields():
			if campo.options in reglas.LIBRES and fila.get(campo.fieldname):
				usados.setdefault(campo.options, set()).add(fila.get(campo.fieldname))
	return [
		(doctype, nombre)
		for doctype, nombres in sorted(usados.items())
		for nombre in frappe.get_all(
			doctype, filters={"name": ["in", nombres], reglas.SIN_REVISAR: 1}, pluck="name", order_by="name"
		)
	]


def dar_por_revisado(doctype, nombre):
	doc = frappe.get_doc(doctype, nombre)
	doc.db_set(reglas.SIN_REVISAR, 0, update_modified=False)
	doc.add_comment("Info", "Marcado como revisado")


def _puede_revisar(doc):
	return bool(doc.get(reglas.SIN_REVISAR) and not agentes.es_agente() and doc.has_permission("write"))


def al_abrir(doc, method=None):
	"""onload: si el formulario ofrece «Marcar como revisado»."""
	doc.set_onload("dte_revisar", _puede_revisar(doc))


@frappe.whitelist(methods=["POST"])
def marcar_como_revisado(doctype, name):
	agentes.solo_personas()
	if doctype not in reglas.LIBRES:
		frappe.throw(reglas.NO_PUEDE)
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	if _puede_revisar(doc):
		dar_por_revisado(doctype, name)


@frappe.whitelist(methods=["POST"])
def crear(doctype, valores):
	"""Un agente crea un proveedor o un artículo. En ERPNext, los roles que los crean también cambian precios, y un agente no los tiene:
	basta que pueda leerlos."""
	frappe.only_for(reglas.ROL)
	if doctype not in reglas.CREA_EL_CONECTOR:
		frappe.throw(reglas.NO_PUEDE)
	frappe.has_permission(doctype, "read", throw=True)
	doc = frappe.get_doc({**frappe.parse_json(valores), "doctype": doctype, "docstatus": 0})
	if doc.get("standard_rate"):  # ERPNext crearía con él un precio de lista
		frappe.throw(reglas.PIDE_APROBACION)
	return doc.insert(ignore_permissions=True).name


@frappe.whitelist()
def articulos_de_la_caja(**peticion):
	"""Los que ofrece ERPNext, que revisa el permiso, sin los que nadie ha revisado."""
	salida = frappe.call(get_items, **peticion)
	articulos = salida and salida.get("items")
	if not articulos:
		return salida
	codigos = [a["item_code"] for a in articulos]
	ocultos = frappe.get_all("Item", filters={"name": ["in", codigos], reglas.SIN_REVISAR: 1}, pluck="name")
	return {**salida, "items": [a for a in articulos if a["item_code"] not in ocultos]}
