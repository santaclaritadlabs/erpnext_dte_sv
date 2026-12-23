"""Instalar, migrar y desinstalar: rol, catálogos y campos que la app agrega a ERPNext."""

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from erpnext_dte_sv import __version__, bitacora, datos
from erpnext_dte_sv.catalogos import sincronizar
from erpnext_dte_sv.reglas.configuracion import (
	CONTRAPARTE,
	DOCTYPES_DE_ERPNEXT,
	ENTREGAS,
	EXPORTACION,
	LIQUIDACION_A_MANDANTE,
	RETENCION,
	TRANSFERENCIA,
	VENTA,
	VENTAS,
	VENTAS_LOCALES,
	campo_antes_de_la_seccion,
	sale_de,
)
from erpnext_dte_sv.reglas.cre import DOCUMENTOS
from erpnext_dte_sv.reglas.fex import ACTIVIDAD_MAXIMA, CONCEPTOS
from erpnext_dte_sv.reglas.formatos import PERSONA_JURIDICA, PERSONA_NATURAL
from erpnext_dte_sv.reglas.nre import DE_LA_ENTREGA, PROPIEDAD
from erpnext_dte_sv.reglas.tercero import CASILLA
from erpnext_dte_sv.reglas.traslados import DEL_ALMACEN

ROL = "Administrador DTE"
SECCION = "Facturación electrónica (MH)"
TIPO_DE_PERSONA = {"Customer": "customer_type", "Supplier": "supplier_type"}

# Una compra no los lleva: el esquema de la factura de sujeto excluido no tiene «otrosDocumentos».
DOCUMENTOS_ASOCIADOS = [
	{
		"fieldname": "dte_seccion_asociados",
		"fieldtype": "Section Break",
		"label": "Documentos asociados del DTE",
		"collapsible": 1,
		"collapsible_depends_on": "eval:(doc.dte_documentos_asociados || []).length",
		"depends_on": f"eval:(doc.__dte_aplica || doc.dte) && [{', '.join(repr(t) for t in VENTAS)}].includes(doc.dte_tipo_dte)",
	},
	{
		"fieldname": "dte_documentos_asociados",
		"fieldtype": "Table",
		"label": "Documentos asociados",
		"options": "Documento Asociado DTE",
		"description": "Documentos que respaldan la venta y que el cliente verá en el DTE, como su orden de "
		"compra, un contrato o, en una exportación, un permiso o una licencia. Opcional.",
	},
]


def _vigentes(doctype, *extra):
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


def _link(fieldname, label, catalogo, **kw):
	return {
		"fieldname": fieldname,
		"fieldtype": "Link",
		"label": label,
		"options": catalogo,
		"link_filters": _vigentes(catalogo),
		**kw,
	}


