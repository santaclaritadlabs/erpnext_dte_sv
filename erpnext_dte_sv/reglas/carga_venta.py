"""Las filas de una venta, una nota o una devolución de la carga (ESP-026), desde su DTE recuperado y con los nombres de los campos de
ERPNext. Reglas puras: el JSON llega ya leído, con los números como Decimal."""

import datetime
from decimal import Decimal

from erpnext_dte_sv.reglas import fex, turismo
from erpnext_dte_sv.reglas.carga_compra import monto
from erpnext_dte_sv.reglas.carga_excel import CAMBIA_EL_IVA, DUI, FALTA, filas
from erpnext_dte_sv.reglas.cargos import PROPINA
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	CREDITO_FISCAL,
	EXPORTACION,
	NOTA_DEBITO,
	NOTAS,
	REMISION,
)
from erpnext_dte_sv.reglas.documento import (
	CERO,
	CUENTAS_POR_PAGAR,
	OCHO,
	SERVICIO,
	TASA_IVA,
	receptor_con_documento,
	receptor_de,
	tipo,
)
from erpnext_dte_sv.reglas.documento import r as redondear
from erpnext_dte_sv.reglas.formatos import PERSONA_NATURAL

CON_IVA_APARTE = (CREDITO_FISCAL, *NOTAS)
SEIS = Decimal("0.000001")


def receptor(json_):
	"""El cliente del DTE, siempre con tipoDocumento y numDocumento."""
	return receptor_con_documento(receptor_de(json_)) or {}


def original(json_):
	"""El código del DTE que ajusta una nota o un retorno."""
	d = json_["documentoRelacionado"][0]
	return d.get("codigoGeneracion") or d["numeroDocumento"]


def unico(opciones):
	"""La opción, si es una sola: con varias, elige la persona."""
	opciones = list(dict.fromkeys(opciones))
	return opciones[0] if len(opciones) == 1 else FALTA


# --- Las líneas ---


def _precios(l):
	"""(precio antes del descuento de la línea, precio que se cobró)."""
	precio = monto(l, "precioUni")
	return precio, precio - monto(l, "montoDescu") / l["cantidad"]


def _en_centavos(precios, por):
	return all(redondear(p * por, SEIS) == redondear(p * por) for par in precios for p in par)


def iva_incluido(lineas, *, con_iva):
	"""Si la persona escribió los precios con el IVA incluido. El DTE los lleva de una sola forma, y solo en la que se escribieron
	caben en centavos: 2.50 más IVA es 2.825 en una factura. con_iva: si el DTE los lleva con IVA."""
	gravados = [_precios(l) for l in lineas if monto(l, "ventaGravada")]
	if _en_centavos(gravados, 1) or not _en_centavos(gravados, _cambio(con_iva=con_iva)):
		return con_iva
	return not con_iva


def _cambio(*, con_iva):
	"""Por cuánto se multiplica un precio del DTE para pasarlo a la otra forma."""
	factor = 1 + TASA_IVA / 100
	return 1 / factor if con_iva else factor


def _unidad(l, del_articulo):
	"""La unidad de ERPNext que el DTE llevó con ese código del MH. Un servicio lleva siempre el mismo, y vale la del artículo.
	del_articulo: [(unidad, su código del MH)], con la de venta primero."""
	if l["tipoItem"] == SERVICIO or not del_articulo:
		return None
	return unico(nombre for nombre, codigo in del_articulo if codigo == str(l["uniMedida"]))


def _linea(l, conocido, *, por, signo):
	precio, cobrado = _precios(l)
	gravada, sin_iva = monto(l, "ventaGravada"), monto(l, *CAMBIA_EL_IVA)
	if gravada:
		precio, cobrado = (redondear(p * por, OCHO).normalize() for p in (precio, cobrado))
	plantilla = {}
	if sin_iva and not gravada:
		cual = "plantilla_no_sujeta" if monto(l, "ventaNoSuj") else "plantilla_exenta"
		plantilla = {"item_tax_template": conocido[cual] or FALTA}
	return {
		"item_code": l.get("codigo") or FALTA,
		"description": l["descripcion"],
		"qty": signo * l["cantidad"],
		"uom": _unidad(l, conocido["unidades"].get(l.get("codigo"))),
		"price_list_rate": precio,
		"rate": cobrado,
		"warehouse": None,
		**({"discount_percentage": 100} if precio and not cobrado else {}),
		**plantilla,
	}


# --- Los impuestos, los cargos y el descuento ---


def _impuestos(json_, conocido, *, incluido, signo):
	lineas, resumen = json_["cuerpoDocumento"], json_["resumen"]
	exporta = EXPORTACION in (tipo(json_), conocido["tipo_del_original"])
	resultado = [
		{
			"charge_type": "On Net Total",
			"account_head": conocido["cuenta_de_iva"] or FALTA,
			"rate": CERO if exporta else TASA_IVA,
			"included_in_print_rate": int(incluido and not exporta),
			"description": "IVA",
		}
	]
	ventas = [l for l in lineas if not monto(l, "noGravado")]
	# Si solo algunas líneas son de alojamiento, la fila la pone la plantilla de esos artículos.
	if ventas and all(turismo.TRIBUTO in (l.get("tributos") or []) for l in ventas):
		cuenta = conocido["cuenta_de_turismo"]
		resultado.append(
			{
				"charge_type": "On Net Total",
				"account_head": cuenta or FALTA,
				"rate": turismo.TASA,
				"description": "Turismo",
			}
		)
	# Un retorno nombra distinto los totales de estos dos cargos.
	fijos = [
		(conocido["cuenta_de_seguro"], monto(resumen, "seguro", "totalSeguro"), fex.SEGURO),
		(conocido["cuenta_de_flete"], monto(resumen, "flete", "totalFlete"), fex.FLETE),
	]
	for l in lineas:
		cuenta = conocido["cuenta_de_propinas" if l["descripcion"] == PROPINA else "cuenta_de_cargos"]
		fijos.append((cuenta, monto(l, "noGravado"), l["descripcion"]))
	return resultado + [
		{
			"charge_type": "Actual",
			"account_head": cuenta or FALTA,
			"tax_amount": signo * valor,
			"description": nombre,
		}
		for cuenta, valor, nombre in fijos
		if valor
	]


