"""«Descargar Excel» de la carga masiva (ESP-026): arma cada Excel con lo que dicen los DTE recuperados que no tienen su documento y los
recibidos que no tienen su compra. Qué va en cada celda lo deciden reglas/carga_excel.py y reglas/carga_venta.py."""

import io

import frappe
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from erpnext_dte_sv import cargos, compras, datos, lectura, panel, recibidos
from erpnext_dte_sv.carga import dia_del_dano, json_del_dte
from erpnext_dte_sv.registro import DE_ORIGEN, DT, PROCESADO
from erpnext_dte_sv.reglas import carga as rcarga
from erpnext_dte_sv.reglas import carga_excel as reglas
from erpnext_dte_sv.reglas import carga_venta as ventas
from erpnext_dte_sv.reglas import fex, turismo
from erpnext_dte_sv.reglas import recibidos as rrec
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	NOTA_CREDITO,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
	VENTAS,
)
from erpnext_dte_sv.reglas.documento import TRIBUTO_IVA
from erpnext_dte_sv.reglas.formatos import solo_digitos
from erpnext_dte_sv.reglas.recibidos import COMPRA

DE_VENTA, DE_COMPRA = (*VENTAS, *AJUSTES), (SUJETO_EXCLUIDO, RETENCION)
# {documento: (campo de la persona, cómo la llama la regla, su DocType)}
QUIEN = {
	rcarga.VENTA: ("customer", "cliente", rcarga.CLIENTE),
	COMPRA: ("supplier", "proveedor", rcarga.PROVEEDOR),
}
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
	if isinstance(valor, reglas.PorRevisar):
		celda.fill, valor = POR_COMPLETAR, valor.valor
	if valor is reglas.FALTA:
		celda.fill = POR_COMPLETAR
	elif isinstance(valor, reglas.Igual):
		origen = f"{get_column_letter(columnas.index(valor.columna) + 1)}{celda.row}"
		celda.value = f'=IF({origen}="","",{valor.signo}{origen})'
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
	retenciones = _retenciones(empresa)
	fijos = {
		"empresa": empresa,
		"cuenta_de_iva": cuenta,
		"plantilla_sin_iva": _plantilla_sin_iva(empresa, cuenta),
	}
	filas, dano = [], dia_del_dano(empresa)
	for d in _sin_compra(empresa, notas=notas):
		json_, proveedor = json_del_dte(d), recibidos.persona_con("Supplier", d.emisor_nit)
		original, mueve = _compra_que_ajusta(empresa, json_) if notas else (None, 1)
		conocido = {
			**fijos,
			"proveedor": proveedor,
			"articulos": _articulos_de(proveedor),
			"original": original,
			"mueve_existencias": mueve,
			"dia_del_dano": dano,
			"retencion": None if notas else retenciones.pop(d.codigo, None),
		}
		filas += reglas.compra(json_, d, conocido)
	propios = sin_documento(empresa, (RETORNO,) if notas else (SUJETO_EXCLUIDO, RETENCION))
	for d, json_ in _leidos(propios):
		if d.tipo_dte == RETENCION and d.name not in retenciones.values():
			continue
		if notas and _tipo_del_original(json_) != SUJETO_EXCLUIDO:
			continue
		filas += reglas.compra_propia(json_, d, fijos | _de_quien(COMPRA, json_, ajusta=notas))
	return filas


def _retenciones(empresa):
	"""{número del documento del proveedor: código} de los comprobantes de retención sin su compra. El de una persona no inscrita no lo
	lleva: lo une su factura de sujeto excluido."""
	leidos = _leidos(sin_documento(empresa, (RETENCION,)))
	numeros = {json_["cuerpoDocumento"][0]["numeroDocumento"]: d.name for d, json_ in leidos}
	return {numero: codigo for numero, codigo in numeros.items() if numero}


def _notas(empresa):
	return _compras(empresa, notas=True)


def _plantilla_sin_iva(empresa, cuenta, **filtros):
	"""La plantilla de impuestos de artículo que le quita el IVA a una línea."""
	tasa_cero = frappe.get_all(
		"Item Tax Template Detail", {"tax_type": cuenta, "tax_rate": 0}, pluck="parent"
	)
	encontradas = frappe.get_all(
		"Item Tax Template",
		{"company": empresa, "disabled": 0, "name": ["in", tasa_cero or [""]], **filtros},
		pluck="name",
		order_by="dte_no_sujeta, name",
		limit=1,
	)
	return encontradas[0] if encontradas else None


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
		COMPRA,
		{"company": empresa, "docstatus": 1, "bill_no": ["in", codigos or [""]]},
		["name", "update_stock"],
	) or (None, 1)


