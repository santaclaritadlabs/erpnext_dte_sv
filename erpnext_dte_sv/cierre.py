"""Los cierres de ERPNext: la fecha de congelación, el período contable y el cierre anual."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import bitacora, datos
from erpnext_dte_sv.reglas import cierre as reglas
from erpnext_dte_sv.reglas.carga import CAMPO
from erpnext_dte_sv.reglas.recibidos import COMPRA, VENTA


def antes_de_cambiar_cuenta(doc):
	"""DTE-CIERRE-01. Con el período cerrado, ERPNext guarda la cuenta nueva en la factura validada, pero no logra rehacer los asientos."""
	if doc.doctype not in (COMPRA, VENTA) or not datos.emisor_activo(doc.company):
		return
	if _cuentas(doc) != _cuentas(doc.get_doc_before_save()):
		datos.error(reglas.error_cambiar_cuenta(getdate(doc.posting_date), esta_cerrado(doc)))


def antes_de_validar_compra(doc, method=None):
	"""before_submit de toda compra, también de quien tiene el rol que puede registrar en períodos cerrados."""
	if not datos.emisor_activo(doc.company):
		return
	datos.error(
		reglas.error_de_compra(
			getdate(doc.posting_date),
			bitacora.ahora_sv().date(),
			cerrado=esta_cerrado(doc),
			recuperada=bool(doc.get(CAMPO) or doc.get("dte_recuperado")),
		)
	)


def _cuentas(doc):
	"""Las cuentas que ERPNext deja cambiar en una factura validada: son las que rehacen los asientos."""
	return {
		(d.name, campo.fieldname): d.get(campo.fieldname) or None
		for d in (doc, *doc.get_all_children())
		for campo in d.meta.get("fields", {"fieldtype": "Link", "options": "Account", "allow_on_submit": 1})
	}


def esta_cerrado(doc):
	"""Si alguno de los tres cierres cubre la fecha del documento. No cuenta el rol que puede registrar en períodos cerrados."""
	congelada = frappe.db.get_value("Company", doc.company, "accounts_frozen_till_date")
	if congelada and getdate(doc.posting_date) <= getdate(congelada):
		return True
	anual = {"company": doc.company, "docstatus": 1, "period_end_date": [">=", doc.posting_date]}
	if frappe.db.exists("Period Closing Voucher", anual):
		return True
	periodos = frappe.get_all(
		"Accounting Period",
		{
			"company": doc.company,
			"disabled": 0,
			"start_date": ["<=", doc.posting_date],
			"end_date": [">=", doc.posting_date],
		},
		pluck="name",
	)
	cerrado = {"parent": ["in", periodos], "document_type": doc.doctype, "closed": 1}
	return bool(periodos and frappe.db.exists("Closed Document", cerrado))
