"""Lee de ERPNext los documentos que un DTE relaciona (ESP-013): las notas de remisión de las entregas de una factura y las
facturas de una entrega. También avisa de las entregas que falta facturar."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import asuetos, datos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT, PROCESADO, nota_que_corrige
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import notas, nre
from erpnext_dte_sv.reglas import relacionados as reglas
from erpnext_dte_sv.reglas.configuracion import AJUSTES, ENTREGA, REMISION, VENTAS


def entrega_de(it):
	"""La entrega de una línea de factura. Una factura de reemplazo la guarda aparte mientras la reemplazada siga validada."""
	return it.get("delivery_note") or it.get("dte_entrega_original")


def _del_documento(doctype, nombre, tipos):
	"""El Relacionado del DTE vigente de un documento, o None. Lanza con DTE-NRE-08 si el MH lo rechazó."""
	codigo = nombre and frappe.db.get_value(doctype, nombre, "dte")
	if codigo and doctype == ENTREGA:
		codigo = nota_que_corrige(codigo) or codigo
	dte = codigo and frappe.db.get_value(DT, codigo, ["tipo_dte", "estado", "fecha_emision"], as_dict=True)
	if not dte or dte.tipo_dte not in tipos or not reglas.vigente(dte.estado):
		return None
	datos.error(reglas.error_rechazado(doctype, nombre, dte.estado))
	return reglas.Relacionado(dte.tipo_dte, codigo, getdate(dte.fecha_emision))


def _por_documento(doctype, nombres, tipos):
	return {n: _del_documento(doctype, n, tipos) for n in dict.fromkeys(nombres)}


def de_la_factura(inv, liquidacion):
	"""La nota de remisión de cada línea de la factura, o el comprobante de liquidación que cobra (un Relacionado) en todas."""
	entregas = [entrega_de(it) for it in inv.items]
	notas_ = _por_documento(ENTREGA, entregas, (REMISION,))
	por_linea = [notas_[e] for e in entregas]
	datos.error(reglas.error_de_la_factura(por_linea, cobra_liquidacion=bool(liquidacion)))
	return [liquidacion] * len(entregas) if liquidacion else por_linea


def de_la_entrega(entrega):
	"""La factura de cada línea de la entrega, si se facturó antes."""
	facturas = [it.against_sales_invoice for it in entrega.items]
	dtes = _por_documento("Sales Invoice", facturas, VENTAS)
	por_linea = [dtes[f] for f in facturas]
	datos.error(reglas.error_de_la_entrega(por_linea))
	return por_linea


def avisos(inv):
	"""Lo que quien valida la factura confirma antes: el plazo vencido (DTE-NRE-03) y las entregas sin nota vigente. Vacío en una
	liquidación o una donación, que no tienen artículos."""
	entregas = list(dict.fromkeys(filter(None, map(entrega_de, inv.get("items") or []))))
	if not entregas or inv.dte_tipo_dte in AJUSTES or not datos.aplica(inv):
		return []
	con_nota = {e: d for e, d in _por_documento(ENTREGA, entregas, (REMISION,)).items() if d}
	sin_nota = [e for e in entregas if e not in con_nota] if datos.emite(inv.company, REMISION) else []
	return list(
		filter(
			None,
			[
				reglas.aviso_fuera_de_plazo(
					{e: d.fecha for e, d in con_nota.items()},
					ahora_sv().date(),
					asuetos.del_emisor(inv.company),
				),
				reglas.aviso_sin_nota(sin_nota, alguna_con_nota=bool(con_nota)),
			],
		)
	)


@frappe.whitelist()
def aviso_al_validar(doc):
	"""Para el formulario: los avisos de la factura en un solo texto, o None."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	inv.check_permission("submit")
	return " ".join(avisos(inv)) or None


def sin_sello(copia):
	"""El primer DTE relacionado que todavía no tiene sello, y antes el que ya no lo tendrá: {espera (la de notas.espera), tipo,
	documento_tipo, documento, estado}; None si todos lo tienen. copia: el JSON tomado al validar."""
	por_sellar = reglas.por_sellar(rd.leer(copia)) if copia else {}
	if not por_sellar:
		return None
	esperan = [
		{**dte, "espera": espera}
		for dte in frappe.get_all(
			DT,
			filters={"name": ["in", list(por_sellar)]},
			fields=["tipo_dte", "documento_tipo", "documento", "estado"],
			order_by="creation",
		)
		if (espera := notas.espera(dte.estado))
	]
	return min(esperan, key=lambda d: d["espera"] != notas.NO_HABRA_SELLO, default=None)


# --- DTE-NRE-06 ---


def avisar_sin_factura():
	"""Dos días hábiles antes del límite: a quien validó cada entrega del mes pasado con nota sellada y sin factura, con copia a los
	administradores. Un aviso por persona, con todas sus entregas."""
	hoy = ahora_sv().date()
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		lista = asuetos.del_emisor(empresa)
		mes = datos.emite(empresa, REMISION) and reglas.mes_por_facturar(hoy, lista)
		if mes:
			_avisar_del_mes(empresa, mes, lista)


def sin_facturar(empresa, **filtros):
	"""Las entregas con nota de remisión sellada que no están facturadas por completo, en el ambiente en uso."""
	ambiente = frappe.db.get_value("Emisor DTE", empresa, "ambiente")
	entregas = frappe.get_all(
		ENTREGA,
		filters={
			"company": empresa,
			"docstatus": 1,
			"status": ["in", ("To Bill", "Partially Billed")],
			"dte_estado": PROCESADO,
			"dte_titulo_bienes": nre.PROPIEDAD,  # lo que se entrega por otra razón no se factura
			**filtros,
		},
		fields=[
			"name",
			"customer_name",
			"posting_date",
			"dte.validado_por",
			"dte.fecha_emision",
			"dte.ambiente",
		],
		order_by="name",
	)
	return [e for e in entregas if e.ambiente == ambiente]


def _avisar_del_mes(empresa, mes, lista):
	por_persona = {}
	for e in sin_facturar(empresa, posting_date=["between", (mes.replace(day=1), mes)]):
		por_persona.setdefault(e.validado_por, []).append(e.name)
	for persona, entregas in por_persona.items():
		datos.avisar(
			[persona, *datos.administradores()],
			f"[{reglas.SIN_FACTURA}] Entregas sin factura: {len(entregas)}, validadas por {persona}",
			reglas.msg_sin_factura(entregas, mes, lista),
			nombre=empresa,
		)