def _mandante(label, description, **kw):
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
		_link(
			"dte_tipo_documento_identificacion",
			"Tipo de documento de identificación",
			"Tipo de documento de identificacion MH",
			description=f"El número va en el campo de identificación fiscal («ID Fiscal») del {quien}.",
		),
		NRC,
		_link(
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
				_link(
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
				{
					"fieldname": "dte_retencion_no_inscritos",
					"fieldtype": "Check",
					"label": "Retención de IVA del 13 % a no inscritos (art. 162 inciso 7)",
					"default": "0",
					"description": "Márquela si comprar este artículo a una persona natural no inscrita en el IVA obliga a "
					"retener el 13 %: arrendamiento, transporte de carga, intereses de préstamos, dietas, caña de azúcar, café o "
					"leche en estado natural, y carne en pie o en canal.",
				},
				_mandante(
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


def _campos_de_exportacion():
	"""Los de la factura de exportación (ESP-011). La marca __dte_aduana la pone el formulario con lo que dice el servidor
	(eventos.borrador); una factura validada los muestra si los tiene."""
	con_aduana = (
		f"doc.dte_tipo_dte == '{EXPORTACION}' && (doc.__dte_aduana === undefined ? doc.dte_recinto_fiscal : "
		"doc.__dte_aduana)"
	)
	return [
		{
			"fieldname": "dte_seccion_aduana",
			"fieldtype": "Section Break",
			"label": "Datos aduaneros del DTE",
			"depends_on": f"eval:{con_aduana}",
		},
		_link(
			"dte_recinto_fiscal",
			"Recinto fiscal",
			"Recinto fiscal MH",
			description="La aduana o zona franca por donde salen los bienes. Está en la declaración de mercancías.",
		),
		{"fieldname": "dte_columna_aduana", "fieldtype": "Column Break"},
		_link(
			"dte_regimen",
			"Régimen de exportación",
			"Regimen MH",
			description="El régimen aduanero de la salida, por ejemplo Exportación Definitiva, Régimen Común. Si no lo sabe, "
			"pregúntelo a su agente aduanal.",
		),
		{"fieldname": "dte_tipo_regimen", "fieldtype": "Data", "label": "Tipo de régimen", "read_only": 1},
		{
			"fieldname": "dte_seccion_transporte",
			"fieldtype": "Section Break",
			"label": "Detalles de transporte",
			"depends_on": f"eval:{con_aduana}",
		},
		{
			"fieldname": "dte_transportes",
			"fieldtype": "Table",
			"label": "Transportes para el MH",
			"options": "Transporte DTE",
			"description": "Un vehículo por fila, con su conductor. Opcional. Si el envío no tiene conductor, por ejemplo un "
			"envío marítimo o aéreo, deja la tabla vacía: el MH pide el conductor en todo transporte.",
		},
	]


def _campos_de_correccion(dt):
	"""Los del reemplazo de una venta y de «Corregir venta de caja cerrada» (ESP-009)."""
	return [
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


def _campo_de_la_liquidacion():
	"""La factura de la comisión que se le cobra a un mandante. ERPNext no tiene notas de comisión en POS Invoice."""
	tipos = f"[{', '.join(repr(t) for t in VENTAS_LOCALES)}].includes(doc.dte_tipo_dte)"
	return [
		{
			"fieldname": "dte_liquidacion",
			"fieldtype": "Link",
			"label": "Liquidación que se cobra",
			"options": LIQUIDACION_A_MANDANTE,
			"depends_on": f"eval:(doc.__dte_con_mandantes && {tipos}) || doc.dte_liquidacion",
			"description": "Si esta factura cobra la comisión de una liquidación, elíjala. Queda relacionada en el documento.",
		}
	]


def _campo_del_titulo():
	catalogo = "Titulo de remision MH"
	return _link(
		"dte_titulo_bienes",
		"Bienes remitidos a título de",
		catalogo,
		link_filters=_vigentes(catalogo, [catalogo, "name", "in", list(DE_LA_ENTREGA)]),
		default=PROPIEDAD,
		description="Propiedad si los bienes son de una venta, ya facturada o por facturar. Otros si se entregan por otra razón, por "
		"ejemplo una muestra o un préstamo.",
	)


def _campos_de_la_transferencia():
	"""El título y el cliente los pone el conector: los dicen los almacenes de las líneas."""
	return [
		_link(
			"dte_titulo_bienes",
			"Bienes remitidos a título de",
			"Titulo de remision MH",
			read_only=1,
			description="Traslado si los bienes van a otro establecimiento de la empresa. Si van al almacén de un cliente, el título de ese "
			"almacén.",
		),
		{
			"fieldname": "dte_cliente",
			"fieldtype": "Link",
			"label": "Cliente que recibe los bienes",
			"options": "Customer",
			"read_only": 1,
			"depends_on": "dte_cliente",
			"description": "El del almacén de destino.",
		},
	]


def _ultimo_campo(dt):
	"""Con lo que termina la primera parte de la sección: el título de los bienes o la condición de la operación."""
	if dt == TRANSFERENCIA:
		return _campos_de_la_transferencia()
	if dt in ENTREGAS:
		return [_campo_del_titulo()]
	return [
		_link(
			"dte_condicion_operacion",
			"Condición de la operación",
			"Condicion de la operacion MH",
			description="Contado si se paga al emitir; a crédito si se paga después.",
			depends_on=f"eval:doc.dte_tipo_dte!='{RETENCION}'",  # un comprobante de retención no la lleva
		)
	]


def _campos_de_la_factura(dt):
	"""Los de una venta o una compra, que una entrega no lleva: su reemplazo, el mandante, los asociados y sus notas."""
	es_compra = CONTRAPARTE[dt] == "supplier"
	return [
		{
			# Texto y no enlace: un enlace desde una factura validada impediría cancelar la reemplazada.
			"fieldname": "dte_reemplaza_a",
			"fieldtype": "Data",
			"label": "Reemplaza a",
			"read_only": 1,
			"description": "La factura cuyo DTE se invalida y que esta factura reemplaza.",
		},
		*(_campo_de_la_liquidacion() if dt == "Sales Invoice" else ()),
		_mandante(
			"Venta por cuenta de",
			"El mandante de los ítems de esta factura. Se cambia en la ficha de cada ítem, no aquí. Una factura no "
			"puede mezclar ventas propias y ventas de un mandante.",
			read_only=1,
			depends_on="eval:doc.__dte_con_mandantes || doc.dte_mandante",
		),
		{
			"fieldname": "dte_nota",
			"fieldtype": "Small Text",
			"label": "Aviso",
			"read_only": 1,
			"depends_on": "eval:doc.dte_nota",
		},
		*(_campos_de_exportacion() if sale_de(EXPORTACION, dt, VENTA) else ()),
		*([] if es_compra else DOCUMENTOS_ASOCIADOS),
		# La marca __dte_notas la pone el formulario con lo que dice el servidor (notas.de_la_factura).
		{
			"fieldname": "dte_seccion_notas",
			"fieldtype": "Section Break",
			"label": "Notas sobre este crédito fiscal",
			"depends_on": "eval:doc.__dte_notas",
		},
		{"fieldname": "dte_notas", "fieldtype": "HTML", "label": "Notas"},
		{
			"fieldname": "dte_valor_ajustado",
			"fieldtype": "Currency",
			"label": "Valor ajustado (MH)",
			"options": "Company:company:default_currency",
			"read_only": 1,
			"allow_on_submit": 1,
			"in_standard_filter": 1,
			"depends_on": "eval:doc.__dte_valor_ajustado",
			"description": "Total de la operación del crédito fiscal o la factura, menos las notas de crédito y los "
			"retornos, más las notas de débito, sin contar los invalidados ni los rechazados. Es el valor de hoy, aunque una "
			"nota o un retorno sea de otro mes.",
		},
		*([] if es_compra else _campos_de_correccion(dt)),
	]


def campos_de_documento(dt):
	"""Sección del documento de origen. Se muestra solo si el emisor activo emite desde ese documento."""
	es_entrega = dt in ENTREGAS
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
		*_ultimo_campo(dt),
	]
	campos += [
		{
			"fieldname": "dte_lista",
			"fieldtype": "HTML",
			"depends_on": "eval:doc.__dte_varios",
		},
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
	if not es_entrega:
		campos += _campos_de_la_factura(dt)
	ultimo = "dte_titulo_bienes" if es_entrega else "dte_condicion_operacion"
	return {
		dt: cadena(
			dt,
			[{**c, "no_copy": 1} for c in campos],
			depends_on="eval:doc.__dte_aplica || doc.dte || doc.dte_correccion_no_aceptada",
			# Abierta mientras falte un valor o haya un aviso; plegada cuando están los cuatro.
			collapsible_depends_on="eval:doc.dte_nota || !(doc.dte_tipo_dte && doc.dte_establecimiento && doc.dte_punto_venta "
			f"&& doc.{ultimo})",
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


def after_install():
	if not frappe.db.exists("Role", ROL):
		frappe.get_doc({"doctype": "Role", "role_name": ROL, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	after_migrate()


def after_migrate():
	sincronizar()
	con_domicilio = frappe.db.has_column("Supplier", "dte_domiciliado")
	create_custom_fields(campos_de_erpnext())
	if not con_domicilio:
		domicilio_de_los_proveedores()
	for dt in DOCTYPES_DE_ERPNEXT:
		create_custom_fields(campos_de_documento(dt))
	create_custom_fields(campos_de_la_compra())
	tipos_de_persona()
	create_custom_fields(campos_del_reemplazo())
	anotar_version()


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
		campos_del_reemplazo(),
		*map(campos_de_documento, DOCTYPES_DE_ERPNEXT),
	)
	return [f"{dt}-{c['fieldname']}" for grupo in grupos for dt, campos in grupo.items() for c in campos]


def before_uninstall():
	print("Se borran los campos que la app agregó a ERPNext. Los datos guardados en esos campos se pierden.")
	for nombre in _campos_de_la_app():
		frappe.delete_doc("Custom Field", nombre, ignore_permissions=True, ignore_missing=True)
	for dt, campo in TIPO_DE_PERSONA.items():
		frappe.db.delete("Property Setter", {"doc_type": dt, "field_name": campo, "property": "options"})
