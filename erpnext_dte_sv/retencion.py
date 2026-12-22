"""Retención y percepción de IVA del 1 % (RF-031): las filas que el conector pone en los impuestos de la factura de venta y de
compra, con las mismas reglas del JSON."""

import frappe

from erpnext_dte_sv import datos, lectura, notas
from erpnext_dte_sv.reglas import ccf, configuracion, cre, tipos
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import SIN_RETENCION

RETENCION = "Retención IVA 1 % (art. 162 CT)"
PERCEPCION = "Percepción IVA 1 % (art. 163 CT)"
AL_PROVEEDOR = "Retención IVA 1 % al proveedor (art. 162 CT)"
# La cuenta del Emisor DTE en que va cada fila.
CUENTAS = {
	RETENCION: "cuenta_iva_retenido",
	PERCEPCION: "cuenta_iva_percibido",
	AL_PROVEEDOR: "cuenta_iva_retenido_proveedores",
}


def es_fila_de_retencion(t):
	return t.charge_type == "Actual" and t.description == RETENCION


def _es_del_conector(t):
	return t.charge_type == "Actual" and t.description in CUENTAS


def poner_filas(inv):
	"""Las pone, cambia o quita el conector al guardar, y ERPNext recalcula los totales con ellas ya puestas. No se tocan
	en una factura ya registrada; sí en una que llega validada en un solo paso por la API (nueva con docstatus 1)."""
	if inv.docstatus != 0 and not (inv.docstatus == 1 and inv.is_new()):
		return
	es_compra = datos.es_compra(inv)
	if es_compra and inv.get("is_return") and not datos.devuelve_retencion(inv):
		return
	if not es_compra and not inv.get("taxes"):
		# Factura creada por la API sin impuestos: carga la plantilla, como hace el formulario.
		inv.set_taxes()
		if inv.get("taxes"):
			inv.calculate_taxes_and_totals()
	montos = _montos_de_la_compra(inv) if es_compra else _montos(inv)
	actuales = [t for t in inv.taxes if _es_del_conector(t)]
	repetidas = _repetidas(inv) if montos and es_compra else []
	if [(t.description, lectura.D(t.tax_amount)) for t in actuales] == list(montos.items()) and not repetidas:
		return
	if repetidas:
		datos.aviso(cre.FILA_REPETIDA)
	for t in (*actuales, *repetidas):
		inv.remove(t)
	for rotulo, monto in montos.items():
		inv.append(
			"taxes",
			{
				"charge_type": "Actual",
				"account_head": _cuenta(inv.company, rotulo),
				"description": rotulo,
				"tax_amount": monto,
				"cost_center": inv.get("cost_center")
				or frappe.get_cached_value("Company", inv.company, "cost_center"),
				**({"category": "Total", "add_deduct_tax": "Deduct"} if es_compra else {}),
			},
		)
	inv.calculate_taxes_and_totals()


def lleva_retencion(compra):
	"""Si el conector decide la fila de retención de la compra o de la devolución."""
	if compra.get("is_return"):
		return datos.emisor_activo(compra.company) and datos.devuelve_retencion(compra)
	return datos.empresa_retiene(compra.company)


def _montos_de_la_compra(inv):
	"""{rótulo: monto} de la fila que le deduce al proveedor lo que la empresa le retiene o, en una devolución, la parte que se
	revierte: ERPNext copia en ella la fila completa de la compra."""
	if inv.get("is_return"):
		revertido = notas.retencion_que_se_revierte(inv)
		return {AL_PROVEEDOR: -revertido} if revertido else {}
	if configuracion.RETENCION not in datos.habilitados(inv):
		return {}
	return {AL_PROVEEDOR: lectura.retencion_al_proveedor(inv)[1]}


def _repetidas(inv):
	"""Las filas con que alguien descontó a mano la misma retención."""
	cuenta = _cuenta(inv.company, AL_PROVEEDOR)
	return [t for t in inv.taxes if t.account_head == cuenta and not _es_del_conector(t)]


def retenido_al_proveedor(compra):
	"""Lo que la compra deduce con la fila del conector."""
	return sum(lectura.D(t.base_tax_amount) for t in compra.taxes if t.description == AL_PROVEEDOR)


def _montos(inv):
	"""{rótulo: monto} de las filas que le tocan a la factura: la retención resta y la percepción suma."""
	if inv.dte_tipo_dte in SIN_RETENCION:
		return {}
	filas = lectura.filas_de_iva(inv)
	if not (inv.customer and inv.dte_tipo_dte in tipos.REGLAS and len(filas) == 1):
		return {}
	d = lectura.ventas(inv, filas[0])
	if not (d["agente_retencion"] or d["percibe"]):
		return {}
	resumen = tipos.REGLAS[inv.dte_tipo_dte].calcular(d)[1]
	signo = -1 if inv.get("is_return") else 1  # ERPNext lleva una devolución en negativo
	montos = {RETENCION: -resumen["ivaRete"], PERCEPCION: resumen.get("ivaPerci")}
	return {rotulo: signo * monto for rotulo, monto in montos.items() if monto}


def _cuenta(empresa, rotulo):
	cuenta = frappe.db.get_value("Emisor DTE", empresa, CUENTAS[rotulo])
	if cuenta:
		return cuenta
	if rotulo == PERCEPCION:
		datos.fallar_con_copia(
			empresa,
			ccf.CCF_02,
			f"Falta la cuenta de IVA percibido de {empresa}",
			ccf.SIN_CUENTA_DE_PERCEPCION,
		)
	if rotulo == AL_PROVEEDOR:
		datos.fallar_con_copia(
			empresa, cre.CRE_03, "Falta la cuenta de IVA retenido a proveedores", cre.SIN_CUENTA
		)
	frappe.throw(rd.SIN_CUENTA_DE_RETENCION, title="Facturación electrónica (MH)")


CAMPOS_DE_LA_FILA = ("description", "account_head", "tax_amount", "category", "add_deduct_tax")


@frappe.whitelist()
def aviso_al_validar(doc):
	"""Lo que quien valida la compra confirma antes (DTE-CRE-04), o None."""
	compra = frappe.get_doc(frappe.parse_json(doc))
	compra.check_permission("submit")
	return lectura.aviso_de_otro_mes(compra) if datos.aplica(compra) else None


@frappe.whitelist()
def filas_propuestas(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar. Devuelve los rótulos de las filas
	del conector y las que le tocan a la factura y, en una compra con retención, el aviso del total."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	es_compra = datos.es_compra(inv)
	if not (inv.supplier and lleva_retencion(inv) if es_compra else datos.aplica(inv)):
		return None
	inv.run_method("set_missing_values")
	inv.calculate_taxes_and_totals()
	poner_filas(inv)
	retenido = es_compra and not inv.is_return and retenido_al_proveedor(inv)
	return {
		"total_al_proveedor": cre.aviso_del_total(inv.dte_documento_proveedor, lectura.total_factura(inv))
		if retenido
		else "",
		"rotulos": list(CUENTAS),
		"filas": [
			{campo: t.get(campo) for campo in CAMPOS_DE_LA_FILA if t.get(campo)}
			for t in inv.taxes
			if _es_del_conector(t)
		],
	}
