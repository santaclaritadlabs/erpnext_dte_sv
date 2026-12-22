"""Lee de ERPNext los datos de una factura para armar su DTE (reglas/fe.py, reglas/ccf.py y reglas/notas.py). Sin decisiones de negocio:
cuando falta un dato maestro, devuelve el mensaje DTE-JSON-01 que dice dónde completarlo."""

import json
from decimal import Decimal

import frappe
from frappe.utils import cstr, getdate, strip_html

from erpnext_dte_sv import conservacion
from erpnext_dte_sv.registro import DT, jws_vigente
from erpnext_dte_sv.reglas import asociados, ccf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import AJUSTES, RETORNO
from erpnext_dte_sv.reglas.formatos import solo_digitos

NO_APLICA = "N/A"  # marca «no aplica» de ERPNext en la plantilla de impuestos del artículo


class FaltaDato(frappe.ValidationError):
	pass


def falta(texto):
	frappe.throw(rd.msg_json_01(texto), FaltaDato, title="Facturación electrónica (MH)")


def D(valor):
	return Decimal(cstr(valor or 0))


def _codigo(doctype, nombre):
	return nombre and frappe.db.get_value(doctype, nombre, "codigo")


def direccion(nombre):
	"""Dirección del JSON: códigos del MH y complemento. None si falta el distrito."""
	if not nombre:
		return None
	a = frappe.db.get_value(
		"Address",
		nombre,
		["address_line1", "address_line2", "city", "dte_departamento", "dte_municipio", "dte_distrito"],
		as_dict=True,
	)
	if not (a and a.dte_departamento and a.dte_municipio and a.dte_distrito):
		return None
	complemento = rd.texto(", ".join(p for p in (a.address_line1, a.address_line2, a.city) if p), 200)
	return {
		"departamento": _codigo("Departamento MH", a.dte_departamento),
		"municipio": _codigo("Municipio MH", a.dte_municipio),
		"distrito": _codigo("Distrito MH", a.dte_distrito),
		"complemento": complemento,
	}


def actividad(codigo):
	return (
		(codigo, frappe.db.get_value("Actividad economica MH", codigo, "nombre")) if codigo else (None, None)
	)


def emisor(empresa, establecimiento, punto_de_venta):
	c = frappe.db.get_value(
		"Company",
		empresa,
		[
			"tax_id",
			"company_name",
			"dte_nrc",
			"dte_actividad_economica",
			"dte_nombre_comercial",
			"phone_no",
			"email",
		],
		as_dict=True,
	)
	est = (
		frappe.db.get_value(
			"Establecimiento DTE", establecimiento, ["direccion", "codigo_interno"], as_dict=True
		)
		or {}
	)
	pdv = frappe.db.get_value("Punto de Venta DTE", punto_de_venta, "codigo_interno")
	cod, desc = actividad(c.dte_actividad_economica)
	if len(rd.texto(c.phone_no) or "") < 8:
		falta(
			f"La empresa {empresa} no tiene teléfono (8 caracteres o más). Complétalo en la empresa (campo «Teléfono»)."
		)
	if not rd.CORREO.match(rd.texto(c.email) or ""):
		falta(
			f"La empresa {empresa} no tiene un correo válido. Complétalo en la empresa (campo «Correo electrónico»)."
		)
	return {
		"nit": solo_digitos(c.tax_id),
		"nrc": solo_digitos(c.dte_nrc),
		"nombre": rd.texto(c.company_name),  # razón social al validar la factura; queda en la copia del DTE
		"codActividad": cod,
		"descActividad": desc,
		"nombreComercial": rd.texto(c.dte_nombre_comercial) or None,
		"direccion": direccion(est.get("direccion")),
		"telefono": rd.texto(c.phone_no),
		"correo": rd.texto(c.email),
		"codEstable": est.get("codigo_interno") or None,
		"codPuntoVenta": pdv or None,
	}


