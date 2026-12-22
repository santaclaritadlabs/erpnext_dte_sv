"""«Lista de asuetos del MH» (ESP-010): lee la Holiday List del Emisor DTE, recalcula los plazos en días hábiles cuando
cambia y avisa cuando no alcanza."""

import datetime
from collections import defaultdict

import frappe
from frappe.utils import add_months, get_datetime

from erpnext_dte_sv import bitacora, datos
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import plazos


def leer(lista):
	"""La Holiday List como plazos.Asuetos, o None. Un medio día libre cuenta como hábil."""
	periodo = lista and frappe.db.get_value("Holiday List", lista, ["from_date", "to_date"])
	if not periodo:
		return None
	dias = frappe.get_all("Holiday", filters={"parent": lista, "is_half_day": 0}, pluck="holiday_date")
	return plazos.Asuetos(lista, *periodo, frozenset(dias))


def del_emisor(empresa):
	return leer(frappe.db.get_value("Emisor DTE", empresa, "lista_asuetos"))


def vencimiento(empresa, sello, asuetos):
	"""Fecha y hora en que vence el plazo en días hábiles de un DTE sellado ese día; avisa (DTE-HABIL-01) si la lista no lo cubre."""
	ultimo, cubierto = plazos.limite(sello, asuetos)
	if not cubierto:
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-HABIL-01] Plazo contado sin la lista de asuetos en {empresa}: {plazos.periodo(ultimo)}",
			plazos.msg_habil_01(empresa, asuetos, sello, ultimo),
			nombre=empresa,
		)
	return datetime.datetime.combine(ultimo, plazos.FIN_DEL_DIA)


def recalcular(empresa):
	"""Vuelve a contar «Invalidar hasta» de los DTE de la empresa con plazo en días hábiles, si no venció el que tienen
	o el que les toca con la lista de ahora: un asueto cargado tarde puede alargar un plazo que ya se daba por vencido. El
	plazo depende solo del mes del sello, así que se escribe y se anota en la bitácora una vez por mes."""
	ahora, por_mes = bitacora.ahora_sv(), defaultdict(list)
	for d in frappe.get_all(
		DT,
		filters={
			"empresa": empresa,
			"tipo_dte": ["in", plazos.EN_DIAS_HABILES],
			# El plazo vence el mes siguiente al del sello: los sellos anteriores al mes pasado ya vencieron.
			"fecha_procesamiento": [">=", add_months(ahora.date(), -1).replace(day=1)],
			"invalidar_hasta": ["is", "set"],
		},
		fields=["name", "fecha_procesamiento", "invalidar_hasta"],
		order_by="name",
	):
		por_mes[get_datetime(d.fecha_procesamiento).date().replace(day=1)].append(d)
	asuetos = por_mes and del_emisor(empresa)
	for mes, dtes in sorted(por_mes.items()):
		hasta = datetime.datetime.combine(plazos.limite(mes, asuetos)[0], plazos.FIN_DEL_DIA)
		vigentes = [d for d in dtes if max(hasta, get_datetime(d.invalidar_hasta)) >= ahora]
		if not vigentes:
			continue
		hasta = vencimiento(empresa, mes, asuetos)
		cambian = [d for d in vigentes if get_datetime(d.invalidar_hasta) != hasta]
		if not cambian:
			continue
		frappe.db.set_value(
			DT,
			{"name": ["in", [d.name for d in cambian]]},
			{"transmitir_invalidacion_hasta": hasta, "invalidar_hasta": hasta},
		)
		bitacora.anotar(
			"Plazo de invalidación recalculado",
			empresa,
			detalle={
				"lista": asuetos and asuetos.lista,
				"sellados_en": plazos.periodo(mes),
				"invalidar_hasta": str(hasta),
				"invalidar_hasta_anterior": {d.name: str(d.invalidar_hasta) for d in cambian},
			},
		)


def lista_guardada(doc, method=None):
	"""Al guardar una Holiday List: recalcula los plazos de los emisores que la usan."""
	for empresa in frappe.get_all("Emisor DTE", filters={"lista_asuetos": doc.name}, pluck="name"):
		recalcular(empresa)


def avisar_ano_siguiente():
	"""DTE-HABIL-02, el 1 de diciembre."""
	ano = bitacora.ahora_sv().year + 1
	for e in frappe.get_all(
		"Emisor DTE", filters={"activo": 1, "lista_asuetos": ["is", "set"]}, fields=["name", "lista_asuetos"]
	):
		asuetos = leer(e.lista_asuetos)
		if plazos.falta_el_ano(asuetos, ano):
			datos.avisar(
				datos.administradores_y_tecnicos(),
				f"[DTE-HABIL-02] La lista de asuetos de {e.name} no cubre {ano}",
				plazos.msg_habil_02(e.name, asuetos, ano),
				nombre=e.name,
			)
