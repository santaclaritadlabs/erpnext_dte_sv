"""«Conciliación» (ESP-017): cruza los documentos validados de ERPNext con sus DTE para encontrar lo que no llegó al MH. Decide si un
documento lleva DTE con las mismas funciones que usa el conector al validarlo. Solo lee."""

import json

import frappe
from frappe import _dict
from frappe.query_builder.functions import Min
from frappe.utils import get_datetime, get_first_day, get_last_day, now_datetime

from erpnext_dte_sv import datos, descarga, emision_validar, panel, recibidos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.registro import DE_ORIGEN, DT
from erpnext_dte_sv.reglas import conciliacion as reglas
from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas import recibidos as reglas_recibidos
from erpnext_dte_sv.reglas.caja import corregida_por
from erpnext_dte_sv.reglas.configuracion import (
	CONTRAPARTE,
	DOCTYPES_DE_ORIGEN,
	DOCUMENTOS,
	ENTREGA,
	LIQUIDACION_A_MANDANTE,
	NOMBRES,
	ORIGENES,
	TRANSFERENCIA,
)
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.reglas.plazos import periodo

# Las tablas que hacen falta para saber si un documento lleva DTE; las de los demás no se leen.
TABLAS = {
	"Purchase Invoice": {"items": "Purchase Invoice Item", "taxes": "Purchase Taxes and Charges"},
	TRANSFERENCIA: {"items": "Stock Entry Detail"},
}
TOTAL = {TRANSFERENCIA: "total_outgoing_value", LIQUIDACION_A_MANDANTE: "total"}
# De aquí sale cuándo se validó un documento: ERPNext escribe estos asientos al validarlo.
ASIENTOS = {
	"Sales Invoice": "GL Entry",
	"Purchase Invoice": "GL Entry",
	ENTREGA: "Stock Ledger Entry",
	TRANSFERENCIA: "Stock Ledger Entry",
}
DEL_DTE = (
	"name",
	"tipo_dte",
	"estado",
	"ambiente",
	"fecha_emision",
	"descripcion_msg",
	"validado_por",
	"creation",
)


def historia(empresa):
	"""Cuándo estuvo activo el emisor y en qué ambiente, de la bitácora. En hora de El Salvador."""
	lineas = frappe.get_all(
		"Bitacora DTE",
		filters={
			"cadena": empresa,
			"tipo": "Cambio de configuración",
			"detalle": ["like", '%"Emisor DTE"%'],
		},
		fields=["fecha", "detalle"],
		order_by="numero asc",
	)
	detalles = [(get_datetime(l.fecha), json.loads(l.detalle)) for l in lineas]
	return reglas.historia(
		[(fecha, d.get("cambios") or {}) for fecha, d in detalles if d["documento"][0] == panel.EMISOR]
	)


def conciliar(p, doctype=None):
	"""(filas, saldos iniciales) del período p. doctype: solo ese documento, o todos."""
	emisor = _Emisor(p)
	filas, saldos = [], 0
	for dt in [doctype] if doctype else DOCTYPES_DE_ORIGEN:
		documentos, dtes = _documentos(dt, p), _dtes(dt, p)
		sustituidos = _sustituidos(dt, p)
		incompletas = _incompletas(documentos, dtes, emisor) if dt == "Purchase Invoice" else {}
		for nombre, suyos in dtes.items():
			filas += _con_dte(
				documentos[nombre], suyos, sustituidos.get(nombre), incompletas.get(nombre), emisor
			)
		for d, doc in _que_no_tienen(dt, {n: d for n, d in documentos.items() if n not in dtes}, emisor):
			saldo = datos.es_saldo_inicial(doc)
			saldos += saldo
			filas += _sin_dte(d, doc, sustituidos.get(d.name), emisor, saldo=saldo)
		filas += _sin_recibido(dt, documentos, emisor)
	return sorted(
		filas, key=lambda f: (reglas.ORDEN.index(f["situacion"]), f["fecha"], f["documento"])
	), saldos


