"""Los campos que la app agrega a los registros y los documentos de ERPNext, fuera de la sección del documento de origen."""

import json

import frappe

from erpnext_dte_sv.reglas import carga
from erpnext_dte_sv.reglas.agentes import CUENTA_BANCARIA, LIBRES, MARCA, MARCADOS, SIN_REVISAR
from erpnext_dte_sv.reglas.configuracion import DEL_CONECTOR, SUJETO_EXCLUIDO, campo_antes_de_la_seccion
from erpnext_dte_sv.reglas.cre import DOCUMENTOS
from erpnext_dte_sv.reglas.fex import ACTIVIDAD_MAXIMA, CONCEPTOS
from erpnext_dte_sv.reglas.renta import TIPOS_DEL_ARTICULO
from erpnext_dte_sv.reglas.renta_compra import AQUI, LUGARES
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
# Las marcas __dte_ las pone el formulario con lo que dice el servidor (renta_configuracion.situacion).
CON_MOTIVO = (
	"eval:doc.__dte_ofrece_paraiso && (doc.dte_paraiso_fiscal || 0) != (doc.dte_paraiso_propuesto || 0)"
)
CON_CERTIFICADO = "eval:doc.__dte_convenio && doc.dte_aplica_convenio"
RENTA_DEL_PROVEEDOR = [
	{
		"fieldname": "dte_paraiso_fiscal",
		"fieldtype": "Check",
		"label": "Es de un paraíso fiscal",
		"default": "0",
		"depends_on": "eval:doc.__dte_ofrece_paraiso",
		"description": "Al marcarla se le retiene 25 % (Código Tributario, art. 158-A). Márquela también si se constituyó en un paraíso fiscal "
		"aunque su oficina esté en otro lugar, si tiene un régimen especial (un holding, un trust o una IBC) o si cobra a través de "
		"alguien de un paraíso fiscal. Suele estar en el contrato o en los términos de servicio",
	},
	{
		"fieldname": "dte_motivo_paraiso",
		"fieldtype": "Data",
		"label": "Motivo del cambio",
		"depends_on": CON_MOTIVO,
		"mandatory_depends_on": CON_MOTIVO,
		"description": "Por qué la respuesta es distinta de la que da la lista del MH. Por ejemplo: Constituida en Delaware.",
	},
	{
		"fieldname": "dte_paraiso_propuesto",
		"fieldtype": "Check",
		"label": "Paraíso fiscal según la lista del MH",
		"default": "0",
		"hidden": 1,
		"read_only": 1,
		"no_copy": 1,
	},
	{
		"fieldname": "dte_razon_paraiso",
		"fieldtype": "Data",
		"label": "Razón según la lista del MH",
		"length": 255,
		"hidden": 1,
		"read_only": 1,
		"no_copy": 1,
	},
	{
		# El formulario pone el nombre del país en el título.
		"fieldname": "dte_aplica_convenio",
		"fieldtype": "Check",
		"label": "Aplicar el convenio con su país",
		"default": "0",
		"no_copy": 1,
		"depends_on": "eval:doc.__dte_convenio",
		"description": "Márquela cuando tenga su certificado de residencia fiscal. No la marque si cobra a través de una oficina o "
		"sucursal en El Salvador, o por cuenta de otra empresa.",
	},
	{
		"fieldname": "dte_certificado_residencia",
		"fieldtype": "Attach",
		"label": "Certificado de residencia fiscal",
		"no_copy": 1,
		"depends_on": CON_CERTIFICADO,
		"mandatory_depends_on": CON_CERTIFICADO,
		"description": "El que emite la autoridad de su país; en España, la Agencia Tributaria.",
	},
	{
		"fieldname": "dte_certificado_emision",
		"fieldtype": "Date",
		"label": "Fecha de emisión del certificado",
		"no_copy": 1,
		"depends_on": CON_CERTIFICADO,
		"mandatory_depends_on": CON_CERTIFICADO,
	},
	{
		"fieldname": "dte_certificado_hasta",
		"fieldtype": "Date",
		"label": "Certificado válido hasta",
		"no_copy": 1,
		"depends_on": CON_CERTIFICADO,
		"description": "Se propone un año después de la emisión. Si el certificado trae un vencimiento o cubre un solo año fiscal, "
		"escriba esa fecha.",
	},
	{
		"fieldname": "dte_grupo_renta",
		"fieldtype": "Link",
		"label": "Grupo de renta",
		"options": "Tax Withholding Group",
		"read_only": 1,
		"no_copy": 1,
		"depends_on": "eval:doc.__dte_calcula_renta",
		"description": "Lo calcula el conector al guardar. De él y del tipo de renta del artículo sale la tasa.",
	},
	{
		"fieldname": "dte_asume_renta",
		"fieldtype": "Check",
		"label": "La empresa asume la renta",
		"default": "0",
		"depends_on": "eval:doc.__dte_calcula_renta",
		"description": "Márquela si el proveedor cobra el monto completo y no acepta el descuento, como muchos servicios del exterior que se "
		"pagan con tarjeta. La renta se registra como un gasto de la empresa. Se puede cambiar en cada compra.",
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
		"Supplier": cadena(
			"Supplier", [*_identificacion("proveedor"), *CAMPOS_DEL_PROVEEDOR, *RENTA_DEL_PROVEEDOR]
		),
		"Address": [
			# Junto a la ciudad, y en la creación rápida. Sin él se puede guardar una dirección que ya existía.
			{
				**enlace("dte_distrito", "Distrito", "Distrito MH"),
				"link_filters": vigentes("Distrito MH", ["Distrito MH", "codigo", "!=", "00"]),
				"insert_after": "address_line2",
				"depends_on": sv,
				"mandatory_depends_on": f"{sv} && doc.__islocal",
				"allow_in_quick_entry": 1,
				"placeholder": "Ej.: Apaneca",
				"description": "",
			},
			# Salen del distrito, en el lugar de «County» y «State/Province».
			*(
				{
					**enlace(campo, etiqueta, f"{etiqueta} MH"),
					"insert_after": despues_de,
					"depends_on": f"{sv} && doc.{campo}",
					"read_only": 1,
					"description": "",
				}
				for campo, etiqueta, despues_de in (
					("dte_municipio", "Municipio", "county"),
					("dte_departamento", "Departamento", "state"),
				)
			),
		],
		"Item Tax Template": cadena(
			"Item Tax Template",
			[
				{
					"fieldname": "dte_no_sujeta",
					"fieldtype": "Check",
					"label": "Venta no sujeta",
					"in_list_view": 1,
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
				{
					"fieldname": "dte_tipo_renta",
					"fieldtype": "Select",
					"label": "Tipo de renta",
					"options": "\n".join(("", *TIPOS_DEL_ARTICULO)),
					"description": "Con esto se calcula cuánta renta se retiene al comprarlo o al venderlo. Elija Licencias si se paga por "
					"usar un programa, una marca o una obra. Elija Servicios si se paga por un trabajo. Déjelo vacío si es un bien.",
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
					in_list_view=1,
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
					in_list_view=1,
				),
			],
		),
		"Account": cadena(
			"Account",
			[
				{
					**enlace("dte_tributo", "Tributo del MH", "Tributo MH"),
					"in_list_view": 1,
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
				{
					"fieldname": "dte_cargo_sin_impuesto",
					"fieldtype": "Check",
					"label": "Cargo sin impuesto",
					"depends_on": "eval:!doc.is_group && !doc.dte_tributo",
					"description": "Lo que se cobra en esta cuenta va en el DTE sin IVA, aparte de los artículos. Por ejemplo, la "
					"indemnización por un daño.",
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


def campos_del_agente():
	"""La marca del borrador que hizo o cambió un agente de IA, que los documentos del conector ya traen, y la del cliente, proveedor o
	artículo que creó y nadie ha revisado."""
	marcas = {
		**dict.fromkeys(sorted(MARCADOS - set(DEL_CONECTOR)), (MARCA, "Hecho por un agente")),
		**dict.fromkeys(LIBRES, (SIN_REVISAR, "Sin revisar")),
	}
	return {
		dt: [
			{
				"fieldname": campo,
				"fieldtype": "Check",
				"label": rotulo,
				"read_only": 1,
				"no_copy": 1,
				"in_standard_filter": 1,
				"depends_on": campo,
				"insert_after": "account_name" if dt == CUENTA_BANCARIA else "naming_series",
			}
		]
		for dt, (campo, rotulo) in marcas.items()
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
			},
			{
				"fieldname": "dte_documento_recibido",
				"fieldtype": "Link",
				"label": "Documento recibido",
				"options": "Documento Recibido",
				"insert_after": "dte_documento_proveedor",
				"read_only": 1,
				"no_copy": 1,
				"allow_on_submit": 1,
				"ignore_user_permissions": 1,
				"in_standard_filter": 1,
				"depends_on": "dte_documento_recibido",
			},
		]
	}


def _lugar_del_servicio(**kw):
	return {
		"fieldname": "dte_lugar_servicio",
		"fieldtype": "Select",
		"label": "¿Dónde se prestó el servicio?",
		"options": "\n".join(("", *LUGARES)),
		"description": f"Con convenio, un servicio prestado desde el exterior no lleva renta. Déjelo en «{AQUI}» si alguien vino al país a "
		"prestarlo.",
		**kw,
	}


def _motivo_de_la_renta(**kw):
	return {
		"fieldname": "dte_motivo_renta",
		"fieldtype": "Data",
		"label": "Motivo de la renta",
		"length": 255,
		"read_only": 1,
		"depends_on": "dte_motivo_renta",
		**kw,
	}


def _constancia_ya_entregada(**kw):
	return {
		"fieldname": "dte_constancia_entregada",
		"fieldtype": "Data",
		"label": "Constancia de renta que ya tiene el proveedor",
		"placeholder": "RENTA-2027-00012",
		"length": 30,
		"no_copy": 1,
		"depends_on": "eval:doc.dte_constancia_entregada || (doc.__dte_constancia_entregada && !doc.is_return)",
		**kw,
	}


def campos_de_la_renta():
	"""Los de la retención de renta en la compra y en el anticipo. La marca __dte_calcula_renta la pone el formulario con lo que dice el
	servidor (eventos.valores_propuestos y renta_compra.del_pago); __dte_pregunta_lugar, solo el pago."""
	oculto = {"hidden": 1, "read_only": 1}
	return {
		"Purchase Invoice": [
			{
				"fieldname": "dte_asume_renta",
				"fieldtype": "Check",
				"label": "La empresa asume la renta",
				"default": "0",
				"insert_after": "apply_tds",
				"depends_on": f"eval:doc.__dte_calcula_renta && doc.dte_tipo_dte != '{SUJETO_EXCLUIDO}'",
				"description": "El proveedor cobra completo y la renta es un gasto de la empresa.",
			},
			{
				"fieldname": "dte_asume_de",
				"fieldtype": "Data",
				"label": "Proveedor del que se tomó",
				"insert_after": "dte_asume_renta",
				**oculto,
			},
			_constancia_ya_entregada(insert_after="dte_asume_de"),
		],
		"Purchase Invoice Item": [
			_lugar_del_servicio(insert_after="tax_withholding_category", depends_on="dte_pregunta_lugar"),
			_motivo_de_la_renta(insert_after="dte_lugar_servicio"),
			{
				"fieldname": "dte_pregunta_lugar",
				"fieldtype": "Check",
				"label": "Pregunta dónde se prestó",
				"default": "0",
				"insert_after": "dte_motivo_renta",
				**oculto,
			},
			{
				"fieldname": "dte_renta_propuesta",
				"fieldtype": "Data",
				"label": "Retención propuesta",
				"insert_after": "dte_pregunta_lugar",
				**oculto,
			},
		],
		"Purchase Taxes and Charges": [
			{  # se copia a la devolución, para que el conector encuentre ahí su fila
				"fieldname": "dte_renta_asumida",
				"fieldtype": "Check",
				"label": "Renta que asume la empresa",
				"default": "0",
				"insert_after": "description",
				**oculto,
			},
		],
		"Payment Entry": [
			{
				"fieldname": "dte_tipo_renta",
				"fieldtype": "Select",
				"label": "Tipo de renta",
				"options": "\n".join(("", *TIPOS_DEL_ARTICULO)),
				"insert_after": "party_name",
				"depends_on": "eval:doc.__dte_calcula_renta || doc.dte_tipo_renta",
				"description": "Qué se paga por adelantado: la renta se retiene al pagar el anticipo. No hace falta si el pago es de una factura "
				"ya registrada.",
			},
			_lugar_del_servicio(
				insert_after="dte_tipo_renta",
				depends_on="eval:doc.__dte_pregunta_lugar || doc.dte_lugar_servicio",
			),
			_motivo_de_la_renta(insert_after="dte_lugar_servicio"),
			_constancia_ya_entregada(insert_after="dte_motivo_renta"),
			{
				"fieldname": "dte_seccion_renta_clientes",
				"fieldtype": "Section Break",
				"label": "Renta retenida por el cliente",
				"insert_after": "total_taxes_and_charges",
				"depends_on": "eval:doc.__dte_renta_de_clientes || (doc.dte_renta_de_clientes || []).length",
				"description": "Lo que el cliente descontó del pago como retención de renta. Con cada fila el conector agrega la deducción y "
				"la factura queda pagada completa.",
			},
			{
				"fieldname": "dte_renta_de_clientes",
				"fieldtype": "Table",
				"label": "Retenciones del cliente",
				"options": "Renta retenida por cliente",
				"insert_after": "dte_seccion_renta_clientes",
				"no_copy": 1,
				"allow_on_submit": 1,  # la constancia suele llegar después del pago
			},
		],
	}


def campos_de_la_carga():
	"""La marca del Data Import que creó «Subir Excel», con lo que dijo su última revisión, y de qué carga es cada documento."""
	fijo = {"read_only": 1, "no_copy": 1}
	de_que_carga = {
		**fijo,
		"fieldname": carga.CAMPO,
		"fieldtype": "Link",
		"label": "Carga de recuperación",
		"options": carga.IMPORTACION,
		"in_standard_filter": 1,
		"depends_on": carga.CAMPO,
		"insert_after": "naming_series",
	}
	return {
		carga.IMPORTACION: [
			{
				**fijo,
				"fieldname": carga.CAMPO,
				"fieldtype": "Check",
				"label": "Carga de recuperación",
				"in_standard_filter": 1,
				"depends_on": carga.CAMPO,
				"insert_after": "import_type",
			},
			{
				**fijo,
				"fieldname": carga.REVISION,
				"fieldtype": "Long Text",
				"label": "Última revisión",
				"hidden": 1,
				"insert_after": carga.CAMPO,
			},
		],
		carga.VENTA: [de_que_carga],
		carga.PAGO: [de_que_carga],
		carga.COMPRA: [
			de_que_carga,
			{
				"fieldname": carga.CAMPO_RECUPERADA,
				"fieldtype": "Select",
				"label": carga.RECUPERADA,
				"options": f"\n{carga.R}",
				"hidden": 1,  # solo existe para que Data Import lea esa columna del Excel
				"no_copy": 1,
				"print_hide": 1,
				"insert_after": carga.CAMPO,
			},
		],
	}
