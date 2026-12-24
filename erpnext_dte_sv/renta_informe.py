"""Lo que el contador lee de la renta retenida a proveedores (ESP-016): cada retención con la fila del F14 donde va, y su comparación con
la cuenta contable. Sale de los registros de retención de ERPNext, no de las constancias."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import datos, renta_compra, renta_configuracion
from erpnext_dte_sv.lectura import D
from erpnext_dte_sv.reglas import constancia_renta as rcr
from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.reglas import renta_compra as rc

COMPRA, PAGO, ENTRADA = "Purchase Invoice", "Payment Entry", "Tax Withholding Entry"


def cuenta(empresa):
	return frappe.db.get_value("Emisor DTE", empresa, "cuenta_renta_retenida")


def retenciones(empresa, desde, hasta):
	"""Las del período y las devoluciones del período, que restan. Una línea que quedó en 0 % no es una retención."""
	categorias = frappe.get_all(
		"Tax Withholding Account", {"company": empresa, "account": cuenta(empresa) or ""}, pluck="parent"
	)
	filas = _originales(empresa, categorias, withholding_date=["between", [desde, hasta]])
	filas += _devueltas(empresa, categorias, getdate(desde), getdate(hasta))
	_completar(filas)
	return sorted(filas, key=lambda f: (f["fecha"], f["documento"], f["tipo_de_renta"]))


def _originales(empresa, categorias, **filtros):
	"""Lo que retuvo cada compra o cada pago. Una compra también trae lo que ya había retenido su anticipo: esas filas son del pago."""
	entradas = frappe.get_all(
		ENTRADA,
		{
			"company": empresa,
			"party_type": "Supplier",
			"docstatus": 1,
			"tax_withholding_category": ["in", categorias or [""]],
			"withholding_amount": [">", 0],
			**filtros,
		},
		["*"],
	)
	return [
		{
			"fecha": e.withholding_date,
			"proveedor": e.party,
			"categoria": e.tax_withholding_category,
			"tipo_de_renta": rc.CATEGORIAS.get(e.tax_withholding_category, e.tax_withholding_category),
			# ERPNext no siempre lo copia a su registro.
			"grupo": e.tax_withholding_group
			or frappe.db.get_value(e.parenttype, e.parent, "tax_withholding_group"),
			"base": D(e.taxable_amount),
			"tasa": e.tax_rate,
			"renta": D(e.withholding_amount),
			"documento_tipo": e.parenttype,
			"documento": e.parent,
			"origen": e.parent,
			"de_otro_mes": False,
		}
		for e in entradas
		if (e.parenttype, e.parent) == (e.withholding_doctype, e.withholding_name)
	]


def _devueltas(empresa, categorias, desde, hasta):
	compras = frappe.get_all(
		COMPRA,
		{
			"company": empresa,
			"is_return": 1,
			"docstatus": 1,
			"return_against": ["is", "set"],
			"posting_date": ["between", [desde, hasta]],
		},
		pluck="return_against",
		distinct=True,
	)
	return [
		fila
		for compra in compras
		for fila in _de_una_compra(empresa, categorias, compra)
		if desde <= fila["fecha"] <= hasta
	]


def _de_una_compra(empresa, categorias, compra):
	"""Cada devolución, en orden, quita primero lo que retuvo la compra y después lo de sus anticipos, como en las constancias. La del
	mismo mes de la retención resta; la de otro mes va aparte."""
	anticipos = renta_compra.anticipos(compra)
	fuentes = {}
	for f in _originales(empresa, categorias, parent=["in", [compra, *anticipos]]):
		fuentes[None if f["documento"] == compra else f["documento"], f["categoria"]] = f
	propia = {c: (f["base"], f["renta"]) for (pago, c), f in fuentes.items() if pago is None}
	filas, revertida, antes = [], {}, {}
	for nota in frappe.get_all(
		COMPRA,
		{"return_against": compra, "docstatus": 1},
		["name", "posting_date"],
		order_by="posting_date, creation",
	):
		entradas = frappe.get_all(ENTRADA, {"parent": nota.name, "withholding_name": ["is", "set"]}, ["*"])
		for categoria, (base, monto) in renta_compra.por_categoria(entradas).items():
			previa = revertida.get(categoria, (D(0), D(0)))
			revertida[categoria] = (previa[0] + base, previa[1] + monto)
		ahora = {
			(pago, categoria): suma
			for pago, sumas in rcr.repartir(propia, anticipos, revertida).items()
			for categoria, suma in sumas.items()
		}
		for clave, (base, monto) in ahora.items():
			previa = antes.get(clave, (D(0), D(0)))
			if clave not in fuentes or (base, monto) == previa:
				continue
			fuente = fuentes[clave]
			filas.append(
				{
					**fuente,
					"fecha": nota.posting_date,
					"base": previa[0] - base,
					"renta": previa[1] - monto,
					"documento_tipo": COMPRA,
					"documento": nota.name,
					"de_otro_mes": (fuente["fecha"].year, fuente["fecha"].month)
					!= (nota.posting_date.year, nota.posting_date.month),
				}
			)
		antes = ahora
	return filas


def _completar(filas):
	"""El proveedor, su país, la constancia vigente, el artículo de la ley y la fila del F14."""
	proveedores = {}
	for f in filas:
		if f["proveedor"] not in proveedores:
			p = frappe.get_doc("Supplier", f["proveedor"])
			pais = datos.pais(p)
			proveedores[p.name] = {
				"nombre": p.supplier_name,
				"identificacion": p.tax_id,
				"pais": renta_configuracion.nombre_del_pais(pais) if pais else None,
			}
		constancia, base_legal = _constancia(f["origen"], f["tipo_de_renta"])
		f.update(
			proveedores[f["proveedor"]],
			constancia=constancia,
			articulo=base_legal,
			fila=renta.fila_del_f14(f["grupo"], f["tipo_de_renta"]),
		)


def _constancia(documento, tipo):
	nombre = frappe.db.get_value(
		"Constancia de retencion de renta", {"documento": documento, "reemplazada_por": ["is", "not set"]}
	)
	return nombre, nombre and frappe.db.get_value(
		"Linea de constancia de renta", {"parent": nombre, "tipo_de_renta": tipo}, "base_legal"
	)


def movimiento(empresa, desde, hasta):
	"""Lo que las compras y los pagos sumaron a la cuenta en el período. No cuenta el pago al MH ni los asientos manuales."""
	gl = frappe.qb.DocType("GL Entry")
	filas = (
		frappe.qb.from_(gl)
		.select(gl.voucher_type, gl.debit, gl.credit)
		.where((gl.company == empresa) & (gl.account == cuenta(empresa)) & (gl.is_cancelled == 0))
		.where(gl.posting_date[desde:hasta] & gl.voucher_type.isin([COMPRA, PAGO]))
		.run(as_dict=True)
	)
	# En un pago, el débito es la declaración que se paga al MH.
	return sum((D(f.credit) - (D(f.debit) if f.voucher_type == COMPRA else 0) for f in filas), D(0))
