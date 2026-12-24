"""El «Resumen del período» (ESP-017): cuántos DTE hay por tipo y estado, y cuánto suman los que tienen sello, para compararlos
con los libros de IVA. Lee los montos copiados al registro DTE; no abre ningún JSON ni escribe nada."""

import frappe
from frappe.query_builder.functions import Count, Sum
from frappe.utils import add_days, flt, getdate
from pypika.terms import Case

from erpnext_dte_sv import datos, panel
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
from erpnext_dte_sv.reglas import documento, montos
from erpnext_dte_sv.reglas import panel as limites
from erpnext_dte_sv.reglas.configuracion import PRODUCCION
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA

CON_SELLO = (PROCESADO, INVALIDADO)
SIN_SELLO = (PENDIENTE, TRANSMITIENDO, CONTINGENCIA, RECHAZADO)


class Periodo:
	"""Lo que se eligió en los filtros, ya revisado: la empresa, sus fechas, el ambiente y, si se eligió, el establecimiento."""

	def __init__(self, filtros):
		panel.revisar_acceso(filtros["empresa"])
		self.empresa = filtros["empresa"]
		self.desde, self.hasta = getdate(filtros["desde"]), getdate(filtros["hasta"])
		datos.error(limites.error_de_rango(self.desde, self.hasta))
		self.ambiente_en_uso = frappe.db.get_value(panel.EMISOR, self.empresa, "ambiente")
		# Un emisor que todavía está en Pruebas no tiene otro ambiente que elegir.
		en_produccion = self.ambiente_en_uso == PRODUCCION
		self.ambiente = (en_produccion and filtros.get("ambiente")) or self.ambiente_en_uso
		self.establecimiento = filtros.get("establecimiento")
		self.siguiente = add_days(self.hasta, 1)

	def filtros(self):
		"""Los de la lista «DTE y eventos»."""
		return {
			"empresa": self.empresa,
			"ambiente": self.ambiente,
			"fecha_emision": ["Between", [str(self.desde), str(self.hasta)]],
			**({"establecimiento": self.establecimiento} if self.establecimiento else {}),
		}

	def de(self, t):
		"""La condición sobre el registro t."""
		condicion = (
			(t.empresa == self.empresa)
			& (t.ambiente == self.ambiente)
			& t.fecha_emision.between(self.desde, self.hasta)
		)
		return condicion & (t.establecimiento == self.establecimiento) if self.establecimiento else condicion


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
	"""Las facturas de lo que vendió y liquidó un consignatario: no llevan DTE propio, y sus montos son los de ERPNext."""
	if p.ambiente != p.ambiente_en_uso:
		return []
	filtros = {
		"company": p.empresa,
		"docstatus": 1,
		"dte_operacion": LIQUIDADA,
		"posting_date": ["between", [p.desde, p.hasta]],
		**({"dte_establecimiento": p.establecimiento} if p.establecimiento else {}),
	}
	facturas = frappe.get_all(
		"Sales Invoice", filters=filtros, fields=["name", "base_net_total", "base_total_taxes_and_charges"]
	)
	if not facturas:
		return []
	suman = {"monto_otro": "base_net_total", "monto_iva": "base_total_taxes_and_charges"}
	return [
		_con_decimales(
			{
				**dict.fromkeys(montos.CAMPOS, 0),
				**{campo: sum(flt(f[de]) for f in facturas) for campo, de in suman.items()},
				"tipo": None,
				"con_mandante": False,
				"tarde": False,
				"cuantos": len(facturas),
			}
		)
	]