class _Emisor:
	def __init__(self, p):
		e = frappe.db.get_value(panel.EMISOR, p.empresa, ["activo", "ambiente", "activo_desde"], as_dict=True)
		self.empresa, self.ambiente, self.activo_desde = p.empresa, p.ambiente, e.activo_desde
		self.tipos = datos.tipos(p.empresa)
		self.cambios = historia(p.empresa)
		self.hoy = reglas.Cambio(None, bool(e.activo), e.ambiente)
		self.desfase = ahora_sv() - now_datetime()

	def al(self, momento):
		"""Cómo estaba en ese momento, dado en la hora del sitio."""
		return reglas.en_ese_momento(self.cambios, momento + self.desfase, self.hoy)

	def anterior(self, momento):
		return not self.activo_desde or momento + self.desfase < self.activo_desde


# --- Lecturas ---


def _del_periodo(doctype, t, p):
	condicion = (t.company == p.empresa) & t.posting_date.between(p.desde, p.hasta)
	if doctype == TRANSFERENCIA:  # las demás entradas de inventario no trasladan bienes
		condicion &= t.purpose == "Material Transfer"
	return condicion & (t.dte_establecimiento == p.establecimiento) if p.establecimiento else condicion


def _documentos(doctype, p):
	"""{nombre: documento} de los validados y los cancelados."""
	t = frappe.qb.DocType(doctype)
	consulta = frappe.qb.from_(t)
	if doctype == TRANSFERENCIA:
		cliente = frappe.qb.DocType("Customer")
		consulta = consulta.left_join(cliente).on(cliente.name == t.dte_cliente)
		contraparte = cliente.customer_name
	else:
		contraparte = t[f"{CONTRAPARTE[doctype]}_name"]
	filas = (
		consulta.select(
			t.name,
			t.docstatus,
			t.posting_date,
			t.creation,
			t[TOTAL.get(doctype, "base_grand_total")].as_("total"),
			contraparte.as_("contraparte"),
		)
		.where(_del_periodo(doctype, t, p) & t.docstatus.isin((1, 2)))
		.run(as_dict=True)
	)
	return {f.name: _dict(f, doctype=doctype) for f in filas}


def _dtes(doctype, p):
	"""{documento: sus DTE}, sin los que otro reemplazó."""
	t, d = frappe.qb.DocType(doctype), frappe.qb.DocType(DT)
	filas = (
		frappe.qb.from_(t)
		.join(d)
		.on((d.documento == t.name) & (d.documento_tipo == doctype))
		.select(d.documento, *(d[c] for c in DEL_DTE))
		.where(
			_del_periodo(doctype, t, p)
			& t.docstatus.isin((1, 2))
			& d.clase.isin(DE_ORIGEN)
			& (d.dte_nuevo.isnull() | (d.dte_nuevo == ""))
		)
		.run(as_dict=True)
	)
	por_documento = {}
	for f in filas:
		por_documento.setdefault(f.documento, []).append(f)
	return por_documento


def _sustituidos(doctype, p):
	"""{documento: motivo} de los que otro validado corrigió o reemplazó: la operación la lleva el nuevo."""
	motivos = {}
	for campo, motivo in (("dte_corrige_a", corregida_por), ("dte_reemplaza_a", reglas.reemplazada_por)):
		if not frappe.get_meta(doctype).has_field(campo):
			continue
		original, nuevo = frappe.qb.DocType(doctype).as_("original"), frappe.qb.DocType(doctype).as_("nuevo")
		pares = (
			frappe.qb.from_(original)
			.join(nuevo)
			.on(nuevo[campo] == original.name)
			.select(original.name, nuevo.name)
			.where(_del_periodo(doctype, original, p) & (nuevo.docstatus == 1))
			.run()
		)
		motivos.update({nombre: motivo(por) for nombre, por in pares})
	return motivos


def _enteros(doctype, nombres):
	"""Los documentos como los lee el conector al validarlos, en pocas consultas. Solo traen las tablas de TABLAS."""
	if not nombres:
		return []
	tablas = {}
	for campo, hija in TABLAS.get(doctype, {}).items():
		for fila in frappe.get_all(
			hija, filters={"parent": ["in", nombres], "parenttype": doctype}, fields=["*"]
		):
			tablas.setdefault(fila.parent, {}).setdefault(campo, []).append(fila)
	return [
		frappe.get_doc({**f, "doctype": doctype, **tablas.get(f.name, {})})
		for f in frappe.get_all(doctype, filters={"name": ["in", nombres]}, fields=["*"])
	]


