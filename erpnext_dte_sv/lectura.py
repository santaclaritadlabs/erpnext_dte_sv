"""Lee de ERPNext los datos de una factura de venta o de compra para armar su DTE (reglas/tipos.py). Sin decisiones de negocio:
cuando falta un dato maestro, devuelve el mensaje DTE-JSON-01 que dice dónde completarlo."""

import json

import frappe
from frappe.utils import getdate, strip_html

from erpnext_dte_sv import archivos, cargos, compras, relacionados
from erpnext_dte_sv import datos as base
from erpnext_dte_sv.datos import D
from erpnext_dte_sv.registro import DT, jws_vigente
from erpnext_dte_sv.reglas import (
	asociados,
	ccf,
	cde,
	cle,
	clientes,
	cre,
	fex,
	fse,
	nota_retencion,
	tercero,
	tipos,
)
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	DONACION,
	EXPORTACION,
	LIQUIDACION,
	LIQUIDACION_A_MANDANTE,
	RETENCION,
	RETORNO,
	SIN_RETENCION,
	TRANSFERENCIA,
)
from erpnext_dte_sv.reglas.formatos import solo_digitos
from erpnext_dte_sv.reglas.relacionados import Relacionado


class FaltaDato(frappe.ValidationError):
	pass


def falta(texto):
	frappe.throw(rd.msg_json_01(texto), FaltaDato, title="Facturación electrónica (MH)")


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


def _del_extranjero(inv):
	"""Lo que una exportación pide además del cliente: su país y su dirección como texto, su tipo de persona y su actividad."""
	c = frappe.db.get_value("Customer", inv.customer, ["customer_type", "dte_actividad_texto"], as_dict=True)
	campos = ["country", "address_line1", "address_line2", "city", "state", "pincode"]
	a = (inv.customer_address and frappe.db.get_value("Address", inv.customer_address, campos)) or [None] * 6
	codigo = ((a[0] and frappe.get_cached_value("Country", a[0], "code")) or "").upper()
	nombre = codigo and frappe.db.get_value("Pais MH", codigo, "nombre")
	return {
		"actividad_texto": c.dte_actividad_texto,
		"cod_pais": codigo if nombre else None,
		"nombre_pais": nombre or None,
		"en_el_salvador": clientes.esta_en_el_salvador(a[0]),
		"complemento": ", ".join(parte for parte in a[1:] if parte),
		"tipo_de_persona": c.customer_type,
	}


def _de_la_ficha(persona):
	"""Lo que documento.receptor toma de la ficha del cliente o del proveedor."""
	cod, desc = actividad(persona.dte_actividad_economica)
	return {
		"nombre": persona.customer_name if persona.doctype == "Customer" else persona.supplier_name,
		"tipo_documento": persona.dte_tipo_documento_identificacion,
		"numero": persona.tax_id,
		"nrc": persona.dte_nrc,
		"cod_actividad": cod,
		"desc_actividad": desc,
	}


def _direccion_de(inv, persona):
	if base.es_compra(inv):
		return base.direccion_principal(persona)
	return inv.shipping_address_name if base.es_entrega(inv) else inv.customer_address


def receptor(inv):
	"""(receptor, avisos) del cliente o del proveedor de la factura: ver documento.receptor y fex.receptor. La dirección del
	cliente es la de la factura o, en una entrega, adonde van los bienes; la del proveedor, su dirección principal."""
	c = base.contraparte(inv)
	telefono = inv.get("contact_mobile") or (
		inv.get("contact_person") and frappe.db.get_value("Contact", inv.contact_person, "phone")
	)
	persona = _de_la_ficha(c) | {
		"nombre": base.nombre_de_contraparte(inv),
		"direccion": direccion(_direccion_de(inv, c)),
		"telefono": telefono,
		"correo": inv.get("contact_email"),
	}
	if inv.dte_tipo_dte in (EXPORTACION, DONACION):
		return tipos.REGLAS[inv.dte_tipo_dte].receptor(persona | _del_extranjero(inv))
	return rd.receptor(persona)


