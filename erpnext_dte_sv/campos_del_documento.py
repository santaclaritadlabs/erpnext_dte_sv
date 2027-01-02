"""La sección «Facturación electrónica (MH)» de cada documento de ERPNext que da un DTE."""

import json

from erpnext_dte_sv.campos import cadena, campo_mandante, enlace, vigentes
from erpnext_dte_sv.reglas.cargos import LLEVAN_CARGOS, PROPINA
from erpnext_dte_sv.reglas.configuracion import (
	CONTRAPARTE,
	ENTREGAS,
	EXPORTACION,
	FACTURA,
	LIQUIDACION_A_MANDANTE,
	RETENCION,
	TRANSFERENCIA,
	VENTA,
	VENTAS,
	VENTAS_LOCALES,
	sale_de,
)
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA, OPERACIONES, VENTA_NORMAL
from erpnext_dte_sv.reglas.factura import SALDO_INICIAL
from erpnext_dte_sv.reglas.nre import DE_LA_ENTREGA, PROPIEDAD

ES_LIQUIDADA = f"doc.dte_operacion == '{LIQUIDADA}'"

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
		enlace(
			"dte_recinto_fiscal",
			"Recinto fiscal",
			"Recinto fiscal MH",
			description="La aduana o zona franca por donde salen los bienes. Está en la declaración de mercancías.",
		),
		{"fieldname": "dte_columna_aduana", "fieldtype": "Column Break"},
		enlace(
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
	return enlace(
		"dte_titulo_bienes",
		"Bienes remitidos a título de",
		catalogo,
		link_filters=vigentes(catalogo, [catalogo, "name", "in", list(DE_LA_ENTREGA)]),
		default=PROPIEDAD,
		description="Propiedad si los bienes son de una venta, ya facturada o por facturar. Otros si se entregan por otra razón, por "
		"ejemplo una muestra o un préstamo.",
	)


def _campos_de_la_transferencia():
	"""El título y el cliente los pone el conector: los dicen los almacenes de las líneas."""
	return [
		enlace(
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
		enlace(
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
		campo_mandante(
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


def _campos_de_la_operacion():
	"""La venta que el consignatario ya liquidó no da un DTE. La marca __dte_en_consignacion la pone el formulario con lo que dice el
	servidor (consignacion.almacenes)."""
	return [
		{
			"fieldname": "dte_operacion",
			"fieldtype": "Select",
			"label": "Operación",
			"options": "\n".join(OPERACIONES),
			"default": VENTA_NORMAL,
			"depends_on": f"eval:doc.__dte_en_consignacion || {ES_LIQUIDADA}",
			"description": "Elija la segunda solo para registrar lo que el consignatario ya vendió y liquidó con su CLE.",
		},
		{
			"fieldname": "dte_cle_recibido",
			"fieldtype": "Data",
			"label": "CLE recibido",
			"length": 36,
			"depends_on": f"eval:{ES_LIQUIDADA}",
			"mandatory_depends_on": f"eval:{ES_LIQUIDADA}",
			"description": "El código de generación del comprobante de liquidación que le entregó el consignatario.",
		},
	]


ES_SALDO_INICIAL = f"doc.dte_situacion=='{SALDO_INICIAL}'"


def _sin_dte_si_es_saldo_inicial(campos):
	"""Un saldo inicial no los pide: la sección solo dice por qué no emite."""
	return [
		{**c, "depends_on": f"eval:({_condicion(c)}) && !({ES_SALDO_INICIAL})"}
		if c["fieldtype"] == "Link"
		else c
		for c in campos
	]


def _condicion(campo):
	"""El depends_on de un campo como expresión: Frappe acepta «eval:…» o solo el nombre de otro campo."""
	depende = campo.get("depends_on") or "eval:true"
	return depende[len("eval:") :] if depende.startswith("eval:") else f"doc.{depende}"


def _sin_dte_si_es_liquidada(campos):
	"""Los datos del DTE no se piden en una venta liquidada."""
	return [{**c, "depends_on": f"eval:!({ES_LIQUIDADA})"} if c["fieldtype"] == "Link" else c for c in campos]


def _campos_de_la_propina(dt):
	"""Junto a los totales (ESP-020). La marca __dte_propina la pone el formulario con lo que dice el servidor (cargos.se_ofrece)."""
	if not sale_de(FACTURA, dt, VENTA):
		return []
	ofrecida = (
		f"doc.__dte_propina && [{', '.join(repr(t) for t in LLEVAN_CARGOS)}].includes(doc.dte_tipo_dte)"
	)
	return [
		{
			"fieldname": "dte_propina",
			"fieldtype": "Currency",
			"label": PROPINA,
			"options": "currency",
			"non_negative": 1,
			"no_copy": 1,
			"insert_after": "total_taxes_and_charges",
			"depends_on": f"eval:({ofrecida}) || doc.dte_propina",
		},
		{
			"fieldname": "dte_propina_escrita",
			"fieldtype": "Check",
			"label": "Propina escrita por una persona",
			"hidden": 1,
			"no_copy": 1,
			"insert_after": "dte_propina",
		},
	]


def campos_de_documento(dt):
	"""Sección del documento de origen. Se muestra solo si el emisor activo emite desde ese documento."""
	es_entrega = dt in ENTREGAS
	campos = [
		enlace("dte_tipo_dte", "Tipo de DTE", "Tipo de documento MH"),
		enlace(
			"dte_establecimiento",
			"Establecimiento",
			"Establecimiento DTE",
			link_filters=json.dumps([["Establecimiento DTE", "activo", "=", 1]]),
			description="Desde dónde se emite. Aparece en el número de control.",
		),
		{"fieldname": "dte_columna", "fieldtype": "Column Break"},
		enlace(
			"dte_punto_venta",
			"Punto de venta",
			"Punto de Venta DTE",
			link_filters=json.dumps([["Punto de Venta DTE", "activo", "=", 1]]),
			description="La caja o canal que emite.",
		),
		*_ultimo_campo(dt),
	]
	completos = (
		f"doc.dte_tipo_dte && doc.dte_establecimiento && doc.dte_punto_venta && doc.{campos[-1]['fieldname']}"
	)
	se_muestra = f"doc.__dte_aplica || doc.dte || doc.dte_correccion_no_aceptada || {ES_SALDO_INICIAL}"
	if dt == "Sales Invoice":
		campos = _campos_de_la_operacion() + _sin_dte_si_es_liquidada(campos)
		completos = f"{ES_LIQUIDADA} ? doc.dte_cle_recibido : ({completos})"
		se_muestra += f" || {ES_LIQUIDADA}"
	campos = _sin_dte_si_es_saldo_inicial(campos)
	campos += [
		{
			"fieldname": "dte_lista",
			"fieldtype": "HTML",
			"depends_on": "eval:doc.__dte_varios",
		},
		{"fieldname": "dte_columna_estado", "fieldtype": "Column Break"},
		{
			"fieldname": "dte_recuperado",
			"fieldtype": "Link",
			"label": "DTE recuperado",
			"options": "DTE",
			"read_only": 1,
			"depends_on": "dte_recuperado",
		},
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
	return {
		dt: cadena(
			dt,
			[{**c, "no_copy": 1} for c in campos],
			depends_on=f"eval:{se_muestra}",
			# Abierta mientras falte un valor o haya un aviso; plegada cuando están todos.
			collapsible_depends_on=f"eval:doc.dte_nota || !({completos})",
		)
		+ _campos_de_la_propina(dt)
	}
