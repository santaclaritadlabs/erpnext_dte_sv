"""La renta que la empresa retiene al comprar y al pagar un anticipo (ESP-016). ERPNext la calcula con la categoría y el grupo que el
conector pone antes de guardar; aquí también se revisa el resultado."""

import frappe
from frappe import _dict
from frappe.utils import cint, escape_html, get_link_to_form, getdate

from erpnext_dte_sv import bitacora, datos, lectura, numeracion, renta_configuracion
from erpnext_dte_sv.datos import D
from erpnext_dte_sv.reglas import clientes, formatos, renta
from erpnext_dte_sv.reglas import renta_compra as rc
from erpnext_dte_sv.reglas.configuracion import SUJETO_EXCLUIDO

LINEA, ENTRADA = "Purchase Invoice Item", "Tax Withholding Entry"
DE_LA_LINEA = ("tax_withholding_category", "apply_tds", "dte_lugar_servicio", "dte_motivo_renta")


# --- La compra: antes de guardar ---


def proponer(compra):
	"""La categoría de cada línea y el grupo del proveedor, con los que ERPNext calcula la renta."""
	if compra.is_return and compra.return_against:
		return _como_la_original(compra)
	if not renta_configuracion.calcula(compra.company):
		return _sin_categorias_del_conector(compra)
	if compra.is_return:
		return _sin_retener(compra)
	if datos.es_saldo_inicial(compra) or not compra.supplier:
		return None
	proveedor = datos.contraparte(compra)
	quien = renta_configuracion.para_retener(proveedor, compra.posting_date)
	antes = compra.get_doc_before_save()
	previas = {it.name: it for it in antes.items} if antes else {}
	quitada = antes and antes.apply_tds and not compra.apply_tds and antes.supplier == compra.supplier
	for it in compra.items:
		if quitada:  # la persona desmarcó la retención de toda la compra
			it.apply_tds = 0
		_proponer_linea(it, previas.get(it.name), quien)
	compra.tax_withholding_group = quien.grupo_de_erpnext
	compra.apply_tds = cint(any(it.apply_tds for it in compra.items))
	if compra.dte_asume_de != compra.supplier:
		compra.update({"dte_asume_renta": proveedor.dte_asume_renta, "dte_asume_de": compra.supplier})


def _proponer_linea(it, previa, quien):
	tipo_del_articulo = _articulo(it).dte_tipo_renta
	it.dte_pregunta_lugar = cint(rc.pregunta_el_lugar(tipo_del_articulo, con_certificado=bool(quien.tasas)))
	it.dte_lugar_servicio = (it.dte_lugar_servicio or rc.AQUI) if it.dte_pregunta_lugar else None
	tipo = rc.tipo_que_retiene(tipo_del_articulo, it.dte_lugar_servicio)
	propuesta = renta.nombre_de_la_categoria(tipo) if tipo else None
	it.tax_withholding_category = formatos.tras_un_cambio(
		it.tax_withholding_category or None,
		guardado=(previa or it).tax_withholding_category or None,
		propuesto_antes=(previa or it).dte_renta_propuesta or None,
		propuesto=propuesta,
	)
	it.dte_renta_propuesta = propuesta
	if not it.tax_withholding_category:
		it.apply_tds = 0  # ERPNext la llenaría con la categoría general del artículo o del proveedor
	elif previa and not previa.tax_withholding_category:
		it.apply_tds = 1
	elegido = rc.CATEGORIAS.get(it.tax_withholding_category)
	it.dte_motivo_renta = rc.motivo(elegido, quien) if elegido and it.apply_tds else None
	if propuesta and not it.apply_tds:
		it.dte_motivo_renta = rc.QUITADA


def _articulo(it):
	campos = ["dte_tipo_renta", "is_stock_item"]
	return (it.item_code and frappe.get_cached_value("Item", it.item_code, campos, as_dict=True)) or _dict()


def _como_la_original(devolucion):
	"""Se revierte lo que retuvo la compra: con sus categorías y su grupo, aunque el artículo o el proveedor hayan cambiado."""
	original = frappe.db.get_value(
		devolucion.doctype, devolucion.return_against, ["apply_tds", "tax_withholding_group"], as_dict=True
	)
	if not original or not renta_configuracion.es_grupo_del_conector(original.tax_withholding_group):
		return
	devolucion.update(original)
	filas = frappe.get_all(
		LINEA, filters={"parent": devolucion.return_against}, fields=["name", *DE_LA_LINEA]
	)
	lineas = {f.pop("name"): f for f in filas}
	for it in devolucion.items:
		it.update(lineas.get(it.purchase_invoice_item, {}))