def receptor_de_la_ficha(cliente):
	"""(receptor, avisos) de un cliente, con el contacto y la dirección principales de su ficha: ver documento.receptor."""
	ficha = frappe.get_cached_doc("Customer", cliente)
	return rd.receptor(
		_de_la_ficha(ficha)
		| {
			"direccion": direccion(base.direccion_principal(ficha)),
			"telefono": ficha.mobile_no,
			"correo": ficha.email_id,
		}
	)


def mandantes(inv):
	"""[{nombre, mandante, nombre_mandante}] de las líneas de la factura, como lo pide reglas/tercero; vacío si la empresa no
	emite el comprobante de liquidación, porque entonces no vende por cuenta de nadie."""
	if not base.emite(inv.company, LIQUIDACION):
		return []
	filas = [it for it in inv.get("items") or [] if it.item_code]
	mandante_de = dict(
		frappe.get_all(
			"Item",
			filters={"name": ["in", {it.item_code for it in filas}], "dte_mandante": ["is", "set"]},
			fields=["name", "dte_mandante"],
			as_list=True,
		)
	)
	nombres = {m: frappe.get_cached_value("Customer", m, "customer_name") for m in set(mandante_de.values())}
	return [
		{"nombre": it.item_name, "mandante": m, "nombre_mandante": nombres.get(m)}
		for it, m in ((it, mandante_de.get(it.item_code)) for it in filas)
	]


def venta_por_cuenta_de(inv):
	"""La sección ventaTercero de una venta; None si es propia. El mandante lo puso el servidor en la factura al guardarla."""
	if error := tercero.error_mezcla(mandantes(inv)):
		frappe.throw(error, FaltaDato)
	if not inv.dte_mandante:
		return None
	datos_del_mandante, _ = receptor_de_la_ficha(inv.dte_mandante)
	if error := tercero.error_datos(datos_del_mandante["nombre"] or inv.dte_mandante, datos_del_mandante):
		frappe.throw(error, FaltaDato)
	return tercero.armar(datos_del_mandante)


def liquidacion_que_se_cobra(inv):
	"""El Relacionado del comprobante de liquidación cuya comisión cobra la factura, o None."""
	nombre = inv.get("dte_liquidacion")
	if not nombre:
		return None
	liquidacion = frappe.db.get_value(
		LIQUIDACION_A_MANDANTE, nombre, ["company", "customer", "dte"], as_dict=True
	)
	dte = frappe.db.get_value(DT, liquidacion.dte, ["name", "estado", "fecha_emision"], as_dict=True) or {}
	corresponde = (liquidacion.company, liquidacion.customer) == (inv.company, inv.customer)
	if error := cle.error_liquidacion_que_se_cobra(nombre, corresponde=corresponde, estado=dte.get("estado")):
		frappe.throw(error, FaltaDato)
	return Relacionado(LIQUIDACION, dte["name"], dte["fecha_emision"])


def cliente_retiene(inv):
	"""Si el cliente le retiene el 1 % de IVA a la empresa, por las casillas de los dos (ESP-010, «Quién retiene»)."""
	cliente = frappe.db.get_value(
		"Customer", inv.customer, ["dte_gran_contribuyente", "dte_agente_designado"], as_dict=True
	)
	return bool(cliente) and rd.comprador_retiene(
		vendedor_gran_contribuyente=frappe.db.get_value("Emisor DTE", inv.company, "gran_contribuyente"),
		gran_contribuyente=cliente.dte_gran_contribuyente,
		agente_designado=cliente.dte_agente_designado,
	)


def empresa_percibe(inv):
	"""Si la empresa le percibe el 1 % de IVA al cliente en un crédito fiscal (ESP-010, «Quién retiene»)."""
	return ccf.empresa_percibe(
		emisor_gran_contribuyente=frappe.db.get_value("Emisor DTE", inv.company, "gran_contribuyente"),
		gran_contribuyente=frappe.db.get_value("Customer", inv.customer, "dte_gran_contribuyente"),
	)


