"""Retención y percepción de IVA del 1 % (RF-031): las filas que el conector pone en los impuestos de la factura, con las
mismas reglas del JSON."""

import frappe
from frappe.utils import escape_html

from erpnext_dte_sv import datos, lectura
from erpnext_dte_sv.reglas import ccf, tipos
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL

RETENCION = "Retención IVA 1 % (art. 162 CT)"
PERCEPCION = "Percepción IVA 1 % (art. 163 CT)"
NADA = ([], {"ivaRete": rd.CERO, "ivaPerci": rd.CERO}, False)
# La cuenta del Emisor DTE en que va cada fila.
CUENTAS = {RETENCION: "cuenta_iva_retenido", PERCEPCION: "cuenta_iva_percibido"}


def es_fila_de_retencion(t):
	return t.charge_type == "Actual" and t.description == RETENCION


def _es_del_conector(t):
	return t.charge_type == "Actual" and t.description in CUENTAS


def poner_filas(inv):
	"""Las pone, cambia o quita el conector al guardar, y ERPNext recalcula los totales con ellas ya puestas. No se tocan
	en una factura ya registrada; sí en una que llega validada en un solo paso por la API (nueva con docstatus 1)."""
	if inv.docstatus != 0 and not (inv.docstatus == 1 and inv.is_new()):
		return
	if not inv.get("taxes"):
		# Factura creada por la API sin impuestos: carga la plantilla, como hace el formulario.
		inv.set_taxes()
		if inv.get("taxes"):
			inv.calculate_taxes_and_totals()
	montos = _montos(inv)
	actuales = [t for t in inv.taxes if _es_del_conector(t)]
	if [(t.description, lectura.D(t.tax_amount)) for t in actuales] == list(montos.items()):
		return
	for t in actuales:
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
			},
		)
	inv.calculate_taxes_and_totals()


def avisar_ambos(inv):
	"""DTE-CCF-04 al guardar el borrador de un crédito fiscal, cuando todavía se puede dividir la línea."""
	if inv.docstatus == 0 and inv.dte_tipo_dte == CREDITO_FISCAL:
		aviso = ccf.aviso_ambos(*_calcular(inv))
		datos.aviso(aviso and escape_html(aviso))


def _calcular(inv):
	"""(cuerpo, resumen, si la empresa percibe) de la factura; todo vacío si nadie retiene ni percibe."""
	filas = lectura.filas_de_iva(inv)
	if not (inv.customer and inv.dte_tipo_dte in tipos.REGLAS and len(filas) == 1):
		return NADA
	d = lectura.ventas(inv, filas[0])
	if not (d["agente_retencion"] or d["percibe"]):
		return NADA
	return *tipos.REGLAS[inv.dte_tipo_dte].calcular(d), d["percibe"]


def _montos(inv):
	"""{rótulo: monto} de las filas que le tocan a la factura: la retención resta y la percepción suma."""
	_, resumen, _ = _calcular(inv)
	signo = -1 if inv.get("is_return") else 1  # ERPNext lleva una devolución en negativo
	montos = {RETENCION: -resumen["ivaRete"], PERCEPCION: resumen.get("ivaPerci")}
	return {rotulo: signo * monto for rotulo, monto in montos.items() if monto}


def _cuenta(empresa, rotulo):
	cuenta = frappe.db.get_value("Emisor DTE", empresa, CUENTAS[rotulo])
	if cuenta:
		return cuenta
	if rotulo == PERCEPCION:
		_avisar_sin_cuenta(empresa)
		datos.fallar(ccf.SIN_CUENTA_DE_PERCEPCION, ccf.CCF_02, titulo="Facturación electrónica (MH)")
	frappe.throw(rd.SIN_CUENTA_DE_RETENCION, title="Facturación electrónica (MH)")


def _avisar_sin_cuenta(empresa):
	"""DTE-CCF-02 con copia a los técnicos, después de que el guardado se deshace. Hace commit entonces."""

	def avisar():
		asunto = f"[{ccf.CCF_02}] Falta la cuenta de IVA percibido de {empresa}"
		datos.avisar(datos.tecnicos(), asunto, ccf.SIN_CUENTA_DE_PERCEPCION, "Emisor DTE", empresa)
		frappe.db.commit()

	frappe.db.after_rollback.add(avisar)


@frappe.whitelist()
def filas_propuestas(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar. Devuelve los rótulos de las filas
	del conector y las que le tocan a la factura."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	if not datos.aplica(inv):
		return None
	inv.run_method("set_missing_values")
	inv.calculate_taxes_and_totals()
	poner_filas(inv)
	return {
		"rotulos": list(CUENTAS),
		"filas": [
			{"description": t.description, "account_head": t.account_head, "tax_amount": t.tax_amount}
			for t in inv.taxes
			if _es_del_conector(t)
		],
	}
