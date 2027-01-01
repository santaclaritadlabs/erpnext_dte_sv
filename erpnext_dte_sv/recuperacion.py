"""Un documento de ERPNext que se registra otra vez después de perder datos (ESP-022): se une al DTE que el MH ya selló, sin emitir otro.
El campo «DTE recuperado» (dte_recuperado) del documento dice cuál."""

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.utils import getdate

from erpnext_dte_sv import bitacora, datos, emision_validar, lectura, notas, registro
from erpnext_dte_sv.registro import DE_ORIGEN, DT, PROCESADO
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import recuperacion as reglas
from erpnext_dte_sv.reglas.configuracion import AJUSTES, CONTRAPARTE, NOTA_DEBITO, TRANSFERENCIA
from erpnext_dte_sv.reglas.originales import relacionado

CAMPOS = (
	"name",
	"empresa",
	"ambiente",
	"clase",
	"estado",
	"tipo_dte",
	"numero_control",
	"fecha_emision",
	"hora_emision",
	"receptor",
	"documento_validado",
	"documento_tipo",
	"documento",
	"establecimiento",
	"punto_de_venta",
	"facturas_anteriores",
)


def _numero(dte):
	return dte.numero_control or dte.name


@frappe.whitelist()
def registrar(nombre):
	"""«Registrar venta» y los demás botones de «Por atender»: el documento del DTE recuperado, sin guardar, con la persona y la fecha del DTE.
	Una devolución o una nota trae las líneas de su factura."""
	dte = frappe.db.get_value(DT, nombre, CAMPOS, as_dict=True)
	if not dte:
		frappe.throw("No existe ese DTE.", frappe.DoesNotExistError)
	frappe.has_permission(DT, "read", nombre, throw=True)
	documento = rd.leer(dte.documento_validado)
	if dte.tipo_dte in AJUSTES:
		doc = _ajuste(dte, documento)
	else:
		doctype = reglas.doctype_que_registra(documento)
		frappe.has_permission(doctype, "create", throw=True)
		doc = frappe.new_doc(doctype, company=dte.empresa)
		if doctype == TRANSFERENCIA:  # su cliente, si lo hay, es el de la bodega
			doc.stock_entry_type = "Material Transfer"
		else:
			campo = CONTRAPARTE[doctype]
			doc.set(campo, _persona(frappe.get_meta(doctype).get_field(campo).options, dte, documento))
	doc.update({"posting_date": dte.fecha_emision, "posting_time": dte.hora_emision, "set_posting_time": 1})
	doc.dte_recuperado = nombre
	_revisar_disponible(doc, dte)
	return doc


def _ajuste(dte, documento):
	original = frappe.db.get_value(DT, relacionado(documento), ["documento_tipo", "documento"], as_dict=True)
	if not original or not original.documento:
		frappe.throw(reglas.msg_falta_la_factura(_numero(dte)))
	frappe.has_permission(original.documento_tipo, "create", throw=True)
	frappe.has_permission(original.documento_tipo, "read", original.documento, throw=True)
	if dte.tipo_dte == NOTA_DEBITO:
		return notas.nota_de_debito(original.documento)
	return make_return_doc(original.documento_tipo, original.documento)


def _persona(doctype, dte, documento):
	"""El cliente o el proveedor del DTE: el de ese número de documento o, sin él, el de ese nombre. None si no es uno solo."""
	if numero := reglas.del_receptor(documento):
		return datos.persona_con(doctype, numero)
	campo = f"{doctype.lower()}_name"
	con_ese_nombre = frappe.get_all(
		doctype, {campo: dte.receptor or "", "disabled": 0}, pluck="name", limit=2
	)
	return con_ese_nombre[0] if len(con_ese_nombre) == 1 else None


def completar(doc):
	"""Al guardar: el tipo, el establecimiento y el punto de venta son los del DTE, aunque ya no estén activos."""
	dte = frappe.db.get_value(DT, doc.dte_recuperado, CAMPOS, as_dict=True)
	if not datos.aplica(doc):
		datos.error(reglas.error_no_sale_de_aqui(_numero(dte), dte.tipo_dte))
	doc.dte_tipo_dte = dte.tipo_dte
	doc.dte_establecimiento, doc.dte_punto_venta = dte.establecimiento, dte.punto_de_venta


def revisar(doc, contenido=None):
	"""Al validar, en lugar de las revisiones de una emisión: el DTE está libre y dice lo mismo que el documento (DTE-NUM-03). No confirma la
	transacción. contenido: el JSON del documento, si ya se armó."""
	dte = _bloquear(doc.dte_recuperado)
	_revisar_disponible(doc, dte)
	datos.error(_diferencia(doc, dte, contenido))
	otro = emision_validar.segundo(doc)
	if otro:
		otro.dte_recuperado = _el_segundo(otro)
	doc.flags.dte_segundo = otro


