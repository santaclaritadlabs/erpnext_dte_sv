"""El registro DTE: sus estados y las escrituras que el conector hace en él. Lo usan la emisión, la transmisión, la
contingencia y la entrega; no depende de ninguna de ellas."""

import datetime

import frappe

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ORIGEN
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


def revisar_invalidaciones():
	"""Después de un sello, un rechazo o el fin de una contingencia: una invalidación puede estar esperando."""
	if frappe.db.exists(DT, {"clase": INVALIDACION, "estado": PENDIENTE}):
		frappe.enqueue(
			"erpnext_dte_sv.invalidacion_revision.revisar",
			queue="short",
			job_id="dte-invalidaciones",
			deduplicate=True,
		)
