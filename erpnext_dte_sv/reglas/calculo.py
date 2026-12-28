"""El cálculo de una venta, igual para todos los tipos de DTE: sus líneas, el reparto del descuento de la factura, los totales
y la base de la retención (ESP-007 y ESP-010)."""

from decimal import Decimal

from erpnext_dte_sv.reglas.documento import (
	CERO,
	MAX_DESCRIPCION,
	NOMBRE_IVA,
	OCHO,
	SERVICIO,
	TASA_IVA,
	TASA_RETENCION,
	TRIBUTO_IVA,
	UMBRAL_RETENCION,
	UNIDAD_SERVICIO,
	r,
	texto,
)


def factor(*, iva_incluido, con_iva):
	"""Por cuánto se multiplica un monto gravado para pasarlo de como viene (con el IVA incluido o no) a como va."""
	if iva_incluido == con_iva:
		return Decimal(1)
	con = 1 + TASA_IVA / 100
	return con if con_iva else 1 / con


def linea(l, *, iva_incluido, con_iva):
	"""l: {codigo, descripcion, cantidad, unidad, tipo, precio, descuento, importe, tasa, no_sujeta}.
	precio: precio unitario antes del descuento; descuento: el de la línea, total; importe: el de ERPNext a
	2 decimales. iva_incluido: si esos tres ya traen el IVA; con_iva: si el DTE los lleva con IVA (la factura) o sin él (el
	crédito fiscal). La venta conserva sus decimales (Manual Funcional: solo el resumen va a 2 decimales).
	Ejemplo: 2.50 + IVA = 2.825."""
	gravada = l["tasa"] == TASA_IVA
	por = factor(iva_incluido=iva_incluido, con_iva=con_iva) if gravada else Decimal(1)
	venta = r(l["importe"] * por, OCHO)
	no_sujeta = not gravada and bool(l.get("no_sujeta"))
	codigo = l.get("codigo") or None
	item = {
		"numItem": l["num"],
		"tipoItem": l["tipo"],
		"numeroDocumento": None,
		"cantidad": r(l["cantidad"], OCHO),
		"codigo": codigo if codigo and len(codigo) <= 25 else None,
		"codTributo": None,
		"uniMedida": UNIDAD_SERVICIO if l["tipo"] == SERVICIO else l["unidad"],
		"descripcion": texto(l["descripcion"], MAX_DESCRIPCION),
		"precioUni": r(l["precio"] * por, OCHO),
		"montoDescu": r(l["descuento"] * por, OCHO),
		"ventaNoSuj": venta if no_sujeta else CERO,
		"ventaExenta": CERO if gravada or no_sujeta else venta,
		"ventaGravada": venta if gravada else CERO,
		# Una línea gravada de 0.00, como un artículo gratis, no lleva el tributo (Anexo IV, campo 96, regla 4).
		"tributos": [TRIBUTO_IVA] if gravada and venta and not con_iva else None,
		"psv": CERO,
		"noGravado": CERO,
	}
	if con_iva:
		item["ivaItem"] = r(venta * TASA_IVA / (100 + TASA_IVA), OCHO) if gravada else CERO
	return item


def _cargo(c, num, *, con_iva):
	"""El ítem de un cargo que no afecta la base imponible (Manual Funcional, XII). c: {descripcion, monto}."""
	vacio = {
		"cantidad": 1,
		"tipo": SERVICIO,
		"precio": 0,
		"descuento": 0,
		"importe": 0,
		"tasa": 0,
	}
	item = linea(
		{**vacio, "num": num, "descripcion": c["descripcion"]}, iva_incluido=con_iva, con_iva=con_iva
	)
	return item | {"noGravado": r(c["monto"])}