def _que_se_revisan(doctype, documentos, emisor):
	"""{nombre: fila} de los validados, con cuándo y por quién. Sin los de antes de activar el emisor ni los que se validaron en el
	otro ambiente."""
	nombres = [n for n, d in documentos.items() if d.docstatus == 1]
	validados, filas = _validados(doctype, nombres), {}
	for nombre in nombres:
		momento, por = validados.get(nombre, (documentos[nombre].creation, None))
		if not emisor.anterior(momento) and emisor.al(momento).ambiente == emisor.ambiente:
			filas[nombre] = _dict(documentos[nombre], momento=momento, validado_por=por)
	return filas


def _que_no_tienen(doctype, sin_dte, emisor):
	"""[(fila, documento)] de los validados sin DTE."""
	filas = _que_se_revisan(doctype, sin_dte, emisor)
	return [(filas[doc.name], doc) for doc in _enteros(doctype, list(filas))]


def _sin_recibido(doctype, documentos, emisor):
	"""Las filas de las compras sin el documento de su proveedor o sin su PDF y de las ventas en consignación liquidadas sin su CLE."""
	if doctype not in FALTA_RECIBIDO or not documentos:
		return []
	faltan = FALTA_RECIBIDO[doctype](list(documentos))
	revisadas = _que_se_revisan(doctype, {n: documentos[n] for n in faltan}, emisor)
	return [_fila(d, faltan[n], reglas.MOTIVO_DEL_RECIBIDO[faltan[n]]) for n, d in revisadas.items()]


def _compras_sin_documento(nombres):
	compras = frappe.get_all(
		"Purchase Invoice",
		filters={
			"name": ["in", nombres],
			"docstatus": 1,
			"is_opening": "No",
		},
		fields=[
			"name",
			"dte_tipo_dte",
			"supplier.dte_sujeto_excluido as excluido",
			"supplier.dte_domiciliado as domiciliado",
			"dte_documento_recibido.estado as recibido",
			"dte_documento_recibido.descargables as archivos",
		],
	)
	faltan = {
		c.name: reglas.que_recibido_falta(
			domiciliado=c.domiciliado,
			tiene=c.recibido not in (None, reglas_recibidos.INVALIDADO),
			con_pdf=reglas_recibidos.tiene_pdf(c.archivos),
		)
		for c in compras
		if not reglas_recibidos.la_emite_la_empresa(c.excluido, c.domiciliado, c.dte_tipo_dte)
	}
	return {nombre: situacion for nombre, situacion in faltan.items() if situacion}


def _ventas_sin_cle(nombres):
	liquidadas = frappe.get_all(
		"Sales Invoice",
		filters={"name": ["in", nombres], "docstatus": 1, "dte_operacion": LIQUIDADA},
		pluck="name",
	)
	if not liquidadas:
		return {}
	_, enlace, con_cle = recibidos.cle_de_las_ventas()
	tienen = con_cle.select(enlace.documento).where(enlace.documento.isin(liquidadas)).run(pluck=True)
	return dict.fromkeys(set(liquidadas) - set(tienen), reglas.SIN_CLE)


# Qué recibe la empresa por cada documento: {nombre: situación} de los que no lo tienen.
FALTA_RECIBIDO = {"Purchase Invoice": _compras_sin_documento, "Sales Invoice": _ventas_sin_cle}


def _validados(doctype, nombres):
	"""{documento: (cuándo se validó, quién)}."""
	if doctype not in ASIENTOS or not nombres:
		return {}
	t = frappe.qb.DocType(ASIENTOS[doctype])
	filas = (
		frappe.qb.from_(t)
		.select(t.voucher_no, Min(t.creation), Min(t.owner))
		.where((t.voucher_type == doctype) & t.voucher_no.isin(nombres))
		.groupby(t.voucher_no)
		.run()
	)
	return {nombre: (momento, por) for nombre, momento, por in filas}


def _incompletas(documentos, dtes, emisor):
	"""{compra: tipo que falta} de las que llevan dos DTE y solo tienen uno."""
	con_uno = {}
	for nombre, suyos in dtes.items():
		tipos = {d.tipo_dte for d in suyos}
		for par in factura.SEGUNDO.items():
			if len(tipos.intersection(par)) == 1 and documentos[nombre].docstatus == 1:
				con_uno[nombre] = (*par, par[0] in tipos)
	faltan = {}
	for doc in _enteros("Purchase Invoice", list(con_uno)):
		primero, segundo, tiene_el_primero = con_uno[doc.name]
		doc.dte_tipo_dte = primero
		if tiene_el_primero and emision_validar.segundo(doc):
			faltan[doc.name] = segundo
		elif not tiene_el_primero and primero in datos.habilitados(doc, emisor.tipos):
			faltan[doc.name] = primero
	return faltan


