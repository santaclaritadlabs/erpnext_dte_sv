"""El registro DTE: sus estados y las escrituras que el conector hace en él. Lo usan la emisión, la transmisión, la
contingencia y la entrega; no depende de ninguna de ellas."""

import datetime

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import __version__, datos
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import cre, factura, montos, notas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import (
	DOCTYPES_DE_ORIGEN,
	ENTREGA,
	RETENCION,
	SUJETO_EXCLUIDO,
	VENTAS,
	titulo,
)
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
# Lo que cambia los botones o lo que se lee de un DTE en un formulario.
A_LA_VISTA = {"estado", "situacion", "motivo_espera", "etapa_contingencia", "estado_entrega"}


def escribir(nombre, **valores):
	"""Escribe el DTE (y los campos espejo de su documento de origen) como conector."""
	frappe.flags.dte_conector = True
	try:
		frappe.db.set_value(DT, nombre, valores, update_modified=True)
	finally:
		frappe.flags.dte_conector = False
	if {*CAMPOS_FACTURA, "motivo_espera"} & valores.keys():
		_reflejar(nombre, valores)
	if "estado" in valores and (original := frappe.db.get_value(DT, nombre, "documento_original")):
		guardar_valor_ajustado(original)
	if A_LA_VISTA & valores.keys():
		datos.avisar_a_los_formularios("dte_actualizado", DT, nombre)


def del_documento_firmado(dte, numero, documento):
	"""Los campos del registro que salen del documento firmado. dte: tipo_dte y receptor."""
	# El retorno lleva el receptor de la factura, que puede no tener nombre: queda el del cliente.
	receptor = rd.receptor_de(documento)["nombre"] or dte.receptor
	return {
		"numero_control": numero,
		"total_pagar": rd.total(documento["resumen"]),
		**montos.del_documento(documento),
		"receptor": receptor,
		"version_conector": __version__,
		"motivo_espera": None,
		"titulo": titulo(dte.tipo_dte, numero, receptor),
	}


def _reflejar(nombre, valores):
	"""Los campos espejo del documento de origen: los de su DTE principal y, en el estado, el problema del segundo."""
	tipo, doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"])
	if (
		tipo not in DOCTYPES_DE_ORIGEN
	):  # el origen de un Evento de Contingencia es la contingencia, sin campos espejo
		return
	principal = frappe.db.get_value(tipo, doc, "dte") or nombre
	espejo = {CAMPOS_FACTURA[k]: v for k, v in valores.items() if k in CAMPOS_FACTURA and nombre == principal}
	otros = [(d.tipo_dte, d.estado, d.motivo_espera) for d in de_documento(tipo, doc) if d.name != principal]
	if otros or "estado" in espejo:
		espejo["dte_estado"] = factura.estado_a_la_vista(frappe.db.get_value(DT, principal, "estado"), otros)
	if espejo:
		frappe.db.set_value(tipo, doc, espejo, update_modified=False)


def de_documento(doctype, name):
	"""Los DTE de un documento de origen, el principal primero. Sin los rechazados que otro reemplazó, salvo que el documento
	siga apuntando a él."""
	principal = frappe.db.get_value(doctype, name, "dte")
	filas = frappe.get_all(
		DT,
		filters={"documento_tipo": doctype, "documento": name, "clase": ["in", DE_ORIGEN]},
		fields=[
			"name",
			"tipo_dte",
			"clase",
			"estado",
			"situacion",
			"motivo_espera",
			"numero_control",
			"envios",
			"corregir_hasta",
			"factura_sin_cancelar",
			"correo_receptor",
			"descripcion_msg",
			"estado_entrega",
			"etapa_contingencia",
			"invalidar_hasta",
			"espera_a",
			"dte_nuevo",
		],
		order_by="creation",
	)
	vigentes = [d for d in filas if d.name == principal or not d.dte_nuevo]
	return sorted(vigentes, key=lambda d: d.name != principal)


def poner_principal(doctype, name, nuevo):
	"""El documento pasa a mostrar y a relacionar ese DTE, que reemplazó al suyo."""
	campos = ["estado", "situacion", "numero_control"]
	dte = frappe.db.get_value(DT, nuevo, campos, as_dict=True)
	espejo = {CAMPOS_FACTURA[campo]: dte[campo] for campo in campos}
	espejo |= {"dte": nuevo, "dte_codigo_generacion": nuevo}
	frappe.db.set_value(doctype, name, espejo, update_modified=False)


def nota_que_corrige(nombre):
	"""El DTE nuevo de la nota de remisión que «Corregir NRE» está reemplazando, o None."""
	en_curso = {
		"clase": INVALIDACION,
		"dte_invalidado": nombre,
		"estado": ["in", (PENDIENTE, TRANSMITIENDO, RECHAZADO)],
	}
	return frappe.db.get_value(DT, en_curso, "dte_reemplazo")


def entrega_que_corrige(nombre):
	"""La entrega de la que ese DTE es la nota nueva de «Corregir NRE», mientras la anterior siga vigente; None si no lo es."""
	entrega, tipo = frappe.db.get_value(DT, nombre, ["documento", "documento_tipo"])
	if tipo != ENTREGA:
		return None
	principal = frappe.db.get_value(tipo, entrega, "dte")
	return entrega if principal and principal != nombre else None


def del_tipo(doctype, name, tipo):
	"""El código del DTE de ese tipo de un documento de origen, o None."""
	return next((d.name for d in de_documento(doctype, name) if d.tipo_dte == tipo), None)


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
	if dte.tipo_dte not in (*VENTAS, SUJETO_EXCLUIDO) or not dte.documento_validado or not dte.documento:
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
	"""Después del sello o del rechazo de un DTE: sus notas Pendientes, el segundo DTE de su documento y los que lo relacionan lo
	estaban esperando."""
	for nota in frappe.get_all(
		DT,
		filters={"estado": PENDIENTE},
		or_filters={
			"documento_original": original,
			"espera_a": original,
			"documento_validado": ["like", f"%{original}%"],
		},
		pluck="name",
		order_by="creation",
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
