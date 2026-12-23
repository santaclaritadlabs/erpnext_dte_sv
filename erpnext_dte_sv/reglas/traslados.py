"""Qué transferencia de material da una nota de remisión (ESP-013): la que lleva bienes de un establecimiento a otro de la misma
empresa, o al almacén de un cliente que los tiene en consignación o en depósito."""

from typing import NamedTuple

from erpnext_dte_sv.reglas.nre import CONSIGNACION, DEPOSITO, TRASLADO

SIN_ESTABLECIMIENTO = "DTE-NRE-05"
# Los títulos que ofrece el almacén de un cliente, con su código de CAT-025.
DEL_ALMACEN = {"Consignación": CONSIGNACION, "Depósito": DEPOSITO}


class Lugar(NamedTuple):
	"""Dónde está un almacén: en un establecimiento de la empresa o en el local de un cliente, que tiene los bienes a ese título
	(CAT-025). Vacío si nadie lo dijo."""

	establecimiento: str | None = None
	cliente: str | None = None
	titulo: str | None = None


class Envio(NamedTuple):
	"""Lo que documenta la nota de una transferencia."""

	sale_de: str
	llega_a: Lugar
	titulo: str


def lugar(establecimiento, cliente, titulo, unico=None):
	"""El de un almacén. unico: el establecimiento de una empresa que solo tiene uno: ahí están los almacenes que no son de un
	cliente, sin que nadie los liste."""
	if cliente:
		return Lugar(cliente=cliente, titulo=DEL_ALMACEN.get(titulo))
	return Lugar(establecimiento=establecimiento or unico)


def _de_la_linea(origen, destino):
	"""El Envio de una línea, o None si los bienes no salen del local o regresan de un cliente."""
	if origen.cliente or origen == destino:
		return None
	return Envio(origen.establecimiento, destino, destino.titulo or TRASLADO)


def envio(lineas):
	"""El Envio de la transferencia, o None si no da una nota. lineas: [(Lugar de origen, Lugar de destino)]."""
	return next(filter(None, (_de_la_linea(o, d) for o, d in lineas)), None)


def error(lineas):
	"""Por qué una transferencia no se valida. lineas: [(almacén de origen, su Lugar, almacén de destino, su Lugar)]."""
	sin_lugar = [a for l in lineas for a, donde in (l[:2], l[2:]) if donde == Lugar()]
	if sin_lugar:
		return msg_sin_establecimiento(list(dict.fromkeys(sin_lugar)))
	lugares = [(o, d) for _, o, _, d in lineas]
	if any(o.cliente and d.cliente and o.cliente != d.cliente for o, d in lugares):
		return ENTRE_CLIENTES
	if len({_de_la_linea(o, d) for o, d in lugares}) > 1:
		return VARIOS_ENVIOS
	return None


def msg_sin_establecimiento(almacenes):
	nombres = ", ".join(f"«{a}»" for a in almacenes)
	uno = len(almacenes) == 1
	return (
		f"{SIN_ESTABLECIMIENTO}: {f'El almacén {nombres} no está' if uno else f'Los almacenes {nombres} no están'} en ningún "
		"establecimiento, y el conector no sabe si esta transferencia necesita una nota de remisión. Un administrador DTE "
		f"{'lo' if uno else 'los'} agrega en el Establecimiento DTE, campo «Almacenes de este establecimiento». Si está en el local de "
		"un cliente, llena «Cliente en consignación o depósito» en el almacén."
	)


ENTRE_CLIENTES = (
	f"{SIN_ESTABLECIMIENTO}: Los bienes no pasan del almacén de un cliente al de otro: una nota de remisión sale de un establecimiento "
	"de la empresa. Regrésalos a un almacén tuyo y envíalos desde ahí con otra transferencia."
)
VARIOS_ENVIOS = (
	"DTE-NRE-09: Esta transferencia junta envíos distintos, y cada nota de remisión lleva un solo origen y un solo destino. Haz una "
	"transferencia por cada establecimiento o cliente al que van los bienes, y otra para lo que no sale del local."
)


# --- Dónde está cada almacén ---


def error_almacen_del_cliente(almacen, *, titulo, establecimiento):
	"""establecimiento: el título del que ya lo tiene en su lista, si alguno."""
	if titulo not in DEL_ALMACEN:
		return f"El almacén {almacen} tiene un cliente en consignación o depósito. Elige el título: {' o '.join(DEL_ALMACEN)}."
	if establecimiento:
		return (
			f"El almacén {almacen} está en la lista del establecimiento {establecimiento}, y un almacén en el local de un cliente no es "
			"de un establecimiento. Quítalo de esa lista o quita el cliente."
		)
	return None


def error_almacen_del_establecimiento(almacen, v):
	"""v: empresa (si es de la misma), grupo, cliente y otro (el título del establecimiento que ya lo tiene)."""
	if not v["empresa"]:
		return f"El almacén {almacen} es de otra empresa."
	if v["grupo"]:
		return f"El almacén {almacen} es un grupo. Agrega los almacenes que contiene."
	if v["cliente"]:
		return f"El almacén {almacen} está en el local del cliente {v['cliente']}: no es de un establecimiento de la empresa."
	if v["otro"]:
		return f"El almacén {almacen} ya está en el establecimiento {v['otro']}."
	return None