def _sin_retener(devolucion):
	"""Una devolución que no dice de qué compra es: no se sabe qué se retuvo, y ERPNext revertiría renta sin haberla retenido."""
	devolucion.update({"apply_tds": 0, "dte_asume_renta": 0})
	for it in devolucion.items:
		it.update({"apply_tds": 0, "dte_motivo_renta": None})


def _sin_categorias_del_conector(doc):
	"""Una empresa que no calcula la renta: lo que alguien configuró en ERPNext, con categorías propias, no se toca."""
	for fila in doc.get("items") or [doc]:
		if fila.tax_withholding_category in rc.CATEGORIAS:
			fila.update(
				{"tax_withholding_category": None, "dte_renta_propuesta": None, "dte_motivo_renta": None}
			)
	if renta_configuracion.es_grupo_del_conector(doc.tax_withholding_group):
		doc.tax_withholding_group = None


# --- La compra: con la renta ya calculada ---


def completar(compra):
	"""Lo que ERPNext no hace: el gasto de la renta que asume la empresa, y lo pagado y el límite de una devolución."""
	if compra.get("dte_asume_renta") and SUJETO_EXCLUIDO in datos.habilitados(compra):
		compra.dte_asume_renta = 0
		datos.aviso(rc.AVISO_ASUMIDA_CON_FSEE)
	_poner_asumida(compra)
	_igualar_lo_devuelto(compra)
	if compra.is_return and compra.return_against:
		_revisar_lo_revertido(compra)


def _descontada(compra):
	return sum((D(t.tax_amount) for t in compra.taxes if t.is_tax_withholding_account), D(0))


def total_del_proveedor(compra):
	"""El total que dice su factura, que no sabe de la renta que se le descuenta."""
	return lectura.total_factura(compra) + (0 if compra.get("dte_asume_renta") else _descontada(compra))


def _poner_asumida(compra):
	"""El proveedor cobra completo: la renta es un gasto más de la empresa."""
	asumida = _descontada(compra) if compra.get("dte_asume_renta") else D(0)
	gasto = frappe.db.get_value("Emisor DTE", compra.company, "cuenta_renta_asumida")
	filas = [  # la descripción se puede editar, y la cuenta puede cambiar después de guardar el borrador
		t
		for t in compra.taxes
		if t.charge_type == "Actual" and (t.description == rc.ASUMIDA or (gasto and t.account_head == gasto))
	]
	if [D(t.tax_amount) for t in filas] == ([asumida] if asumida else []):
		return
	for t in filas:
		compra.remove(t)
	if asumida:
		compra.append(
			"taxes",
			{
				"charge_type": "Actual",
				"category": "Total",
				"add_deduct_tax": "Add",
				"account_head": cuenta(
					compra.company, "cuenta_renta_asumida", "asumir la renta de un proveedor"
				),
				"description": rc.ASUMIDA,
				"tax_amount": asumida,
				"cost_center": compra.cost_center
				or frappe.get_cached_value("Company", compra.company, "cost_center"),
			},
		)
	compra.calculate_taxes_and_totals()


def cuenta(empresa, campo, para):
	"""La del Emisor DTE; sin ella no se guarda (DTE-RENTA-05)."""
	valor = frappe.db.get_value("Emisor DTE", empresa, campo)
	if not valor:
		datos.error(renta.error_sin_cuenta(empresa, frappe.get_meta("Emisor DTE").get_label(campo), para))
	return valor


def _igualar_lo_devuelto(devolucion):
	"""ERPNext le resta a lo pagado la renta de toda la compra, aunque se devuelva una parte."""
	if not (devolucion.is_return and devolucion.is_paid and _descontada(devolucion)):
		return
	pagada = frappe.db.get_value(
		devolucion.doctype,
		devolucion.return_against,
		["paid_amount", "grand_total", "rounded_total"],
		as_dict=True,
	)
	total = devolucion.rounded_total or devolucion.grand_total
	if not pagada or D(pagada.paid_amount) != D(pagada.rounded_total or pagada.grand_total):
		return
	if D(devolucion.paid_amount) != D(total):
		devolucion.paid_amount = total
		devolucion.base_paid_amount = devolucion.base_rounded_total or devolucion.base_grand_total
		devolucion.calculate_taxes_and_totals()


