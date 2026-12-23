"""Lee de ERPNext la venta en consignación que el cliente ya liquidó con su comprobante (reglas/consignacion.py)."""

import frappe
from frappe.utils import escape_html

from erpnext_dte_sv import datos, retencion
from erpnext_dte_sv.reglas import consignacion as reglas
from erpnext_dte_sv.reglas import cre, factura
from erpnext_dte_sv.reglas.configuracion import REMISION


def almacenes(doc):
	"""Los que el cliente tiene en consignación, si la factura puede ser una venta liquidada; vacío si no puede."""
	no_se_ofrece = ("is_return", "is_debit_note", "is_pos", "is_consolidated", "dte_reemplaza_a")
	if (
		doc.doctype != "Sales Invoice"
		or not doc.get("customer")
		or any(doc.get(campo) for campo in no_se_ofrece)
		or not datos.emite(doc.company, REMISION)
	):
		return []
	filtros = {
		"company": doc.company,
		"dte_cliente": doc.customer,
		"dte_titulo": reglas.TITULO_DEL_ALMACEN,
		"disabled": 0,
		"is_group": 0,
	}
	return frappe.get_all("Warehouse", filters=filtros, pluck="name", order_by="name")


def preparar(doc):
	"""Al guardar una factura de venta: la liquidada queda sin los datos de un DTE ni las filas de retención, y dice con qué
	comprobante se liquidó."""
	if doc.get("dte_operacion") != reglas.LIQUIDADA:
		if doc.get("dte_cle_recibido"):
			doc.update({"dte_cle_recibido": None, "dte_situacion": None})
		return
	doc.dte_cle_recibido = cre.numero(doc.dte_cle_recibido)
	doc.update(dict.fromkeys(campo for campo, _ in factura.CAMPOS))
	doc.update({"dte_nota": None, "dte_liquidacion": None})
	doc.dte_situacion = doc.dte_cle_recibido and reglas.situacion(doc.dte_cle_recibido)
	retencion.poner_filas(doc)
	if otras := _con_el_mismo_cle(doc):
		datos.aviso(reglas.msg_cle_repetido(escape_html(doc.dte_cle_recibido), otras))


def _con_el_mismo_cle(doc):
	"""Las otras facturas validadas de la empresa que registran esa liquidación."""
	if not doc.dte_cle_recibido:
		return []
	filtros = {
		"company": doc.company,
		"dte_cle_recibido": doc.dte_cle_recibido,
		"docstatus": 1,
		"is_return": 0,
		"name": ["!=", doc.name or ""],
	}
	return frappe.get_all("Sales Invoice", filters=filtros, pluck="name", order_by="name")


def revisar(doc):
	"""Al validar, la última barrera: el formulario ya pone el almacén y pide el código."""
	if doc.get("dte_operacion") != reglas.LIQUIDADA or not datos.emisor_activo(doc.company):
		return
	paquetes = {p.parent_item for p in doc.get("packed_items") or []}
	lineas = [it for it in doc.items if it.item_code not in paquetes] + (doc.get("packed_items") or [])
	datos.error(
		reglas.error(
			{
				"cliente": escape_html(doc.customer_name or doc.customer),
				"almacenes": almacenes(doc),
				"codigo": doc.dte_cle_recibido,
				"actualiza_inventario": doc.update_stock,
				"lineas": [
					(
						escape_html(it.item_code or it.item_name),
						it.warehouse,
						it.item_code and frappe.get_cached_value("Item", it.item_code, "is_stock_item"),
					)
					for it in lineas
				],
			}
		)
	)