def _bloquear(nombre):
	"""La fila queda tomada hasta que termine la transacción: dos documentos a la vez no se unen al mismo DTE."""
	return frappe.db.get_value(DT, nombre, CAMPOS, as_dict=True, for_update=True)


def _revisar_disponible(doc, dte):
	ambiente = frappe.db.get_value("Emisor DTE", doc.company, "ambiente")
	sirve = (dte.estado, dte.empresa, dte.ambiente) == (PROCESADO, doc.company, ambiente)
	datos.error(
		reglas.error_no_disponible(
			_numero(dte),
			dte.estado,
			sirve=sirve and dte.clase in DE_ORIGEN,
			ocupado_por=_ocupado_por(dte, doc),
		)
	)


def _ocupado_por(dte, doc):
	"""El documento que ya lleva ese DTE, o None. El que se canceló no cuenta."""
	if not dte.documento or (dte.documento_tipo, dte.documento) == (doc.doctype, doc.name):
		return None
	cancelado = frappe.db.get_value(dte.documento_tipo, dte.documento, "docstatus") in (None, 2)
	return None if cancelado else dte.documento


def _diferencia(doc, dte, contenido=None):
	fecha = getdate(dte.fecha_emision)
	propio = rd.leer(contenido or emision_validar.de_muestra(doc, fecha))
	return reglas.error_distinto(
		_numero(dte),
		reglas.lo_que_dice(propio, lectura.fecha_de_emision(doc)),
		reglas.lo_que_dice(rd.leer(dte.documento_validado), fecha),
	)


def _el_segundo(otro):
	"""El código del otro DTE recuperado del mismo documento: una compra a un no inscrito lleva también su comprobante de retención."""
	candidatos = frappe.get_all(
		DT,
		filters={
			"empresa": otro.company,
			"ambiente": frappe.db.get_value("Emisor DTE", otro.company, "ambiente"),
			"tipo_dte": otro.dte_tipo_dte,
			"estado": PROCESADO,
			"fecha_emision": lectura.fecha_de_emision(otro),
		},
		pluck="name",
		order_by="creation",
	)
	for nombre in candidatos:
		dte = _bloquear(nombre)
		if not _ocupado_por(dte, otro) and not _diferencia(otro, dte):
			return nombre
	return frappe.throw(reglas.msg_falta_el_segundo(otro.dte_tipo_dte))


def unir(doc):
	"""on_submit: el documento queda con su DTE recuperado. No transmite, no envía correos ni confirma la transacción."""
	for d in (doc, doc.flags.dte_segundo):
		if d:
			_enlazar(d)
	registro.poner_principal(doc.doctype, doc.name, doc.dte_recuperado)
	registro.guardar_valor_ajustado(_original(doc) or doc.dte_recuperado)


def _original(doc):
	"""El código del DTE que ajusta la nota o el retorno; None en los demás."""
	return lectura.original(doc).name if doc.dte_tipo_dte in AJUSTES else None


def _enlazar(doc):
	codigo = doc.dte_recuperado
	dte = frappe.db.get_value(DT, codigo, CAMPOS, as_dict=True)
	otra = dte.documento if dte.documento != doc.name else None
	registro.escribir(
		codigo,
		documento_tipo=doc.doctype,
		documento=doc.name,
		facturas_anteriores="\n".join(t for t in (dte.facturas_anteriores, otra) if t) or None,
		documento_original=_original(doc),
		receptor=datos.nombre_de_contraparte(doc),
		mandante=doc.get("dte_mandante"),
	)
	bitacora.anotar(
		"Documento de origen cambiado",
		doc.company,
		codigo,
		detalle={"factura": doc.name, "anterior": otra, "recuperado": True},
	)


def soltar(doc):
	"""El documento deja de tener su DTE recuperado, que sigue sellado y vuelve a quedar sin documento; después se puede cancelar. No
	confirma la transacción."""
	if not doc.get("dte_recuperado") or not doc.dte:
		frappe.throw(reglas.MSG_SOLO_RECUPERADOS)
	for dte in registro.de_documento(doc.doctype, doc.name):
		registro.escribir(dte.name, documento_tipo=None, documento=None)
		bitacora.anotar(
			"Documento de origen cambiado",
			doc.company,
			dte.name,
			detalle={"factura": None, "anterior": doc.name, "recuperado": True},
		)
	doc.db_set(dict.fromkeys(reglas.DEL_DTE), update_modified=False)
