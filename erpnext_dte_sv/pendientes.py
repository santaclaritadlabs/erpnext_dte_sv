"""«Por atender» (ESP-017): junta de cada parte del conector lo que necesita que una persona haga algo. Qué se atiende y cuándo
vence lo decide reglas/pendientes.py. Lo usan Inicio, Por atender y su reporte."""

import frappe
from frappe.utils import get_datetime, now_datetime

from erpnext_dte_sv import asuetos, contingencia, datos, liquidacion, relacionados, respaldo_correo
from erpnext_dte_sv.archivos import CONSTANCIA
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.invalidacion_base import EN_CURSO
from erpnext_dte_sv.registro import DE_ORIGEN, DT, INVALIDACION, PENDIENTE, PROCESADO, RECHAZADO
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import constancia_renta as rcr
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import originales as ro
from erpnext_dte_sv.reglas import pendientes as reglas
from erpnext_dte_sv.reglas import recibidos as rrec
from erpnext_dte_sv.reglas import recuperacion as rrc
from erpnext_dte_sv.reglas import relacionados as rr


def _hora(valor):
	return get_datetime(valor) if valor else None


def asuntos(empresa):
	"""Todos los asuntos de la empresa en el ambiente que usa hoy, en el orden en que se atienden. No revisa permisos."""
	ahora, ambiente = ahora_sv(), frappe.db.get_value("Emisor DTE", empresa, "ambiente")
	dtes = _por_corregir(empresa, ambiente)
	juntos = [
		*(reglas.del_dte(d, ahora) for d in dtes),
		reglas.del_emisor(empresa, dtes),
		*(
			reglas.de_la_numeracion(serie)
			for serie in frappe.get_all(
				reglas.CORRELATIVO, {"empresa": empresa, "detenida": 1}, pluck="name", order_by="name"
			)
		),
		_correo_de_respaldo(empresa),
		*_contingencias(empresa, ambiente, ahora),
		*_invalidaciones(empresa, ambiente),
		*_entregas(empresa),
		*_liquidaciones(empresa, ahora.date()),
		*_recibidos_sin_sello(empresa, ambiente),
		*_recuperados(empresa, ambiente),
		*_invalidaciones_sin_dte(empresa, ambiente),
		*_constancias_sin_registro(empresa, ambiente),
	]
	return reglas.ordenar([a for a in juntos if a], ahora)


def _correo_de_respaldo(empresa):
	em = frappe.db.get_value("Emisor DTE", empresa, ["copia_correo", "fallos_correo_respaldo"], as_dict=True)
	if not em.copia_correo:
		return None
	return reglas.del_correo_de_respaldo(
		empresa,
		respaldo_correo.sin_copia(empresa),
		em.fallos_correo_respaldo,
		en_la_cola=respaldo_correo.detenidos_en_la_cola(empresa),
	)


def _validados(dtes):
	"""Los DTE cuyo documento de origen sigue validado: uno cancelado ya no pide nada."""
	por_tipo = {}
	for d in dtes:
		por_tipo.setdefault(d.documento_tipo, set()).add(d.documento)
	validados = {
		(tipo, nombre)
		for tipo, nombres in por_tipo.items()
		for nombre in frappe.get_all(tipo, filters={"name": ["in", nombres], "docstatus": 1}, pluck="name")
	}
	return [d for d in dtes if (d.documento_tipo, d.documento) in validados]


def rechazados(empresa, ambiente):
	"""Los DTE rechazados que nadie ha corregido."""
	return [d for d in _por_corregir(empresa, ambiente) if d.estado == RECHAZADO]


def _por_corregir(empresa, ambiente):
	dtes = _validados(
		frappe.get_all(
			DT,
			filters={
				"empresa": empresa,
				"ambiente": ambiente,
				"clase": ["in", DE_ORIGEN],
				"estado": ["in", (PENDIENTE, RECHAZADO)],
				"dte_nuevo": ["is", "not set"],
			},
			fields=[
				"name",
				"estado",
				"motivo_espera",
				"situacion",
				"corregir_hasta",
				"descripcion_msg",
				"receptor",
				"documento_tipo",
				"documento",
			],
		)
	)
	observaciones = {
		o.parent: o.campo or o.texto
		for o in frappe.get_all(
			"DTE Observacion",
			filters={"parent": ["in", [d.name for d in dtes if d.estado == RECHAZADO]], "parenttype": DT},
			fields=["parent", "campo", "texto"],
			order_by="idx desc",  # queda la primera
		)
	}
	for d in dtes:
		d.motivo = observaciones.get(d.name) or d.descripcion_msg or "el MH no dijo el motivo"
		d.corregir_hasta = _hora(d.corregir_hasta)
	return dtes


def _contingencias(empresa, ambiente, ahora):
	for c in frappe.get_all(
		contingencia.CT,
		filters={
			"empresa": empresa,
			"ambiente": ambiente,
			"estado": ["in", [e for e in contingencia.ABIERTAS if e != rc.ACTIVA]],
		},
		fields=["name", "estado", "evento_hasta", "prorroga_hasta"],
	):
		c.evento_hasta, c.prorroga_hasta = _hora(c.evento_hasta), _hora(c.prorroga_hasta)
		limites = [
			plazo for _, _, plazo, afectados in contingencia.limites(c.name, c.evento_hasta) if afectados
		]
		yield reglas.de_la_contingencia(c, limites, ahora)


