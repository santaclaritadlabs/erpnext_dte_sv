"""Lecturas de una factura de compra para saber si la empresa le retiene IVA al proveedor (ESP-012). Sin decisiones: están en
reglas/cre.py."""

import json
from decimal import Decimal

import frappe
from frappe.query_builder import Case
from frappe.query_builder.functions import Count, Sum
from frappe.utils import cstr, flt

from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import RETENCION, SUJETO_EXCLUIDO

EMPRESA = ["gran_contribuyente", "mediano_contribuyente", "agente_retencion"]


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


def emite_los_dos(empresa):
	"""Si la empresa emite la factura de sujeto excluido y el comprobante de retención."""
	return (
		bool(empresa)
		and frappe.db.count(
			"Tipo DTE Emisor",
			{
				"parent": empresa,
				"parenttype": "Emisor DTE",
				"tipo_documento": ["in", (SUJETO_EXCLUIDO, RETENCION)],
			},
		)
		== 2
	)


def codigo_de_retencion(compra, proveedor):
	"""El código de lo que la empresa le retiene al proveedor por esa compra, sin mirar el monto, o None."""
	empresa = _empresa(compra)
	return empresa and cre.codigo_de_retencion(
		empresa, proveedor, con_marcados=any(_marcada(it) for it in compra.get("items") or [])
	)


def _empresa(compra):
	casillas = frappe.db.get_value("Emisor DTE", compra.company, EMPRESA, as_dict=True)
	return casillas and {**casillas, "emite_los_dos": emite_los_dos(compra.company)}


def _marcada(it):
	return bool(it.get("item_code")) and bool(
		frappe.get_cached_value("Item", it.get("item_code"), "dte_retencion_no_inscritos")
	)


def retencion_al_proveedor(compra, proveedor):
	"""La cre.Retencion de la compra, o None si la empresa no le retiene a ese proveedor."""
	codigo = codigo_de_retencion(compra, proveedor)
	return codigo and cre.retencion(
		codigo, compra.get("dte_documento_proveedor"), _lineas(compra, codigo, proveedor)
	)


def retiene_por_opcion(compra, proveedor):
	"""Si la retención sale solo del inciso 7 y el proveedor está inscrito: la persona confirma que le toca."""
	return cre.solo_por_lo_marcado(_empresa(compra), proveedor)


def _lineas(compra, codigo, proveedor):
	"""[(neto, tasa)] para cre.base, de las líneas a las que les toca la retención."""
	filas = _filas_de_iva(compra)
	solo_marcadas = cre.solo_lo_marcado(codigo, _empresa(compra), proveedor)
	return [
		(
			Decimal(cstr(it.get("base_net_amount") or 0)),
			cre.tasa_de_linea(filas, _tasas_de_iva(it, filas)),
		)
		for it in compra.get("items") or []
		if not solo_marcadas or _marcada(it)
	]


def base_devuelta(devolucion, codigo):
	"""La venta gravada que devuelve una devolución de una compra con comprobante de retención, sin signo. codigo: el de ese
	comprobante."""
	# shortcut: las líneas marcadas se leen del artículo y de las casillas de hoy; si cambian después de la compra, la nota sale
	# por otra base. Guardar la marca en la línea si un emisor las cambia con devoluciones pendientes.
	documento = frappe.db.get_value(devolucion.doctype, devolucion.return_against, "dte_documento_proveedor")
	proveedor = frappe.get_cached_doc("Supplier", devolucion.supplier)
	return abs(cre.base(codigo, documento, _lineas(devolucion, codigo, proveedor)))


def retenido(compra):
	"""Lo que la compra deduce con la fila de retención de IVA del conector."""
	return sum(
		(
			Decimal(cstr(t.get("base_tax_amount") or 0))
			for t in compra.get("taxes") or []
			if t.get("description") in cre.ROTULOS.values()
		),
		Decimal(0),
	)


def montos(compra):
	"""(crédito fiscal, gravado, exento y no sujeto) de la compra, sin signo."""
	filas = _filas_de_iva(compra)
	de_iva = {cuenta for cuenta, _ in filas}
	credito = sum(
		Decimal(cstr(t.base_tax_amount_after_discount_amount or 0))
		for t in compra.taxes
		if t.account_head in de_iva
	)
	lineas = [
		(Decimal(cstr(it.base_net_amount or 0)), cre.tasa_de_linea(filas, _tasas_de_iva(it, filas)))
		for it in compra.get("items") or []
	]
	gravado = sum(neto for neto, tasa in lineas if tasa)
	return tuple(abs(Decimal(m)) for m in (credito, gravado, sum(neto for neto, _ in lineas) - gravado))


def otros_impuestos(compra):
	"""Lo que suma cada fila que no es IVA, sin signo: ahí va el IVA percibido."""
	de_iva = {cuenta for cuenta, _ in _filas_de_iva(compra)}
	return [
		abs(Decimal(cstr(t.base_tax_amount or 0)))
		for t in compra.taxes
		if t.account_head not in de_iva and t.add_deduct_tax != "Deduct"
	]


def cuenta_de_iva(empresa):
	"""La cuenta del IVA en la plantilla de impuestos de compra que la empresa usa siempre, o None."""
	plantilla = frappe.db.get_value(
		"Purchase Taxes and Charges Template", {"company": empresa, "is_default": 1, "disabled": 0}
	)
	filas = plantilla and _filas_de_iva(frappe.get_doc("Purchase Taxes and Charges Template", plantilla))
	return filas[0][0] if filas else None


def totales(empresa, desde, hasta, carga):
	"""{registradas, total, credito} de las compras de la empresa con fecha contable en esos días: las validadas y los borradores de esa carga.
	registradas: cuántas no son de ella. Una devolución resta. El IVA que va al costo no da crédito."""
	c, t, cuenta = (
		frappe.qb.DocType(dt) for dt in ("Purchase Invoice", "Purchase Taxes and Charges", "Account")
	)
	de_la_carga = c.dte_carga == carga
	entran = (
		(c.company == empresa)
		& c.posting_date[desde:hasta]
		& ((c.docstatus == 1) | ((c.docstatus == 0) & de_la_carga))
	)
	((total, todas),) = frappe.qb.from_(c).select(Sum(c.base_grand_total), Count("*")).where(entran).run()
	((suyas,),) = frappe.qb.from_(c).select(Count("*")).where(entran & de_la_carga).run()
	monto = t.base_tax_amount_after_discount_amount
	((credito,),) = (
		frappe.qb.from_(c)
		.join(t)
		.on((t.parent == c.name) & (t.parenttype == "Purchase Invoice"))
		.join(cuenta)
		.on((cuenta.name == t.account_head) & (cuenta.dte_tributo == rd.TRIBUTO_IVA))
		.select(Sum(Case().when(t.add_deduct_tax == "Deduct", -monto).else_(monto)))
		.where(entran & (t.category != "Valuation"))
		.run()
	)
	return {"registradas": todas - suyas, "total": flt(total, 2), "credito": flt(credito, 2)}