# --- Un documento ---


def _con_dte(d, dtes, sustituido, falta, emisor):
	al_validar = emisor.al(min(x.creation for x in dtes))
	if al_validar.ambiente != emisor.ambiente and not any(x.ambiente == emisor.ambiente for x in dtes):
		return []
	if d.docstatus == 2:
		return [_fila(d, *resultado) for resultado in reglas.del_cancelado(dtes, emisor.ambiente)]
	por_tipo = {}
	for x in dtes:
		por_tipo.setdefault(x.tipo_dte, []).append(x)
	resultados = [reglas.del_tipo(suyos, emisor.ambiente) for suyos in por_tipo.values()]
	if sustituido and not any(situacion == reglas.SELLADO for situacion, *_ in resultados):
		return [_fila(d, reglas.NO_LLEVA, sustituido)]
	filas = [_fila(d, *resultado) for resultado in resultados]
	return [*filas, _fila(d, *reglas.sin_ninguno(al_validar), falta)] if falta else filas


def _sin_dte(d, doc, sustituido, emisor, *, saldo):
	if sustituido:
		return [_fila(d, reglas.NO_LLEVA, sustituido)]
	if habilitados := datos.habilitados(doc, emisor.tipos):
		if doc.dte_tipo_dte not in habilitados:
			doc.dte_tipo_dte = habilitados[0]
		segundo = emision_validar.segundo(doc)
		tipos = [doc.dte_tipo_dte, *([segundo.dte_tipo_dte] if segundo else [])]
		return [_fila(d, *reglas.sin_ninguno(emisor.al(d.momento)), tipo) for tipo in tipos]
	motivo = reglas.por_que_no_lleva(
		{
			"doctype": d.doctype,
			"es_devolucion": bool(doc.get("is_return")),
			**{campo: doc.get(campo) for campo in factura.SIN_DTE},
			"saldo_inicial": saldo,
			"liquidada": datos.venta_liquidada(doc),
			"interna": datos.entrega_interna(doc),
			"con_tipos": any(dt == d.doctype and tipo in emisor.tipos for dt, _, tipo in ORIGENES),
		}
	)
	return [_fila(d, reglas.NO_LLEVA, motivo)]


def _fila(d, situacion, motivo, dte=None, tipo=None):
	dte = dte or _dict()
	return {
		"situacion": situacion,
		"doctype": d.doctype,
		"documento": d.name,
		"contraparte": d.contraparte,
		"total": d.total,
		"motivo": motivo,
		"accion": reglas.accion(situacion, d.doctype),
		"abre": [DT, dte.name] if situacion.abre == reglas.DTE else [d.doctype, d.name],
		"fecha": d.posting_date,
		"fecha_dte": dte.fecha_emision if dte.fecha_emision != d.posting_date else None,
		"clase": DOCUMENTOS[d.doctype].capitalize(),
		"tipo_dte": NOMBRES.get(tipo or dte.tipo_dte),
		"dte": dte.name,
		"validado_por": dte.validado_por or d.validado_por,
	}


# --- El cierre del mes en «Inicio» ---


@frappe.whitelist()
def cierre(empresa):
	"""Cómo va la Conciliación del mes pasado, o None si el emisor todavía no estaba activo."""
	desde = get_first_day(ahora_sv().date(), d_months=-1)
	p = Periodo({"empresa": empresa, "desde": desde, "hasta": get_last_day(desde)})
	activo_desde = frappe.db.get_value(panel.EMISOR, empresa, "activo_desde")
	if not activo_desde or activo_desde.date() > p.hasta:
		return None
	situaciones = [f["situacion"] for f in conciliar(p)[0]]
	texto, color = reglas.como_va(situaciones)
	return {
		"desde": p.desde,
		"hasta": p.hasta,
		"mes": periodo(p.desde),
		"texto": texto,
		"color": color,
		"recibidos": reglas.como_van_los_recibidos(situaciones),
		"descarga_pedida": descarga.pedida(p),
	}
