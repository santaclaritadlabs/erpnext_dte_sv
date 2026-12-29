"""Qué se pide aprobar de lo que hace un agente, a quién y con qué textos (ESP-018)."""

import hashlib
import json
from decimal import Decimal
from math import inf

from erpnext_dte_sv.reglas.agentes import CUENTA_BANCARIA, DIRECCIONES, FICHAS, MOVIMIENTO, PRECIOS, RECEPCION
from erpnext_dte_sv.reglas.configuracion import NOMBRES, ORIGENES, TIPOS_SOPORTADOS

SOLICITUD = "Solicitud de Aprobacion DTE"
# Qué se pide.
VALIDAR = "Validar"
INVALIDAR = "Invalidar"
CORREGIR_INVALIDACION = "Corregir la invalidación"
CORREGIR_NOTA = "Corregir la nota de remisión"
ACTIVAR = "Activar la cuenta bancaria"
GUARDAR = "Guardar los cambios"
SOBRE_UN_DTE = (INVALIDAR, CORREGIR_INVALIDACION, CORREGIR_NOTA)
QUE = (VALIDAR, *SOBRE_UN_DTE, ACTIVAR, GUARDAR)

ESPERA, APROBADA, RECHAZADA, ANULADA = "Pendiente", "Aprobada", "Rechazada", "Anulada"

# La columna «Qué» de «Quién aprueba».
TODO = "Todo lo demás"
INVALIDACIONES = "Invalidaciones"
COMPRAS = "Facturas de compra"
PAGOS = "Pagos y asientos"
CUENTAS = "Cuentas bancarias"
DE_PRECIOS = "Precios y descuentos"
DE_FICHAS = "Datos de clientes, proveedores y artículos"
INVENTARIO = "Inventario"
DE_UN_DTE = {
	tipo: NOMBRES[tipo].removesuffix(" electrónica").removesuffix(" electrónico")
	for tipo in sorted(TIPOS_SOPORTADOS)
}
POR_DOCTYPE = {
	"Purchase Invoice": COMPRAS,
	"Payment Entry": PAGOS,
	"Payment Request": PAGOS,
	"Payment Order": PAGOS,
	"Journal Entry": PAGOS,
	CUENTA_BANCARIA: CUENTAS,
	"Stock Reconciliation": INVENTARIO,
	MOVIMIENTO: INVENTARIO,
	RECEPCION: INVENTARIO,
	**dict.fromkeys(sorted(PRECIOS), DE_PRECIOS),
	**dict.fromkeys(sorted(FICHAS), DE_FICHAS),
}
FILAS = (
	TODO,
	*DE_UN_DTE.values(),
	INVALIDACIONES,
	COMPRAS,
	PAGOS,
	CUENTAS,
	DE_PRECIOS,
	DE_FICHAS,
	INVENTARIO,
)
SIN_EMPRESA = (
	CUENTAS,
	DE_PRECIOS,
	DE_FICHAS,
)  # los aprueba quien figure en cualquiera de los emisores del sitio
PERSONA, ROL = "User", "Role"

SIN_APROBADOR = "[DTE-APROBAR-01] Nadie puede aprobar esto. Agrega en Emisor DTE, «Quién aprueba», a alguien que en ERPNext pueda validarlo y leer sus artículos."
CAMBIO = "[DTE-APROBAR-03] El documento o sus datos cambiaron después de pedir la aprobación. Hay que pedirla de nuevo."
SIN_MOTIVO = "Escribe el motivo del rechazo."
NO_HACE_FALTA = "Esto no necesita aprobación."
NO_ES_INVALIDACION = "Este DTE no es una invalidación."
SIN_CAMBIOS = "No hay ningún cambio que proponer."
MEZCLA = "Pide en una solicitud los precios y en otra los datos de clientes, proveedores y artículos."
UNA_POR_UNA = "En Producción se aprueba una por una."


def huella(visto):
	"""El hash de unos valores. Un mismo monto da la misma huella aunque otra versión del conector lo escriba distinto: 0, 0.0 o 0.00."""

	def numero(texto):
		return float(texto) or 0.0  # -0.0 también es cero

	texto = json.dumps(
		visto, sort_keys=True, default=lambda v: float(v) if isinstance(v, Decimal) else str(v)
	)
	iguales = json.loads(texto, parse_int=numero, parse_float=numero)
	return hashlib.sha256(json.dumps(iguales, sort_keys=True).encode()).hexdigest()


def msg_otro_aprueba(personas):
	quien = " o ".join(personas) or "quien figure en Emisor DTE, «Quién aprueba»"
	return f"[DTE-APROBAR-02] Este documento lo hizo un agente. Lo aprueba {quien}."


