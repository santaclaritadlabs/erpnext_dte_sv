"""Instalar, migrar y desinstalar: rol, catálogos y campos que la app agrega a ERPNext."""

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpnext_dte_sv import __version__, bitacora
from erpnext_dte_sv.catalogos import sincronizar
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ORIGEN, campo_antes_de_la_seccion

ROL = "Administrador DTE"
SECCION = "Facturación electrónica (MH)"


def _vigentes(doctype, *extra):
	return json.dumps([[doctype, "vigente", "=", 1], *extra])


def _final_de_la_primera_pestana(dt):
	campos = [
		(d.fieldname, d.fieldtype) for d in frappe.get_meta(dt).fields if not d.fieldname.startswith("dte_")
	]
	return campo_antes_de_la_seccion(campos)


def _seccion(dt, **kw):
	return {
		"fieldname": "dte_seccion",
		"fieldtype": "Section Break",
		"label": SECCION,
		"collapsible": 1,
		"insert_after": _final_de_la_primera_pestana(dt),
		**kw,
	}


def _link(fieldname, label, catalogo, **kw):
	return {
		"fieldname": fieldname,
		"fieldtype": "Link",
		"label": label,
		"options": catalogo,
		"link_filters": _vigentes(catalogo),
		**kw,
	}


def cadena(dt, campos, **seccion):
	"""La sección al final del formulario y los campos uno tras otro dentro de ella."""
	anterior = ["dte_seccion"] + [c["fieldname"] for c in campos]
	return [_seccion(dt, **seccion)] + [{**c, "insert_after": anterior[i]} for i, c in enumerate(campos)]


NRC = {
	"fieldname": "dte_nrc",
	"fieldtype": "Data",
	"label": "NRC (registro de IVA)",
	"description": "El número de registro de contribuyente de la tarjeta de IVA, por ejemplo 123456-7.",
}


def campos_de_erpnext():
	"""Campos que la app agrega a los registros maestros de ERPNext. Ninguno es obligatorio al guardar."""
	sv = "eval:doc.country=='El Salvador'"
	return {
		"Company": cadena(
			"Company",
			[
				NRC,
				_link(
					"dte_actividad_economica",
					"Actividad económica",
					"Actividad economica MH",
					description="La actividad principal con la que estás inscrito en el MH. Escribe una palabra, por ejemplo software.",
				),
				{
					"fieldname": "dte_nombre_comercial",
					"fieldtype": "Data",
					"label": "Nombre comercial",
					"length": 150,
					"description": "El nombre con que te conocen tus clientes, si es distinto de la razón social.",
				},
			],
		),
		"Customer": cadena(
			"Customer",
			[
				_link(
					"dte_tipo_documento_identificacion",
					"Tipo de documento de identificación",
					"Tipo de documento de identificacion MH",
					description="El número va en el campo de identificación fiscal (Tax ID) del cliente.",
				),
				NRC,
				_link(
					"dte_actividad_economica",
					"Actividad económica",
					"Actividad economica MH",
					description="La que aparece en la tarjeta de IVA del cliente.",
				),
				_link(
					"dte_tipo_dte_habitual",
					"Tipo de DTE habitual",
					"Tipo de documento MH",
					description="El documento que se propone al facturarle. Déjalo vacío para factura; elige crédito "
					"fiscal si este cliente siempre lo pide.",
				),
				{
					"fieldname": "dte_agente_retencion",
					"fieldtype": "Check",
					"label": "Agente de retención de IVA (1 %)",
					"default": "0",
					"description": "Márquela si este cliente le retiene el 1 % de IVA a esta empresa: un gran "
					"contribuyente, cuando esta empresa no lo es, o un agente designado por el MH. El cliente lo indica y lo "
					"respalda con su designación.",
				},
			],
		),
		"Address": cadena(
			"Address",
			[
				{**_link("dte_departamento", "Departamento", "Departamento MH"), "depends_on": sv},
				{
					**_link("dte_municipio", "Municipio", "Municipio MH"),
					"depends_on": sv,
					"description": "Uno de los 44 municipios vigentes desde 2024, por ejemplo San Salvador Centro.",
				},
				{
					**_link("dte_distrito", "Distrito", "Distrito MH"),
					"depends_on": sv,
					"description": "El nombre de tu ciudad o pueblo, que antes era el municipio. Por ejemplo, Apaneca.",
				},
			],
		),
		"Item Tax Template": cadena(
			"Item Tax Template",
			[
				{
					"fieldname": "dte_no_sujeta",
					"fieldtype": "Check",
					"label": "Venta no sujeta",
					"default": "0",
					"description": "Solo cuenta si esta plantilla no cobra IVA. Márcala si la venta no está sujeta al IVA: la "
					"ley no la grava, por ejemplo la venta de un terreno o de un local, que no son bienes muebles (Ley del IVA, "
					"art. 4). Déjala sin marcar si la venta es exenta: la ley la grava pero la libera del impuesto, por ejemplo "
					"el alquiler de una vivienda o la matrícula de un colegio autorizado (art. 46). Si no sabes cuál es, "
					"consúltalo con tu contador.",
				},
			],
		),
		"Item": cadena(
			"Item",
			[
				_link(
					"dte_tipo_item",
					"Tipo de ítem",
					"Tipo de item MH",
					description="Bien, servicio o ambos, como lo pide el MH. Se propone según si el artículo maneja inventario.",
				),
			],
		),
		"UOM": cadena(
			"UOM",
			[
				_link(
					"dte_unidad_medida",
					"Unidad de medida del MH",
					"Unidad de medida MH",
					description="La unidad del MH que equivale a esta. Se usa al emitir el DTE.",
				),
			],
		),
		"Mode of Payment": cadena(
			"Mode of Payment",
			[
				_link(
					"dte_forma_pago",
					"Forma de pago del MH",
					"Forma de pago MH",
					description="La forma de pago del MH que equivale a este modo de pago.",
				),
			],
		),
		"Account": cadena(
			"Account",
			[
				{
					**_link("dte_tributo", "Tributo del MH", "Tributo MH"),
					"depends_on": "eval:doc.account_type=='Tax'",
					"description": "El tributo del MH que se registra en esta cuenta. Por ejemplo, la cuenta de IVA débito "
					"fiscal corresponde a 20.",
				},
			],
		),
	}