def filas_de_iva(inv):
	return [t for t in inv.taxes if compras.es_iva(t.account_head)]


def tasa_de_linea(item, iva):
	"""La tasa de IVA de la línea, NO_APLICA si su plantilla lo dice, y cero en una factura sin fila de IVA."""
	if not iva:
		return rd.CERO
	mapa = json.loads(item.item_tax_rate or "{}")
	tasa = mapa.get(iva.account_head, iva.rate)
	return cre.NO_APLICA if tasa == cre.NO_APLICA else D(tasa)


def _linea(it):
	"""Lo que una línea de venta o de compra lleva al DTE, sin su IVA."""
	if not it.item_code:
		falta(f"La línea {it.idx} no tiene artículo. Elige uno con su «Tipo de ítem» del MH.")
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
	precio, rate = D(it.base_price_list_rate), D(it.base_rate)
	antes = precio if precio > rate else rate
	return {
		"codigo": it.item_code,
		"nombre": it.item_name,
		"descripcion": strip_html(it.description or "") or it.item_name,
		"cantidad": D(it.qty),
		"unidad": int(_codigo("Unidad de medida MH", unidad)),
		"tipo": codigo_tipo,
		"precio": antes,
		"descuento": (antes - rate) * D(it.qty),
		"importe": D(it.base_amount),
	}


def _revisar_cuantas_lineas(inv):
	if len(inv.items) > rd.MAX_ITEMS:
		falta(f"El documento tiene {len(inv.items)} líneas. El MH acepta como máximo {rd.MAX_ITEMS}.")


