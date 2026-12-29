"""La propina, los cargos sin impuesto y el turismo de una venta (ESP-020): sus filas en la tabla de impuestos y lo que la pantalla
propone. Las decisiones están en reglas/cargos.py y reglas/turismo.py."""

import json

import frappe
from frappe import _dict
from frappe.utils import cstr, strip_html

from erpnext_dte_sv import datos
from erpnext_dte_sv.datos import D
from erpnext_dte_sv.reglas import calculo, cre, turismo
from erpnext_dte_sv.reglas import cargos as reglas
from erpnext_dte_sv.reglas.configuracion import EXPORTACION, VENTA, VENTAS_LOCALES
from erpnext_dte_sv.reglas.documento import CERO, r

CUENTA = "cuenta_propinas"  # del Emisor DTE


def total_sin_filas_fijas(inv):
	"""Lo que ERPNext cobra por las líneas con su IVA y su turismo, sin signo: el total sin la propina, los cargos ni la retención, que
	una compra deduce."""
	fijas = sum(
		D(t.base_tax_amount) * (-1 if t.get("add_deduct_tax") == "Deduct" else 1)
		for t in inv.get("taxes") or []
		if t.charge_type == "Actual"
	)
	return abs(D(inv.base_grand_total) - fijas)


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


# --- Turismo ---


def _es_turismo(cuenta):
	return frappe.get_cached_value("Account", cuenta, "dte_tributo") == turismo.TRIBUTO


def _tasas_del_articulo(it):
	"""{cuenta: tasa} de la plantilla de impuestos de la línea."""
	return json.loads(it.item_tax_rate or "{}")


def lleva_turismo(inv, it):
	"""Si la línea cobra el 5 % por alojamiento: lo dice su plantilla o, si no nombra la cuenta, la fila de la factura."""
	filas = {t.account_head: t.rate for t in inv.get("taxes") or [] if _es_turismo(t.account_head)}
	del_articulo = {c: tasa for c, tasa in _tasas_del_articulo(it).items() if _es_turismo(c)}
	tasa = sum(D(t) for t in (filas | del_articulo).values() if t != cre.NO_APLICA)
	datos.error(turismo.error_tasa(it.item_code, tasa))
	if tasa and inv.dte_tipo_dte == EXPORTACION:
		datos.error(turismo.error_exportacion(it.item_code))
	return bool(tasa)


def poner_fila_de_turismo(inv):
	"""ERPNext solo cobra la tasa de la plantilla de un artículo si la factura tiene la fila de esa cuenta: agrega la que falte, como
	hace su formulario. Devuelve si cambió la factura."""
	con_fila = {t.account_head for t in inv.taxes}
	de_los_articulos = dict.fromkeys(c for it in inv.items for c in _tasas_del_articulo(it) if _es_turismo(c))
	faltan = [c for c in de_los_articulos if c not in con_fila]
	for cuenta in faltan:
		inv.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": cuenta,
				"rate": 0,
				"description": frappe.get_cached_value("Account", cuenta, "account_name"),
				"cost_center": inv.get("cost_center"),
				"set_by_item_tax_template": 1,
			},
		)
	return bool(faltan)


def revisar_filas_de_turismo(inv):
	vistas = set()
	for t in inv.get("taxes") or []:
		if not _es_turismo(t.account_head):
			continue
		if t.included_in_print_rate:
			datos.error(turismo.INCLUIDA)
		if t.charge_type != "On Net Total" or t.account_head in vistas:
			datos.error(turismo.error_fila(strip_html(cstr(t.description))))
		vistas.add(t.account_head)