def _descuento(json_, *, con_iva, incluido, signo):
	"""El descuento de toda la factura: sobre el total si los precios llevan el IVA, y sobre el neto si no."""
	resumen = json_["resumen"]
	gravado, otros = monto(resumen, "descuGravada"), monto(resumen, "descuExenta", "descuNoSuj")
	if con_iva != incluido:
		gravado *= _cambio(con_iva=con_iva)
	if not (gravado or otros):
		return {}
	return {
		"apply_discount_on": "Grand Total" if incluido else "Net Total",
		"discount_amount": signo * redondear(gravado + otros),
	}


# --- La cabecera y los pagos ---


def _pagos(json_, conocido):
	"""(el plazo en días, las filas de pago de la factura)."""
	plazo, resultado = 0, []
	for p in json_["resumen"].get("pagos") or []:
		if p["periodo"]:
			plazo = int(p["periodo"])
		if p["codigo"] and not (p["codigo"] == CUENTAS_POR_PAGAR and p["periodo"]):
			modo = unico(conocido["modos_de_pago"].get(p["codigo"]) or [])
			resultado.append({"mode_of_payment": modo, "amount": p["montoPago"]})
	return plazo, resultado


def _aduana(json_):
	"""Lo que una exportación de bienes pide además."""
	emisor, incoterm = json_["emisor"], json_["resumen"].get("codIncoterms")
	return {
		"dte_recinto_fiscal": emisor.get("recintoFiscal"),
		"dte_regimen": emisor.get("regimen"),
		"incoterm": next((nombre for nombre, (c, _) in fex.INCOTERMS.items() if c == incoterm), None),
	}


def venta(json_, dte, conocido):
	"""Las filas de la factura, la nota o la devolución de un DTE. dte: name, tipo_dte y fecha_emision de su registro. conocido: lo que ya
	está en ERPNext: empresa, cliente, direccion, original (la factura que ajusta), mueve_existencias (si la movió, 1 sin ella), tipo_del_original, pos_profile, cuenta_de_iva,
	cuenta_de_turismo, cuenta_de_propinas, cuenta_de_cargos, cuenta_de_seguro, cuenta_de_flete, plantilla_exenta y
	plantilla_no_sujeta, cada uno None si no está; unidades {artículo: [(unidad, código del MH)]} y modos_de_pago {código del MH: [modo]}."""
	es = dte["tipo_dte"]
	con_iva, signo = es not in CON_IVA_APARTE, -1 if es in AJUSTES and es != NOTA_DEBITO else 1
	lineas = [l for l in json_["cuerpoDocumento"] if not monto(l, "noGravado")]
	incluido = iva_incluido(lineas, con_iva=con_iva)
	plazo, pagos = _pagos(json_, conocido) if es not in AJUSTES else (0, [])
	remitida = any(d["tipoDocumento"] == REMISION for d in json_.get("documentoRelacionado") or [])
	cabecera = {
		"customer": conocido["cliente"] or FALTA,
		"customer_address": conocido["direccion"],
		"company": conocido["empresa"],
		"set_posting_time": 1,
		"posting_date": dte["fecha_emision"],
		"posting_time": json_["identificacion"]["horEmi"],
		"due_date": dte["fecha_emision"] + datetime.timedelta(days=plazo),
		"dte_recuperado": dte["name"],
		# Una nota de débito cobra más, y lo que salió con una nota de remisión ya bajó las existencias.
		"update_stock": int(es != NOTA_DEBITO and not remitida and conocido["mueve_existencias"]),
		"ignore_pricing_rule": 1,
		"is_pos": int(bool(pagos)),
		"pos_profile": (conocido["pos_profile"] or FALTA) if pagos else None,
		**_descuento(json_, con_iva=con_iva, incluido=incluido, signo=signo),
	}
	if es in AJUSTES:
		marca = "is_debit_note" if es == NOTA_DEBITO else "is_return"
		cabecera |= {marca: 1, "return_against": conocido["original"] or FALTA}
	if es == EXPORTACION:
		cabecera |= _aduana(json_)
	por = 1 if con_iva == incluido else _cambio(con_iva=con_iva)
	return filas(
		cabecera,
		("items", [_linea(l, conocido, por=por, signo=signo) for l in lineas]),
		("taxes", _impuestos(json_, conocido, incluido=incluido, signo=signo)),
		("payments", pagos),
	)


def cliente(json_):
	"""La fila de un cliente que todavía no está en ERPNext."""
	r = receptor(json_)
	nombres = {codigo: nombre for nombre, codigo in fex.TIPOS_DE_PERSONA.items()}
	return {
		"customer_name": r.get("nombre"),
		"customer_type": nombres.get(r.get("tipoPersona"))
		or (PERSONA_NATURAL if len(r.get("numDocumento") or "") == DUI else FALTA),
		"customer_group": FALTA,
		"territory": FALTA,
		"dte_tipo_documento_identificacion": r.get("tipoDocumento"),
		"tax_id": r.get("numDocumento"),
		"dte_nrc": r.get("nrc"),
		"dte_actividad_economica": r.get("codActividad"),
		"dte_actividad_texto": r.get("descActividad") if r.get("tipoPersona") else None,
	}
