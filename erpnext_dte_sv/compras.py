"""Lecturas de una factura de compra para saber si la empresa le retiene IVA al proveedor (ESP-012). Sin decisiones: están en
reglas/cre.py."""

import json
from decimal import Decimal

import frappe
from frappe.utils import cstr

from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.reglas import documento as rd


def es_iva(cuenta):
	return frappe.get_cached_value("Account", cuenta, "dte_tributo") == rd.TRIBUTO_IVA


def _filas_de_iva(compra):
	"""[(cuenta, tasa)]: por la cuenta o, si nadie le puso su «Tributo del MH», por la tasa. Un IVA escrito como monto fijo no
	tiene tasa en ERPNext."""
	filas = [
		(
			t.get("account_head"),
			None if t.get("charge_type") == "Actual" else Decimal(cstr(t.get("rate") or 0)),
		)
		for t in compra.get("taxes") or []
		if t.get("account_head") and t.get("add_deduct_tax") != "Deduct"
	]
	return [
		(cuenta, rd.TASA_IVA if tasa is None else tasa)
		for cuenta, tasa in filas
		if tasa == rd.TASA_IVA or es_iva(cuenta)
	]


def _tasas_de_iva(item, filas):
	"""{cuenta: tasa} de la plantilla del artículo. ERPNext agrega ahí las demás cuentas de la compra, también la de la retención."""
	de_la_compra = [cuenta for cuenta, _ in filas]
	tasas = json.loads(item.get("item_tax_rate") or "{}")
	return {cuenta: tasa for cuenta, tasa in tasas.items() if cuenta in de_la_compra or es_iva(cuenta)}


def retencion_al_proveedor(compra, proveedor):
	"""(base, IVA retenido) según cre.retencion, o None si la empresa no le retiene a ese proveedor."""
	empresa = frappe.db.get_value(
		"Emisor DTE", compra.company, ["gran_contribuyente", "agente_retencion"], as_dict=True
	)
	if not (
		empresa
		and proveedor.dte_domiciliado
		and rd.comprador_retiene(
			vendedor_gran_contribuyente=proveedor.dte_gran_contribuyente,
			gran_contribuyente=empresa.gran_contribuyente,
			agente_designado=empresa.agente_retencion,
		)
	):
		return None
	return cre.retencion(compra.get("dte_documento_proveedor"), _lineas(compra))


def _lineas(compra):
	"""[(neto, tasa)] para cre.base."""
	filas = _filas_de_iva(compra)
	return [
		(
			Decimal(cstr(it.get("base_net_amount") or 0)),
			cre.tasa_de_linea(filas, _tasas_de_iva(it, filas)),
		)
		for it in compra.get("items") or []
	]


def base_devuelta(devolucion):
	"""La venta gravada que devuelve una devolución de una compra con comprobante de retención, sin signo."""
	documento = frappe.db.get_value(devolucion.doctype, devolucion.return_against, "dte_documento_proveedor")
	return abs(cre.base(documento, _lineas(devolucion)))