def _proveedores(empresa):
	"""Los que emitieron un documento sin compra, o recibieron el DTE de una, y no están en ERPNext; uno por documento de identidad."""
	pendientes = _sin_compra(empresa, notas=False) + _sin_compra(empresa, notas=True)
	faltan = {d.emisor_nit: d for d in pendientes if not recibidos.persona_con("Supplier", d.emisor_nit)}
	filas = [reglas.proveedor(json_del_dte(d), nit) for nit, d in faltan.items()]
	for _, json_ in _leidos(sin_documento(empresa, (SUJETO_EXCLUIDO, RETENCION))):
		receptor = ventas.receptor(json_)
		numero = solo_digitos(receptor.get("numDocumento"))
		if numero not in faltan and not _persona("Supplier", receptor):
			faltan[numero] = json_
			filas.append(reglas.proveedor({"emisor": receptor}, numero))
	return filas


# --- Los DTE recuperados ---


def sin_documento(empresa, tipos=DE_VENTA + DE_COMPRA):
	"""Los DTE sellados y vigentes, del ambiente de la empresa, cuyo documento de ERPNext se perdió o se deshizo y que ningún borrador
	recupera."""
	sellados = frappe.get_all(
		DT,
		filters={
			"empresa": empresa,
			"ambiente": frappe.db.get_value(recibidos.EMISOR, empresa, "ambiente"),
			"clase": ["in", DE_ORIGEN],
			"estado": PROCESADO,
			"tipo_dte": ["in", tipos],
			"documento": ["is", "not set"],
		},
		fields=["name", "tipo_dte", "fecha_emision", "punto_de_venta", "total_pagar"],
		order_by="fecha_emision, creation",
	)
	con_borrador = {
		codigo
		for dt in (rcarga.VENTA, COMPRA)
		for codigo in frappe.get_all(
			dt, {"company": empresa, "docstatus": 0, "dte_recuperado": ["is", "set"]}, pluck="dte_recuperado"
		)
	}
	return [d for d in sellados if d.name not in con_borrador]


def _leidos(dtes):
	"""(DTE, su JSON), por la hora de emisión dentro de cada día."""
	leidos = [(d, lectura.emitido(d)) for d in dtes]
	return sorted(leidos, key=lambda par: (par[0].fecha_emision, par[1]["identificacion"]["horEmi"]))


def _persona(tipo, receptor):
	"""El cliente o el proveedor del DTE: por su documento o, si el DTE no lo trae, por su nombre."""
	if numero := solo_digitos(receptor.get("numDocumento")):
		return recibidos.persona_con(tipo, numero)
	campo = "customer_name" if tipo == rcarga.CLIENTE else "supplier_name"
	iguales = frappe.get_all(
		tipo, {campo: receptor.get("nombre") or "", "disabled": 0}, pluck="name", limit=2
	)
	return iguales[0] if len(iguales) == 1 else None


def _tipo_del_original(json_):
	return json_["documentoRelacionado"][0]["tipoDocumento"]


def _de_quien(doctype, json_, *, ajusta):
	"""El cliente o el proveedor y, en una nota o un retorno, la factura que ajusta: de ella sale también su cliente, que el DTE puede no
	nombrar."""
	campo, clave, tipo = QUIEN[doctype]
	original = ajusta and frappe.db.get_value(
		doctype,
		{"dte": ventas.original(json_), "docstatus": 1},
		["name", campo, "update_stock"],
		as_dict=True,
	)
	return {
		"original": original.name if original else None,
		"mueve_existencias": original.update_stock if original else 1,
		clave: original[campo] if original else _persona(tipo, ventas.receptor(json_)),
	}


def _cuenta(empresa, **filtros):
	"""La cuenta de la empresa que cumple los filtros, si es una sola."""
	cuentas = frappe.get_all(
		"Account", {"company": empresa, "is_group": 0, "disabled": 0, **filtros}, pluck="name", limit=2
	)
	return cuentas[0] if len(cuentas) == 1 else None


def _configuracion(empresa):
	"""Lo que usan todas las ventas de la empresa."""
	iva = _cuenta_de_iva_en_ventas(empresa)
	modos = {}
	for m in frappe.get_all(
		"Mode of Payment", {"enabled": 1, "dte_forma_pago": ["is", "set"]}, ["name", "dte_forma_pago"]
	):
		modos.setdefault(m.dte_forma_pago, []).append(m.name)
	return {
		"empresa": empresa,
		"cuenta_de_iva": iva,
		"cuenta_de_turismo": _cuenta(empresa, dte_tributo=turismo.TRIBUTO),
		"cuenta_de_propinas": cargos.cuenta_de_propinas(empresa),
		"cuenta_de_cargos": _cuenta(empresa, dte_cargo_sin_impuesto=1),
		"cuenta_de_seguro": _cuenta(empresa, dte_concepto_exportacion=fex.SEGURO),
		"cuenta_de_flete": _cuenta(empresa, dte_concepto_exportacion=fex.FLETE),
		"plantilla_exenta": _plantilla_sin_iva(empresa, iva, dte_no_sujeta=0),
		"plantilla_no_sujeta": _plantilla_sin_iva(empresa, iva, dte_no_sujeta=1),
		"modos_de_pago": modos,
	}


