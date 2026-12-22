"""Notas sobre un crédito fiscal (ESP-010): las revisiones contra el documento original al validar la nota, y lo que la
factura original muestra de sus notas. Las decisiones están en reglas/notas.py."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import datos, invalidacion_envio, lectura
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, PROCESADO
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas import notas as reglas


def revisar_original(doc):
	"""Una devolución ajusta un DTE del conector, del mismo ambiente y vigente (DTE-NOTA-02), dentro de su plazo
	(DTE-NOTA-03) y con un tipo que la empresa emite. La de una factura (FE) no emite DTE: no se revisa."""
	original = lectura.original(doc)
	tipo = original and original.tipo_dte
	if original and tipo not in factura.AJUSTE:
		return
	ambiente = frappe.db.get_value("Emisor DTE", doc.company, "ambiente")
	datos.error(
		reglas.error_original(
			{
				"factura": doc.get("return_against"),
				"estado": original.estado if original else None,
				"mismo_ambiente": bool(original) and original.ambiente == ambiente,
			}
		)
	)
	datos.error(conf.error_empresa_no_emite(doc.company, factura.AJUSTE[tipo], datos.tipos(doc.company)))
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
	"""Lo que una factura con DTE muestra de sus notas: si la sección aplica, una fila por nota, y el botón «Nota de
	crédito», que reemplaza al de devolución de ERPNext."""
	frappe.has_permission(doctype, "read", name, throw=True)
	empresa, dte = frappe.db.get_value(doctype, name, ["company", "dte"])
	original = dte and frappe.db.get_value(
		DT, dte, ["name", "tipo_dte", "estado", "fecha_emision"], as_dict=True
	)
	if not original or original.tipo_dte not in factura.AJUSTE or not datos.emisor_activo(empresa):
		return None
	tipos = datos.tipos(empresa)
	notas = _de(dte)
	return {
		"con_valor_ajustado": any(t in tipos for t in conf.NOTAS),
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
		"nota_de_credito": reglas.se_ofrece(
			{
				"estado": original.estado,
				"habilitado": conf.NOTA_CREDITO in tipos,
				"puede_crear": frappe.has_permission(doctype, "create"),
				"en_invalidacion": bool(invalidacion_envio.en_curso(dte)),
				"emision": getdate(original.fecha_emision),
				"hoy": ahora_sv().date(),
				"quedan": _por_acreditar(dte, notas),
			}
		),
	}


def fecha_limite(dte):
	"""Hasta cuándo se puede ajustar el DTE con una nota de crédito, o None si ya no se puede o la empresa no las emite."""
	if (
		dte.estado != PROCESADO
		or conf.NOTA_CREDITO != factura.AJUSTE.get(dte.tipo_dte)
		or conf.NOTA_CREDITO not in datos.tipos(dte.empresa)
	):
		return None
	limite = reglas.limite(getdate(dte.fecha_emision))
	return limite if ahora_sv().date() <= limite else None
