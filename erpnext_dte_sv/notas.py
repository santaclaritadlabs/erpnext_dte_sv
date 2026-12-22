"""Notas sobre un crédito fiscal (ESP-010): las revisiones contra el documento original al validar la nota, y lo que la
factura original muestra de sus notas. Las decisiones están en reglas/notas.py."""

import frappe
from frappe import _dict
from frappe.model.mapper import get_mapped_doc
from frappe.utils import add_days, getdate

from erpnext_dte_sv import datos, invalidacion_envio, lectura
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, PROCESADO
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas import notas as reglas

SI = "Sales Invoice"


def revisar_original(doc):
	"""Una devolución o una nota de débito ajusta un crédito fiscal del conector, del mismo cliente y ambiente, y vigente
	(DTE-NOTA-01 y 02), dentro de su plazo (DTE-NOTA-03) y con un tipo que la empresa emite. La devolución de una factura
	(FE) no emite DTE: no se revisa."""
	condicion = datos.condicion(doc)
	original = lectura.original(doc) or _dict()
	if original.tipo_dte == conf.FACTURA:
		return datos.error(reglas.error_sobre_factura(condicion, doc.return_against))
	ambiente = frappe.db.get_value("Emisor DTE", doc.company, "ambiente")
	datos.error(
		reglas.error_original(
			{
				"condicion": condicion,
				"factura": doc.get("return_against"),
				"tipo": original.tipo_dte,
				"estado": original.estado,
				"mismo_cliente": frappe.db.get_value(
					doc.doctype, doc.get("return_against"), ["company", "customer"]
				)
				== (doc.company, doc.customer),
				"mismo_ambiente": original.ambiente == ambiente,
			}
		)
	)
	tipo = factura.AJUSTE[original.tipo_dte, condicion]
	datos.error(conf.error_empresa_no_emite(doc.company, tipo, datos.tipos(doc.company)))
	datos.error(
		reglas.error_plazo(doc.return_against, getdate(original.fecha_emision), getdate(doc.posting_date))
	)


def _de(original, *, bloquear=False):
	"""Los registros DTE de las notas sobre un DTE. Con bloquear, la lectura ve lo último confirmado: dos notas a la vez no
	pasan juntas del tope."""
	if bloquear:
		frappe.db.get_value(DT, original, "name", for_update=True)
	return frappe.db.get_values(
		DT,
		{"documento_original": original},
		[
			"name",
			"tipo_dte",
			"estado",
			"documento_tipo",
			"documento",
			"numero_control",
			"fecha_emision",
			"documento_validado",
		],
		as_dict=True,
		for_update=bloquear,
		order_by="fecha_emision, creation",
	)


def _resumen(copia):
	return rd.leer(copia)["resumen"]


def _por_acreditar(original, notas):
	"""Lo que las notas dejan sin acreditar del DTE original, según las copias con que se firmaron."""
	copia = frappe.db.get_value(DT, original, "documento_validado")
	return reglas.por_acreditar(
		_resumen(copia), [(n.tipo_dte, n.estado, _resumen(n.documento_validado)) for n in notas]
	)


def revisar_tope(doc, contenido):
	"""DTE-NOTA-04. contenido: los bytes del JSON armado de la nota."""
	original = lectura.original(doc)
	# La corrección de una nota rechazada reutiliza su registro, que como rechazado ya no cuenta.
	quedan = _por_acreditar(original.name, _de(original.name, bloquear=True))
	datos.error(reglas.error_tope(doc.return_against, _resumen(contenido), quedan))


@frappe.whitelist()
def de_la_factura(doctype, name):
	"""Lo que una factura con DTE muestra de sus notas: si la sección aplica, una fila por nota, y los tipos de nota con botón,
	que reemplazan al de devolución de ERPNext. Una nota no se ajusta con otra: no muestra la sección ni los botones."""
	frappe.has_permission(doctype, "read", name, throw=True)
	empresa, dte = frappe.db.get_value(doctype, name, ["company", "dte"])
	original = dte and frappe.db.get_value(
		DT, dte, ["name", "tipo_dte", "estado", "fecha_emision"], as_dict=True
	)
	if not original or original.tipo_dte == conf.FACTURA or not datos.emisor_activo(empresa):
		return None
	tipos = datos.tipos(empresa)
	notas = _de(dte)
	return {
		"con_valor_ajustado": original.tipo_dte in conf.VENTAS and any(t in tipos for t in conf.NOTAS),
		"filas": [
			{
				"tipo": conf.NOMBRES[n.tipo_dte],
				"fecha": n.fecha_emision,
				"numero_control": n.numero_control,
				"monto": _resumen(n.documento_validado)["montoTotalOperacion"],
				"estado": n.estado,
				"doctype": n.documento_tipo,
				"documento": n.documento,
			}
			for n in notas
		],
		"se_ofrecen": reglas.se_ofrecen(
			{
				"estado": original.estado,
				"habilitadas": [t for t in factura.ajustes(original.tipo_dte, doctype) if t in tipos],
				"puede_crear": frappe.has_permission(doctype, "create"),
				"en_invalidacion": bool(invalidacion_envio.en_curso(dte)),
				"emision": getdate(original.fecha_emision),
				"hoy": ahora_sv().date(),
				"quedan": _por_acreditar(dte, notas),
			}
		),
	}


def todavia_se_ajusta(dte):
	"""(los tipos de nota, el último día) con que se puede ajustar el DTE, o None si ya no se puede o la empresa no las
	emite."""
	emitidas = datos.tipos(dte.empresa)
	tipos = [t for t in factura.ajustes(dte.tipo_dte, dte.documento_tipo) if t in emitidas]
	limite = reglas.limite(getdate(dte.fecha_emision))
	if not tipos or dte.estado != PROCESADO or ahora_sv().date() > limite:
		return None
	return tipos, limite


@frappe.whitelist()
def nota_de_debito(source_name, target_doc=None):
	"""Para el botón «Nota de débito»: la nota sin guardar, con los productos y precios de la factura original. ERPNext tiene
	la casilla «Is Rate Adjustment Entry (Debit Note)», pero no un botón que la llene."""

	def completar(origen, nota):
		nota.is_debit_note = 1
		nota.return_against = origen.name
		# Un cargo no mueve inventario, no se cobra en caja y no hereda el descuento de la venta.
		nota.update(
			{"update_stock": 0, "is_pos": 0, "discount_amount": 0, "additional_discount_percentage": 0}
		)
		nota.update({"payments": [], "advances": [], "payment_schedule": []})
		dias = (getdate(origen.due_date) - getdate(origen.posting_date)).days
		nota.due_date = add_days(
			getdate(ahora_sv()), dias
		)  # los mismos días de crédito; el formulario la exige
		nota.update({"ignore_pricing_rule": 1, "pricing_rules": [], "timesheets": []})

	return get_mapped_doc(
		SI,
		source_name,
		{SI: {"doctype": SI, "validation": {"docstatus": ["=", 1]}}},
		target_doc,
		completar,
	)
