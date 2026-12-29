"""El «Resumen del período» (ESP-017): cuántos DTE hay por tipo y estado, y cuánto suman los que tienen sello, para compararlos
con los libros de IVA. Lee los montos copiados al registro DTE; no abre ningún JSON ni escribe nada."""

import frappe
from frappe.query_builder.functions import Count, Sum
from pypika.terms import Case

from erpnext_dte_sv import recibidos
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DE_ORIGEN,
	DT,
	INVALIDACION,
	INVALIDADO,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
)
from erpnext_dte_sv.reglas import documento, montos, turismo
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA

CON_SELLO = (PROCESADO, INVALIDADO)
SIN_SELLO = (PENDIENTE, TRANSMITIENDO, CONTINGENCIA, RECHAZADO)


def con_sello(p):
	"""(filas, cifras) de la tabla «Montos con sello»."""
	filas, cifras = montos.resumen(
		_generados(p) + _invalidados(p) + _consignacion(p),
		frappe.db.count(DT, {**p.filtros(), "clase": ["in", DE_ORIGEN], "estado": ["in", SIN_SELLO]}),
	)
	propios = {
		montos.SIN_SELLO: {"clase": ["in", DE_ORIGEN], "estado": ["in", SIN_SELLO]},
		montos.DESPUES_DEL_CIERRE: {
			"clase": ["in", (*DE_ORIGEN, INVALIDACION)],
			"estado": ["in", CON_SELLO],
			"fecha_procesamiento": [">=", str(p.siguiente)],
		},
	}
	for fila in filas:
		if fila["documento"] in propios:
			fila["filtros"] = {**p.filtros(), **propios[fila["documento"]]}
		elif "tipo_dte" in (fila.get("filtros") or {}):
			fila["filtros"] |= {**p.filtros(), "estado": ["in", CON_SELLO]}
	return filas, cifras


def cantidades(p):
	t = frappe.qb.DocType(DT)
	return [
		{**fila, "filtros": {**p.filtros(), **fila["filtros"]}}
		for fila in montos.cantidades(
			frappe.qb.from_(t)
			.select(t.clase, t.tipo_dte, t.estado, Count("*"))
			.where(p.de(t))
			.groupby(t.clase, t.tipo_dte, t.estado)
			.run()
		)
	]


def _tarde(t, p):
	return Case().when(t.fecha_procesamiento >= p.siguiente, 1).else_(0).as_("tarde")


def _con_decimales(fila):
	return {**fila, **{campo: documento.r(fila[campo] or 0) for campo in montos.CAMPOS}}


def _generados(p):
	t = frappe.qb.DocType(DT)
	claves = [
		t.tipo_dte.as_("tipo"),
		Case().when(t.mandante.isnull() | (t.mandante == ""), 0).else_(1).as_("con_mandante"),
		_tarde(t, p),
		# Separan los ajustes de cada grupo (montos.SEGUN_SU_MONTO).
		(t.monto_exportacion > 0).as_("exporta"),
		(t.monto_otro > 0).as_("otro"),
	]
	filas = (
		frappe.qb.from_(t)
		.select(*claves, Count("*").as_("cuantos"), *(Sum(t[campo]).as_(campo) for campo in montos.CAMPOS))
		.where(p.de(t) & t.clase.isin(DE_ORIGEN) & t.estado.isin(CON_SELLO))
		.groupby(*(frappe.qb.Field(c.alias) for c in claves))
		.run(as_dict=True)
	)
	return [_con_decimales(f) for f in filas]