def receptor(inv):
	"""(receptor, avisos) del cliente de la factura: ver documento.receptor."""
	c = frappe.db.get_value(
		"Customer",
		inv.customer,
		[
			"tax_id",
			"dte_tipo_documento_identificacion",
			"dte_nrc",
			"dte_actividad_economica",
		],
		as_dict=True,
	)
	cod, desc = actividad(c.dte_actividad_economica)
	telefono = inv.get("contact_mobile") or (
		inv.contact_person and frappe.db.get_value("Contact", inv.contact_person, "phone")
	)
	return rd.receptor(
		{
			"nombre": inv.customer_name,
			"tipo_documento": c.dte_tipo_documento_identificacion,
			"numero": c.tax_id,
			"nrc": c.dte_nrc,
			"cod_actividad": cod,
			"desc_actividad": desc,
			"direccion": direccion(inv.customer_address),
			"telefono": telefono,
			"correo": inv.get("contact_email"),
		}
	)


def cliente_retiene(inv):
	"""Si el cliente le retiene el 1 % de IVA a la empresa, por las casillas de los dos (ESP-010, «Quién retiene»)."""
	cliente = frappe.db.get_value(
		"Customer", inv.customer, ["dte_gran_contribuyente", "dte_agente_designado"], as_dict=True
	)
	return bool(cliente) and rd.cliente_retiene(
		emisor_gran_contribuyente=frappe.db.get_value("Emisor DTE", inv.company, "gran_contribuyente"),
		gran_contribuyente=cliente.dte_gran_contribuyente,
		agente_designado=cliente.dte_agente_designado,
	)


def empresa_percibe(inv):
	"""Si la empresa le percibe el 1 % de IVA al cliente en un crédito fiscal (ESP-010, «Quién retiene»)."""
	return ccf.empresa_percibe(
		emisor_gran_contribuyente=frappe.db.get_value("Emisor DTE", inv.company, "gran_contribuyente"),
		gran_contribuyente=frappe.db.get_value("Customer", inv.customer, "dte_gran_contribuyente"),
	)


def es_iva(cuenta):
	return frappe.get_cached_value("Account", cuenta, "dte_tributo") == rd.TRIBUTO_IVA


def filas_de_iva(inv):
	return [t for t in inv.taxes if es_iva(t.account_head)]


def tasa_de_linea(item, iva):
	mapa = json.loads(item.item_tax_rate or "{}")
	tasa = mapa.get(iva.account_head, iva.rate)
	return NO_APLICA if tasa == NO_APLICA else D(tasa)


def lineas(inv, iva):
	resultado = []
	if len(inv.items) > rd.MAX_ITEMS:
		falta(f"La factura tiene {len(inv.items)} líneas. El MH acepta como máximo {rd.MAX_ITEMS}.")
	for it in inv.items:
		tipo = frappe.db.get_value("Item", it.item_code, "dte_tipo_item")
		if not tipo:
			falta(
				f"El artículo {it.item_code} no tiene su tipo de ítem del MH. Complétalo en el artículo (campo «Tipo de ítem»)."
			)
		unidad = frappe.db.get_value("UOM", it.uom, "dte_unidad_medida")
		if not unidad:
			falta(
				f"La unidad de medida «{it.uom}» no tiene su equivalente del MH. Configúralo en la unidad de medida "
				"(campo «Unidad de medida del MH»)."
			)
		codigo_tipo = int(_codigo("Tipo de item MH", tipo))
		if error := rd.error_tipo_de_item(it.item_code, codigo_tipo):
			frappe.throw(error, FaltaDato)
		tasa = tasa_de_linea(it, iva)
		if tasa == NO_APLICA:
			falta(
				f"La línea {it.idx} ({it.item_code}) tiene el IVA marcado como «no aplica». Usa una plantilla de impuestos "
				"del artículo con el IVA al 13 % o al 0 %."
			)
		error = rd.error_tasa_de_linea(it.item_code, tasa)
		if error:
			frappe.throw(error, FaltaDato)
		precio, rate = D(it.base_price_list_rate), D(it.base_rate)
		antes = precio if precio > rate else rate
		resultado.append(
			{
				"codigo": it.item_code,
				"descripcion": strip_html(it.description or "") or it.item_name,
				"cantidad": D(it.qty),
				"unidad": int(_codigo("Unidad de medida MH", unidad)),
				"tipo": codigo_tipo,
				"precio": antes,
				"descuento": (antes - rate) * D(it.qty),
				"importe": D(it.base_amount),
				"tasa": tasa,
				"no_sujeta": bool(
					it.item_tax_template
					and frappe.db.get_value("Item Tax Template", it.item_tax_template, "dte_no_sujeta")
				),
			}
		)
	return resultado


