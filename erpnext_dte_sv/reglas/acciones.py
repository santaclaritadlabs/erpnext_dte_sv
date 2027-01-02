"""Qué acciones de un DTE aplican según su estado (RNF-098: cada botón hace una sola cosa y aparece solo cuando
aplica). La factura y el registro DTE muestran exactamente esta lista."""

from erpnext_dte_sv.reglas.correlativo import NO_SE_ENVIA, NUM_05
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
CORREGIR_NRE = "corregir_nre"
INVALIDAR, CORREGIR_INVALIDACION, DESCARTAR_INVALIDACION, IMPRIMIR_INVALIDACION, REENVIAR_INVALIDACION = (
	"invalidar",
	"corregir_invalidacion",
	"descartar_invalidacion",
	"imprimir_invalidacion",
	"reenviar_invalidacion",
)


def del_dte(estado, motivo_espera=None, *, es_evento=False, es_administrador=False, con_pdf=True):
	"""Lista ordenada de acciones. Imprimir y reenviar son de quien lee la factura; el resto, del Administrador DTE
	o del técnico. Un DTE Pendiente que salió de la tolerancia de fecha no se emite: se cancela la factura.
	Tampoco uno que el MH ya selló con otro archivo o que está por comprobar.
	Imprimir y reenviar esperan al PDF, que se genera en segundo plano después del sello."""
	acciones = []
	if estado in (PROCESADO, CONTINGENCIA) and not es_evento and con_pdf:
		acciones += [IMPRIMIR, REENVIAR]
	if not es_administrador:
		return acciones
	if estado == PENDIENTE and motivo_espera not in (FUERA_DE_TOLERANCIA, *NO_SE_ENVIA):
		acciones.append(EMITIR_AHORA)
	if estado == RECHAZADO and es_evento:
		acciones.append(ENVIAR_EVENTO)
	if estado in (TRANSMITIENDO, CONTINGENCIA) and motivo_espera != NUM_05 and not es_evento:
		acciones.append(CONSULTAR)
	if estado == PROCESADO and not es_evento:
		acciones.append(REGENERAR)
	return acciones


def de_la_invalidacion(estado, c):
	"""Acciones del registro de un Evento de Invalidación (ESP-009, «Lo que se ve»): corregir (dentro del plazo de
	transmisión) y descartar si se rechazó, descartar si espera, imprimir y reenviar si se selló. Corregir y descartar,
	solo con permiso de cancelar la factura (D5). En la factura, solo «Imprimir invalidación» y solo sin correo.
	Imprimir y reenviar esperan al PDF del evento, que se genera en segundo plano después del sello.
	c: es_administrador, puede_cancelar, en_plazo, en_la_factura, con_correo, con_pdf y se_descarta (no, si dejaría dos notas de
	remisión en una entrega)."""
	if not c.get("es_administrador"):
		return []
	if estado == PROCESADO:
		if not c.get("con_pdf", True):
			return []
		if c.get("en_la_factura"):
			return [] if c.get("con_correo", True) else [IMPRIMIR_INVALIDACION]
		return [IMPRIMIR_INVALIDACION, REENVIAR_INVALIDACION]
	if c.get("en_la_factura") or not c.get("puede_cancelar"):
		return []
	descartar = [DESCARTAR_INVALIDACION] if c.get("se_descarta", True) else []
	if estado == RECHAZADO:
		return ([CORREGIR_INVALIDACION] if c.get("en_plazo", True) else []) + descartar
	return descartar if estado == PENDIENTE else []
