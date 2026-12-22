"""Sección «Facturación electrónica (MH)» del documento de origen: cuándo aplica, valores
propuestos y validaciones."""

from erpnext_dte_sv.reglas import estados
from erpnext_dte_sv.reglas.configuracion import FACTURA, ORIGENES, VENTA, plural

CONTADO = "1"
A_CREDITO = "2"
CAMPOS = (
	("dte_tipo_dte", "el tipo de DTE"),
	("dte_establecimiento", "el establecimiento"),
	("dte_punto_venta", "el punto de venta"),
	("dte_condicion_operacion", "la condición de la operación"),
)


# Los campos que marcan un documento que no emite DTE: la factura que consolida un cierre de caja y la devolución de
# «Corregir venta de caja cerrada», que deshace una venta que el MH nunca aceptó.
CONSOLIDADA = "is_consolidated"
CORRECCION_NO_ACEPTADA = "dte_correccion_no_aceptada"
SIN_DTE = (CONSOLIDADA, CORRECCION_NO_ACEPTADA)


def condicion(*, es_devolucion, sin_dte):
	"""La condición del documento en ORIGENES. None si no da un DTE: una devolución o uno de SIN_DTE."""
	return None if es_devolucion or sin_dte else VENTA


def sujeta(emisor_activo, doctype, condicion_):
	"""Documento que el conector revisa: tiene una fila en ORIGENES con esa condición."""
	return bool(emisor_activo) and any((d, c) == (doctype, condicion_) for d, c, _ in ORIGENES)


def aplica(sujeta, habilitados):
	"""La sección y sus cuatro campos: solo si algún tipo del emisor sale de este documento."""
	return bool(sujeta) and bool(habilitados)


def tipo_propuesto(habitual, habilitados):
	"""El habitual del cliente; si no tiene, factura. Vacío si el propuesto no está habilitado."""
	propuesto = habitual or FACTURA
	return propuesto if propuesto in habilitados else ""


def punto_de_venta_propuesto(del_perfil, del_usuario, activos):
	"""En orden: el del perfil de punto de venta, el predeterminado del usuario, el único activo."""
	if del_perfil:
		return del_perfil
	if del_usuario:
		return del_usuario
	return activos[0] if len(activos) == 1 else ""


def condicion_propuesta(fecha, vencimiento):
	return A_CREDITO if vencimiento and vencimiento > fecha else CONTADO


def error_falta_campo(valores):
	"""valores: {campo: valor}. Devuelve el mensaje del primer campo vacío."""
	for campo, nombre in CAMPOS:
		if not valores.get(campo):
			return f"Falta {nombre}. Elige {'uno' if nombre.startswith('el ') else 'una'} en la sección Facturación electrónica (MH)."
	return None


def error_tipo_del_punto_de_venta(punto_de_venta, tipo, permitidos):
	if not tipo or tipo in permitidos:
		return None
	return f"El punto de venta {punto_de_venta} no emite {plural(tipo)}."


def error_establecimiento_de_otra_empresa(codigo, empresa_del_establecimiento, empresa):
	if not codigo or empresa_del_establecimiento == empresa:
		return None
	return f"El establecimiento {codigo} no es de la empresa {empresa}."


def error_punto_de_venta_de_otro_establecimiento(pdv, estab_del_pdv, estab, codigo_pdv, codigo_estab):
	if not pdv or not estab or estab_del_pdv == estab:
		return None
	return f"El punto de venta {codigo_pdv} no pertenece al establecimiento {codigo_estab}."


def error_punto_de_venta_de_la_caja(pdv, pdv_de_la_caja, caja, codigo_pdv_de_la_caja):
	if not pdv_de_la_caja or pdv == pdv_de_la_caja:
		return None
	return f"Este documento es de la caja «{caja}», que emite con el punto de venta {codigo_pdv_de_la_caja}."


def error_inactivo(que, codigo, activo):
	"""que: «El establecimiento» o «El punto de venta»."""
	if not codigo or activo:
		return None
	return f"{que} {codigo} está inactivo. Elige otro."


def error_al_cancelar(estado_del_dte):
	"""Por qué no se cancela una factura según el estado de su DTE; None si se puede cancelar. Solo se cancela una
	factura cuyo DTE el MH no tiene: en camino se espera, y con sello o entregado en contingencia se invalida."""
	return {
		estados.TRANSMITIENDO: "DTE-ORIGEN-01: El DTE de esta factura se envió al MH y todavía no hay respuesta. Espera la "
		"respuesta o pide a un administrador DTE que lo consulte en el MH.",
		estados.CONTINGENCIA: "DTE-ORIGEN-01: El DTE de esta factura se emitió en contingencia y el cliente ya lo recibió. "
		"No se cancela: cuando tenga sello del MH, se invalida.",
		estados.PROCESADO: "DTE-ORIGEN-02: Esta factura tiene un DTE con sello del MH. No se cancela: se invalida.",
	}.get(estado_del_dte)


BLOQUEA_EL_CIERRE, ESPERA_AL_MH = "bloquea", "espera"
FUERA_DE_TOLERANCIA = "DTE-FECHA-02"


def en_el_cierre_de_caja(estado_del_dte, motivo_espera=None):
	"""Qué hace una venta con el cierre de caja: lo bloquea si su DTE está rechazado o pendiente fuera de la tolerancia
	de fecha (nadie lo emitirá sin corregir la venta); solo avisa si todavía espera al MH; None si no afecta."""
	if estado_del_dte == estados.RECHAZADO or (estado_del_dte, motivo_espera) == (
		estados.PENDIENTE,
		FUERA_DE_TOLERANCIA,
	):
		return BLOQUEA_EL_CIERRE
	if estado_del_dte in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA):
		return ESPERA_AL_MH
	return None


def msg_caja_05(ventas):
	return (
		"DTE-CAJA-05: No se puede cerrar la caja: estas ventas tienen el DTE rechazado o sin emitir: "
		f"{', '.join(ventas)}. Corrige cada una (cancelar y corregir) o, si está fuera de fecha, cancélala y vuelve a "
		"registrarla. Después cierra la caja."
	)
