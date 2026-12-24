"""La renta que los clientes le retienen a la empresa (ESP-016): se registra en el pago recibido, que la descuenta en la cuenta de
activo, y se vigila que llegue su constancia."""

import frappe
from frappe.utils import cint, getdate

from erpnext_dte_sv import asuetos, bitacora, datos, renta_compra, renta_configuracion
from erpnext_dte_sv.lectura import D
from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.reglas import renta_cobro as reglas
from erpnext_dte_sv.reglas.formatos import PERSONA_JURIDICA

VENTA, FILA, TABLA = "Sales Invoice", "Renta retenida por cliente", "dte_renta_de_clientes"


def _es_de_cliente(pago):
	return pago.payment_type == "Receive" and pago.party_type == "Customer" and bool(pago.party)


def _aplica(pago):
	return _es_de_cliente(pago) and renta_configuracion.calcula(pago.company)


# --- El pago recibido ---


def antes_de_guardar_pago(pago, method=None):
	"""Las deducciones salen de la tabla, y lo que cubren se asigna a sus facturas."""
	antes = pago.get_doc_before_save()
	if not _aplica(pago):
		pago.set(TABLA, [])
	if not (pago.get(TABLA) or (antes and antes.get(TABLA))):
		return
	cuenta = renta_compra.cuenta(
		pago.company, "cuenta_renta_clientes", "registrar la renta que retiene un cliente"
	)
	for f in pago.get(TABLA):
		f.monto = f.monto or float(reglas.monto(D(f.base), f.tasa or 0))
	centro = pago.cost_center or frappe.get_cached_value("Company", pago.company, "cost_center")
	pago.set("deductions", [d for d in pago.deductions if d.account != cuenta])
	for f in pago.get(TABLA):
		pago.append(
			"deductions",
			{
				"account": cuenta,
				"cost_center": centro,
				"amount": f.monto,
				"description": reglas.descripcion(f.factura),
			},
		)
	_asignar(pago)


def _asignar(pago):
	"""Con $1,080.00 recibidos y $50.00 retenidos, la factura de $1,130.00 queda pagada.
	shortcut: solo si el pago y la factura van en la moneda de la empresa; en otra moneda la persona asigna el monto."""
	moneda = frappe.get_cached_value("Company", pago.company, "default_currency")
	if {pago.paid_from_account_currency or moneda, pago.paid_to_account_currency or moneda} != {moneda}:
		return
	libre = (
		D(pago.paid_amount)
		+ sum(D(d.amount) for d in pago.deductions if not d.is_exchange_gain_loss)
		- sum(D(ref.allocated_amount) for ref in pago.references)
	)
	for f in pago.get(TABLA):
		falta = min(libre, D(f.monto))
		for ref in _referencias(pago, f.factura):
			mas = min(falta, _pendiente(ref) - D(ref.allocated_amount))
			if mas > 0:
				ref.allocated_amount = float(D(ref.allocated_amount) + mas)
				falta -= mas
				libre -= mas


def _referencias(pago, factura):
	return [f for f in pago.references if f.reference_doctype == VENTA and f.reference_name == factura]


def _pendiente(ref):
	"""Una referencia que llega por API todavía no trae el saldo."""
	return D(ref.outstanding_amount or frappe.db.get_value(VENTA, ref.reference_name, "outstanding_amount"))


def validar_pago(pago, method=None):
	por_factura = {}
	for f in pago.get(TABLA) or []:
		datos.error(reglas.error_constancia_publica(f.constancia))
		if f.factura not in por_factura:
			por_factura[f.factura] = _ya_registrada(f.factura, pago.name)
		datos.error(
			reglas.error_fila(
				{
					"numero": f.idx,
					"factura": f.factura,
					"base": D(f.base),
					"monto": D(f.monto),
					"en_el_pago": bool(_referencias(pago, f.factura)),
					"neto": D(frappe.db.get_value(VENTA, f.factura, "base_net_total")),
					"otras": por_factura[f.factura],
				}
			)
		)
		por_factura[f.factura] += D(f.base)
		if pago.docstatus == 0:
			datos.aviso(reglas.aviso_monto(f.idx, D(f.base), f.tasa or 0, D(f.monto)))


def _ya_registrada(factura, pago):
	filas = frappe.get_all(
		FILA,
		{"factura": factura, "docstatus": 1, "parenttype": "Payment Entry", "parent": ["!=", pago or ""]},
		pluck="base",
	)
	return sum((D(b) for b in filas), D(0))


def antes_de_cambiar_pago_validado(pago, method=None):
	"""ERPNext no deja cambiar la factura ni los montos de una fila; aquí, tampoco agregar ni quitar filas."""
	antes = pago.get_doc_before_save()
	if [f.name for f in pago.get(TABLA)] != [f.name for f in antes.get(TABLA)]:
		datos.error(reglas.FILAS_FIJAS)
	for f in pago.get(TABLA):
		datos.error(reglas.error_constancia_publica(f.constancia))


