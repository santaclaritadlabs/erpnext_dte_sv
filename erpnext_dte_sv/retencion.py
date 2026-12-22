"""Retención de IVA del 1 % (RF-031): la fila que el conector pone en la factura, con la misma regla del JSON."""

import frappe

from erpnext_dte_sv import datos, lectura
from erpnext_dte_sv.reglas import documento as rd

ROTULO_RETENCION = "Retención IVA 1 % (art. 162 CT)"


def es_fila_de_retencion(t):
	return t.charge_type == "Actual" and t.description == ROTULO_RETENCION


def poner_retencion(inv):
	"""Fila de retención del 1 % (RF-031): la pone, cambia o quita el conector al guardar, con la misma regla pura
	del JSON, y ERPNext recalcula los totales con la fila ya puesta. No se toca en una factura ya registrada; sí en una
	que llega validada en un solo paso por la API (nueva con docstatus 1)."""
	if inv.docstatus != 0 and not (inv.docstatus == 1 and inv.is_new()):
		return
	if not inv.get("taxes"):
		# Factura creada por la API sin impuestos: carga la plantilla, como hace el formulario.
		inv.set_taxes()
		if inv.get("taxes"):
			inv.calculate_taxes_and_totals()
	monto = retencion_calculada(inv)
	actuales = [t for t in inv.taxes if es_fila_de_retencion(t)]
	if monto and actuales and len(actuales) == 1 and lectura.D(actuales[0].tax_amount) == -monto:
		return
	for t in actuales:
		inv.remove(t)
	if monto:
		cuenta = frappe.db.get_value("Emisor DTE", inv.company, "cuenta_iva_retenido")
		if not cuenta:
			frappe.throw(rd.SIN_CUENTA_DE_RETENCION, title="Facturación electrónica (MH)")
		inv.append(
			"taxes",
			{
				"charge_type": "Actual",
				"account_head": cuenta,
				"description": ROTULO_RETENCION,
				"tax_amount": -monto,
				"cost_center": inv.get("cost_center")
				or frappe.get_cached_value("Company", inv.company, "cost_center"),
			},
		)
	if monto or actuales:
		inv.calculate_taxes_and_totals()


def retencion_calculada(inv):
	"""Monto de la retención del 1 % que le toca a la factura; cero si el cliente no es agente de retención."""
	if not (inv.customer and frappe.db.get_value("Customer", inv.customer, "dte_agente_retencion")):
		return rd.CERO
	filas = lectura.filas_de_iva(inv)
	if len(filas) != 1:
		return rd.CERO
	resumen = rd.calcular(
		lectura.lineas(inv, filas[0]),
		bool(filas[0].included_in_print_rate),
		lectura.D(inv.base_discount_amount),
		inv.apply_discount_on == "Grand Total",
		lectura.D(inv.additional_discount_percentage),
	)[1]
	return rd.retencion(resumen, agente=True)


@frappe.whitelist()
def retencion_propuesta(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	if not datos.aplica(inv):
		return 0
	inv.run_method("set_missing_values")
	inv.calculate_taxes_and_totals()
	poner_retencion(inv)
	fila = next((t for t in inv.taxes if es_fila_de_retencion(t)), None)
	return {
		"monto": float(-lectura.D(fila.tax_amount)) if fila else 0,
		"cuenta": fila.account_head if fila else None,
		"rotulo": ROTULO_RETENCION,
	}