def _repartir_descuento(d, ventas, *, con_iva):
	"""(no sujeta, exenta, gravada) del descuento adicional de la factura, en proporción a las ventas y como las reparte
	ERPNext: con el IVA si el descuento es sobre el total, sin él si es sobre el neto. ventas: sumas sin redondear."""
	descuento, incluye = Decimal(d.get("descuento") or 0), d.get("descuento_con_iva", True)
	gravada = ventas["ventaGravada"]
	total = (
		ventas["ventaNoSuj"] + ventas["ventaExenta"] + gravada * factor(iva_incluido=con_iva, con_iva=incluye)
	)
	if not (total and descuento):
		return CERO, CERO, CERO
	no_suj = r(descuento * ventas["ventaNoSuj"] / total)
	exenta = min(r(descuento * ventas["ventaExenta"] / total), descuento - no_suj)
	resto = (descuento - no_suj - exenta) * factor(iva_incluido=incluye, con_iva=con_iva)
	# Se redondea la venta ya descontada, no el descuento, para que el total no se aleje más de un centavo.
	return no_suj, exenta, r(gravada) - r(gravada - resto)


def calcular(d, *, con_iva):
	"""Cuerpo y resumen sin pagos, retención ni percepción. d: lineas, iva_incluido, y el descuento adicional de la
	factura: descuento, descuento_con_iva (si es sobre el total) y porcentaje; y cargos, los que no llevan impuestos: [{descripcion,
	monto}]. con_iva: ver linea()."""
	cuerpo = [
		linea({**l, "num": i}, iva_incluido=d["iva_incluido"], con_iva=con_iva)
		for i, l in enumerate(d["lineas"], 1)
	]
	ventas = {k: sum(c[k] for c in cuerpo) for k in ("ventaNoSuj", "ventaExenta", "ventaGravada")}
	tot = {k: r(v) for k, v in ventas.items()}
	no_suj, exenta, gravada = _repartir_descuento(d, ventas, con_iva=con_iva)
	globales = no_suj + exenta + gravada
	sub_ventas = sum(tot.values())
	sub_total = sub_ventas - globales
	resumen = {
		"totalNoSuj": tot["ventaNoSuj"],
		"totalExenta": tot["ventaExenta"],
		"totalGravada": tot["ventaGravada"],
		"subTotalVentas": sub_ventas,
		"descuNoSuj": no_suj,
		"descuExenta": exenta,
		"descuGravada": gravada,
		"porcentajeDescuento": r(d.get("porcentaje") or 0),
		"totalDescu": r(sum(c["montoDescu"] for c in cuerpo) + globales),
		"tributos": None,
		"subTotal": sub_total,
		"ivaRete": CERO,
		"montoTotalOperacion": sub_total,
		"totalNoGravado": CERO,
		"totalPagar": sub_total,
		"totalLetras": None,
		"saldoFavor": CERO,
		"condicionOperacion": None,
		"pagos": None,
		"numPagoElectronico": None,
		"observaciones": None,
	}
	if con_iva:
		resumen["totalIva"] = r(sum(c["ivaItem"] for c in cuerpo) - gravada * TASA_IVA / (100 + TASA_IVA))
	else:
		resumen["ivaPerci"] = CERO
		if any(c["tributos"] for c in cuerpo):
			iva = r((tot["ventaGravada"] - gravada) * TASA_IVA / 100)
			resumen["tributos"] = [{"codigo": TRIBUTO_IVA, "descripcion": NOMBRE_IVA, "valor": iva}]
			resumen["montoTotalOperacion"] += iva
	cargos = [_cargo(c, num, con_iva=con_iva) for num, c in enumerate(d.get("cargos") or [], len(cuerpo) + 1)]
	resumen["totalNoGravado"] = r(sum(c["noGravado"] for c in cargos))
	return cuerpo + cargos, resumen


def base_de_retencion(resumen):
	"""Ventas gravadas sin IVA, después del descuento de la factura."""
	return resumen["totalGravada"] - resumen["descuGravada"] - resumen.get("totalIva", CERO)


def retencion(resumen, retiene):
	"""IVA retenido del 1 % (art. 162 CT): solo si el cliente retiene y la base llega a USD 100."""
	base = base_de_retencion(resumen)
	return r(base * TASA_RETENCION) if retiene and base >= UMBRAL_RETENCION else CERO
