"""El cálculo de una venta, igual para todos los tipos de DTE: sus líneas, el reparto del descuento de la factura, los totales
y la base de la retención (ESP-007 y ESP-010)."""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_DOWN, Decimal

from erpnext_dte_sv.reglas import turismo
from erpnext_dte_sv.reglas.documento import (
	CERO,
	DOS,
	MAX_DESCRIPCION,
	NOMBRE_IVA,
	OCHO,
	SERVICIO,
	TASA_IVA,
	TASA_RETENCION,
	TRIBUTO_IVA,
	UMBRAL_RETENCION,
	UNIDAD_SERVICIO,
	monto_total,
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
	"""l: {codigo, descripcion, cantidad, unidad, tipo, precio, descuento, importe, tasa, no_sujeta, turismo}.
	precio: precio unitario antes del descuento; descuento: el de la línea, total; importe: el de ERPNext a
	2 decimales; turismo: si es alojamiento. iva_incluido: si esos tres ya traen el IVA; con_iva: si el DTE los lleva con IVA (la factura) o sin él (el
	crédito fiscal). La venta conserva sus decimales (Manual Funcional: solo el resumen va a 2 decimales).
	Ejemplo: 2.50 + IVA = 2.825."""
	gravada = l["tasa"] == TASA_IVA
	por = factor(iva_incluido=iva_incluido, con_iva=con_iva) if gravada else Decimal(1)
	venta = r(l["importe"] * por, OCHO)
	no_sujeta = not gravada and bool(l.get("no_sujeta"))
	codigo = l.get("codigo") or None
	# Una línea de 0.00, como un artículo gratis, no lleva tributos (Anexo IV, campo 96, regla 4).
	tributos = [TRIBUTO_IVA] if gravada and venta and not con_iva else []
	tributos += [turismo.TRIBUTO] if l.get("turismo") and venta else []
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
		"tributos": tributos or None,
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


def turismo_sin_descuento(d):
	"""El 5 % del alojamiento sin IVA, antes del descuento de la factura y sin redondear. d: lo que pide calcular."""
	sin_iva = factor(iva_incluido=d.get("iva_incluido"), con_iva=False)
	return sum(
		l["importe"] * (sin_iva if l["tasa"] == TASA_IVA else 1) * turismo.TASA / 100
		for l in d["lineas"]
		if l.get("turismo")
	)


def suma_de_erpnext(d, *, con_iva):
	"""Lo que suman las líneas en ERPNext, sin signo, antes del descuento de la factura y sin el turismo."""
	gravada = factor(iva_incluido=d["iva_incluido"], con_iva=con_iva)
	return abs(sum(l["importe"] * (gravada if l["tasa"] == TASA_IVA else 1) for l in d["lineas"]))


def parte_del_descuento(d):
	"""Qué parte de cada línea rebaja el descuento de la factura, que ERPNext reparte en la misma proporción."""
	sobre_el_total = d.get("descuento_con_iva", True)
	total = suma_de_erpnext(d, con_iva=sobre_el_total)
	if sobre_el_total:
		total += abs(turismo_sin_descuento(d))
	return abs(Decimal(d.get("descuento") or 0)) / total if total else CERO


def holgura(exacto):
	"""Los centavos que están a no más de uno de exacto: es la holgura del MH (NCT 7.3) y la de error_cuadre."""
	return (exacto - DOS).quantize(DOS, ROUND_CEILING), (exacto + DOS).quantize(DOS, ROUND_FLOOR)


def entre(desde, meta, hasta):
	return max(desde, min(meta, hasta))


def _turismo_que_cuadra(exacto, falta):
	"""El turismo redondeado. falta: lo que resta para el total que cobró ERPNext. Medio centavo exacto va al lado que se acerca a él; si
	los redondeos de las ventas y del IVA lo dejan a más de un centavo, se mueve otro, sin dejar la holgura de su 5 %."""
	limpio = r(exacto, OCHO)  # el reparto de un descuento deja 4.62499…
	valor = entre(limpio.quantize(DOS, ROUND_HALF_DOWN), falta, r(limpio))
	for desde, hasta in (holgura(falta), holgura(exacto)):
		valor = entre(desde, valor, hasta)
	return max(CERO, valor)


def _repartir_descuento(d, ventas, contribucion, *, con_iva):
	"""(no sujeta, exenta, gravada, turismo) del descuento adicional de la factura, en proporción a las ventas y como las reparte
	ERPNext: con el IVA y el turismo si el descuento es sobre el total, sin ellos si es sobre el neto. ventas y contribucion, la de
	turismo: sumas sin redondear."""
	descuento, incluye = Decimal(d.get("descuento") or 0), d.get("descuento_con_iva", True)
	gravada = ventas["ventaGravada"]
	total = (
		ventas["ventaNoSuj"] + ventas["ventaExenta"] + gravada * factor(iva_incluido=con_iva, con_iva=incluye)
	)
	if not (total and descuento):
		return CERO, CERO, CERO, CERO
	if contribucion and incluye:
		descuento = descuento * total / (total + contribucion)
	no_suj = r(descuento * ventas["ventaNoSuj"] / total)
	exenta = min(r(descuento * ventas["ventaExenta"] / total), r(descuento) - no_suj)
	resto = max(descuento - no_suj - exenta, CERO) * factor(iva_incluido=incluye, con_iva=con_iva)
	# Se redondea la venta ya descontada, no el descuento, para que el total no se aleje más de un centavo.
	return no_suj, exenta, r(gravada) - r(gravada - resto), contribucion * descuento / total


def calcular(d, *, con_iva):
	"""Cuerpo y resumen sin pagos, retención ni percepción. d: lineas, iva_incluido, y el descuento adicional de la
	factura: descuento, descuento_con_iva (si es sobre el total) y porcentaje; cargos, los que no llevan impuestos: [{descripcion, monto}];
	y total, si hay turismo: el que cobró ERPNext por las líneas con sus impuestos, sin signo. con_iva: ver linea()."""
	cuerpo = [
		linea({**l, "num": i}, iva_incluido=d["iva_incluido"], con_iva=con_iva)
		for i, l in enumerate(d["lineas"], 1)
	]
	ventas = {k: sum(c[k] for c in cuerpo) for k in ("ventaNoSuj", "ventaExenta", "ventaGravada")}
	tot = {k: r(v) for k, v in ventas.items()}
	contribucion = turismo_sin_descuento(d)
	no_suj, exenta, gravada, de_turismo = _repartir_descuento(d, ventas, contribucion, con_iva=con_iva)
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
		if any(TRIBUTO_IVA in (c["tributos"] or []) for c in cuerpo):
			iva = r((tot["ventaGravada"] - gravada) * TASA_IVA / 100)
			resumen["tributos"] = [{"codigo": TRIBUTO_IVA, "descripcion": NOMBRE_IVA, "valor": iva}]
			resumen["montoTotalOperacion"] += iva
	if contribucion:
		valor = _turismo_que_cuadra(contribucion - de_turismo, d["total"] - resumen["montoTotalOperacion"])
		fila = {"codigo": turismo.TRIBUTO, "descripcion": turismo.NOMBRE, "valor": valor}
		resumen["tributos"] = [*(resumen["tributos"] or []), fila]
		resumen["montoTotalOperacion"] += valor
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


def descuento_sobre_el_total(d, resumen):
	"""El descuento con IVA, y con el signo de ERPNext, que da el total del DTE; None si ERPNext no puede haber sumado de más. d:
	lo que pide calcular."""
	if not d.get("iva_incluido") or d["descuento_con_iva"] or not d["descuento"]:
		return None
	total = sum(l["importe"] for l in d["lineas"]) + turismo_sin_descuento(d)
	return r(total) - monto_total(resumen).copy_sign(total)