# --- La compra: avisos ---


def avisar(compra):
	"""Al guardar el borrador. Ninguno detiene."""
	if compra.docstatus != 0:
		return
	if compra.is_return:
		if compra.return_against:
			_avisar_devolucion(compra)
		return
	if (
		not renta_configuracion.calcula(compra.company)
		or datos.es_saldo_inicial(compra)
		or not compra.supplier
	):
		return
	proveedor = datos.contraparte(compra)
	quien = renta_configuracion.para_retener(proveedor, compra.posting_date)
	lineas = [(it, _articulo(it)) for it in compra.items if it.item_code]
	datos.aviso(
		rc.aviso_sin_tipo([_nombre(it) for it, a in lineas if not a.dte_tipo_renta and not a.is_stock_item])
	)
	_avisar_diferencia(compra, quien)
	_avisar_lineas(compra, quien)
	if not proveedor.dte_domiciliado and quien.codigo == "SV":
		datos.aviso(
			rc.aviso_bien_en_el_pais(
				[
					_nombre(it)
					for it, a in lineas
					if rc.es_bien(a.dte_tipo_renta, con_inventario=a.is_stock_item) and not it.apply_tds
				]
			)
		)
	_avisar_del_proveedor(proveedor, quien, compra.posting_date, {a.dte_tipo_renta for _, a in lineas})
	_anotar_cambios(compra)


def _nombre(it):
	return escape_html(it.item_name or it.item_code)


def _tipo(it):
	return rc.CATEGORIAS.get(it.tax_withholding_category) if it.apply_tds else None


def _retenida_con_lo_asignado(compra):
	"""La renta de la compra, contando de cada anticipo solo la del monto asignado: ERPNext cuenta de más cuando se
	asigna en parte. Ejemplo: de 100.00 con 10.00 de renta se asignan 50.00 y cuenta 5.56 en vez de 5.00."""
	de_mas = D(0)
	asignado = {a.reference_name: D(a.allocated_amount) for a in compra.get("advances") or []}
	for e in compra.get("tax_withholding_entries") or []:
		if e.taxable_name == compra.name and e.withholding_name in asignado:
			de_mas += max(D(e.withholding_amount) - asignado[e.withholding_name] * D(e.tax_rate) / 100, D(0))
	return lectura.renta(compra)["operacion"] - de_mas


def _avisar_diferencia(compra, quien):
	pedidos, cambiadas = [], []
	for it in compra.items:
		propuesto = rc.CATEGORIAS.get(it.dte_renta_propuesta)
		if _tipo(it) == renta.BIEN_EN_EL_PAIS and not propuesto:  # lo que pide DTE-RENTA-14
			propuesto = renta.BIEN_EN_EL_PAIS
		pedidos.append((propuesto, D(it.base_net_amount)))
		if rc.esperada([(propuesto, D(100))], quien) != rc.esperada([(_tipo(it), D(100))], quien):
			cambiadas.append(f"línea {it.idx} ({_nombre(it)})")
	datos.aviso(
		rc.aviso_distinta(
			_retenida_con_lo_asignado(compra),
			rc.esperada(pedidos, quien),
			cambiadas,
			con_anticipo=bool(compra.get("advances")),
		)
	)


def _avisar_lineas(compra, quien):
	tipos = [_tipo(it) for it in compra.items]
	if quien.grupo == renta.EMPRESA and renta.INTERESES in tipos and not lectura.renta(compra)["operacion"]:
		datos.aviso(rc.AVISO_INTERESES)
	if renta.DESDE_EL_EXTERIOR in tipos:
		datos.aviso(rc.AVISO_DESDE_EL_EXTERIOR)


def _avisar_del_proveedor(proveedor, quien, fecha, tipos):
	if quien.ofrece_paraiso:
		datos.aviso(rc.aviso_falta_la_lista(getdate(fecha).year, quien.ano))
	if any(renta.TASAS[t][renta.NATURAL] != renta.TASAS[t][renta.EMPRESA] for t in tipos if t in renta.TASAS):
		datos.aviso(renta_configuracion.aviso_persona_como_empresa(proveedor))