def campos_de_documento(dt):
	"""Sección del documento de origen. Se muestra solo si el emisor activo emite desde ese documento."""
	campos = [
		_link("dte_tipo_dte", "Tipo de DTE", "Tipo de documento MH"),
		_link(
			"dte_establecimiento",
			"Establecimiento",
			"Establecimiento DTE",
			link_filters=json.dumps([["Establecimiento DTE", "activo", "=", 1]]),
			description="Desde dónde se emite. Aparece en el número de control.",
		),
		{"fieldname": "dte_columna", "fieldtype": "Column Break"},
		_link(
			"dte_punto_venta",
			"Punto de venta",
			"Punto de Venta DTE",
			link_filters=json.dumps([["Punto de Venta DTE", "activo", "=", 1]]),
			description="La caja o canal que emite.",
		),
		_link(
			"dte_condicion_operacion",
			"Condición de la operación",
			"Condicion de la operacion MH",
			description="Contado si se paga al emitir; a crédito si se paga después.",
		),
	]
	campos += [
		{"fieldname": "dte_columna_estado", "fieldtype": "Column Break"},
		{"fieldname": "dte", "fieldtype": "Link", "label": "DTE", "options": "DTE", "read_only": 1},
		{
			"fieldname": "dte_estado",
			"fieldtype": "Data",
			"label": "Estado del DTE",
			"read_only": 1,
			"in_list_view": 1,
			"in_standard_filter": 1,
		},
		{"fieldname": "dte_situacion", "fieldtype": "Small Text", "label": "Situación", "read_only": 1},
		{
			"fieldname": "dte_numero_control",
			"fieldtype": "Data",
			"label": "Número de control",
			"read_only": 1,
		},
		{
			"fieldname": "dte_codigo_generacion",
			"fieldtype": "Data",
			"label": "Código de generación",
			"read_only": 1,
		},
	]
	return {
		dt: cadena(
			dt,
			[
				{**c, "no_copy": 1}
				for c in [
					*campos,
					{
						# Texto y no enlace: un enlace desde una factura validada impediría cancelar la reemplazada.
						"fieldname": "dte_reemplaza_a",
						"fieldtype": "Data",
						"label": "Reemplaza a",
						"read_only": 1,
						"description": "La factura cuyo DTE se invalida y que esta factura reemplaza.",
					},
					{
						"fieldname": "dte_entrega_pendiente",
						"fieldtype": "Check",
						"label": "El inventario sale al cancelar la factura que reemplaza",
						"read_only": 1,
						"depends_on": "dte_entrega_pendiente",
						"description": "Los bienes ya salieron con la factura que esta reemplaza. Al cancelarla, el conector crea la "
						"entrega de esta.",
					},
					{
						"fieldname": "dte_corrige_a",
						"fieldtype": "Link",
						"label": "Corrige a",
						"options": dt,
						"read_only": 1,
						"depends_on": "dte_corrige_a",
						"description": "La venta de una caja ya cerrada que el MH no aceptó y que esta venta corrige.",
					},
					{
						"fieldname": "dte_correccion_no_aceptada",
						"fieldtype": "Check",
						"label": "Corrección de una venta que el MH no aceptó",
						"read_only": 1,
						"depends_on": "dte_correccion_no_aceptada",
						"description": "Devolución que solo deshace la venta en ERPNext: no se envía al MH, que nunca aceptó esa "
						"venta.",
					},
				]
			],
			depends_on="eval:doc.__dte_aplica || doc.dte || doc.dte_correccion_no_aceptada",
			# Abierta mientras falte un valor; plegada cuando están los cuatro.
			collapsible_depends_on="eval:!(doc.dte_tipo_dte && doc.dte_establecimiento && doc.dte_punto_venta "
			"&& doc.dte_condicion_operacion)",
		)
	}


