"""Notas sobre un crédito fiscal y retornos sobre una factura (ESP-010), una exportación (ESP-011) o una factura de sujeto
excluido (ESP-012): las revisiones contra el documento original al validarlos, y lo que la factura original muestra de
ellos. Las decisiones están en reglas/notas.py y reglas/retorno.py."""

import frappe
from frappe import _dict
from frappe.model.mapper import get_mapped_doc
from frappe.utils import add_days, getdate

from erpnext_dte_sv import datos, invalidacion_envio, lectura
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, PROCESADO
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import factura, fex, retorno, tipos
from erpnext_dte_sv.reglas import notas as rn

SI = "Sales Invoice"


def revisar_original(doc):
	"""Una devolución o una nota de débito ajusta un DTE del conector, del mismo cliente y ambiente, y vigente (DTE-NOTA-01 y
	02, DTE-RET-01), dentro de su plazo (DTE-NOTA-03, DTE-RET-02) y con un tipo que la empresa emite."""
	condicion, contraparte = datos.condicion(doc), conf.CONTRAPARTE[doc.doctype]
	original = lectura.original(doc) or _dict()
	datos.error(rn.error_sin_nota_de_debito(condicion, doc.get("return_against"), original.tipo_dte))
	reglas = tipos.DE_AJUSTE.get(original.tipo_dte, rn)
	ambiente = frappe.db.get_value("Emisor DTE", doc.company, "ambiente")
	datos.error(
		reglas.error_original(
			{
				"condicion": condicion,
				"factura": doc.get("return_against"),
				"tipo": original.tipo_dte,
				"estado": original.estado,
				"contraparte": conf.NOMBRE_DE_CONTRAPARTE[contraparte],
				"mismo_cliente": frappe.db.get_value(
					doc.doctype, doc.get("return_against"), ["company", contraparte]
				)
				== (doc.company, doc.get(contraparte)),
				"mismo_ambiente": original.ambiente == ambiente,
			}
		)
	)
	tipo = factura.AJUSTE[original.tipo_dte, condicion]
	datos.error(conf.error_empresa_no_emite(doc.company, tipo, datos.tipos(doc.company)))
	datos.error(
		reglas.error_plazo(
			doc.return_against, getdate(original.fecha_emision), getdate(doc.posting_date), _limite(original)
		)
	)
	if original.tipo_dte == conf.EXPORTACION:
		_revisar_aduana(doc)


def _revisar_aduana(doc):
	"""DTE-FEX-07: el retorno repite el recinto y el régimen de su exportación, que siguen en los catálogos."""
	catalogos = lectura.catalogos()
	error = fex.error_aduana_sin_catalogo(
		doc.return_against,
		lectura.documento_original(doc)["emisor"],
		catalogos["recintos"],
		catalogos["regimenes"],
	)
	if error:
		datos.fallar_con_copia(doc.company, fex.FEX_07, "Actualizar el conector", error)


def _limite(original):
	"""El último día para emitir una nota o un retorno sobre el DTE. original: name, tipo_dte, fecha_emision y
	retornar_hasta."""
	emision = getdate(original.fecha_emision)
	if not factura.se_retorna(original.tipo_dte):
		return rn.limite(emision)
	if original.retornar_hasta:
		return getdate(original.retornar_hasta)
	# Todavía sin sello: solo corre el plazo desde la emisión.
	copia = rd.leer(frappe.db.get_value(DT, original.name, "documento_validado"))
	return retorno.limite(original.tipo_dte, emision, None, copia["emisor"]["codActividad"]).date()


def _de(original, *, bloquear=False):
	"""Los registros DTE de las notas o los retornos sobre un DTE. Con bloquear, la lectura ve lo último confirmado: dos notas a la vez no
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
	tipo, copia = frappe.db.get_value(DT, original, ["tipo_dte", "documento_validado"])
	return tipos.DE_AJUSTE[tipo].por_acreditar(
		_resumen(copia), [(n.tipo_dte, n.estado, _resumen(n.documento_validado)) for n in notas]
	)


def por_acreditar(doc):
	"""Lo que queda por acreditar de la factura original sin contar esta nota de crédito o este retorno."""
	original = lectura.original(doc).name
	# La corrección de una nota rechazada reutiliza su registro, que como rechazado ya no cuenta.
	return _por_acreditar(original, _de(original, bloquear=True))


@frappe.whitelist()
def de_la_factura(doctype, name):
	"""Lo que una factura con DTE muestra de sus notas o retornos: si la sección aplica, sus textos, una fila por cada uno, y
	los tipos con botón, que reemplazan al de devolución de ERPNext. Una nota o un retorno no se ajusta: no muestra la
	sección ni los botones."""
	frappe.has_permission(doctype, "read", name, throw=True)
	empresa, dte = frappe.db.get_value(doctype, name, ["company", "dte"])
	original = dte and frappe.db.get_value(
		DT, dte, ["name", "tipo_dte", "estado", "fecha_emision", "retornar_hasta"], as_dict=True
	)
	if not original or not datos.emisor_activo(empresa):
		return None
	emitidas = datos.tipos(empresa)
	reglas = tipos.DE_AJUSTE.get(original.tipo_dte)
	if original.tipo_dte == conf.RETENCION:  # su devolución no da un DTE: queda el botón de ERPNext
		return None
	if not reglas:
		return {"con_valor_ajustado": False, "seccion": rn.SECCION, "filas": [], "se_ofrecen": []}
	notas = _de(dte)
	habilitadas = [t for t in factura.ajustes(original.tipo_dte, doctype) if t in emitidas]
	return {
		"con_valor_ajustado": bool(habilitadas),
		"seccion": reglas.SECCION,
		"filas": [
			{
				"tipo": conf.NOMBRES[n.tipo_dte],
				"fecha": n.fecha_emision,
				"referencia": n.numero_control or n.name,
				"monto": _resumen(n.documento_validado)["montoTotalOperacion"],
				"estado": n.estado,
				"doctype": n.documento_tipo,
				"documento": n.documento,
			}
			for n in notas
		],
		"se_ofrecen": rn.se_ofrecen(
			{
				"estado": original.estado,
				"habilitadas": habilitadas,
				"puede_crear": frappe.has_permission(doctype, "create"),
				"en_invalidacion": bool(invalidacion_envio.en_curso(dte)),
				"limite": _limite(original),
				"hoy": ahora_sv().date(),
				"quedan": _por_acreditar(dte, notas),
			}
		),
	}


def todavia_se_ajusta(dte):
	"""(los tipos de nota o el retorno, el último día) con que se puede ajustar el DTE, o None si ya no se puede o la empresa no las
	emite."""
	emitidas = datos.tipos(dte.empresa)
	ajustes = [t for t in factura.ajustes(dte.tipo_dte, dte.documento_tipo) if t in emitidas]
	if not ajustes or dte.estado != PROCESADO or ahora_sv().date() > _limite(dte):
		return None
	return ajustes, _limite(dte)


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
