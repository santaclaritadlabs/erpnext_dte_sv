"""Los campos que la app agrega a los registros y los documentos de ERPNext, fuera de la sección del documento de origen."""

import json

import frappe

from erpnext_dte_sv.reglas.configuracion import campo_antes_de_la_seccion
from erpnext_dte_sv.reglas.cre import DOCUMENTOS
from erpnext_dte_sv.reglas.fex import ACTIVIDAD_MAXIMA, CONCEPTOS
from erpnext_dte_sv.reglas.tercero import CASILLA
from erpnext_dte_sv.reglas.traslados import DEL_ALMACEN

SECCION = "Facturación electrónica (MH)"


def vigentes(doctype, *extra):
	return json.dumps([[doctype, "vigente", "=", 1], *extra])


def _final_de_la_primera_pestana(dt):
	# Los de la app son «dte», el enlace al DTE, y los que empiezan con «dte_»: la sección nunca va detrás de uno suyo.
	campos = [
		(d.fieldname, d.fieldtype) for d in frappe.get_meta(dt).fields if d.fieldname.split("_")[0] != "dte"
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


def enlace(fieldname, label, catalogo, **kw):
	return {
		"fieldname": fieldname,
		"fieldtype": "Link",
		"label": label,
		"options": catalogo,
		"link_filters": vigentes(catalogo),
		**kw,
	}


def campo_mandante(label, description, **kw):
	return {
		"fieldname": "dte_mandante",
		"fieldtype": "Link",
		"label": label,
		"options": "Customer",
		"link_filters": json.dumps([["Customer", "dte_es_mandante", "=", 1]]),
		"ignore_user_permissions": 1,
		"description": description,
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


def _identificacion(quien):
	"""El tipo de documento, el NRC y la actividad económica de un cliente o de un proveedor."""
	return [
		enlace(
			"dte_tipo_documento_identificacion",
			"Tipo de documento de identificación",
			"Tipo de documento de identificacion MH",
			description=f"El número va en el campo de identificación fiscal («ID Fiscal») del {quien}.",
		),
		NRC,
		enlace(
			"dte_actividad_economica",
			"Actividad económica",
			"Actividad economica MH",
			description=f"La que aparece en la tarjeta de IVA del {quien}.",
		),
	]


CAMPOS_DEL_PROVEEDOR = [
	{
		"fieldname": "dte_domiciliado",
		"fieldtype": "Check",
		"label": "Domiciliado en El Salvador para impuestos",
		"default": "1",
		"description": "Márquela si el proveedor vive en El Salvador más de 200 días seguidos en el año o tiene aquí su "
		"negocio principal (Código Tributario, art. 53). La nacionalidad no cuenta.",
	},
	{
		"fieldname": "dte_sujeto_excluido",
		"fieldtype": "Check",
		"label": "Sujeto excluido del IVA",
		"default": "0",
		"depends_on": "eval:doc.dte_domiciliado",
		"description": "Márquela si este proveedor no está inscrito en IVA. Sus compras dan una factura de sujeto "
		"excluido.",
	},
	{
		"fieldname": "dte_gran_contribuyente",
		"fieldtype": "Check",
		"label": "Gran contribuyente",
		"default": "0",
		"description": "Márquela si el MH clasificó a este proveedor como gran contribuyente. A un gran contribuyente solo "
		"le retiene una empresa que el MH designó agente de retención.",
	},
]


def campos_de_erpnext():
	"""Campos que la app agrega a los registros maestros de ERPNext. Ninguno es obligatorio al guardar."""
	sv = "eval:doc.country=='El Salvador'"
	return {
		"Company": cadena(
			"Company",
			[
				NRC,
				enlace(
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
				*_identificacion("cliente"),
				{
					# La marca __dte_pide_actividad la pone el formulario con lo que dice el servidor.
					"fieldname": "dte_actividad_texto",
					"fieldtype": "Data",
					"label": "Actividad del cliente (texto)",
					"length": ACTIVIDAD_MAXIMA,
					"depends_on": "eval:doc.__dte_pide_actividad",
					"description": "A qué se dedica el cliente, en pocas palabras. El MH lo pide en la factura de exportación.",
				},
				enlace(
					"dte_tipo_dte_habitual",
					"Tipo de DTE habitual",
					"Tipo de documento MH",
					description="El documento que se propone al facturarle. Déjalo vacío para factura; elige crédito "
					"fiscal si este cliente siempre lo pide.",
				),
				{
					"fieldname": "dte_gran_contribuyente",
					"fieldtype": "Check",
					"label": "Gran contribuyente",
					"default": "0",
					"description": "Márquela si el MH clasificó a este cliente como gran contribuyente. El conector calcula "
					"con esto la retención y la percepción del 1 %.",
				},
				{
					"fieldname": "dte_agente_designado",
					"fieldtype": "Check",
					"label": "Agente de retención designado por el MH",
					"default": "0",
					"description": "Márquela si el MH designó a este cliente para retener el 1 % de IVA a todos sus "
					"proveedores, como una alcaldía, un ministerio o una institución autónoma. No hace falta si ya marcó "
					"«Gran contribuyente» y no tiene esa designación.",
				},
				{
					# La marca __dte_ofrece_mandante la pone el formulario con lo que dice el servidor.
					"fieldname": "dte_es_mandante",
					"fieldtype": "Check",
					"label": CASILLA,
					"default": "0",
					"depends_on": "eval:doc.__dte_ofrece_mandante",
					"description": "Márquela si la empresa vende bienes o servicios de este cliente por su encargo. Sus ventas "
					"llevan su nombre y a fin de mes se le emite un comprobante de liquidación.",
				},
			],
		),
		"Supplier": cadena("Supplier", [*_identificacion("proveedor"), *CAMPOS_DEL_PROVEEDOR]),
		"Address": cadena(
			"Address",
			[
				{**enlace("dte_departamento", "Departamento", "Departamento MH"), "depends_on": sv},
				{
					**enlace("dte_municipio", "Municipio", "Municipio MH"),
					"depends_on": sv,
					"description": "Uno de los 44 municipios vigentes desde 2024, por ejemplo San Salvador Centro.",
				},
				{
					**enlace("dte_distrito", "Distrito", "Distrito MH"),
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
				enlace(
					"dte_tipo_item",
					"Tipo de ítem",
					"Tipo de item MH",
					description="Bien, servicio o ambos, como lo pide el MH. Se propone según si el artículo maneja inventario.",
				),
				{
					"fieldname": "dte_retencion_no_inscritos",
					"fieldtype": "Check",
					"label": "Retención de IVA del 13 % a no inscritos (art. 162 inciso 7)",
					"default": "0",
					"description": "Márquela si comprar este artículo a una persona natural no inscrita en el IVA obliga a "
					"retener el 13 %: arrendamiento, transporte de carga, intereses de préstamos, dietas, caña de azúcar, café o "
					"leche en estado natural, y carne en pie o en canal.",
				},
				campo_mandante(
					"Se vende por cuenta de",
					"Si este ítem, producto o servicio, es de un mandante, elíjalo. Las facturas con este ítem dirán que la "
					"venta es por su cuenta. Si lo vende también como propio, cree otro ítem.",
					depends_on="eval:doc.__dte_con_mandantes",
				),
			],
		),
		"UOM": cadena(
			"UOM",
			[
				enlace(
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
				enlace(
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
					**enlace("dte_tributo", "Tributo del MH", "Tributo MH"),
					"depends_on": "eval:doc.account_type=='Tax'",
					"description": "El tributo del MH que se registra en esta cuenta. Por ejemplo, la cuenta de IVA débito "
					"fiscal corresponde a 20.",
				},
				{
					"fieldname": "dte_concepto_exportacion",
					"fieldtype": "Select",
					"label": "Concepto en la exportación",
					"options": "\n".join(("", *CONCEPTOS)),
					"depends_on": "eval:doc.__dte_exporta",
					"description": "Si esta cuenta registra el seguro o el flete que se cobra al cliente en una exportación.",
				},
			],
		),
		# La marca __dte_remision la pone el formulario con lo que dice el servidor.
		"Warehouse": cadena(
			"Warehouse",
			[
				{
					"fieldname": "dte_cliente",
					"fieldtype": "Link",
					"label": "Cliente en consignación o depósito",
					"options": "Customer",
					"description": "El cliente que tiene estos bienes en consignación o en depósito. Un envío a este almacén da una nota "
					"de remisión a su nombre.",
				},
				{
					"fieldname": "dte_titulo",
					"fieldtype": "Select",
					"label": "Título",
					"options": "\n".join(("", *DEL_ALMACEN)),
					"depends_on": "dte_cliente",
					"mandatory_depends_on": "dte_cliente",
					"description": "A qué título tiene el cliente los bienes: en consignación, para venderlos; en depósito, para guardarlos.",
				},
			],
			depends_on="eval:doc.__dte_remision",
			collapsible_depends_on="dte_cliente",
		),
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
			),
			campo(
				"dte_devolucion_de_correccion",
				"Devolución de «Corregir NRE»",
				"Check",
				description="Lo que la nota de remisión decía de más y no salió del almacén. No es una devolución del cliente.",
			),
		],
		"POS Closing Entry": [
			campo("dte_fuera_del_cierre", "Ventas fuera de este cierre", "Small Text", insert_after="user")
		],
	}


def campos_de_la_compra():
	"""El documento del proveedor, junto a su número y su fecha. La marca __dte_pide_documento la pone el formulario con lo que dice el
	servidor (eventos.valores_propuestos)."""
	return {
		"Purchase Invoice": [
			{
				"fieldname": "dte_documento_proveedor",
				"fieldtype": "Select",
				"label": "Documento del proveedor",
				"options": "\n".join(("", *DOCUMENTOS)),
				"insert_after": "supplier_invoice_details",
				"no_copy": 1,
				"depends_on": "eval:(doc.__dte_pide_documento && !doc.is_return) || doc.dte_documento_proveedor",
				"description": "El documento que le dio el proveedor. Pega en «Factura de proveedor No.» su código de generación (o su "
				"número, si es de papel).",
			}
		]
	}