def _anotar_cambios(doc):
	"""«Renta cambiada» en la bitácora: cada línea en que alguien puso algo distinto de lo propuesto, cuando lo cambia."""
	antes = doc.get_doc_before_save()
	previas = {it.name: it for it in (antes.get("items") or [antes])} if antes else {}
	cambios = []
	for it in doc.get("items") or [doc]:
		propio = it.dte_lugar_servicio == rc.DESDE_EL_EXTERIOR or (it.get("dte_renta_propuesta") or None) != (
			it.tax_withholding_category if it.apply_tds else None
		)
		previa = previas.get(it.name)
		if propio and (not previa or any(previa.get(c) != it.get(c) for c in DE_LA_LINEA[:3])):
			cambios.append(
				{
					"linea": it.idx,
					"propuesta": it.get("dte_renta_propuesta"),
					**{c: it.get(c) for c in DE_LA_LINEA},
				}
			)
	if cambios:
		bitacora.anotar("Renta cambiada", doc.company, detalle={"documento": doc.name, "cambios": cambios})


# --- La devolución y la cancelación ---


def por_categoria(entradas):
	"""{categoría: (base, renta)}, sin signo."""
	montos = {}
	for e in entradas:
		base, retenida = montos.get(e.tax_withholding_category, (D(0), D(0)))
		montos[e.tax_withholding_category] = (
			base + abs(D(e.taxable_amount)),
			retenida + abs(D(e.withholding_amount)),
		)
	return montos


def anticipos(compra):
	"""{pago: {categoría: (base, renta)}} de lo que ya se había retenido en los anticipos de la compra."""
	filas = frappe.get_all(
		ENTRADA,
		{
			"parenttype": "Purchase Invoice",
			"parent": compra,
			"withholding_doctype": "Payment Entry",
			"docstatus": 1,
		},
		["withholding_name", "tax_withholding_category", "taxable_amount", "withholding_amount"],
		order_by="withholding_name",
	)
	pagos = {}
	for f in filas:
		pagos.setdefault(f.withholding_name, []).append(f)
	return {pago: por_categoria(suyas) for pago, suyas in pagos.items()}


def _retenida(compra):
	"""{categoría: (base, renta)} de la compra y la fecha más antigua en que se retuvo."""
	filas = frappe.get_all(
		ENTRADA,
		filters={
			"taxable_name": compra,
			"docstatus": 1,
			"withholding_name": ["is", "set"],
			"taxable_amount": [">", 0],
		},
		fields=["tax_withholding_category", "taxable_amount", "withholding_amount", "withholding_date"],
	)
	return por_categoria(filas), min((f.withholding_date for f in filas), default=None)


def _revisar_lo_revertido(devolucion):
	"""DTE-RENTA-19: entre todas sus devoluciones no se revierte más renta de la que retuvo la compra."""
	if not renta_configuracion.es_grupo_del_conector(devolucion.tax_withholding_group):
		return
	anteriores = frappe.get_all(
		devolucion.doctype,
		{
			"return_against": devolucion.return_against,
			"docstatus": 1,
			"name": ["!=", devolucion.name],
		},
		pluck="name",
	)
	antes = por_categoria(
		frappe.get_all(
			ENTRADA,
			{"taxable_name": ["in", anteriores], "docstatus": 1, "withholding_name": ["is", "set"]},
			["tax_withholding_category", "taxable_amount", "withholding_amount"],
		)
	)
	ahora = por_categoria(
		e
		for e in devolucion.get("tax_withholding_entries") or []
		if e.taxable_name == devolucion.name and e.withholding_name
	)
	retenida, _fecha = _retenida(devolucion.return_against)
	nada = (D(0), D(0))
	for categoria, (_base, revierte) in ahora.items():
		datos.error(
			rc.error_devuelve_de_mas(
				rc.CATEGORIAS.get(categoria, categoria),
				revierte,
				retenida.get(categoria, nada)[1] - antes.get(categoria, nada)[1],
				devoluciones=len(anteriores) + 1,
			)
		)


def _avisar_devolucion(devolucion):
	if not renta_configuracion.es_grupo_del_conector(devolucion.tax_withholding_group):
		return
	retenida, fecha = _retenida(devolucion.return_against)
	real = abs(lectura.renta(devolucion)["operacion"])
	devuelto = {}
	for it in devolucion.items:
		if it.apply_tds and it.tax_withholding_category in retenida:
			c = it.tax_withholding_category
			devuelto[c] = devuelto.get(c, 0) + abs(D(it.base_net_amount))
	pide = sum((lectura.rd.r(base * retenida[c][1] / retenida[c][0]) for c, base in devuelto.items()), D(0))
	datos.aviso(rc.aviso_devolucion_distinta(real, pide))
	datos.aviso(fecha and rc.aviso_otro_mes(real, fecha, getdate(devolucion.posting_date)))


