"""Notas sobre un crédito fiscal o un comprobante de retención, y retornos sobre una factura (ESP-010), una exportación
(ESP-011) o una factura de sujeto excluido (ESP-012): las revisiones contra el documento original al validarlos, y lo que
la factura original muestra de ellos. Las decisiones están en reglas/notas.py, reglas/nota_retencion.py y reglas/retorno.py."""

import frappe
from frappe import _dict
from frappe.model.mapper import get_mapped_doc
from frappe.utils import add_days, getdate

from erpnext_dte_sv import cargos, compras, datos, invalidacion_base, lectura
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, PROCESADO, de_documento
from erpnext_dte_sv.reglas import cargos as reglas_de_cargos
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import factura, fex, nota_retencion, retorno, tipos
from erpnext_dte_sv.reglas import notas as rn

SI = "Sales Invoice"


def revisar_original(doc):
	"""Una devolución o una nota de débito ajusta un DTE del conector, del mismo cliente y ambiente, y vigente (DTE-NOTA-01 y
	02, DTE-RET-01), dentro de su plazo (DTE-NOTA-03, DTE-RET-02) y con un tipo que la empresa emite."""
	condicion, contraparte = datos.condicion(doc), conf.CONTRAPARTE[doc.doctype]
	original = lectura.original(doc) or _dict()
	datos.error(rn.error_sin_nota_de_debito(condicion, doc.get("return_against"), original.tipo_dte))
	datos.error(
		factura.error_original_fuera_de_fecha(doc.return_against, original.estado, original.motivo_espera)
	)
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
	if original.tipo_dte == conf.EXPORTACION:
		_revisar_aduana(doc)
	if doc.get("dte_recuperado"):  # no se emite: su DTE ya salió dentro del plazo
		return
	tipo = factura.AJUSTE[original.tipo_dte, condicion]
	datos.error(conf.error_empresa_no_emite(doc.company, tipo, datos.tipos(doc.company)))
	datos.error(
		reglas.error_plazo(
			doc.return_against, getdate(original.fecha_emision), getdate(doc.posting_date), _limite(original)
		)
	)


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


def _las_demas(doc, notas):
	"""Sin el DTE que el documento recupera ni los que esperan su documento: ya están sellados, y el tope no los vuelve a contar."""
	recuperado = doc.get("dte_recuperado")
	return [n for n in notas if n.documento and n.name != recuperado] if recuperado else notas


def _resumen(copia):
	return rd.leer(copia)["resumen"]


def _por_acreditar(original, notas):
	"""Lo que las notas dejan sin acreditar del DTE original, según las copias con que se firmaron."""
	tipo, copia = frappe.db.get_value(DT, original, ["tipo_dte", "documento_validado"])
	return tipos.DE_AJUSTE[tipo].por_acreditar(
		_resumen(copia), [(n.tipo_dte, n.estado, _resumen(n.documento_validado)) for n in notas]
	)


def por_acreditar(doc):
	"""(lo que queda por acreditar de la factura original sin contar esta nota de crédito o este retorno, los JSON de los demás
	ajustes que lo rebajan)."""
	original = lectura.original(doc).name
	# La corrección de una nota rechazada reutiliza su registro, que como rechazado ya no cuenta.
	notas = _las_demas(doc, _de(original, bloquear=True))
	return _por_acreditar(original, notas), _previas(notas)


def _previas(notas):
	"""Los JSON de los ajustes vigentes que rebajan el original."""
	return [
		rd.leer(n.documento_validado)
		for n in notas
		if n.tipo_dte != conf.NOTA_DEBITO and rn.tiene_efecto(n.estado)
	]


def cargos_por_devolver(doc):
	"""(los cargos sin impuesto que quedan por devolver de la factura original, si ya tiene devoluciones vigentes). Vacío si su factura no
	tiene un DTE."""
	original = lectura.original(doc)
	if not original:
		return {}, False
	previas = _previas(_las_demas(doc, _de(original.name)))
	return reglas_de_cargos.por_devolver(lectura.documento_original(doc), previas), bool(previas)


def retencion_que_se_revierte(devolucion):
	"""(código, IVA retenido que revierte) de la devolución de una compra con comprobante de retención."""
	original = datos.retencion_original(devolucion).name
	quedan = _por_acreditar(original, _las_demas(devolucion, _de(original)))
	codigo = lectura.codigo_del_comprobante(devolucion)
	return codigo, nota_retencion.ajuste(codigo, compras.base_devuelta(devolucion, codigo), quedan[0])


def avisar_sin_nota(devolucion, retenido):
	"""DTE-CRE-06, a los administradores DTE y a quien valida, si la devolución revierte retención y no lleva nota."""
	if not retenido:
		return
	texto = nota_retencion.aviso_sin_nota(
		{
			"devolucion": devolucion.name,
			"compra": devolucion.return_against,
			"emision": getdate(datos.retencion_original(devolucion).fecha_emision),
			"retenido": retenido,
		}
	)
	datos.aviso(texto)
	asunto = f"[{nota_retencion.CRE_06}] Devolución sin nota de crédito: {devolucion.name}"
	datos.avisar(datos.administradores(), asunto, texto, devolucion.doctype, devolucion.name)


def _del_segundo(doctype, name, principal):
	"""Las notas sobre los demás DTE del documento."""
	return [n for d in de_documento(doctype, name) if d.name != principal for n in _de(d.name)]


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
	if not reglas:
		return {
			"con_seccion": False,
			"con_valor_ajustado": False,
			"seccion": rn.SECCION,
			"filas": [],
			"se_ofrecen": [],
			"con_la_de_erpnext": False,
		}
	notas = _de(dte)
	limite, hoy, quedan = _limite(original), ahora_sv().date(), _por_acreditar(dte, notas)
	de_retencion = original.tipo_dte == conf.RETENCION
	habilitadas = [t for t in factura.ajustes(original.tipo_dte, doctype) if t in emitidas]
	return {
		"con_seccion": bool(habilitadas),
		# El total de una compra no cambia con las notas sobre su retención.
		"con_valor_ajustado": bool(habilitadas) and not de_retencion,
		"con_la_de_erpnext": de_retencion
		and nota_retencion.queda_la_devolucion_de_erpnext(hoy, limite, quedan),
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
			for n in (*notas, *_del_segundo(doctype, name, dte))
		],
		"se_ofrecen": rn.se_ofrecen(
			{
				"estado": original.estado,
				"habilitadas": habilitadas,
				"puede_crear": frappe.has_permission(doctype, "create"),
				"en_invalidacion": bool(invalidacion_base.en_curso(dte)),
				"limite": limite,
				"hoy": hoy,
				"quedan": quedan,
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
		cargos.quitar(nota)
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
