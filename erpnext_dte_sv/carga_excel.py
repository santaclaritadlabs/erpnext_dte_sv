"""«Descargar Excel» de la carga masiva (ESP-026): arma cada Excel con lo que dicen los documentos recibidos que todavía no tienen su compra.
Qué va en cada celda lo decide reglas/carga_excel.py."""

import io

import frappe
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from erpnext_dte_sv import compras, panel, recibidos
from erpnext_dte_sv.carga import json_del_dte
from erpnext_dte_sv.reglas import carga as rcarga
from erpnext_dte_sv.reglas import carga_excel as reglas
from erpnext_dte_sv.reglas import recibidos as rrec
from erpnext_dte_sv.reglas.configuracion import NOTA_CREDITO
from erpnext_dte_sv.reglas.recibidos import COMPRA

POR_COMPLETAR = PatternFill("solid", fgColor="FFE699")


@frappe.whitelist()
def descargar(empresa, hoja):
	"""Entrega el Excel de esa hoja. Solo para quien administra los DTE de la empresa."""
	panel.revisar_acceso(empresa)
	frappe.local.response.filename = f"{hoja}.xlsx"
	frappe.local.response.filecontent = armar(empresa, hoja)
	frappe.local.response.type = "binary"


def armar(empresa, hoja):
	filas = LLENAN[hoja](empresa)
	columnas = reglas.columnas(hoja, filas)
	if not columnas:
		frappe.throw(rcarga.msg_nada_que_cargar(hoja))
	libro = Workbook()
	pagina = libro.active
	pagina.title, pagina.freeze_panes = hoja, "A2"
	pagina.append(columnas)
	for celda in pagina[1]:
		celda.font = Font(bold=True)
		pagina.column_dimensions[celda.column_letter].width = max(14, len(celda.value) + 2)
	for n, fila in enumerate(filas, start=2):
		for c, columna in enumerate(columnas, start=1):
			_escribir(pagina.cell(n, c), fila.get(columna), columnas)
	salida = io.BytesIO()
	libro.save(salida)
	return salida.getvalue()


def _escribir(celda, valor, columnas):
	if valor is reglas.FALTA:
		celda.fill = POR_COMPLETAR
	elif isinstance(valor, reglas.Igual):
		origen = f"{get_column_letter(columnas.index(valor.columna) + 1)}{celda.row}"
		celda.value = f'=IF({origen}="","",{origen})'
	else:
		celda.value = valor
		if isinstance(valor, str):
			celda.data_type = "s"  # un texto del proveedor que empieza con «=» no es una fórmula


# --- Lo que trae cada uno ---


def _sin_compra(empresa, *, notas):
	"""Los documentos recibidos con sello, del ambiente de la empresa, que son de una compra y no tienen ninguna sin cancelar."""
	d, enlace, compra = (frappe.qb.DocType(dt) for dt in (recibidos.DT, recibidos.ENLACE, COMPRA))
	tipos = [tipo for tipo, de in rrec.ENLACE.items() if de == COMPRA and (tipo == NOTA_CREDITO) == notas]
	con_compra = (
		frappe.qb.from_(enlace)
		.join(compra)
		.on((enlace.documento_tipo == COMPRA) & (enlace.documento == compra.name) & (compra.docstatus < 2))
		.select(enlace.parent)
	)
	return (
		frappe.qb.from_(d)
		.select(d.name, d.codigo, d.tipo_dte, d.fecha_emision, d.hora, d.emisor_nit)
		.where(d.empresa == empresa)
		.where(d.ambiente == frappe.db.get_value(recibidos.EMISOR, empresa, "ambiente"))
		.where((d.clase == rrec.DTE) & (d.estado == rrec.CON_SELLO) & d.tipo_dte.isin(tipos))
		.where(d.name.notin(con_compra))
		.orderby(d.fecha_emision, d.hora, d.name)
		.run(as_dict=True)
	)


def _compras(empresa, *, notas=False):
	cuenta = compras.cuenta_de_iva(empresa)
	fijos = {
		"empresa": empresa,
		"cuenta_de_iva": cuenta,
		"plantilla_sin_iva": _plantilla_sin_iva(empresa, cuenta),
	}
	filas = []
	for d in _sin_compra(empresa, notas=notas):
		json_, proveedor = json_del_dte(d), recibidos.persona_con("Supplier", d.emisor_nit)
		conocido = {
			**fijos,
			"proveedor": proveedor,
			"articulos": _articulos_de(proveedor),
			"original": _compra_que_ajusta(empresa, json_) if notas else None,
		}
		filas += reglas.compra(json_, d, conocido)
	return filas


def _notas(empresa):
	return _compras(empresa, notas=True)


def _plantilla_sin_iva(empresa, cuenta):
	"""La plantilla de impuestos de artículo que le quita el IVA a una línea."""
	plantilla, tasa = frappe.qb.DocType("Item Tax Template"), frappe.qb.DocType("Item Tax Template Detail")
	encontrada = (
		frappe.qb.from_(plantilla)
		.join(tasa)
		.on(tasa.parent == plantilla.name)
		.select(plantilla.name)
		.where((plantilla.company == empresa) & (plantilla.disabled == 0))
		.where((tasa.tax_type == cuenta) & (tasa.tax_rate == 0))
		.orderby(plantilla.dte_no_sujeta, plantilla.name)
		.limit(1)
		.run(pluck=True)
	)
	return encontrada[0] if encontrada else None


def _articulos_de(proveedor):
	"""{código que usa el proveedor: artículo}, de la tabla de proveedores de cada artículo."""
	filas = frappe.get_all(
		"Item Supplier",
		{"supplier": proveedor, "supplier_part_no": ["is", "set"]},
		["supplier_part_no", "parent"],
	)
	return {f.supplier_part_no: f.parent for f in filas}


def _compra_que_ajusta(empresa, json_):
	"""La compra del DTE que nombra la nota de crédito."""
	codigos = [r.get("numeroDocumento") for r in json_.get("documentoRelacionado") or []]
	return frappe.db.get_value(
		COMPRA, {"company": empresa, "docstatus": 1, "bill_no": ["in", codigos or [""]]}
	)


def _proveedores(empresa):
	"""Los que emitieron un documento sin compra y no están en ERPNext, uno por NIT."""
	pendientes = _sin_compra(empresa, notas=False) + _sin_compra(empresa, notas=True)
	faltan = {d.emisor_nit: d for d in pendientes if not recibidos.persona_con("Supplier", d.emisor_nit)}
	return [reglas.proveedor(json_del_dte(d), nit) for nit, d in faltan.items()]


def _pagos(empresa):
	"""Las compras a crédito de las cargas, con su saldo."""
	campos = ["name", "company", "supplier", "credit_to", "outstanding_amount"]
	filtros = {
		"company": empresa,
		"docstatus": 1,
		rcarga.CAMPO: ["is", "set"],
		"outstanding_amount": [">", 0],
	}
	facturas = frappe.get_all(COMPRA, filtros, campos, order_by="posting_date, name")
	return [reglas.pago(f | {"doctype": COMPRA}) for f in facturas]


LLENAN = {
	rcarga.PROVEEDORES: _proveedores,
	rcarga.COMPRAS: _compras,
	rcarga.NOTAS: _notas,
	rcarga.PAGOS: _pagos,
}
