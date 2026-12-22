"""El registro DTE: sus estados y las escrituras que el conector hace en él. Lo usan la emisión, la transmisión, la
contingencia y la entrega; no depende de ninguna de ellas."""

import datetime

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import cre, notas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ORIGEN, RETENCION, SUJETO_EXCLUIDO, VENTAS
from erpnext_dte_sv.reglas.estados import (
	CONECTOR,
	CONTINGENCIA,
	DESCARTADO,
	INVALIDADO,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
	VIGENTE_CONTINGENCIA,
	VIGENTE_ORIGINAL,
)

DT = "DTE"
DOCUMENTO, EVENTO, INVALIDACION = "Documento", "Evento de Contingencia", "Evento de Invalidación"
EVENTO_DE_RETORNO = "Evento de Retorno"
DE_ORIGEN = (DOCUMENTO, EVENTO_DE_RETORNO)  # las clases que salen de una factura, una nota o una devolución
VIGENTES = (PENDIENTE, TRANSMITIENDO, CONTINGENCIA, PROCESADO)
CAMPOS_FACTURA = {
	"estado": "dte_estado",
	"situacion": "dte_situacion",
	"numero_control": "dte_numero_control",
}


def escribir(nombre, **valores):
	"""Escribe el DTE (y los campos espejo de su documento de origen) como conector."""
	frappe.flags.dte_conector = True
	try:
		frappe.db.set_value(DT, nombre, valores, update_modified=True)
	finally:
		frappe.flags.dte_conector = False
	espejo = {CAMPOS_FACTURA[k]: v for k, v in valores.items() if k in CAMPOS_FACTURA}
	if espejo:
		tipo, doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"])
		# Un Evento de Contingencia tiene de origen la contingencia, sin campos espejo.
		if tipo in DOCTYPES_DE_ORIGEN:
			frappe.db.set_value(tipo, doc, espejo, update_modified=False)
	if "estado" in valores and (original := frappe.db.get_value(DT, nombre, "documento_original")):
		guardar_valor_ajustado(original)


def compra_con_el_mismo_documento(inv):
	"""Otra compra con un comprobante de retención vigente por el mismo documento de ese proveedor, o None. No cuenta la que esta
	reemplaza."""
	otras = frappe.get_all(
		inv.doctype,
		filters={
			"supplier": inv.supplier,
			"company": inv.company,
			"bill_no": cre.numero(inv.bill_no),
			"dte_tipo_dte": RETENCION,
			"docstatus": 1,
			"name": ["not in", [inv.name, inv.get("dte_reemplaza_a") or ""]],
		},
		fields=["name", "dte"],
	)
	return next((o.name for o in otras if frappe.db.get_value(DT, o.dte, "estado") in VIGENTES), None)


def dia_de_validacion(dte):
	"""El día en que se validó el documento de origen, desde el que se cuenta la tolerancia de fecha: el de la emisión, salvo en
	un comprobante de retención, que puede llevar la fecha de un mes anterior. dte: tipo_dte, fecha_emision, documento_tipo y
	documento."""
	if dte.tipo_dte != RETENCION:
		return getdate(dte.fecha_emision)
	return getdate(frappe.db.get_value(dte.documento_tipo, dte.documento, "posting_date"))


def admite_contingencia(dte):
	"""dte: lo que pide dia_de_validacion."""
	return rc.admite(
		dte.tipo_dte, de_otro_mes=cre.es_de_otro_mes(getdate(dte.fecha_emision), dia_de_validacion(dte))
	)


def guardar_valor_ajustado(nombre):
	"""«Valor ajustado (MH)» de la factura de un DTE de venta o de compra: su monto total de la operación con el de sus notas."""
	dte = frappe.db.get_value(
		DT, nombre, ["tipo_dte", "documento_tipo", "documento", "documento_validado"], as_dict=True
	)
	if dte.tipo_dte not in (*VENTAS, SUJETO_EXCLUIDO) or not dte.documento_validado:
		return
	sobre_el = frappe.get_all(
		DT,
		filters={"documento_original": nombre},
		fields=["tipo_dte", "estado", "documento_validado"],
	)
	valor = notas.valor_ajustado(
		_monto(dte.documento_validado),
		[(n.tipo_dte, n.estado, _monto(n.documento_validado)) for n in sobre_el],
	)
	frappe.db.set_value(dte.documento_tipo, dte.documento, "dte_valor_ajustado", valor, update_modified=False)


def _monto(copia):
	return rd.monto_total(rd.leer(copia)["resumen"])


def observaciones(nombre, filas):
	frappe.flags.dte_conector = True
	try:
		doc = frappe.get_doc(DT, nombre)
		doc.set("observaciones", [{"texto": t[:1000], "campo": c, "explicacion": e} for t, c, e in filas])
		for fila in doc.observaciones:
			fila.db_insert()
		frappe.db.delete(
			"DTE Observacion",
			{"parent": nombre, "name": ["not in", [f.name for f in doc.observaciones] or [""]]},
		)
	finally:
		frappe.flags.dte_conector = False


def hora(valor):
	"""La hora de emisión guardada (Frappe la devuelve como duración, hora o texto) como datetime.time."""
	if isinstance(valor, datetime.timedelta):
		return (datetime.datetime.min + valor).time()
	if isinstance(valor, datetime.time):
		return valor
	return datetime.datetime.strptime(str(valor).split(".")[0], "%H:%M:%S").time()


def jws_vigente(nombre):
	"""El documento firmado que vale: el original o, si se regeneró en contingencia, <código>-contingencia.jws."""
	vigente = frappe.db.get_value(DT, nombre, "documento_vigente")
	return f"{nombre}-contingencia.jws" if vigente == VIGENTE_CONTINGENCIA else f"{nombre}.jws"


def destinatarios_con_quien_valido(nombre):
	"""Administradores DTE y técnicos, más quien validó la factura si sigue activo."""
	usuario = frappe.db.get_value(DT, nombre, "validado_por")
	activos = set(datos.administradores_y_tecnicos())
	if (
		usuario
		and frappe.db.get_value("User", usuario, "enabled")
		and usuario not in ("Administrator", "Guest")
	):
		activos.add(usuario)
	return sorted(activos)


def encolar_emision(nombre):
	"""Un solo trabajo de emisión por DTE a la vez."""
	frappe.enqueue(
		"erpnext_dte_sv.emision.emitir",
		queue="default",
		job_id=f"dte-emitir-{nombre}",
		deduplicate=True,
		timeout=resp.TIEMPO_DE_EMISION,
		nombre=nombre,
	)


def encolar_entrega(nombre):
	"""Un solo trabajo de entrega por DTE a la vez: genera el PDF y lo envía por correo."""
	frappe.enqueue(
		"erpnext_dte_sv.entrega.generar_y_entregar",
		queue="default",
		job_id=f"dte-entrega-{nombre}",
		deduplicate=True,
		nombre=nombre,
	)


def encolar_notas(original):
	"""Después del sello o del rechazo de un DTE: sus notas Pendientes lo estaban esperando."""
	for nota in frappe.get_all(
		DT, filters={"documento_original": original, "estado": PENDIENTE}, pluck="name", order_by="creation"
	):
		encolar_emision(nota)


def revisar_invalidaciones():
	"""Después de un sello, un rechazo o el fin de una contingencia: una invalidación puede estar esperando."""
	if frappe.db.exists(DT, {"clase": INVALIDACION, "estado": PENDIENTE}):
		frappe.enqueue(
			"erpnext_dte_sv.invalidacion_revision.revisar",
			queue="short",
			job_id="dte-invalidaciones",
			deduplicate=True,
		)
