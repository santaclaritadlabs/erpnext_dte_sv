"""Lecturas de la base de datos que usan los controladores y los hooks. Sin decisiones."""

import frappe

ROL = "Administrador DTE"


def emisor_activo(empresa):
	return bool(empresa) and bool(frappe.db.get_value("Emisor DTE", {"name": empresa, "activo": 1}))


def filas(empresa):
	return [
		(r.tipo_documento, r.doctype_origen)
		for r in frappe.get_all(
			"Tipo DTE Emisor",
			filters={"parent": empresa, "parenttype": "Emisor DTE"},
			fields=["tipo_documento", "doctype_origen"],
		)
	]


def doc_ventas_caja():
	"""POS Settings decide, para todo el sitio, cómo se guardan las ventas de caja."""
	return frappe.db.get_single_value("POS Settings", "invoice_type") or "Sales Invoice"


def tiene_cajas(empresa):
	return bool(frappe.db.exists("POS Profile", {"company": empresa, "disabled": 0}))


def administradores():
	return frappe.get_all(
		"Has Role",
		filters={"role": ROL, "parenttype": "User", "parent": ["not in", ["Administrator", "Guest"]]},
		pluck="parent",
		distinct=True,
		order_by="parent",
	)


def hay_numeros_en_el_ano(empresa, ano):
	return bool(frappe.db.exists("Correlativo DTE", {"empresa": empresa, "ejercicio": ano, "ultimo_numero": [">", 0]}))


def puntos_de_venta_activos(empresa):
	pdv = frappe.qb.DocType("Punto de Venta DTE")
	est = frappe.qb.DocType("Establecimiento DTE")
	return (
		frappe.qb.from_(pdv)
		.join(est)
		.on(pdv.establecimiento == est.name)
		.select(pdv.name)
		.where((pdv.empresa == empresa) & (pdv.activo == 1) & (est.activo == 1))
		.orderby(pdv.name)
		.run(pluck=True)
	)


def punto_de_venta_del_perfil(pos_profile):
	return pos_profile and frappe.db.get_value("Punto de Venta DTE", {"pos_profile": pos_profile, "activo": 1})


def punto_de_venta_del_usuario(empresa, usuario, excluir=None):
	filtros = {"empresa": empresa, "activo": 1}
	if excluir:
		filtros["name"] = ["!=", excluir]
	nombres = frappe.get_all("Punto de Venta DTE", filters=filtros, pluck="name")
	if not nombres:
		return None
	return frappe.db.get_value(
		"Usuario Punto de Venta DTE",
		{"parenttype": "Punto de Venta DTE", "parent": ["in", nombres], "usuario": usuario},
		"parent",
	)


def empresas_de_la_direccion(direccion):
	return frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "parent": direccion, "link_doctype": "Company"},
		pluck="link_name",
	)


def _facturas(campo, valor):
	"""En cualquier estado, también canceladas: el chequeo de enlaces de Frappe las ignora."""
	return sum(frappe.db.count(dt, {campo: valor}) for dt in ("Sales Invoice", "POS Invoice"))


def usos_de_establecimiento(nombre):
	# shortcut: todavía no hay registro DTE; cuando exista, se cuentan también sus DTE.
	return {
		"facturas": _facturas("dte_establecimiento", nombre),
		"puntos de venta": frappe.db.count("Punto de Venta DTE", {"establecimiento": nombre}),
		"correlativos": frappe.db.count("Correlativo DTE", {"establecimiento": nombre}),
	}


def usos_de_punto_de_venta(nombre):
	# shortcut: todavía no hay registro DTE; cuando exista, se cuentan también sus DTE.
	return {"facturas": _facturas("dte_punto_venta", nombre)}


def error(mensaje, titulo=None):
	"""Detiene el guardado con el mensaje de una regla, si la regla devolvió uno."""
	if mensaje:
		frappe.throw(mensaje, title=titulo)


def aviso(mensaje):
	"""Aviso que no impide guardar."""
	if mensaje:
		frappe.msgprint(mensaje, indicator="orange")
