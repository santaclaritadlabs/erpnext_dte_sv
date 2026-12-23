"""Las filas del resumen de cada DTE en su representación gráfica (Anexos II y III): [(nombre, monto con formato)]."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento as rd

MONTO_TOTAL = "Monto total de la operación"


def con_dato(valor):
	"""Regla B: un texto no vacío o un monto distinto de 0.00."""
	if valor is None:
		return False
	if isinstance(valor, (int, float, Decimal)):
		return Decimal(str(valor)) != 0
	return bool(str(valor).strip())


def monto(valor):
	return rd.miles(Decimal(str(valor)))


def negativo(valor):
	return "−" + monto(valor)


def con_signo(valor):
	return negativo(-valor) if valor < 0 else monto(valor)


def tributos(r):
	return [(t["descripcion"], monto(t["valor"])) for t in r.get("tributos") or []]


def resumen_de_nota_de_retencion(r):
	"""El de la nota sobre un comprobante de retención: su total es el IVA retenido que revierte, y no lo resta."""
	return [*resumen({**r, "ivaRete": 0}), ("Total IVA retenido", monto(r["ivaRete"]))]


def resumen_de_remision(r):
	"""El monto total de la operación va al final, como total del documento: la nota de remisión no se cobra."""
	return [fila for fila in resumen(r) if fila[0] != MONTO_TOTAL]


def resumen(r):
	"""Una nota no tiene «Sub total» ni descuentos globales, y nombra «Total» a la retención y a la percepción."""
	es_nota = "subTotal" not in r
	total = "Total IVA" if es_nota else "IVA"
	filas = [
		("Total de operaciones no sujetas", monto(r["totalNoSuj"])),
		("Total de operaciones exentas", monto(r["totalExenta"])),
		("Total de operaciones gravadas", monto(r["totalGravada"])),
		("Suma de operaciones", monto(r["subTotalVentas"])),
	]
	for campo, nombre in (
		("descuNoSuj", "Descuento global a ventas no sujetas"),
		("descuExenta", "Descuento global a ventas exentas"),
		("descuGravada", "Descuento global a ventas gravadas"),
	):
		if con_dato(r.get(campo)):
			filas.append((nombre, negativo(r[campo])))
	filas.append(("Total de descuentos (informativo, ya restados)", monto(r["totalDescu"])))
	if not es_nota:
		filas.append(("Sub total", monto(r["subTotal"])))
	filas += tributos(r)
	if con_dato(r.get("totalNoGravado")):
		filas.append(("Total cargos/abonos que no afectan la base imponible", monto(r["totalNoGravado"])))
	filas.append((MONTO_TOTAL, monto(r["montoTotalOperacion"])))
	if "totalIva" in r and not es_nota:
		filas.append(("IVA 13% (incluido en ventas gravadas)", monto(r["totalIva"])))
	if con_dato(r.get("ivaPerci")):
		filas.append((f"{total} percibido", "+" + monto(r["ivaPerci"])))
	if con_dato(r.get("ivaRete")):
		filas.append((f"{total} retenido", negativo(r["ivaRete"])))
	return filas


def resumen_del_retorno(r, *, exporta=False):
	"""Anexo III, campos 89 a 108: A siempre y B solo con dato. exporta: si el DTE que se retorna es una exportación."""
	cargos = [("Total seguro", monto(r["totalSeguro"])), ("Total flete", monto(r["totalFlete"]))]
	iva = [("IVA 13% (informativo, incluido en ventas gravadas)", monto(r["totalIva"]))]
	filas = [
		("Total de operaciones no sujetas", monto(r["totalNoSuj"])),
		("Total de operaciones exentas", monto(r["totalExenta"])),
		("Total de operaciones gravadas", monto(r["totalGravada"])),
		("Total compras a sujetos excluidos", monto(r["totalCompraExcluidos"])),
		("Suma de operaciones", monto(r["subTotalVentas"])),
		*([*cargos, *tributos(r)] if exporta else []),
		("Total cargos/abonos que no afectan la base imponible", monto(r["totalNoGravado"])),
		(MONTO_TOTAL, monto(r["montoTotalOperacion"])),
		*([] if exporta else iva),
	]
	if con_dato(r["ivaRete"]):
		filas.append(("Total IVA retenido", negativo(r["ivaRete"])))
	if con_dato(r["totalCompraExcluidos"]):
		filas.append(("Total retención renta", monto(r["reteRenta"])))
	return filas


def resumen_de_exportacion(r):
	"""Anexo II, FEXE: todos sus montos se muestran, también en 0.00."""
	descuento = negativo if con_dato(r["descuGravada"]) else monto
	return [
		("Total de operaciones gravadas", monto(r["totalGravada"])),
		("Descuento global a ventas gravadas", descuento(r["descuGravada"])),
		("Seguro", monto(r["seguro"])),
		("Flete", monto(r["flete"])),
		*tributos(r),
		(MONTO_TOTAL, monto(r["montoTotalOperacion"])),
		("Total otros montos no afectos", monto(r["totalNoGravado"])),
	]


def resumen_de_compra(r):
	"""Anexo II, resumen de la FSEE: todos con la letra A."""
	return [
		("Total de operaciones", monto(r["totalCompra"])),
		("Descuento global al total de operaciones", monto(r["descu"])),
		("Sub total", monto(r["subTotal"])),
		("Retención renta", monto(r["reteRenta"])),
	]


def resumen_de_retencion(r):
	"""Anexo II, resumen del comprobante de retención; el total retenido va al final, como total del documento."""
	return [
		("Total monto sujeto a retención", monto(r["totalSujetoRetencion"])),
		("IVA generado 13 %", monto(r["totalIva"])),
	]


def resumen_de_liquidacion(r):
	"""Anexo II, CLE: todos sus montos se muestran, también en 0.00; cada clase de venta puede quedar negativa."""
	return [
		("Total de operaciones no sujetas", con_signo(r["totalNoSuj"])),
		("Total de operaciones exentas", con_signo(r["totalExenta"])),
		("Total de operaciones gravadas", con_signo(r["totalGravada"])),
		("Total de operaciones de exportación", con_signo(r["exportacion"])),
		("Suma de operaciones", monto(r["subTotalVentas"])),
		*tributos(r),
		(MONTO_TOTAL, monto(r["montoTotalOperacion"])),
		("IVA percibido", con_signo(r["ivaPerci"])),
	]
