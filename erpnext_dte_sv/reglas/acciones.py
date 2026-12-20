"""Qué acciones de un DTE aplican según su estado (RNF-098: cada botón hace una sola cosa y aparece solo cuando
aplica). La factura y el registro DTE muestran exactamente esta lista."""

from erpnext_dte_sv.reglas.estados import CONTINGENCIA, PENDIENTE, PROCESADO, RECHAZADO, TRANSMITIENDO
from erpnext_dte_sv.reglas.factura import FUERA_DE_TOLERANCIA

IMPRIMIR, REENVIAR, EMITIR_AHORA, CONSULTAR, ENVIAR_EVENTO, REGENERAR = (
	"imprimir",
	"reenviar",
	"emitir_ahora",
	"consultar",
	"enviar_evento",
	"regenerar",
)
INVALIDAR, CORREGIR_INVALIDACION, DESCARTAR_INVALIDACION, IMPRIMIR_INVALIDACION, REENVIAR_INVALIDACION = (
	"invalidar",
	"corregir_invalidacion",
	"descartar_invalidacion",
	"imprimir_invalidacion",
	"reenviar_invalidacion",
)


def del_dte(estado, motivo_espera=None, *, es_evento=False, es_administrador=False):
	"""Lista ordenada de acciones. Imprimir y reenviar son de quien lee la factura; el resto, del Administrador DTE
	o del técnico. Un DTE Pendiente que salió de la tolerancia de fecha no se emite: se cancela la factura."""
	acciones = []
	if estado in (PROCESADO, CONTINGENCIA) and not es_evento:
		acciones += [IMPRIMIR, REENVIAR]
	if not es_administrador:
		return acciones
	if estado == PENDIENTE and motivo_espera != FUERA_DE_TOLERANCIA:
		acciones.append(EMITIR_AHORA)
	if estado == RECHAZADO and es_evento:
		acciones.append(ENVIAR_EVENTO)
	if estado in (TRANSMITIENDO, CONTINGENCIA) and not es_evento:
		acciones.append(CONSULTAR)
	if estado == PROCESADO and not es_evento:
		acciones.append(REGENERAR)
	return acciones


def de_la_invalidacion(estado, *, es_administrador=False, en_la_factura=False, con_correo=True):
	"""Acciones del registro de un Evento de Invalidación (ESP-009, «Lo que se ve»): corregir y descartar si se rechazó,
	descartar si espera, imprimir y reenviar si se selló. En la factura, solo «Imprimir invalidación» y solo sin correo."""
	if not es_administrador:
		return []
	if estado == PROCESADO:
		if en_la_factura:
			return [] if con_correo else [IMPRIMIR_INVALIDACION]
		return [IMPRIMIR_INVALIDACION, REENVIAR_INVALIDACION]
	if en_la_factura:
		return []
	return {
		RECHAZADO: [CORREGIR_INVALIDACION, DESCARTAR_INVALIDACION],
		PENDIENTE: [DESCARTAR_INVALIDACION],
	}.get(estado, [])