def campos_del_reemplazo():
	"""Lo que la factura de reemplazo de una invalidación guarda hasta que se cancela la que reemplaza, y lo que muestran
	su entrega y el cierre de su caja. Solo se ven cuando tienen valor."""

	def campo(fieldname, label, fieldtype="Data", **kw):
		return {
			"fieldname": fieldname,
			"fieldtype": fieldtype,
			"label": label,
			"read_only": 1,
			"no_copy": 1,
			"depends_on": fieldname,
			**kw,
		}

	de_la_linea = [
		campo("dte_orden_original", "Orden de venta original", "Link", options="Sales Order"),
		campo("dte_fila_orden_original", "Fila de la orden original"),
		campo("dte_entrega_original", "Entrega original", "Link", options="Delivery Note"),
		campo("dte_fila_entrega_original", "Fila de la entrega original"),
	]
	return {
		**{f"{dt} Item": de_la_linea for dt in ("Sales Invoice", "POS Invoice")},
		"Delivery Note": [
			campo(
				"dte_entrega_de_reemplazo_de",
				"Entrega de reemplazo de",
				"Link",
				options="Sales Invoice",
				description="Repite la salida de inventario de la factura que esta reemplazó. Los bienes ya habían salido: no "
				"lleva nota de remisión.",
			)
		],
		"POS Closing Entry": [
			campo("dte_fuera_del_cierre", "Ventas fuera de este cierre", "Small Text", insert_after="user")
		],
	}


def after_install():
	if not frappe.db.exists("Role", ROL):
		frappe.get_doc({"doctype": "Role", "role_name": ROL, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	after_migrate()


def after_migrate():
	sincronizar()
	create_custom_fields(campos_de_erpnext())
	for dt in DOCTYPES_DE_ORIGEN:
		create_custom_fields(campos_de_documento(dt))
	create_custom_fields(campos_del_reemplazo())
	anotar_version()


def anotar_version():
	"""«Instalación del conector» en la bitácora, con la versión anterior y la nueva. Hace commit."""
	anterior = frappe.db.get_default("erpnext_dte_sv_version")
	if anterior != __version__:
		bitacora.instalacion(anterior, __version__)
		frappe.db.set_default("erpnext_dte_sv_version", __version__)
		frappe.db.commit()


def _campos_de_la_app():
	todos = {
		**campos_de_erpnext(),
		**{dt: c for d in DOCTYPES_DE_ORIGEN for dt, c in campos_de_documento(d).items()},
		**campos_del_reemplazo(),
	}
	return [f"{dt}-{c['fieldname']}" for dt, campos in todos.items() for c in campos]


def before_uninstall():
	print("Se borran los campos que la app agregó a ERPNext. Los datos guardados en esos campos se pierden.")
	for nombre in _campos_de_la_app():
		frappe.delete_doc("Custom Field", nombre, ignore_permissions=True, ignore_missing=True)
