"""«Deshacer carga» y «Deshacer» (ESP-026): cancela registros recuperados para cargarlos corregidos. Sus DTE siguen sellados y vuelven a quedar
sin documento. Qué se deshace lo decide reglas/deshacer.py."""

import frappe
from frappe.utils import strip_html

from erpnext_dte_sv import agentes, bitacora, datos, recuperacion, registro
from erpnext_dte_sv import carga as carga_
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv.reglas import carga as rcarga
from erpnext_dte_sv.reglas import deshacer as reglas
from erpnext_dte_sv.reglas.bitacora import REGISTRO_DESHECHO

FACTURAS = (rcarga.VENTA, rcarga.COMPRA)


@frappe.whitelist()
def se_puede(doctype, nombre):
	"""Si el formulario del documento ofrece «Deshacer»."""
	frappe.has_permission(doctype, "read", nombre, throw=True)
	return (
		doctype in rcarga.DOCUMENTOS
		and datos.ROL in frappe.get_roles()
		and not agentes.es_agente()
		and bool(frappe.has_permission(doctype, "cancel", nombre))
		and not _error(frappe.get_doc(doctype, nombre))
	)


@frappe.whitelist()
def que_arrastra(doctype, nombres):
	"""Lo que la persona ve antes de confirmar: las notas que se deshacen también y los pagos que quedan como anticipo."""
	agentes.solo_personas()
	_revisar_permiso(doctype)
	elegidos = frappe.parse_json(nombres)
	todos = [d.name for d in _con_sus_notas(doctype, elegidos)]
	return {"notas": [n for n in todos if n not in elegidos], "pagos": _pagos_de(doctype, todos)}


@frappe.whitelist(methods=["POST"])
def deshacer(doctype, nombres, motivo, de_la_carga=None):
	"""Todos o ninguno. de_la_carga: la carga donde se eligieron; son muchos, y se hace en segundo plano."""
	agentes.solo_personas()
	_revisar_permiso(doctype)
	if not (motivo or "").strip():
		frappe.throw(reglas.SIN_MOTIVO)
	nombres = frappe.parse_json(nombres)
	if not de_la_carga:
		return _cancelar(doctype, nombres, motivo)
	carga_.abrir(de_la_carga)
	carga_.encolar(
		de_la_carga, f"{__name__}.en_segundo_plano", doctype=doctype, nombres=nombres, motivo=motivo
	)


def _revisar_permiso(doctype):
	frappe.only_for(datos.ROL)
	if doctype not in rcarga.DOCUMENTOS:
		raise frappe.PermissionError
	frappe.has_permission(doctype, "cancel", throw=True)


def en_segundo_plano(carga, doctype, nombres, motivo):
	"""Deja en la carga por qué no se pudo, si algo falló. Deshace la transacción en ese caso, y hace commit."""
	error = None
	try:
		carga_.sin_choque(lambda: _cancelar(doctype, nombres, motivo))
	except Exception as e:  # noqa: BLE001 — cualquier rechazo se le muestra a la persona, en la carga
		frappe.db.rollback()
		error = strip_html(str(e)) or type(e).__name__
		if not isinstance(e, frappe.ValidationError | frappe.PermissionError):
			frappe.log_error(f"Carga: no se pudo deshacer {carga}", defer_insert=True)
	revision = carga_.ultima_revision(carga) | {rcarga.DESHACER: error}
	carga_.guardar_revision(carga, revision)
	frappe.db.commit()


def _cancelar(doctype, nombres, motivo):
	"""No confirma la transacción: si uno falla, quien llama la deshace completa."""
	for d in _con_sus_notas(doctype, nombres):
		doc = frappe.get_doc(doctype, d.name)
		try:
			_cancelar_uno(doc, motivo)
		except frappe.QueryDeadlockError:
			raise
		except frappe.ValidationError as e:
			frappe.clear_messages()
			frappe.throw(reglas.msg_no_se_deshizo(doc.name, str(e)))


def _cancelar_uno(doc, motivo):
	codigos = [dte.name for dte in registro.de_documento(doc.doctype, doc.name)] if doc.get("dte") else []
	if codigos:
		recuperacion.soltar(doc)
	doc.flags.dte_se_deshace = True
	doc.cancel()
	for codigo in codigos or [None]:
		detalle = {"documento": doc.name, "motivo": motivo.strip()}
		bitacora.anotar(REGISTRO_DESHECHO, doc.company, codigo, detalle=detalle)


def _con_sus_notas(doctype, nombres):
	"""Los elegidos y las notas y devoluciones recuperadas que los ajustan, en el orden en que se cancelan."""
	documentos = {nombre: frappe.get_doc(doctype, nombre) for nombre in nombres}
	if doctype in FACTURAS:
		suyas = {
			"return_against": ["in", nombres or [""]],
			"docstatus": 1,
			"name": ["not in", nombres or [""]],
		}
		for nombre in frappe.get_all(doctype, suyas, pluck="name"):
			nota = frappe.get_doc(doctype, nombre)
			if not _es_recuperado(nota):
				frappe.throw(reglas.msg_nota_normal(nota.return_against, nombre))
			documentos[nombre] = nota
	for doc in documentos.values():
		doc.check_permission("cancel")
		datos.error(_error(doc))
	return sorted(documentos.values(), key=lambda d: reglas.orden(d.as_dict()))


def _error(doc):
	dtes = registro.de_documento(doc.doctype, doc.name) if doc.get("dte") else []
	return reglas.error_de(
		doc.name,
		validado=doc.docstatus == 1,
		recuperado=_es_recuperado(doc),
		estados=[dte.estado for dte in dtes],
		invalidandose=any(base.en_curso(dte.name) for dte in dtes),
	)


def _es_recuperado(doc):
	"""El que emite DTE, solo si se unió a uno recuperado; el que no, solo si entró con una carga."""
	return bool(doc.get("dte_recuperado") if doc.get("dte") else doc.get(rcarga.CAMPO))


def _pagos_de(doctype, nombres):
	"""Los pagos aparte que cubren esas facturas: ERPNext los deja sin factura."""
	if doctype not in FACTURAS:
		return []
	return sorted(
		set(
			frappe.get_all(
				"Payment Entry Reference",
				{"reference_doctype": doctype, "reference_name": ["in", nombres], "docstatus": 1},
				pluck="parent",
			)
		)
	)
