"""Representación gráfica guardada y entrega al receptor (RF-012, RF-013, NCT 11): correo con <código>.json y
<código>.pdf, constancia de envío en la bitácora, impresión, reenvío y regeneración con motivo."""

import json

import frappe
from frappe.utils import now_datetime

from erpnext_dte_sv import bitacora, conservacion, datos, representacion
from erpnext_dte_sv.emision import DT, PROCESADO, escribir
from erpnext_dte_sv.reglas import representacion as reglas_rg

ENVIADO, ERROR, SIN_CORREO, IMPRESA, PENDIENTE_ENVIO = ("Enviado", "Error al enviar", "Sin correo", "Impresa",
	"Pendiente de envío")
ROLES_ADMIN = ("System Manager", datos.ROL)


def _pdf(nombre):
	return f"{nombre}.pdf"


def _tiene_pdf(nombre):
	return bool(conservacion._fila(nombre, _pdf(nombre)))


def generar_y_entregar(nombre):
	"""Trabajo después del sello: genera y guarda la representación gráfica una sola vez y la envía por correo."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "correo_receptor"], as_dict=True)
	if not dte or dte.estado != PROCESADO:
		return
	if not _tiene_pdf(nombre):
		contenido = representacion.generar(nombre)
		h = conservacion.guardar(nombre, _pdf(nombre), contenido)
		bitacora.anotar("Representación gráfica", empresa=dte.empresa, dte=nombre,
			detalle={"archivos": {_pdf(nombre): h}, "bytes": len(contenido)})
		frappe.db.commit()
	if dte.correo_receptor:
		enviar(nombre, dte.correo_receptor)
	else:
		escribir(nombre, estado_entrega=SIN_CORREO)
	frappe.db.commit()


def enviar(nombre, correo):
	"""Encola el correo con los archivos guardados, revisados contra la bitácora. La constancia llega después."""
	dte = frappe.get_doc(DT, nombre)
	adjuntos = [{"fname": f"{nombre}.json", "fcontent": conservacion.entregar(nombre, f"{nombre}.json", "correo")},
		{"fname": _pdf(nombre), "fcontent": conservacion.entregar(nombre, _pdf(nombre), "correo")}]
	empresa = frappe.db.get_value("Company", dte.empresa, "company_name")
	ident = json.loads(adjuntos[0]["fcontent"])["identificacion"]
	asunto = f"Factura electrónica {dte.numero_control} de {empresa}"
	cuerpo = representacion.entorno.get_template("correo_dte.html").render({
		"empresa": empresa, "codigo": dte.codigo_generacion, "numero": dte.numero_control,
		"fecha": reglas_rg.fecha_dmy(ident["fecEmi"]), "total": f"{dte.total_pagar:,.2f}",
		"url": reglas_rg.url_consulta(ident)})
	cuenta = frappe.db.get_value("Email Account", {"company": dte.empresa, "enable_outgoing": 1}, "email_id")
	if not cuenta and not frappe.db.exists("Email Account", {"enable_outgoing": 1, "default_outgoing": 1}):
		# Sin cuenta de correo saliente el correo nunca saldría: el DTE sigue Procesado y el aviso dice qué falta.
		escribir(nombre, correo_receptor=correo)
		_fallo(frappe._dict(name=nombre, empresa=dte.empresa, correo_receptor=correo),
			"el sitio no tiene una cuenta de correo saliente (Email Account) para la empresa ni una por omisión")
		return
	cola = frappe.sendmail(recipients=[correo], sender=cuenta or None, subject=asunto, message=cuerpo,
		attachments=adjuntos, reference_doctype=DT, reference_name=nombre, add_unsubscribe_link=0, now=False)
	escribir(nombre, correo_receptor=correo, estado_entrega=PENDIENTE_ENVIO, correo_cola=cola.name if cola else None,
		fecha_entrega=None)


def revisar_constancias():
	"""Cada 5 minutos: lee en la cola de correo el estado de los correos de DTE y deja la constancia en la bitácora,
	porque Frappe cambia ese estado sin avisar y borra la cola antigua."""
	for d in frappe.get_all(DT, filters={"estado_entrega": PENDIENTE_ENVIO, "correo_cola": ["is", "set"]},
			fields=["name", "empresa", "correo_cola", "correo_receptor"]):
		cola = frappe.db.get_value("Email Queue", d.correo_cola, ["status", "message_id", "error", "modified"],
			as_dict=True)
		if not cola:
			_fallo(d, "La cola de correo ya no tiene el mensaje.")
		elif cola.status == "Sent":
			escribir(d.name, estado_entrega=ENVIADO, fecha_entrega=cola.modified)
			bitacora.anotar("Entrega", empresa=d.empresa, dte=d.name, usuario="Administrator", detalle={
				"medio": "correo", "destinatario": d.correo_receptor, "fecha": str(cola.modified),
				"message_id": cola.message_id, "archivos": [f"{d.name}.json", _pdf(d.name)]})
		elif cola.status == "Error":
			_fallo(d, cola.error.strip().splitlines()[-1] if (cola.error or "").strip() else "Error del servidor de correo")
		frappe.db.commit()


def _fallo(d, motivo):
	escribir(d.name, estado_entrega=ERROR, fecha_entrega=now_datetime())
	bitacora.anotar("Entrega", empresa=d.empresa, dte=d.name, resultado="Error", usuario="Administrator",
		detalle={"medio": "correo", "destinatario": d.correo_receptor, "error": motivo[:500]})
	texto = (f"DTE-ENT-01: No se pudo enviar el DTE {d.name} a {d.correo_receptor}: {motivo[:300]}. El DTE sigue "
		"Procesado. Revisa el correo del cliente y usa «Reenviar DTE por correo».")
	usuarios = set(datos.administradores())
	quien = frappe.db.get_value(DT, d.name, "validado_por")
	if quien and frappe.db.get_value("User", quien, "enabled") and quien not in ("Administrator", "Guest"):
		usuarios.add(quien)
	datos.avisar(sorted(usuarios), f"[DTE-ENT-01] DTE {d.name} sin entregar", texto, DT, d.name)


# --- Botones ---


def _procesado(nombre):
	if frappe.db.get_value(DT, nombre, "estado") != PROCESADO:
		frappe.throw("Solo un DTE Procesado tiene representación gráfica para entregar.")


def _respuesta_archivo(nombre, contenido, archivo):
	frappe.local.response.filename = archivo
	frappe.local.response.filecontent = contenido
	frappe.local.response.type = "pdf"


@frappe.whitelist()
def imprimir(nombre):
	"""PDF guardado del DTE, sin generarlo de nuevo. Sin correo de entrega, la anota como «Impresa»."""
	frappe.has_permission(DT, "read", nombre, throw=True)
	_procesado(nombre)
	contenido = conservacion.entregar(nombre, _pdf(nombre), "imprimir")
	dte = frappe.db.get_value(DT, nombre, ["empresa", "correo_receptor"], as_dict=True)
	if not dte.correo_receptor:
		escribir(nombre, estado_entrega=IMPRESA, fecha_entrega=now_datetime())
	bitacora.anotar("Entrega", empresa=dte.empresa, dte=nombre, detalle={"medio": "impresión", "archivo": _pdf(nombre)})
	frappe.db.commit()
	_respuesta_archivo(nombre, contenido, _pdf(nombre))


def puede_leer_factura(nombre):
	tipo, doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"])
	return frappe.has_permission(tipo, "read", doc)


@frappe.whitelist(methods=["POST"])
def reenviar(nombre, correo=None):
	"""Envía otra vez los mismos archivos guardados al correo de la factura o a otro que escribe la persona."""
	dte = frappe.db.get_value(DT, nombre, ["correo_receptor", "validado_por", "owner", "documento_tipo", "documento"],
		as_dict=True)
	creador = frappe.db.get_value(dte.documento_tipo, dte.documento, "owner")
	if not (set(frappe.get_roles()) & set(ROLES_ADMIN) or frappe.session.user == creador):
		frappe.throw("Reenvían el DTE el administrador DTE, el System Manager y quien creó la factura.",
			frappe.PermissionError)
	_procesado(nombre)
	correo = (correo or dte.correo_receptor or "").strip()
	from erpnext_dte_sv.reglas.fe import CORREO
	if not CORREO.match(correo):
		frappe.throw("Escribe un correo válido para reenviar el DTE.")
	enviar(nombre, correo)
	return correo


@frappe.whitelist(methods=["POST"])
def regenerar(nombre, motivo):
	"""NCT 11.3.1: corrige un error de la representación gráfica. Conserva la anterior como <código>-anterior-N.pdf."""
	frappe.only_for(ROLES_ADMIN)
	_procesado(nombre)
	motivo = (motivo or "").strip()
	if not motivo:
		frappe.throw("Escribe el motivo: queda en la bitácora.")
	anterior = conservacion.entregar(nombre, _pdf(nombre), "regenerar")
	contenido = representacion.generar(nombre)
	conservacion.renombrar_anterior(nombre, _pdf(nombre), "anterior")
	h = conservacion.guardar(nombre, _pdf(nombre), contenido)
	empresa = frappe.db.get_value(DT, nombre, "empresa")
	bitacora.anotar("Representación gráfica", empresa=empresa, dte=nombre, detalle={
		"motivo": motivo, "hash_anterior": conservacion.sha256(anterior), "archivos": {_pdf(nombre): h}})


def _ajustes_cambiaron(nombre):
	dte = frappe.db.get_value(DT, nombre, ["punto_de_venta", "tamano_rg", *representacion.AJUSTES], as_dict=True)
	if not dte.punto_de_venta:
		return False
	return representacion.ajustes_de(dte) != representacion.ajustes_del_punto_de_venta(dte.punto_de_venta)


@frappe.whitelist()
def ajustes_cambiaron(nombre):
	frappe.has_permission(DT, "read", nombre, throw=True)
	return _ajustes_cambiaron(nombre)


@frappe.whitelist()
def copia_con_ajustes_actuales(nombre):
	"""Solo para imprimir: mismo contenido con los ajustes actuales del punto de venta. No se guarda ni se envía."""
	frappe.only_for(ROLES_ADMIN)
	_procesado(nombre)
	if not _ajustes_cambiaron(nombre):
		frappe.throw("Los ajustes del punto de venta son los mismos del DTE: usa «Imprimir DTE».")
	pdv = frappe.db.get_value(DT, nombre, "punto_de_venta")
	ajustes = representacion.ajustes_del_punto_de_venta(pdv)
	contenido = representacion.generar(nombre, ajustes)
	bitacora.anotar("Copia de impresión", empresa=frappe.db.get_value(DT, nombre, "empresa"), dte=nombre, detalle={ "ajustes": ajustes, "hash_copia": conservacion.sha256(contenido)})
	frappe.db.commit()
	_respuesta_archivo(nombre, contenido, f"{nombre}-copia.pdf")


@frappe.whitelist()
def pagina_de_prueba(punto_de_venta):
	frappe.only_for(ROLES_ADMIN)
	_respuesta_archivo(None, representacion.pagina_de_prueba(punto_de_venta), "pagina-de-prueba.pdf")
