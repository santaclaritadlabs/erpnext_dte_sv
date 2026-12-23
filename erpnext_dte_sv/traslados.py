"""Lee de una transferencia de material de ERPNext de dónde salen los bienes y a dónde van (reglas/traslados.py), y revisa dónde
está cada almacén."""

import frappe

from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas import traslados as reglas
from erpnext_dte_sv.reglas.configuracion import TRANSFERENCIA

EN_ESTABLECIMIENTO = "Almacen de Establecimiento DTE"


def es_transferencia(doc):
	return doc.doctype == TRANSFERENCIA and doc.get("purpose") == "Material Transfer"


def _regresa_de_un_taller(doc):
	"""La devolución de materiales que ERPNext crea desde una orden de subcontratación."""
	return bool(doc.get("is_return") and (doc.get("subcontracting_order") or doc.get("purchase_order")))


def _lugares(empresa, almacenes):
	activos = frappe.get_all("Establecimiento DTE", filters={"emisor": empresa, "activo": 1}, pluck="name")
	unico = activos[0] if len(activos) == 1 else None
	del_establecimiento = dict(
		frappe.get_all(
			EN_ESTABLECIMIENTO,
			filters={"almacen": ["in", almacenes], "parenttype": "Establecimiento DTE"},
			fields=["almacen", "parent"],
			as_list=True,
		)
	)
	return {
		a.name: reglas.lugar(del_establecimiento.get(a.name), a.dte_cliente, a.dte_titulo, unico)
		for a in frappe.get_all(
			"Warehouse", filters={"name": ["in", almacenes]}, fields=["name", "dte_cliente", "dte_titulo"]
		)
	}


def _lineas(doc):
	"""Las que ya tienen los dos almacenes, como las pide reglas/traslados.error. Un borrador puede tenerlos solo en su encabezado."""
	pares = [
		(it.get("s_warehouse") or doc.get("from_warehouse"), it.get("t_warehouse") or doc.get("to_warehouse"))
		for it in doc.get("items") or []
	]
	pares = [p for p in pares if all(p)]
	lugares = _lugares(doc.company, list({a for p in pares for a in p})) if pares else {}
	vacio = reglas.Lugar()
	lineas = [(o, lugares.get(o, vacio), d, lugares.get(d, vacio)) for o, d in pares]
	if _regresa_de_un_taller(doc):  # el almacén del taller no es de la empresa ni de un cliente
		return [l for l in lineas if l[1] != vacio]
	return lineas


def envio(doc):
	"""El Envio que documenta la nota de la transferencia, o None si no da una."""
	if not es_transferencia(doc):
		return None
	lineas = _lineas(doc)
	return None if reglas.error(lineas) else reglas.envio([(o, d) for _, o, _, d in lineas])


def error(doc):
	return reglas.error(_lineas(doc)) if es_transferencia(doc) else None


def preparar(doc):
	"""Al guardar: el cliente y el título los dicen los almacenes. Sin una nota, la sección queda vacía."""
	e = envio(doc)
	doc.update({"dte_cliente": e and e.llega_a.cliente, "dte_titulo_bienes": e and e.titulo})
	if not e:
		doc.update(dict.fromkeys(campo for campo, _ in factura.CAMPOS_DE_LA_ENTREGA))


# --- Dónde está cada almacén ---


def _en_lista(almacen, excepto=None):
	"""El título del establecimiento que tiene el almacén en su lista, o None."""
	filtros = {"almacen": almacen, "parenttype": "Establecimiento DTE", "parent": ["!=", excepto or ""]}
	establecimiento = frappe.db.get_value(EN_ESTABLECIMIENTO, filtros, "parent")
	return establecimiento and frappe.db.get_value("Establecimiento DTE", establecimiento, "titulo")


def validar_almacen(doc, method=None):
	"""Warehouse: el que está en el local de un cliente lleva su título y no es de un establecimiento."""
	if not doc.get("dte_cliente"):
		doc.dte_titulo = None
		return
	if error_ := reglas.error_almacen_del_cliente(
		doc.name or doc.warehouse_name, titulo=doc.dte_titulo, establecimiento=_en_lista(doc.name)
	):
		frappe.throw(error_)


def validar_establecimiento(doc):
	"""Establecimiento DTE: sus almacenes son de la empresa y no están en otro lugar."""
	vistos = set()
	for fila in doc.almacenes:
		a = frappe.db.get_value(
			"Warehouse", fila.almacen, ["company", "is_group", "dte_cliente"], as_dict=True
		)
		error_ = reglas.error_almacen_del_establecimiento(
			fila.almacen,
			{
				"empresa": a.company == doc.emisor,
				"grupo": a.is_group,
				"cliente": a.dte_cliente,
				"otro": doc.titulo if fila.almacen in vistos else _en_lista(fila.almacen, excepto=doc.name),
			},
		)
		if error_:
			frappe.throw(error_)
		vistos.add(fila.almacen)