@frappe.whitelist()
def del_cobro(doc):
	"""Para el formulario del pago recibido: si muestra la tabla y, por cada factura que todavía no está en ella, lo que el cliente
	pudo retener. completa: el pago asigna todo el saldo, así que lo recibido fue menos."""
	pago = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(pago.doctype, "create" if pago.is_new() else "read", throw=True)
	if not _aplica(pago):
		return {"aplica": False}
	filas = [] if pago.docstatus else _propuestas(pago)
	return {
		"aplica": True,
		"filas": filas,
		"pregunta": reglas.pregunta(sum(D(f["monto"]) for f in filas)) if filas else None,
	}


def _propuestas(pago):
	cliente = datos.persona(frappe.get_cached_doc("Customer", pago.party))
	if cliente["tipo_de_persona"] != PERSONA_JURIDICA or not cliente["en_el_salvador"]:
		return []
	# shortcut: una persona natural se reconoce por su DUI como NIT; con el NIT de 14 números se propone la tasa de empresa.
	grupo = renta.NATURAL if len(datos.nit(pago.company) or "") == 9 else renta.EMPRESA
	asignado, filas = {}, []
	for ref in pago.references:
		if ref.reference_doctype == VENTA:
			asignado[ref.reference_name] = asignado.get(ref.reference_name, D(0)) + D(ref.allocated_amount)
	for factura in set(asignado) - {f.factura for f in pago.get(TABLA)}:
		filas += _de_la_factura(pago, factura, asignado[factura], grupo)
	return sorted(filas, key=lambda f: (f["factura"], f["tasa"]))


def _de_la_factura(pago, factura, asignado, grupo):
	si = frappe.get_doc(VENTA, factura)
	if (
		si.customer != pago.party
		or si.company != pago.company
		or si.is_return
		or not si.has_permission("read")
	):
		return []
	tipos = [
		(frappe.get_cached_value("Item", it.item_code, "dte_tipo_renta"), it)
		for it in si.items
		if it.item_code
	]
	por_tasa = reglas.bases([(tipo, D(it.base_net_amount)) for tipo, it in tipos], grupo)
	pendiente = D(si.outstanding_amount)
	filas = reglas.propuesta(por_tasa, total=D(si.base_grand_total), pendiente=pendiente, asignado=asignado)
	return [
		{
			"factura": factura,
			"base": float(base),
			"tasa": tasa,
			"monto": float(monto),
			"completa": cint(asignado >= pendiente),
		}
		for base, tasa, monto in filas
	]


# --- La factura de venta ---


def revisar_venta(doc):
	"""DTE-RENTA-13. La retención de ERPNext suma al total de una venta."""
	if doc.doctype == VENTA and any(D(e.withholding_amount) for e in doc.tax_withholding_entries):
		datos.error(reglas.ERROR_RETENCION_DE_ERPNEXT)


# --- Las constancias que faltan ---


def recordar():
	"""DTE-RENTA-11, una vez al mes: a los administradores DTE y a los contadores."""
	for e in frappe.get_all("Emisor DTE", {"activo": 1, "calcular_renta": 1}, pluck="name"):
		cuantas = len(retenidas({"company": e, "sin_constancia": 1}))
		aviso = reglas.recordatorio(e, getdate(bitacora.ahora_sv()), asuetos.del_emisor(e), cuantas)
		if aviso and not frappe.db.exists("Notification Log", {"subject": aviso[0], "document_name": e}):
			datos.avisar({*datos.administradores(), *datos.contadores()}, *aviso, nombre=e)


def retenidas(filtros):
	"""Las filas de los pagos validados, para el informe y el recordatorio. filtros: company, from_date, to_date, customer y
	sin_constancia."""
	pago, fila = frappe.qb.DocType("Payment Entry"), frappe.qb.DocType(FILA)
	venta, cliente = frappe.qb.DocType(VENTA), frappe.qb.DocType("Customer")
	consulta = (
		frappe.qb.from_(fila)
		.join(pago)
		.on((pago.name == fila.parent) & (fila.parenttype == "Payment Entry"))
		.left_join(venta)
		.on(venta.name == fila.factura)
		.left_join(cliente)
		.on(cliente.name == pago.party)
		.select(
			pago.posting_date.as_("fecha"),
			pago.name.as_("pago"),
			pago.company,
			pago.party.as_("cliente"),
			cliente.customer_name.as_("nombre"),
			cliente.tax_id.as_("nit"),
			fila.factura,
			venta.dte.as_("codigo_de_generacion"),
			fila.base,
			fila.tasa,
			fila.monto,
			fila.numero_constancia,
			fila.fecha_constancia,
			fila.constancia,
		)
		.where((pago.docstatus == 1) & (pago.company == filtros["company"]))
		.orderby(pago.posting_date, pago.name, fila.idx)
	)
	if filtros.get("from_date"):
		consulta = consulta.where(pago.posting_date >= filtros["from_date"])
	if filtros.get("to_date"):
		consulta = consulta.where(pago.posting_date <= filtros["to_date"])
	if filtros.get("customer"):
		consulta = consulta.where(pago.party == filtros["customer"])
	filas = consulta.run(as_dict=True)
	return [f for f in filas if not f.constancia] if cint(filtros.get("sin_constancia")) else filas
