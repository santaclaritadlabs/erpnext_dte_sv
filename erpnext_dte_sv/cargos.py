"""La propina y los cargos sin impuesto de una venta (ESP-020): sus filas en la tabla de impuestos y lo que la pantalla propone. Las
decisiones están en reglas/cargos.py."""

import frappe
from frappe import _dict
from frappe.utils import cstr, strip_html

from erpnext_dte_sv import datos
from erpnext_dte_sv.datos import D
from erpnext_dte_sv.reglas import calculo
from erpnext_dte_sv.reglas import cargos as reglas
from erpnext_dte_sv.reglas.configuracion import VENTA, VENTAS_LOCALES
from erpnext_dte_sv.reglas.documento import CERO, r

CUENTA = "cuenta_propinas"  # del Emisor DTE


def cuenta_de_propinas(empresa):
	return frappe.db.get_value("Emisor DTE", empresa, CUENTA)


def de(inv):
	"""[{descripcion, monto}] de las filas de la factura que van en el DTE como cargos; en una devolución, sin signo."""
	if inv.dte_tipo_dte not in reglas.LLEVAN_CARGOS:
		return []
	propinas, signo = cuenta_de_propinas(inv.company), -1 if inv.get("is_return") else 1
	resultado = []
	for t in inv.get("taxes") or []:
		if not (
			t.account_head == propinas
			or frappe.get_cached_value("Account", t.account_head, "dte_cargo_sin_impuesto")
		):
			continue
		descripcion, monto = strip_html(cstr(t.description)), signo * D(t.base_tax_amount)
		datos.error(reglas.error_monto_fijo(descripcion, monto, fijo=t.charge_type == "Actual"))
		if monto:
			resultado.append({"descripcion": descripcion, "monto": monto})
	return resultado


def validar_cuenta(doc, method=None):
	"""Account."""
	datos.error(reglas.error_cuenta(doc.get("dte_tributo"), doc.get("dte_cargo_sin_impuesto")))


def _punto_de_venta(nombre):
	return (
		nombre
		and frappe.db.get_value(
			"Punto de Venta DTE", nombre, ["propina", "porcentaje_propina", "nombre"], as_dict=True
		)
	) or _dict()


def revisar_cuenta_de_propinas(empresa, cuenta):
	"""La del Emisor DTE: de pasivo; si no tiene, ningún punto de venta la puede necesitar."""
	if cuenta:
		es_pasivo = frappe.get_cached_value("Account", cuenta, "root_type") == "Liability"
		datos.error(reglas.error_cuenta_de_propinas(cuenta, es_pasivo=es_pasivo))
		return
	con_propina = {"empresa": empresa, "propina": ["in", (reglas.MANUAL, reglas.SUGERIDA)]}
	datos.error(reglas.error_cuenta_en_uso(frappe.db.get_value("Punto de Venta DTE", con_propina, "titulo")))


def se_ofrece(empresa, punto_de_venta):
	return reglas.se_ofrece(_punto_de_venta(punto_de_venta).propina, con_cuenta=cuenta_de_propinas(empresa))


def _lleva_propina(inv):
	return (
		inv.dte_tipo_dte in VENTAS_LOCALES
		and datos.condicion(inv) == VENTA
		and se_ofrece(inv.company, inv.dte_punto_venta)
	)


def _sugerida(inv, venta):
	"""venta: lo que da lectura.ventas, o None si a la factura todavía le falta algo."""
	pdv = _punto_de_venta(inv.dte_punto_venta)
	if not venta or pdv.propina != reglas.SUGERIDA:
		return None
	return reglas.sugerida(*calculo.calcular({**venta, "cargos": []}, con_iva=False), pdv.porcentaje_propina)


def proponer_propina(inv, venta):
	"""Para la pantalla: pone en la factura, sin guardarla, la propina que le toca. venta: ver _sugerida."""
	if not _lleva_propina(inv):
		inv.dte_propina = 0
	elif not inv.dte_propina_escrita and (propuesta := _sugerida(inv, venta)) is not None:
		inv.dte_propina = propuesta


def al_guardar(inv, venta):
	"""La propina de una factura que llega solo con su fila, por la API o de una copia, pasa a «Propina». venta: ver _sugerida."""
	if datos.condicion(inv) != VENTA:
		return
	if inv.is_new() and not inv.dte_propina:
		inv.dte_propina = sum((D(t.tax_amount) for t in inv.taxes if es_propina(t)), CERO)
	if inv.dte_propina:
		_revisar_que_se_ofrece(inv)
	inv.dte_propina_escrita = reglas.quedo_escrita(
		es_nueva=inv.is_new(),
		escrita=inv.dte_propina_escrita,
		propina=inv.dte_propina,
		propuesta=_lleva_propina(inv) and _sugerida(inv, venta),
	)


def _revisar_que_se_ofrece(inv):
	if not _lleva_propina(inv):
		datos.error(
			reglas.error_propina_no_ofrecida(inv.dte_tipo_dte, _punto_de_venta(inv.dte_punto_venta).nombre)
		)


def revisar_propina(inv):
	"""La última revisión, al armar el DTE: al validar un borrador ya no se ponen las filas, y su punto de venta pudo cambiar."""
	if inv.dte_tipo_dte not in reglas.LLEVAN_CARGOS:
		return
	cuenta = cuenta_de_propinas(inv.company)
	filas = [
		t
		for t in inv.get("taxes") or []
		if D(t.tax_amount) and (es_propina(t) or (cuenta and t.account_head == cuenta))
	]
	if (filas or propina(inv)) and datos.condicion(inv) == VENTA:
		_revisar_que_se_ofrece(inv)
	otra = next((strip_html(cstr(t.description)) for t in filas if not es_propina(t)), None)
	suma = abs(sum((D(t.tax_amount) for t in filas), CERO))
	datos.error(reglas.error_fila_de_propina(propina(inv), suma, otra))


def es_propina(t):
	return t.charge_type == "Actual" and t.description == reglas.PROPINA


def propina(inv):
	return r(D(inv.get("dte_propina") or 0))
