"""Instalar, migrar y desinstalar: rol, catálogos y campos que la app agrega a ERPNext."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission

from erpnext_dte_sv import __version__, bitacora, datos, renta_configuracion
from erpnext_dte_sv.campos import (
	campos_de_erpnext,
	campos_de_la_carga,
	campos_de_la_compra,
	campos_de_la_renta,
	campos_del_agente,
	campos_del_reemplazo,
)
from erpnext_dte_sv.campos_del_documento import campos_de_documento
from erpnext_dte_sv.carga import VEN_LAS_CARGAS
from erpnext_dte_sv.catalogos import sincronizar
from erpnext_dte_sv.reglas.agentes import GUIA
from erpnext_dte_sv.reglas.agentes import ROL as ROL_DE_AGENTE
from erpnext_dte_sv.reglas.carga import IMPORTACION
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ERPNEXT
from erpnext_dte_sv.reglas.formatos import PERSONA_JURIDICA, PERSONA_NATURAL

ROL = "Administrador DTE"
TIPO_DE_PERSONA = {"Customer": "customer_type", "Supplier": "supplier_type"}


def after_install():
	after_migrate()
	anunciar_guia()


def after_migrate():
	for rol in (ROL, ROL_DE_AGENTE):
		if not frappe.db.exists("Role", rol):
			frappe.get_doc({"doctype": "Role", "role_name": rol, "desk_access": 1}).insert(
				ignore_permissions=True
			)
	sincronizar()
	con_domicilio = frappe.db.has_column("Supplier", "dte_domiciliado")
	create_custom_fields(campos_de_erpnext())
	if not con_domicilio:
		domicilio_de_los_proveedores()
	for dt in DOCTYPES_DE_ERPNEXT:
		create_custom_fields(campos_de_documento(dt))
	create_custom_fields(campos_de_la_compra())
	create_custom_fields(campos_de_la_renta())
	tipos_de_persona()
	create_custom_fields(campos_del_reemplazo())
	create_custom_fields(campos_del_agente())
	create_custom_fields(campos_de_la_carga())
	permiso_de_ver_las_cargas()
	renta_configuracion.cargar_convenios()
	renta_configuracion.preparar()
	anotar_version()


def permiso_de_ver_las_cargas():
	"""Data Import es del técnico. A estos roles se les agrega solo leerlo, y carga.puede_ver les deja ver nada más las cargas."""
	for rol in VEN_LAS_CARGAS:
		if not frappe.db.exists("Custom DocPerm", {"parent": IMPORTACION, "role": rol}):
			add_permission(IMPORTACION, rol)


def _instrucciones():
	"""Vacío si esta versión de Frappe no tiene el campo."""
	if not frappe.get_meta("System Settings").has_field("agent_instructions"):
		return ""
	return frappe.db.get_single_value("System Settings", "agent_instructions") or ""


def anunciar_guia():
	"""Agrega la guía a las instrucciones que Frappe da a cada agente al conectarse: su MCP la publica, pero muchos clientes no la listan. Una
	sola vez, para que el técnico la pueda quitar. Las versiones de Frappe sin MCP no tienen el campo."""
	if frappe.get_meta("System Settings").has_field("agent_instructions") and GUIA not in _instrucciones():
		texto = f"{_instrucciones()}\n\n{GUIA}".strip()
		frappe.db.set_single_value("System Settings", "agent_instructions", texto)


def domicilio_de_los_proveedores():
	"""La casilla del domicilio nace marcada: se quita a los proveedores que ya existían con su dirección principal en otro
	país."""
	fuera = [
		s
		for s in frappe.get_all("Supplier", pluck="name")
		if not datos.direccion_en_el_salvador(frappe.get_doc("Supplier", s))
	]
	if fuera:
		frappe.db.set_value("Supplier", {"name": ["in", fuera]}, "dte_domiciliado", 0, update_modified=False)


def tipos_de_persona():
	"""El cliente y el proveedor son persona natural o jurídica (ESP-010 y ESP-012). ERPNext ofrece además «Partnership»:
	una sociedad también es persona jurídica. Primero se pasan los registros, porque uno con un valor que la lista ya no
	tiene no se puede guardar."""
	opciones = f"{PERSONA_JURIDICA}\n{PERSONA_NATURAL}"
	for dt, campo in TIPO_DE_PERSONA.items():
		frappe.db.set_value(dt, {campo: "Partnership"}, campo, PERSONA_JURIDICA, update_modified=False)
		make_property_setter(dt, campo, "options", opciones, "Text")


def anotar_version():
	"""«Instalación del conector» en la bitácora, con la versión anterior y la nueva. Hace commit."""
	anterior = frappe.db.get_default("erpnext_dte_sv_version")
	if anterior != __version__:
		bitacora.instalacion(anterior, __version__)
		frappe.db.set_default("erpnext_dte_sv_version", __version__)
		frappe.db.commit()


def _campos_de_la_app():
	grupos = (
		campos_de_erpnext(),
		campos_de_la_compra(),
		campos_de_la_renta(),
		campos_del_reemplazo(),
		campos_del_agente(),
		campos_de_la_carga(),
		*map(campos_de_documento, DOCTYPES_DE_ERPNEXT),
	)
	return [f"{dt}-{c['fieldname']}" for grupo in grupos for dt, campos in grupo.items() for c in campos]


def before_uninstall():
	print("Se borran los campos que la app agregó a ERPNext. Los datos guardados en esos campos se pierden.")
	for nombre in _campos_de_la_app():
		frappe.delete_doc("Custom Field", nombre, ignore_permissions=True, ignore_missing=True)
	for dt, campo in TIPO_DE_PERSONA.items():
		frappe.db.delete("Property Setter", {"doc_type": dt, "field_name": campo, "property": "options"})
	if GUIA in _instrucciones():
		texto = _instrucciones().replace(GUIA, "").strip()
		frappe.db.set_single_value("System Settings", "agent_instructions", texto)