def _cuenta_de_iva_en_ventas(empresa):
	"""La de la plantilla de impuestos de venta que la empresa usa siempre o, sin ella, la única con ese tributo."""
	plantilla = frappe.db.get_value(
		"Sales Taxes and Charges Template", {"company": empresa, "is_default": 1, "disabled": 0}
	)
	cuentas = frappe.get_all("Sales Taxes and Charges", {"parent": plantilla or ""}, pluck="account_head")
	return next(filter(compras.es_iva, cuentas), None) or _cuenta(empresa, dte_tributo=TRIBUTO_IVA)


def _unidades(codigos):
	"""{artículo: [(unidad, su código del MH)]}, con la que ERPNext usa al venderlo primero."""
	articulos = frappe.get_all("Item", {"name": ["in", codigos or [""]]}, ["name", "sales_uom", "stock_uom"])
	otras = frappe.get_all("UOM Conversion Detail", {"parent": ["in", codigos or [""]]}, ["parent", "uom"])
	del_mh = dict(
		frappe.get_all(
			"UOM", {"dte_unidad_medida": ["is", "set"]}, ["name", "dte_unidad_medida"], as_list=True
		)
	)
	return {
		a.name: [
			(u, del_mh.get(u))
			for u in dict.fromkeys((a.sales_uom, a.stock_uom, *(o.uom for o in otras if o.parent == a.name)))
			if u
		]
		for a in articulos
	}


def _ventas(empresa, tipos=VENTAS):
	leidos = _leidos(sin_documento(empresa, tipos))
	codigos = {l.get("codigo") for _, json_ in leidos for l in json_["cuerpoDocumento"]} - {None}
	comun = _configuracion(empresa) | {"unidades": _unidades(list(codigos))}
	filas = []
	for d, json_ in leidos:
		ajusta = d.tipo_dte in AJUSTES
		tipo = _tipo_del_original(json_) if ajusta else None
		if tipo in DE_COMPRA:
			continue
		perfil = frappe.db.get_value("Punto de Venta DTE", d.punto_de_venta, "pos_profile")
		quien = _de_quien(rcarga.VENTA, json_, ajusta=ajusta)
		cliente = quien["cliente"] and frappe.get_cached_doc(rcarga.CLIENTE, quien["cliente"])
		suyo = {
			"tipo_del_original": tipo,
			"pos_profile": perfil,
			"direccion": cliente and datos.direccion_principal(cliente),
			**quien,
		}
		filas += ventas.venta(json_, d, comun | suyo)
	return filas


def _notas_de_venta(empresa):
	return _ventas(empresa, AJUSTES)


def _clientes(empresa):
	"""Los de un DTE recuperado que no están en ERPNext, uno por documento o por nombre."""
	faltan = {}
	for _, json_ in _leidos(sin_documento(empresa, VENTAS)):
		receptor = ventas.receptor(json_)
		if receptor.get("nombre") and not _persona(rcarga.CLIENTE, receptor):
			faltan.setdefault(receptor.get("numDocumento") or receptor["nombre"], ventas.cliente(json_))
	return list(faltan.values())


# --- Los pagos ---


def _pagos(empresa):
	"""Las ventas y las compras a crédito de las cargas, con su saldo."""
	filas = []
	for doctype, cuenta in ((rcarga.VENTA, "debit_to"), (COMPRA, "credit_to")):
		filtros = {
			"company": empresa,
			"docstatus": 1,
			rcarga.CAMPO: ["is", "set"],
			"outstanding_amount": ["!=", 0],
		}
		campos = [
			"name",
			"company",
			f"{QUIEN[doctype][0]} as persona",
			f"{cuenta} as cuenta",
			"outstanding_amount",
		]
		facturas = frappe.get_all(doctype, filtros, campos, order_by="posting_date, name")
		filas += [reglas.pago(f | {"doctype": doctype}) for f in facturas]
	return filas


LLENAN = {
	rcarga.CLIENTES: _clientes,
	rcarga.PROVEEDORES: _proveedores,
	rcarga.COMPRAS: _compras,
	rcarga.VENTAS: _ventas,
	rcarga.NOTAS_DE_VENTA: _notas_de_venta,
	rcarga.NOTAS: _notas,
	rcarga.PAGOS: _pagos,
}