def al_cancelar(compra):
	"""DTE-RENTA-10 al cancelar una compra o un anticipo de un mes anterior."""
	if not renta_configuracion.es_grupo_del_conector(compra.tax_withholding_group) or compra.get("is_return"):
		return
	filas = [e for e in compra.tax_withholding_entries if e.withholding_name == compra.name]
	monto = sum((D(e.withholding_amount) for e in filas), D(0))
	datos.aviso(rc.aviso_otro_mes(monto, getdate(compra.posting_date), getdate()))


# --- Al validar ---


def revisar_datos(doc):
	"""DTE-RENTA-01: la constancia lleva los datos del proveedor."""
	if doc.get("is_return") or not any(
		D(e.withholding_amount) for e in doc.get("tax_withholding_entries") or []
	):
		return
	if not renta_configuracion.es_grupo_del_conector(doc.tax_withholding_group):
		return
	proveedor = frappe.get_cached_doc("Supplier", doc.get("supplier") or doc.party)
	direccion = datos.direccion_principal(proveedor)
	pais, domicilio, distrito = (
		direccion and frappe.db.get_value("Address", direccion, ["country", "address_line1", "dte_distrito"])
	) or (None, None, None)
	tiene = {
		"pais": pais,
		"numero": proveedor.tax_id,
		"domicilio": domicilio,
		"distrito": distrito or not clientes.esta_en_el_salvador(pais),
	}
	ficha = get_link_to_form("Supplier", proveedor.name, rc.EN_EL_PROVEEDOR)
	enlaces = {
		rc.EN_EL_PROVEEDOR: ficha,
		rc.EN_LA_DIRECCION: get_link_to_form("Address", direccion, rc.EN_LA_DIRECCION)
		if direccion
		else ficha,
	}
	datos.error(rc.error_datos_del_proveedor(escape_html(proveedor.supplier_name), tiene, enlaces))


def aviso_al_validar(compra):
	"""DTE-RENTA-04, que quien valida la compra confirma antes, o None."""
	if compra.is_return or not renta_configuracion.calcula(compra.company) or not _descontada(compra):
		return None
	asignados = {
		a.reference_name: D(a.allocated_amount) * D(compra.conversion_rate or 1) for a in compra.advances
	}
	sueltos, por_tipo = {}, {}
	for e in frappe.get_all(
		ENTRADA,
		filters={
			"party_type": "Supplier",
			"party": compra.supplier,
			"company": compra.company,
			"docstatus": 1,
			"status": "Over Withheld",
			"withholding_doctype": "Payment Entry",
			"tax_withholding_category": ["in", list(rc.CATEGORIAS)],
		},
		fields=["withholding_name", "withholding_amount", "taxable_amount", "tax_withholding_category"],
		order_by="withholding_date, withholding_name",
	):
		if e.withholding_name in asignados:
			tipo = rc.CATEGORIAS[e.tax_withholding_category]
			por_tipo[tipo] = por_tipo.get(tipo, 0) + min(asignados[e.withholding_name], D(e.taxable_amount))
		else:
			sueltos[e.withholding_name] = sueltos.get(e.withholding_name, 0) + D(e.withholding_amount)
	avisos = [rc.aviso_anticipo_sin_asignar(list(sueltos.items()))]
	for tipo, monto in por_tipo.items():
		lineas = sum((D(it.base_net_amount) for it in compra.items if _tipo(it) == tipo), D(0))
		avisos.append(rc.aviso_anticipo_de_otro_tipo(tipo, monto, lineas))
	return " ".join(filter(None, avisos)) or None


# --- El anticipo ---


def _es_a_proveedor(pago):
	return pago.payment_type == "Pay" and pago.party_type == "Supplier" and bool(pago.party)


def _ordenes(pago):
	return [f.reference_name for f in pago.references if f.reference_doctype == "Purchase Order"]


def _es_anticipo(pago):
	"""Con los montos que ERPNext ya calculó: queda algo sin aplicar a facturas, o se aplica a una orden de compra."""
	return bool(D(pago.unallocated_amount) or _ordenes(pago))