def _invalidados(p):
	"""Una línea por invalidación, en la fecha de su evento. La que se hizo fuera del conector no tiene evento: resta en la fecha
	de su DTE."""
	d, ev = frappe.qb.DocType(DT).as_("d"), frappe.qb.DocType(DT).as_("ev")
	campos = [d.tipo_dte.as_("tipo"), d.mandante.as_("con_mandante"), d.fecha_emision.as_("de")]
	campos += [d[campo] for campo in montos.CAMPOS]
	con_evento = (
		frappe.qb.from_(ev)
		.join(d)
		.on(d.name == ev.dte_invalidado)
		.select(ev.name.as_("nombre"), _tarde(ev, p), *campos)
		.where(p.de(ev) & (ev.clase == INVALIDACION) & (ev.estado == PROCESADO))
		.run(as_dict=True)
	)
	fuera = (
		frappe.qb.from_(d)
		.select(d.name.as_("nombre"), *campos)
		.where(p.de(d) & (d.estado == INVALIDADO) & (d.invalidado_fuera == 1))
		.run(as_dict=True)
	)
	return [
		{
			**_con_decimales(f),
			"cuantos": 1,
			"tarde": f.get("tarde"),
			"de": None if p.desde <= f.de <= p.hasta else f.de,
		}
		for f in (*con_evento, *fuera)
	]


def _consignacion(p):
	"""Lo que vendió y liquidó un consignatario no lleva DTE propio: el mes y los montos son los de su comprobante de liquidación o,
	mientras no esté en Documentos recibidos, los de la factura de ERPNext."""
	lineas = {montos.CLE_RECIBIDO: _liquidado_con_cle(p)}
	if p.ambiente == p.ambiente_en_uso:
		lineas[montos.SIN_CLE] = _liquidado_sin_cle(p)
	return [
		_con_decimales(
			{
				**dict.fromkeys(montos.CAMPOS, 0),
				"monto_otro": valor,
				"monto_iva": iva,
				"tipo": None,
				"linea": linea,
				"con_mandante": False,
				"tarde": False,
				"cuantos": cuantos,
			}
		)
		for linea, (cuantos, valor, iva) in lineas.items()
		if cuantos
	]


def _liquidadas(p):
	"""(t, condición) de las facturas de venta en consignación liquidada de la empresa y del establecimiento elegido."""
	t = frappe.qb.DocType("Sales Invoice")
	condicion = (t.company == p.empresa) & (t.docstatus == 1) & (t.dte_operacion == LIQUIDADA)
	return t, condicion & (t.dte_establecimiento == p.establecimiento) if p.establecimiento else condicion


def _liquidado_con_cle(p):
	"""(cuántos, valor sin IVA, IVA) de los comprobantes del período. Uno enlazado a dos facturas cuenta una vez."""
	t, liquidadas = _liquidadas(p)
	r, enlace, consulta = recibidos.cle_de_las_ventas()
	cle = (
		consulta.join(t)
		.on(t.name == enlace.documento)
		.select(r.name, r.valor_liquidado, r.iva_liquidado)
		.distinct()
		.where(
			liquidadas
			& (r.empresa == p.empresa)
			& (r.ambiente == p.ambiente)
			& r.fecha_emision.between(p.desde, p.hasta)
		)
		.run()
	)
	return len(cle), sum(valor for _, valor, _ in cle), sum(iva for *_, iva in cle)


def _liquidado_sin_cle(p):
	t, liquidadas = _liquidadas(p)
	_, enlace, con_cle = recibidos.cle_de_las_ventas()
	del_periodo = (
		liquidadas & t.posting_date.between(p.desde, p.hasta) & t.name.notin(con_cle.select(enlace.documento))
	)
	cuantos, valor, impuestos = (
		frappe.qb.from_(t)
		.select(Count("*"), Sum(t.base_net_total), Sum(t.base_total_taxes_and_charges))
		.where(del_periodo)
		.run()[0]
	)
	fila, cuenta = frappe.qb.DocType("Sales Taxes and Charges"), frappe.qb.DocType("Account")
	((no_es_iva,),) = (
		frappe.qb.from_(t)
		.join(fila)
		.on((fila.parent == t.name) & (fila.parenttype == "Sales Invoice"))
		.join(cuenta)
		.on(cuenta.name == fila.account_head)
		.select(Sum(fila.base_tax_amount_after_discount_amount))
		.where(del_periodo & ((cuenta.dte_tributo == turismo.TRIBUTO) | (cuenta.dte_cargo_sin_impuesto == 1)))
		.run()
	)
	return cuantos, valor, (impuestos or 0) - (no_es_iva or 0)