def lineas(inv, iva):
	_revisar_cuantas_lineas(inv)
	con_turismo = base.es_venta(inv)  # una entrega no lo cobra
	if con_turismo:
		cargos.revisar_filas_de_turismo(inv)
	resultado = []
	for it in inv.items:
		linea, tasa = _linea(it), tasa_de_linea(it, iva)
		if tasa == cre.NO_APLICA:
			falta(
				f"La línea {it.idx} ({it.item_code}) tiene el IVA marcado como «no aplica». Usa una plantilla de impuestos "
				"del artículo con el IVA al 13 % o al 0 %."
			)
		error = rd.error_tasa_de_linea(it.item_code, tasa)
		if error:
			frappe.throw(error, FaltaDato)
		no_sujeta = it.item_tax_template and frappe.db.get_value(
			"Item Tax Template", it.item_tax_template, "dte_no_sujeta"
		)
		resultado.append(
			{
				**linea,
				"tasa": tasa,
				"no_sujeta": bool(no_sujeta),
				"turismo": con_turismo and cargos.lleva_turismo(inv, it),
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
	"""[(forma de pago, monto aplicado, referencia)]: pagos de la factura sin el vuelto, y anticipos sin la renta que se les
	retuvo."""
	resultado = []
	vuelto = D(inv.get("base_change_amount"))
	pagos = [p for p in (inv.get("payments") or []) if D(p.base_amount)]
	efectivo = next((p for p in pagos if p.type == "Cash"), pagos[0] if pagos else None)
	for p in pagos:
		monto = D(p.base_amount) - (vuelto if p is efectivo else 0)
		resultado.append((_forma_de_pago(p.mode_of_payment), monto, p.get("reference_no")))
	# Una compra pagada al validarla. ERPNext solo llena base_paid_amount desde el formulario.
	if inv.get("is_paid") and D(inv.paid_amount):
		if not inv.mode_of_payment:
			falta(
				"La compra está marcada como pagada («Está pagado») y no tiene modo de pago. Elígelo en la compra."
			)
		resultado.append(
			(_forma_de_pago(inv.mode_of_payment), D(inv.paid_amount) * D(inv.conversion_rate or 1), None)
		)
	retenida = renta(inv)["por_anticipo"]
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
		monto = D(a.allocated_amount) * D(inv.conversion_rate or 1) - retenida.get(a.reference_name, 0)
		resultado.append((_forma_de_pago(modo), monto, ref))
	if retenido := compras.retenido(inv):
		# El total a pagar de la factura de sujeto excluido no resta este IVA, y sus pagos tienen que sumarlo.
		resultado.append((fse.FORMA_DEL_IVA_RETENIDO, retenido, fse.REFERENCIA_DEL_IVA_RETENIDO))
	return resultado


def renta(inv):
	"""La renta retenida en una compra, de la tabla «Tax Withholding Entries» de ERPNext: operacion, la de toda la compra;
	en_la_compra, lo que esta factura descuenta en sus impuestos; y por_anticipo, {pago: la que ya se retuvo en él}."""
	propias = [
		e
		for e in inv.get("tax_withholding_entries") or []
		if e.taxable_name == inv.name and e.withholding_name
	]
	por_anticipo = {}
	for e in propias:
		if e.withholding_name != inv.name:
			por_anticipo[e.withholding_name] = por_anticipo.get(e.withholding_name, 0) + D(
				e.withholding_amount
			)
	return {
		"operacion": sum((D(e.withholding_amount) for e in propias), D(0)),
		"en_la_compra": sum(
			(D(t.base_tax_amount) for t in inv.get("taxes") or [] if t.get("is_tax_withholding_account")),
			D(0),
		),
		"por_anticipo": por_anticipo,
	}


def aviso_de_renta(inv):
	"""El aviso de fse.aviso_renta de una compra, o None."""
	servicios = sum(
		D(it.base_net_amount)
		for it in inv.items
		if it.item_code and frappe.db.get_value("Item", it.item_code, "dte_tipo_item") in fse.CON_RENTA
	)
	proveedor = base.contraparte(inv)
	return fse.aviso_renta(
		frappe.utils.escape_html(proveedor.supplier_name),
		proveedor.supplier_type,
		servicios,
		renta(inv)["operacion"],
	)


def saldo(inv):
	"""Lo que queda por cobrar o por pagar, en moneda de la empresa."""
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
	if inv.doctype == TRANSFERENCIA:
		return D(inv.total_incoming_value)
	redondeado = not inv.get("disable_rounded_total") and D(inv.get("base_rounded_total"))
	return D(inv.base_rounded_total) if redondeado else D(inv.base_grand_total)


def total_a_pagar(inv):
	"""El total a pagar del DTE. En una compra con renta retenida en un anticipo, el total de la factura solo descuenta el
	resto: de USD 300.00 con renta de 30.00 y 10.00 ya retenidos, la factura dice 280.00 y el DTE 270.00."""
	return total_sin_renta(inv) - renta(inv)["operacion"]


def total_sin_renta(inv):
	"""El total de la factura antes de restar la renta que ERPNext puso en sus impuestos y el IVA que el conector retuvo."""
	return total_factura(inv) + renta(inv)["en_la_compra"] + compras.retenido(inv)


def por_liquidar(inv):
	"""Lo que se cobra o se le paga a la otra parte: el total a pagar del DTE sin el IVA que se le retuvo al proveedor."""
	return total_a_pagar(inv) - compras.retenido(inv)


def codigo_de_condicion(inv):
	c = inv.dte_condicion_operacion
	return str((c and _codigo("Condicion de la operacion MH", c)) or c)


def firmado_vigente(nombre):
	"""El JSON firmado vigente del DTE: lo que se emitió, no los datos actuales de ERPNext."""
	jws = archivos.leer(nombre, jws_vigente(nombre)).decode()
	return rd.leer(archivos.contenido_firmado(jws))


def original(inv):
	"""El registro DTE que ajusta el documento, de la factura de «Return Against», o None. fecha_emision como fecha."""
	if base.es_nota_de_retencion(inv):
		return base.retencion_original(inv)
	dte = inv.get("return_against") and frappe.db.get_value(inv.doctype, inv.return_against, "dte")
	return dte and frappe.db.get_value(
		DT,
		dte,
		base.CAMPOS_DEL_ORIGINAL,
		as_dict=True,
	)


def documento_original(inv):
	"""El JSON del DTE que ajusta una nota o un retorno."""
	return _emitido(original(inv))


def codigo_del_comprobante(inv):
	"""El código de retención del comprobante de la compra que devuelve el documento."""
	return nota_retencion.codigo(_emitido(base.retencion_original(inv)))


def _emitido(dte):
	"""El JSON firmado de un DTE o, mientras no se firme, la copia tomada al validar su factura, con su código y su fecha."""
	if archivos.existe(dte.name, jws_vigente(dte.name)):
		return firmado_vigente(dte.name)
	documento = rd.leer(frappe.db.get_value(DT, dte.name, "documento_validado"))
	documento["identificacion"].update(codigoGeneracion=dte.name, fecEmi=str(dte.fecha_emision))
	return documento


def _quien_retiene(inv):
	"""{agente_retencion, percibe}: por las casillas del cliente y de la empresa; en una nota o un retorno, lo que
	llevó el DTE que ajusta. Vacío en una exportación, que no lleva ni una ni otra."""
	if inv.dte_tipo_dte in SIN_RETENCION:
		return {}
	if inv.dte_tipo_dte in AJUSTES:
		resumen = documento_original(inv)["resumen"]  # el de una exportación no trae ninguna de las dos
		return {"agente_retencion": resumen.get("ivaRete", 0) > 0, "percibe": resumen.get("ivaPerci", 0) > 0}
	return {
		"agente_retencion": cliente_retiene(inv),
		"percibe": empresa_percibe(inv),  # la factura (FE) no la lleva: fe.calcular no la usa
	}


def ventas(inv, iva):
	"""Lo que calcular de cada tipo necesita: las líneas, el descuento de la factura y quién retiene o percibe. En una
	devolución, los montos van en negativo, como en ERPNext. iva: la fila de IVA de la factura; None si no tiene."""
	return {
		"lineas": lineas(inv, iva),
		"iva_incluido": bool(iva and iva.included_in_print_rate),
		"descuento": D(inv.base_discount_amount),
		"descuento_con_iva": inv.apply_discount_on == "Grand Total",
		"porcentaje": D(inv.additional_discount_percentage),
		"cargos": cargos.de(inv),
		"total": cargos.total_sin_filas_fijas(inv),
		**_quien_retiene(inv),
	}


def tabla(inv, campo_tabla, campos):
	"""Las filas de una tabla de la factura, solo con esos campos."""
	return [{campo: f.get(campo) for campo in campos} for f in inv.get(campo_tabla) or []]


def documentos_asociados(inv, actividad_de_la_empresa):
	"""La tabla «Documentos asociados» de la factura como va en el DTE."""
	filas = tabla(inv, "dte_documentos_asociados", asociados.CAMPOS)
	if error := asociados.error_asociados(filas, actividad_de_la_empresa):
		frappe.throw(error, FaltaDato)
	return asociados.armar(filas)


def compra(inv):
	"""Lo que calcular de la factura de sujeto excluido, o de su retorno, necesita. Un sujeto excluido no cobra IVA."""
	_revisar_cuantas_lineas(inv)
	return {
		"lineas": [{**_linea(it), "tasa": D(0), "tasa_renta": _tasa_de_renta(it)} for it in inv.items],
		"iva_incluido": False,
		"descuento": D(inv.base_discount_amount),
		"total": cargos.total_sin_filas_fijas(inv),
		"renta": renta(inv)["operacion"],
	}


def retencion_al_proveedor(inv):
	"""La cre.Retencion de una compra, o None."""
	return compras.retencion_al_proveedor(inv, base.contraparte(inv))


def documento_del_proveedor(inv):
	"""Lo que calcular del comprobante de retención necesita."""
	retencion = retencion_al_proveedor(inv)
	if retencion and retencion.codigo == cre.TRECE:
		return {"retencion": retencion, "compra": inv.name}
	return {
		"retencion": retencion,
		"documento": inv.dte_documento_proveedor,
		"numero": cre.numero(inv.bill_no),
		"fecha": inv.bill_date and getdate(inv.bill_date),
		"compra": inv.name,
	}


def fecha_de_emision(inv):
	"""La de la factura, salvo en un comprobante de retención por un documento de un mes anterior."""
	fecha = getdate(inv.posting_date)
	if inv.dte_tipo_dte != RETENCION or base.contraparte(inv).dte_sujeto_excluido:
		return fecha
	return cre.fecha_de_emision(inv.bill_date and getdate(inv.bill_date), fecha)


def aviso_de_otro_mes(inv):
	"""DTE-CRE-04 si el comprobante de retención sale con la fecha de un mes anterior, o None."""
	if inv.dte_tipo_dte != RETENCION or fecha_de_emision(inv) == getdate(inv.posting_date):
		return None
	return cre.aviso_otro_mes(documento_del_proveedor(inv))


def _tasa_de_renta(it):
	"""La tasa de renta que llevó la línea de la compra que esta devuelve; cero si no se le retuvo o si no es una devolución."""
	linea = it.get("purchase_invoice_item") and frappe.db.get_value(
		it.doctype,
		it.purchase_invoice_item,
		["apply_tds", "tax_withholding_category", "parent"],
		as_dict=True,
	)
	if not (linea and linea.apply_tds and linea.tax_withholding_category):
		return D(0)
	de_la_compra = {
		"taxable_name": linea.parent,
		"tax_withholding_category": linea.tax_withholding_category,
		"docstatus": 1,
		"withholding_name": ["is", "set"],
	}
	return D(frappe.db.get_value("Tax Withholding Entry", de_la_compra, "tax_rate")) / 100


def _operacion(inv):
	"""El receptor, la condición y los pagos de una venta o de una compra."""
	return {
		"receptor": receptor(inv)[0],
		"condicion": codigo_de_condicion(inv),
		"cobros": cobros(inv),
		"saldo": saldo(inv),
		"dias": rd.dias_de_plazo(getdate(inv.posting_date), vencimiento(inv)),
	}


def fila_de_iva(inv):
	"""La única fila de IVA que lleva una factura local, con su 13 % sobre el neto."""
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
	return iva


def articulos(inv):
	"""[{nombre, tipo}] de las líneas de un borrador; tipo None si el artículo no lo tiene o todavía no hay artículo."""
	resultado = []
	for it in inv.get("items") or []:
		tipo = it.item_code and frappe.db.get_value("Item", it.item_code, "dte_tipo_item")
		resultado.append(
			{"nombre": it.item_name, "tipo": int(_codigo("Tipo de item MH", tipo)) if tipo else None}
		)
	return resultado


def _a_tasa_cero(inv):
	"""Las ventas de una exportación o de su devolución, con el seguro y el flete de sus cargos."""
	filas_iva = filas_de_iva(inv)
	filas = [
		{
			"iva": t in filas_iva,
			"concepto": frappe.get_cached_value("Account", t.account_head, "dte_concepto_exportacion"),
			"fija": t.charge_type == "Actual",
			"monto": D(t.base_tax_amount),
		}
		for t in inv.taxes
	]
	tasas = [tasa_de_linea(it, iva) for iva in filas_iva for it in inv.items]
	if error := fex.error_impuestos(filas, tasas):
		frappe.throw(error, FaltaDato)

	def cargos(concepto):
		return sum((f["monto"] for f in filas if f["concepto"] == concepto and f["fija"]), rd.CERO)

	return {**ventas(inv, None), "seguro": cargos(fex.SEGURO), "flete": cargos(fex.FLETE)}


def _exportacion(inv):
	"""Lo que una exportación agrega a la venta: sus cargos, sus datos aduaneros y las filas de sus dos tablas."""
	d = {
		**_a_tasa_cero(inv),
		"recinto": _codigo("Recinto fiscal MH", inv.dte_recinto_fiscal),
		"regimen": _codigo("Regimen MH", inv.dte_regimen),
		"incoterm": inv.incoterm,
		"asociados": tabla(inv, "dte_documentos_asociados", asociados.CAMPOS),
		"transportes": tabla(inv, "dte_transportes", fex.CAMPOS_DEL_TRANSPORTE),
	}
	if error := fex.error_exportacion(d):
		frappe.throw(error, FaltaDato)
	return d


def lineas_de_donacion(doc):
	"""Las líneas de una donación con sus columnas fijas y su valor donado. tipo y unidad: None mientras no se elijan."""
	return [
		cde.completar(
			{
				"tipo": int(_codigo("Tipo de donacion MH", l.tipo_donacion)) if l.tipo_donacion else None,
				"cantidad": D(l.cantidad),
				"unidad": int(_codigo("Unidad de medida MH", l.unidad)) if l.unidad else None,
				"valor_unitario": D(l.valor_unitario),
				"depreciacion": D(l.depreciacion),
				"codigo": l.item_code,
				"descripcion": l.descripcion,
			}
		)
		for l in doc.get("lineas") or []
	]


def _donacion(doc):
	"""Lo que pide cde.armar además de la identificación y el emisor."""
	resolucion = frappe.db.get_value(
		"Emisor DTE",
		doc.company,
		["resolucion_donatario as identificacion", "detalle_resolucion as descripcion"],
		as_dict=True,
	)
	return {
		"receptor": receptor(doc)[0],
		"resolucion": resolucion,
		"documentos": tabla(doc, "documentos", ("identificacion", "descripcion")),
		"lineas": lineas_de_donacion(doc),
		"pagos": [(_forma_de_pago(p.mode_of_payment), D(p.monto)) for p in doc.pagos],
	}


def datos(inv, identificacion, empresa, establecimiento, punto_de_venta):
	"""Lo que pide armar de cada tipo."""
	datos_del_emisor = emisor(empresa, establecimiento, punto_de_venta)
	if inv.dte_tipo_dte == DONACION:
		return {"identificacion": identificacion, "emisor": datos_del_emisor, **_donacion(inv)}
	if inv.dte_tipo_dte == RETORNO:
		datos_del_emisor |= codigos_del_mh(establecimiento, punto_de_venta)
	comunes = {"identificacion": identificacion, "emisor": datos_del_emisor}
	if inv.dte_tipo_dte in AJUSTES:
		comunes["original"] = documento_original(inv)
	if inv.dte_tipo_dte == RETENCION:
		return {**comunes, **documento_del_proveedor(inv), "receptor": receptor(inv)[0]}
	if base.es_nota_de_retencion(inv):
		codigo = nota_retencion.codigo(comunes["original"])
		return {**comunes, "base": compras.base_devuelta(inv, codigo), "compra": inv.return_against}
	if base.es_compra(inv):
		return {**comunes, **compra(inv), **({} if inv.dte_tipo_dte in AJUSTES else _operacion(inv))}
	if inv.dte_tipo_dte in AJUSTES:
		exporto = rd.tipo(comunes["original"]) == EXPORTACION
		return {**comunes, **(_a_tasa_cero(inv) if exporto else ventas(inv, fila_de_iva(inv)))}
	if inv.dte_tipo_dte == EXPORTACION:
		comunes |= _exportacion(inv)
	else:
		comunes |= ventas(inv, fila_de_iva(inv))
		comunes["asociados"] = documentos_asociados(inv, datos_del_emisor["codActividad"])
	return {
		**comunes,
		"relacionados": relacionados.de_la_factura(inv, liquidacion_que_se_cobra(inv)),
		"tercero": venta_por_cuenta_de(inv),
		**_operacion(inv),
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
		"recintos": codigos("Recinto fiscal MH"),
		"regimenes": codigos("Regimen MH"),
		"paises": codigos("Pais MH"),
		"distritos": distritos,
	}
