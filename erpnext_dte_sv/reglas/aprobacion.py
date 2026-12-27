"""Qué se pide aprobar de lo que hace un agente, a quién y con qué textos (ESP-018)."""

from erpnext_dte_sv.reglas.agentes import CUENTA_BANCARIA, MOVIMIENTO
from erpnext_dte_sv.reglas.configuracion import NOMBRES, ORIGENES, TIPOS_SOPORTADOS

SOLICITUD = "Solicitud de Aprobacion DTE"
# Qué se pide.
VALIDAR = "Validar"
INVALIDAR = "Invalidar"
CORREGIR_INVALIDACION = "Corregir la invalidación"
CORREGIR_NOTA = "Corregir la nota de remisión"
ACTIVAR = "Activar la cuenta bancaria"
SOBRE_UN_DTE = (INVALIDAR, CORREGIR_INVALIDACION, CORREGIR_NOTA)
QUE = (VALIDAR, *SOBRE_UN_DTE, ACTIVAR)

ESPERA, APROBADA, RECHAZADA, ANULADA = "Pendiente", "Aprobada", "Rechazada", "Anulada"

# La columna «Qué» de «Quién aprueba».
TODO = "Todo lo demás"
INVALIDACIONES = "Invalidaciones"
COMPRAS = "Facturas de compra"
PAGOS = "Pagos y asientos"
CUENTAS = "Cuentas bancarias"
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
}
FILAS = (TODO, *DE_UN_DTE.values(), INVALIDACIONES, COMPRAS, PAGOS, CUENTAS, INVENTARIO)
SIN_EMPRESA = (CUENTAS,)  # los aprueba quien figure en cualquiera de los emisores del sitio
PERSONA, ROL = "User", "Role"

SIN_APROBADOR = "[DTE-APROBAR-01] Falta quien apruebe esto. Agrégala en Emisor DTE, «Quién aprueba»."
CAMBIO = "[DTE-APROBAR-03] El documento o sus datos cambiaron después de pedir la aprobación. Hay que pedirla de nuevo."
SIN_MOTIVO = "Escribe el motivo del rechazo."
NO_HACE_FALTA = "Esto no necesita aprobación."
UNA_POR_UNA = "En Producción se aprueba una por una."


def msg_otro_aprueba(personas):
	quien = " o ".join(personas) or "quien figure en Emisor DTE, «Quién aprueba»"
	return f"[DTE-APROBAR-02] Este documento lo hizo un agente. Lo aprueba {quien}."


def msg_no_puede_aprobar(quien, que):
	return f"[DTE-APROBAR-05] {quien} no puede aprobar «{que}»: es un agente, está desactivado o le falta el permiso en ERPNext."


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
	permiso = "write" if clase_ == CUENTAS else "submit"
	return [(doctype, permiso) for doctype, suya in POR_DOCTYPE.items() if suya == clase_]


def asunto(que, nombre, contraparte, total):
	"""El título de la solicitud, que es también el asunto del correo. nombre: lo que se valida, por ejemplo «Nota de remisión»."""
	verbo = "Aprobar" if que == VALIDAR else que
	partes = [f"{verbo} {nombre}" if que in (VALIDAR, INVALIDAR) else verbo, contraparte]
	if total:
		partes.append(f"${total:,.2f}")
	return " · ".join(p for p in partes if p)[:140]