def _forma_de_pago(modo):
	codigo = frappe.db.get_value("Mode of Payment", modo, "dte_forma_pago")
	if not codigo:
		falta(
			f"El modo de pago «{modo}» no tiene su forma de pago del MH. Configúrala en el modo de pago (campo «Forma "
			"de pago del MH»)."
		)
	return _codigo("Forma de pago MH", codigo)


def cobros(inv):
	"""[(forma de pago, monto aplicado, referencia)]: pagos de la factura sin el vuelto, y anticipos."""
	resultado = []
	vuelto = D(inv.get("base_change_amount"))
	pagos = [p for p in (inv.get("payments") or []) if D(p.base_amount)]
	efectivo = next((p for p in pagos if p.type == "Cash"), pagos[0] if pagos else None)
	for p in pagos:
		monto = D(p.base_amount) - (vuelto if p is efectivo else 0)
		resultado.append((_forma_de_pago(p.mode_of_payment), monto, p.get("reference_no")))
	for a in inv.get("advances") or []:
		if not D(a.allocated_amount):
			continue
		modo, ref = (
			frappe.db.get_value("Payment Entry", a.reference_name, ["mode_of_payment", "reference_no"])
			if a.reference_type == "Payment Entry"
			else (None, None)
		) or (None, None)
		if not modo:
			falta(f"El anticipo {a.reference_name} no tiene modo de pago. Complétalo en la entrada de pago.")
		resultado.append((_forma_de_pago(modo), D(a.allocated_amount) * D(inv.conversion_rate or 1), ref))
	return resultado


def saldo(inv):
	"""Lo que queda por cobrar, en moneda de la empresa."""
	moneda = frappe.get_cached_value("Company", inv.company, "default_currency")
	factor = 1 if (inv.get("party_account_currency") or moneda) == moneda else D(inv.conversion_rate or 1)
	return rd.r(D(inv.outstanding_amount) * factor)


def codigos_del_mh(establecimiento, punto_de_venta):
	"""Los códigos con que el MH conoce el establecimiento y el punto de venta. Un DTE los lleva en su número de control."""
	return {
		"codEstableMH": _codigo_mh("Establecimiento DTE", establecimiento),
		"codPuntoVentaMH": _codigo_mh("Punto de Venta DTE", punto_de_venta),
	}


def _codigo_mh(doctype, nombre):
	return frappe.db.get_value(doctype, nombre, "codigo_mh")


def vencimiento(inv):
	cuotas = [getdate(c.due_date) for c in inv.get("payment_schedule") or [] if c.due_date]
	return max(cuotas) if cuotas else (getdate(inv.due_date) if inv.get("due_date") else None)


def total_factura(inv):
	redondeado = not inv.get("disable_rounded_total") and D(inv.get("base_rounded_total"))
	return D(inv.base_rounded_total) if redondeado else D(inv.base_grand_total)


def codigo_de_condicion(inv):
	c = inv.dte_condicion_operacion
	return str((c and _codigo("Condicion de la operacion MH", c)) or c)


def firmado_vigente(nombre):
	"""El JSON firmado vigente del DTE: lo que se emitió, no los datos actuales de ERPNext."""
	jws = conservacion.leer(nombre, jws_vigente(nombre)).decode()
	return rd.leer(conservacion.contenido_firmado(jws))


def original(inv):
	"""El registro DTE de la factura de «Return Against», o None. fecha_emision como fecha."""
	dte = inv.get("return_against") and frappe.db.get_value(inv.doctype, inv.return_against, "dte")
	return dte and frappe.db.get_value(
		DT,
		dte,
		[
			"name",
			"estado",
			"motivo_espera",
			"ambiente",
			"tipo_dte",
			"fecha_emision",
			"documento",
			"retornar_hasta",
		],
		as_dict=True,
	)


