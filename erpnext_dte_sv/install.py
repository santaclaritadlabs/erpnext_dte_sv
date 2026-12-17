"""Instalar, migrar y desinstalar: rol, catálogos y campos que la app agrega a ERPNext."""

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpnext_dte_sv.catalogos import sincronizar

ROL = "Administrador DTE"
SECCION = "Facturación electrónica (MH)"
DOCUMENTOS_DE_ORIGEN = ("Sales Invoice", "POS Invoice")


def _vigentes(doctype, *extra):
	return json.dumps([[doctype, "vigente", "=", 1], *extra])


def _final_de_la_primera_pestana(dt):
	"""En formularios con pestañas, la sección va al final de la primera que tiene datos (no la de resumen)."""
	pestanas = [[]]
	for d in frappe.get_meta(dt).fields:
		if d.fieldtype == "Tab Break":
			pestanas.append([])
		if not d.fieldname.startswith("dte_"):
			pestanas[-1].append(d)
	con_datos = [p for p in pestanas if any(d.fieldtype not in ("Tab Break", "Section Break", "Column Break", "HTML") for d in p)]
	pestana = con_datos[0]
	if pestana is pestanas[-1]:
		return pestana[-1].fieldname
	# Frappe corre una sección nueva hasta la siguiente sección, saltando pestañas: se ancla antes de la última sección.
	secciones = [i for i, d in enumerate(pestana) if d.fieldtype == "Section Break" and i > 1]
	return pestana[secciones[-1] - 1].fieldname if secciones else pestana[-1].fieldname


def _seccion(dt, **kw):
	return {"fieldname": "dte_seccion", "fieldtype": "Section Break", "label": SECCION, "collapsible": 1,
		"insert_after": _final_de_la_primera_pestana(dt), **kw}


def _link(fieldname, label, catalogo, **kw):
	return {"fieldname": fieldname, "fieldtype": "Link", "label": label, "options": catalogo,
		"link_filters": _vigentes(catalogo), **kw}


def cadena(dt, campos, **seccion):
	"""La sección al final del formulario y los campos uno tras otro dentro de ella."""
	anterior = ["dte_seccion"] + [c["fieldname"] for c in campos]
	return [_seccion(dt, **seccion)] + [{**c, "insert_after": anterior[i]} for i, c in enumerate(campos)]


NRC = {"fieldname": "dte_nrc", "fieldtype": "Data", "label": "NRC (registro de IVA)",
	"description": "El número de registro de contribuyente de la tarjeta de IVA, por ejemplo 123456-7."}


def campos_de_erpnext():
	"""Campos que la app agrega a los registros maestros de ERPNext. Ninguno es obligatorio al guardar."""
	sv = "eval:doc.country=='El Salvador'"
	return {
		"Company": cadena("Company", [
			NRC,
			_link("dte_actividad_economica", "Actividad económica", "Actividad economica MH",
				description="La actividad principal con la que estás inscrito en el MH. Escribe una palabra, por ejemplo software."),
			{"fieldname": "dte_nombre_comercial", "fieldtype": "Data", "label": "Nombre comercial", "length": 150,
				"description": "El nombre con que te conocen tus clientes, si es distinto de la razón social."},
		]),
		"Customer": cadena("Customer", [
			_link("dte_tipo_documento_identificacion", "Tipo de documento de identificación",
				"Tipo de documento de identificacion MH",
				description="El número va en el campo de identificación fiscal (Tax ID) del cliente."),
			NRC,
			_link("dte_actividad_economica", "Actividad económica", "Actividad economica MH",
				description="La que aparece en la tarjeta de IVA del cliente."),
			_link("dte_tipo_dte_habitual", "Tipo de DTE habitual", "Tipo de documento MH",
				description="El documento que se propone al facturarle. Déjalo vacío para factura; elige crédito "
				"fiscal si este cliente siempre lo pide."),
		]),
		"Address": cadena("Address", [
			{**_link("dte_departamento", "Departamento", "Departamento MH"), "depends_on": sv},
			{**_link("dte_municipio", "Municipio", "Municipio MH"), "depends_on": sv,
				"description": "Uno de los 44 municipios vigentes desde 2024, por ejemplo San Salvador Centro."},
			{**_link("dte_distrito", "Distrito", "Distrito MH"), "depends_on": sv,
				"description": "El nombre de tu ciudad o pueblo, que antes era el municipio. Por ejemplo, Apaneca."},
		]),
		"Item": cadena("Item", [
			_link("dte_tipo_item", "Tipo de ítem", "Tipo de item MH",
				description="Bien, servicio o ambos, como lo pide el MH. Se propone según si el artículo maneja inventario."),
		]),
		"UOM": cadena("UOM", [
			_link("dte_unidad_medida", "Unidad de medida del MH", "Unidad de medida MH",
				description="La unidad del MH que equivale a esta. Se usa al emitir el DTE."),
		]),
		"Mode of Payment": cadena("Mode of Payment", [
			_link("dte_forma_pago", "Forma de pago del MH", "Forma de pago MH",
				description="La forma de pago del MH que equivale a este modo de pago."),
		]),
		"Account": cadena("Account", [
			{**_link("dte_tributo", "Tributo del MH", "Tributo MH"), "depends_on": "eval:doc.account_type=='Tax'",
				"description": "El tributo del MH que se registra en esta cuenta. Por ejemplo, la cuenta de IVA débito "
				"fiscal corresponde a 20."},
		]),
	}


def campos_de_documento(dt):
	"""Sección del documento de origen. La app la agrega cuando un emisor emite desde ese documento."""
	campos = [
		_link("dte_tipo_dte", "Tipo de DTE", "Tipo de documento MH"),
		_link("dte_establecimiento", "Establecimiento", "Establecimiento DTE",
			link_filters=json.dumps([["Establecimiento DTE", "activo", "=", 1]]),
			description="Desde dónde se emite. Aparece en el número de control."),
		{"fieldname": "dte_columna", "fieldtype": "Column Break"},
		_link("dte_punto_venta", "Punto de venta", "Punto de Venta DTE",
			link_filters=json.dumps([["Punto de Venta DTE", "activo", "=", 1]]), description="La caja o canal que emite."),
		_link("dte_condicion_operacion", "Condición de la operación", "Condicion de la operacion MH",
			description="Contado si se paga al emitir; a crédito si se paga después."),
	]
	return {dt: cadena(dt, [{**c, "no_copy": 1} for c in campos], depends_on="eval:doc.__dte_aplica")}


def agregar_campos_de_documento(doctypes):
	for dt in doctypes:
		if not frappe.get_meta(dt).has_field("dte_tipo_dte"):
			create_custom_fields(campos_de_documento(dt))


def after_install():
	if not frappe.db.exists("Role", ROL):
		frappe.get_doc({"doctype": "Role", "role_name": ROL, "desk_access": 1}).insert(ignore_permissions=True)
	after_migrate()


def after_migrate():
	sincronizar()
	create_custom_fields(campos_de_erpnext())
	# Los documentos de origen que ya tienen la sección la conservan con su definición actual.
	ya = [dt for dt in DOCUMENTOS_DE_ORIGEN if frappe.get_meta(dt).has_field("dte_tipo_dte")]
	for dt in ya:
		create_custom_fields(campos_de_documento(dt))


def before_uninstall():
	print("Se borran los campos que la app agregó a ERPNext. Los datos guardados en esos campos se pierden.")
	for nombre in frappe.get_all("Custom Field", filters={"fieldname": ["like", "dte\\_%"]}, pluck="name"):
		frappe.delete_doc("Custom Field", nombre, ignore_permissions=True)
