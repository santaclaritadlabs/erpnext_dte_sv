"""La renta que un cliente le retiene a la empresa al pagarle (ESP-016): cuánto se propone y qué no se acepta."""

from decimal import Decimal

from erpnext_dte_sv.reglas import plazos, renta
from erpnext_dte_sv.reglas.documento import DOS, miles, r

RENTA_11 = "DTE-RENTA-11"
RENTA_13 = "DTE-RENTA-13"


def bases(lineas, grupo):
	"""{tasa: neto} de lo que lleva retención en una venta. lineas: (tipo de renta, neto); grupo: el de la empresa, que es quien cobra."""
	por_tasa = {}
	for tipo, neto in lineas:
		porcentaje = renta.tasa(tipo, grupo)[0] if tipo in renta.TASAS else 0
		if porcentaje:
			por_tasa[porcentaje] = por_tasa.get(porcentaje, Decimal(0)) + neto
	return por_tasa


def propuesta(por_tasa, *, total, pendiente, asignado):
	"""[(base, tasa, monto)] de un cobro. Si paga todo lo pendiente, la parte de la venta que se cobra es esa; si paga menos, se
	supone que ya descontó la renta: $1,080.00 de una factura de $1,130.00 la cobran completa."""
	descuento = sum(base * tasa / 100 for tasa, base in por_tasa.items())
	if total <= descuento:
		return []
	cobrado = min(asignado * total / (total - descuento), pendiente)
	filas = ((r(base * cobrado / total), tasa) for tasa, base in sorted(por_tasa.items()))
	return [(base, tasa, monto(base, tasa)) for base, tasa in filas if monto(base, tasa)]


def monto(base, tasa):
	return r(base * Decimal(str(tasa)) / 100)


def pregunta(total):
	return f"Este cliente pudo retenerte ${miles(total)} de renta. ¿Lo hizo?"


def descripcion(factura):
	return f"Renta retenida por el cliente en {factura}"


# --- Lo que no se acepta ---


def error_fila(fila):
	"""fila: numero, factura, base y monto; en_el_pago, si el pago la cobra; neto, el de la factura; y otras, la base que ya se
	registró para esa factura."""
	donde = f"Renta retenida por el cliente, fila {fila['numero']}: "
	if not fila["en_el_pago"]:
		return f"{donde}la factura {fila['factura']} no está en las referencias de este pago."
	if not 0 < fila["monto"] < fila["base"]:
		return f"{donde}la renta retenida debe ser mayor que cero y menor que la base."
	if fila["base"] + fila["otras"] > fila["neto"]:
		return (
			f"{donde}la base pasa del valor sin IVA de la factura {fila['factura']}, ${miles(fila['neto'])}"
			+ (f", y ya se registraron ${miles(fila['otras'])}." if fila["otras"] else ".")
		)
	return None


def aviso_monto(numero, base, tasa, retenido):
	"""None si es base por tasa. El cliente pudo retener otro monto, y vale lo que dice su constancia: no detiene."""
	pide = monto(base, tasa)
	if abs(retenido - pide) <= DOS:
		return None
	return (
		f"Renta retenida por el cliente, fila {numero}: el monto es de ${miles(retenido)}, y ${miles(base)} al {tasa:g} % son "
		f"${miles(pide)}. Compárelo con la constancia del cliente. Puede validar igual."
	)


FILAS_FIJAS = (
	"Con el pago validado solo se puede completar la constancia: su número, su fecha y el archivo. Para cambiar la renta, cancele el "
	"pago y corríjalo."
)


def error_constancia_publica(url):
	if url and url.startswith("/files/"):
		return (
			"La constancia del cliente es un archivo público: cualquiera que conozca su dirección la puede descargar. Quítela y súbala "
			"otra vez como archivo privado."
		)
	return None


ERROR_RETENCION_DE_ERPNEXT = (
	f"{RENTA_13}: Esta factura lleva la retención de impuestos de ERPNext («Consider for Tax Withholding»), que sube el total y el DTE "
	"saldría con un monto equivocado. Quítela. La renta que retenga el cliente se registra en el pago, en «Renta retenida por el cliente»."
)


# --- El recordatorio del mes ---


def recordatorio(empresa, hoy, asuetos, cuantas):
	"""DTE-RENTA-11: (asunto, texto) desde el primer día hábil del mes, o None. El asunto lleva el mes: es el mismo todo el mes."""
	if not cuantas or hoy < plazos.primer_habil(hoy, asuetos):
		return None
	son = "1 retención" if cuantas == 1 else f"{cuantas} retenciones"
	return (
		f"[{RENTA_11}] Renta retenida por clientes sin constancia de {empresa}, {plazos.periodo(hoy)}",
		f"{RENTA_11}: {empresa} tiene {son} de renta de sus clientes sin constancia. Pídala a cada cliente y adjúntela en el pago: es el "
		"respaldo del saldo a favor (Código Tributario, art. 145). Están en el informe «Renta retenida por clientes», con el filtro «Sin "
		"constancia».",
	)