def _tipo_de_las_ordenes(pago):
	"""El tipo de renta de las órdenes que se pagan, si todos sus artículos tienen el mismo; si no, None."""
	ordenes = _ordenes(pago)
	articulos = ordenes and frappe.get_all(
		"Purchase Order Item", filters={"parent": ["in", ordenes]}, pluck="item_code", distinct=True
	)
	tipos = {frappe.get_cached_value("Item", a, "dte_tipo_renta") or None for a in articulos or [] if a}
	return tipos.pop() if len(tipos) == 1 else None


def antes_de_guardar_pago(pago, method=None):
	if not renta_configuracion.calcula(pago.company) or not _es_a_proveedor(pago):
		if pago.party_type == "Supplier":
			_sin_categorias_del_conector(pago)
		pago.dte_tipo_renta = pago.dte_lugar_servicio = pago.dte_motivo_renta = None
		return
	quien = renta_configuracion.para_retener(frappe.get_cached_doc("Supplier", pago.party), pago.posting_date)
	pago.dte_tipo_renta = pago.dte_tipo_renta or _tipo_de_las_ordenes(pago)
	pregunta = rc.pregunta_el_lugar(pago.dte_tipo_renta, con_certificado=bool(quien.tasas))
	pago.dte_lugar_servicio = (pago.dte_lugar_servicio or rc.AQUI) if pregunta else None
	tipo = rc.tipo_que_retiene(pago.dte_tipo_renta, pago.dte_lugar_servicio)
	pago.update(
		{
			"apply_tds": cint(bool(tipo)),
			"tax_withholding_category": renta.nombre_de_la_categoria(tipo) if tipo else None,
			"tax_withholding_group": quien.grupo_de_erpnext,
			"dte_motivo_renta": rc.motivo(tipo, quien) if tipo else None,
		}
	)


def validar_pago(pago, method=None):
	if not renta_configuracion.calcula(pago.company) or not _es_a_proveedor(pago):
		return
	if not _es_anticipo(pago):
		return
	if not pago.dte_tipo_renta:
		datos.error(rc.SIN_TIPO_EN_EL_ANTICIPO)
	if pago.docstatus != 0:
		return
	proveedor = frappe.get_cached_doc("Supplier", pago.party)
	if pago.dte_lugar_servicio == rc.DESDE_EL_EXTERIOR:
		datos.aviso(rc.AVISO_DESDE_EL_EXTERIOR)
	if proveedor.dte_asume_renta and D(pago.total_taxes_and_charges):
		datos.aviso(rc.AVISO_ASUMIDA_EN_ANTICIPO)
	quien = renta_configuracion.para_retener(proveedor, pago.posting_date)
	_avisar_del_proveedor(proveedor, quien, pago.posting_date, {pago.dte_tipo_renta})


def antes_de_validar_pago(pago, method=None):
	revisar_datos(pago)


def antes_de_cancelar_pago(pago, method=None):
	"""DTE-RENTA-18: la compra que ya descontó este anticipo quedaría con una parte sin retener."""
	if not renta_configuracion.es_grupo_del_conector(pago.tax_withholding_group):
		return
	compras = frappe.get_all(
		ENTRADA,
		filters={
			"parenttype": "Purchase Invoice",
			"withholding_doctype": pago.doctype,
			"withholding_name": pago.name,
			"docstatus": 1,
		},
		pluck="parent",
		distinct=True,
		order_by="parent",
	)
	datos.error(rc.error_anticipo_usado(compras))


def al_cancelar_pago(pago, method=None):
	al_cancelar(pago)


@frappe.whitelist()
def del_pago(doc):
	"""Para el formulario del pago: si pide el tipo de renta, el que se propone y si pregunta dónde se prestó el servicio."""
	pago = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(pago.doctype, "create" if pago.is_new() else "read", throw=True)
	if not renta_configuracion.calcula(pago.company) or not _es_a_proveedor(pago):
		return {"calcula": False}
	quien = renta_configuracion.para_retener(frappe.get_cached_doc("Supplier", pago.party), pago.posting_date)
	tipo = pago.dte_tipo_renta or _tipo_de_las_ordenes(pago)
	return {
		"calcula": True,
		"constancia_entregada": numeracion.pudo_perder_constancias(pago.company, pago.posting_date),
		"tipo": tipo,
		"pregunta_lugar": rc.pregunta_el_lugar(tipo, con_certificado=bool(quien.tasas)),
	}
