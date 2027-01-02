"""Un documento de ERPNext que se registra otra vez después de perder datos (ESP-022): se une al DTE que el MH ya selló, sin emitir otro.
El campo «DTE recuperado» (dte_recuperado) del documento dice cuál."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import bitacora, datos, emision_validar, lectura, registro
from erpnext_dte_sv.registro import DE_ORIGEN, DT, PROCESADO
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import recuperacion as reglas
from erpnext_dte_sv.reglas.configuracion import AJUSTES

CAMPOS = (
	"name",
	"empresa",
	"ambiente",
	"clase",
	"estado",
	"tipo_dte",
	"numero_control",
	"fecha_emision",
	"documento_validado",
	"documento_tipo",
	"documento",
	"establecimiento",
	"punto_de_venta",
	"facturas_anteriores",
)
# Los campos del documento que escribe el conector al unirlo.
DEL_DTE = ("dte", "dte_codigo_generacion", "dte_estado", "dte_situacion", "dte_numero_control")


def _numero(dte):
	return dte.numero_control or dte.name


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
	doc.db_set(dict.fromkeys(DEL_DTE), update_modified=False)