def _invalidaciones(empresa, ambiente):
	eventos = frappe.get_all(
		DT,
		filters={
			"empresa": empresa,
			"ambiente": ambiente,
			"clase": INVALIDACION,
			"estado": ["in", EN_CURSO],
		},
		fields=[
			"estado",
			"motivo_espera",
			"sin_respuesta_desde",
			"factura_reemplazo",
			"dte_invalidado.transmitir_invalidacion_hasta as transmitir",
			"dte_invalidado.invalidar_hasta as invalidar",
			"dte_invalidado.receptor as receptor",
			"dte_invalidado.documento_tipo as documento_tipo",
			"dte_invalidado.documento as documento",
		],
	)
	for ev in eventos:
		ev.transmitir, ev.invalidar = _hora(ev.transmitir), _hora(ev.invalidar)
		desde = _hora(ev.sin_respuesta_desde)
		ev.sin_respuesta = now_datetime() - desde if desde else None
		yield reglas.de_la_invalidacion(ev)


def _entregas(empresa):
	if not datos.emite(empresa, conf.REMISION):
		return
	lista = asuetos.del_emisor(empresa)
	for e in relacionados.sin_facturar(empresa):
		yield reglas.de_la_entrega(e.name, e.customer_name, rr.limite(e.fecha_emision, lista))


def _liquidaciones(empresa, hoy):
	if not datos.emite(empresa, conf.LIQUIDACION):
		return
	for mes in reglas.meses_por_liquidar(hoy, asuetos.del_emisor(empresa)):
		for mandante in liquidacion.sin_liquidar(empresa, mes[0]):
			nombre = frappe.get_cached_value("Customer", mandante, "customer_name")
			yield reglas.por_liquidar(empresa, mandante, nombre, mes)


def _recibidos_sin_sello(empresa, ambiente):
	filtros = {"empresa": empresa, "ambiente": ambiente, "clase": rrec.DTE, "estado": rrec.SIN_SELLO}
	for r in frappe.get_all(rrec.DOCTYPE, filtros, ["name", "emisor_nombre"], order_by="fecha_emision, name"):
		yield reglas.del_recibido(r.name, r.emisor_nombre)


def _invalidaciones_sin_dte(empresa, ambiente):
	filtros = {"empresa": empresa, "ambiente": ambiente, "clase": INVALIDACION, "recuperado": 1}
	for ev in frappe.get_all(DT, filtros, ["name", "titulo", "dte_invalidado"], order_by="name"):
		if not frappe.db.exists(DT, ev.dte_invalidado):
			yield reglas.de_la_invalidacion_recuperada(ev.name, ev.titulo)


def _constancias_sin_registro(empresa, ambiente):
	c = frappe.qb.DocType(CONSTANCIA)
	for tipo in ("Purchase Invoice", "Payment Entry"):
		doc = frappe.qb.DocType(tipo)
		yield from map(
			reglas.de_la_constancia,
			frappe.qb.from_(c)
			.join(doc)
			.on((c.documento_tipo == tipo) & (c.documento == doc.name) & (doc.docstatus == 2))
			.select(c.name, c.nombre_del_proveedor, c.documento_tipo, c.documento)
			.where((c.empresa == empresa) & (c.ambiente == ambiente) & c.estado.notin(rcr.SIN_VALOR))
			.orderby(c.name)
			.run(as_dict=True),
		)


def _recuperados(empresa, ambiente):
	dtes = frappe.get_all(
		DT,
		filters={
			"empresa": empresa,
			"ambiente": ambiente,
			"clase": ["in", DE_ORIGEN],
			"estado": PROCESADO,
			"recuperado": 1,
			"documento": ["is", "not set"],
		},
		fields=["name", "tipo_dte", "numero_control", "receptor", "fecha_emision", "documento_validado"],
		order_by="fecha_emision, hora_emision, name",
	)
	for d in dtes:
		d.documento = rd.leer(d.documento_validado)
	borradores = {
		b.dte_recuperado: (doctype, b.name)
		for doctype in conf.DOCTYPES_DE_ORIGEN
		if dtes
		for b in frappe.get_all(
			doctype,
			{"dte_recuperado": ["in", [d.name for d in dtes]], "docstatus": 0},
			["name", "dte_recuperado"],
		)
	}
	for d in rrc.por_registrar(dtes):
		if d.tipo_dte not in conf.AJUSTES:
			yield reglas.del_recuperado(d, borrador=borradores.get(d.name))
			continue
		ajustado = ro.relacionado(d.documento)
		original = frappe.db.get_value(DT, ajustado, ["name", "documento"], as_dict=True)
		if not original or original.documento:  # si solo le falta su factura, primero se registra esa
			yield reglas.del_recuperado(d, borrador=borradores.get(d.name), falta_el_original=not original)