def msg_no_puede_aprobar(quien, que):
	return f"[DTE-APROBAR-05] {quien} no puede aprobar «{que}»: es un agente, está desactivado o le falta el permiso en ERPNext."


def msg_sin_revisar(registro):
	return f"[DTE-APROBAR-04] {registro} lo creó un agente y nadie lo ha revisado. Ábrelo y márcalo como revisado."


def msg_pago_de_otros(pago):
	return (
		f"[DTE-APROBAR-06] La factura y su pago {pago} los aprueban personas distintas. Pide primero la aprobación del pago y, cuando "
		"esté validado, la de la factura."
	)


def error_pago(p):
	"""DTE-APROBAR-07: quien aprueba la factura ve un solo monto, así que el pago que va con ella es por ese monto y nada más. p:
	nombre, de_agente, mismos (la empresa y el cliente o proveedor de la factura), sentido (cobra una venta o paga una compra), filas
	(cuántas referencias, deducciones e impuestos tiene) y montos (el asignado y los del pago)."""
	if p["de_agente"] and p["mismos"] and p["sentido"] and not p["filas"] and len(set(p["montos"])) == 1:
		return None
	return (
		f"[DTE-APROBAR-07] El pago {p['nombre']} no se puede registrar con esta factura. Tiene que ser un borrador hecho por un agente, "
		"de la misma empresa y del mismo cliente o proveedor, por el monto exacto que la factura le aplica, y sin otras facturas, "
		"deducciones ni impuestos. Si necesita algo de eso, pide primero la aprobación del pago."
	)


def con_su_pago(nombre):
	return f"{nombre} y su pago"


def msg_no_se_propone(que):
	return f"«{que}» no se propone: lo cambia una persona."


def msg_ya_resuelta(estado):
	return f"Esta solicitud ya está {estado.lower()}."


def opciones(tipos):
	"""Lo que ofrece la columna «Qué» a un emisor con esos tipos de DTE."""
	ajenos = {nombre for tipo, nombre in DE_UN_DTE.items() if tipo not in tipos}
	return [fila for fila in FILAS if fila not in ajenos]


def clase(que, doctype, tipo_dte):
	"""La fila de «Quién aprueba» que le toca. tipo_dte: el del DTE que se emitiría, o vacío."""
	if que in SOBRE_UN_DTE:
		return INVALIDACIONES
	return DE_UN_DTE[tipo_dte] if tipo_dte else POR_DOCTYPE.get(doctype, TODO)


def filas_que_aplican(filas, clase_):
	"""Las de esa clase o, si no hay, las de «Todo lo demás»."""
	return [f for f in filas if f["que"] == clase_] or [f for f in filas if f["que"] == TODO]


def permisos(clase_):
	"""[(doctype, permiso)]: quien aprueba esa clase tiene en ERPNext al menos uno. Vacío en «Todo lo demás», que se revisa al pedir."""
	de_un_dte = {nombre: tipo for tipo, nombre in DE_UN_DTE.items()}
	if clase_ in de_un_dte:
		return [(doctype, "submit") for doctype, _, tipo in ORIGENES if tipo == de_un_dte[clase_]]
	if clase_ == INVALIDACIONES:
		return [(doctype, "cancel") for doctype in dict.fromkeys(doctype for doctype, *_ in ORIGENES)]
	permiso = "write" if clase_ in SIN_EMPRESA else "submit"
	return [
		(doctype, permiso)
		for doctype, suya in POR_DOCTYPE.items()
		if suya == clase_ and doctype not in DIRECCIONES
	]


def clase_de_los_cambios(doctypes):
	"""(la fila que les toca, None), o (None, por qué no se pueden pedir juntos)."""
	if ajenos := [d for d in doctypes if d not in PRECIOS | FICHAS]:
		return None, msg_no_se_propone(ajenos[0])
	clases = {POR_DOCTYPE[d] for d in doctypes}
	if len(clases) != 1:
		return None, MEZCLA if clases else SIN_CAMBIOS
	return clases.pop(), None


def variacion(anterior, nuevo):
	"""Cuánto cambia un número respecto al anterior. Lo que no se puede medir va primero: un texto, o un precio que no había."""
	if not anterior or not all(isinstance(v, int | float) for v in (anterior, nuevo)):
		return inf
	return abs(nuevo - anterior) / abs(anterior)


def asunto(que, nombre, contraparte, total):
	"""El título de la solicitud, que es también el asunto del correo. nombre: lo que se valida, por ejemplo «Nota de remisión»."""
	verbo = "Aprobar" if que == VALIDAR else que
	partes = [f"{verbo} {nombre}" if que in (VALIDAR, INVALIDAR) else verbo, contraparte]
	if total:
		partes.append(f"${total:,.2f}")
	return " · ".join(p for p in partes if p)[:140]