def documento_original(inv):
	"""El JSON del DTE que ajusta una nota o un retorno: el firmado o, mientras no se firme, la copia tomada al validar su factura, con
	su código y su fecha."""
	dte = original(inv)
	if conservacion.existe(dte.name, jws_vigente(dte.name)):
		return firmado_vigente(dte.name)
	documento = rd.leer(frappe.db.get_value(DT, dte.name, "documento_validado"))
	documento["identificacion"].update(codigoGeneracion=dte.name, fecEmi=str(dte.fecha_emision))
	return documento


def _quien_retiene(inv):
	"""{agente_retencion, percibe}: por las casillas del cliente y de la empresa; en una nota o un retorno, lo que
	llevó el DTE que ajusta."""
	if inv.dte_tipo_dte in AJUSTES:
		resumen = documento_original(inv)["resumen"]
		return {"agente_retencion": resumen["ivaRete"] > 0, "percibe": resumen.get("ivaPerci", 0) > 0}
	return {
		"agente_retencion": cliente_retiene(inv),
		"percibe": empresa_percibe(inv),  # la factura (FE) no la lleva: fe.calcular no la usa
	}


def ventas(inv, iva):
	"""Lo que calcular de cada tipo necesita: las líneas, el descuento de la factura y quién retiene o percibe. En una
	devolución, los montos van en negativo, como en ERPNext. iva: la fila de IVA de la factura."""
	return {
		"lineas": lineas(inv, iva),
		"iva_incluido": bool(iva.included_in_print_rate),
		"descuento": D(inv.base_discount_amount),
		"descuento_con_iva": inv.apply_discount_on == "Grand Total",
		"porcentaje": D(inv.additional_discount_percentage),
		**_quien_retiene(inv),
	}


def documentos_asociados(inv, actividad_de_la_empresa):
	"""La tabla «Documentos asociados» de la factura como va en el DTE."""
	filas = [
		{campo: f.get(campo) for campo in asociados.CAMPOS} for f in inv.get("dte_documentos_asociados") or []
	]
	if error := asociados.error_asociados(filas, actividad_de_la_empresa):
		frappe.throw(error, FaltaDato)
	return asociados.armar(filas)


def datos(inv, identificacion, empresa, establecimiento, punto_de_venta):
	"""Lo que pide armar de cada tipo."""
	filas = filas_de_iva(inv)
	if len(filas) != 1:
		frappe.throw(rd.error_impuestos(len(filas), None, None), FaltaDato)
	iva = filas[0]
	error = (
		rd.error_impuestos(1, D(iva.rate), None)
		if iva.charge_type == "On Net Total"
		else (rd.IVA_SOBRE_EL_NETO)
	)
	if error:
		frappe.throw(error, FaltaDato)
	datos_del_emisor = emisor(empresa, establecimiento, punto_de_venta)
	comunes = {"identificacion": identificacion, "emisor": datos_del_emisor, **ventas(inv, iva)}
	if inv.dte_tipo_dte == RETORNO:
		datos_del_emisor |= codigos_del_mh(establecimiento, punto_de_venta)
	if inv.dte_tipo_dte in AJUSTES:
		return {**comunes, "original": documento_original(inv)}
	return {
		**comunes,
		"receptor": receptor(inv)[0],
		"asociados": documentos_asociados(inv, datos_del_emisor["codActividad"]),
		"condicion": codigo_de_condicion(inv),
		"cobros": cobros(inv),
		"saldo": saldo(inv),
		"dias": rd.dias_de_plazo(getdate(inv.posting_date), vencimiento(inv)),
	}


def catalogos():
	"""Códigos vigentes de los catálogos, para la validación local."""

	def codigos(doctype):
		return set(frappe.get_all(doctype, filters={"vigente": 1}, pluck="codigo"))

	distritos = set()
	for d in frappe.get_all("Distrito MH", filters={"vigente": 1}, fields=["codigo", "padre"]):
		dep, mun = d.padre.split("-")
		distritos.add((dep, mun, d.codigo))
	return {
		"unidades": {int(c) for c in codigos("Unidad de medida MH")},
		"formas_pago": codigos("Forma de pago MH"),
		"actividades": codigos("Actividad economica MH"),
		"documentos": codigos("Tipo de documento de identificacion MH"),
		"distritos": distritos,
	}
