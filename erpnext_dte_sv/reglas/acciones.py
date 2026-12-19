"""Qué acciones de un DTE aplican según su estado (RNF-098: cada botón hace una sola cosa y aparece solo cuando
aplica). La factura y el registro DTE muestran exactamente esta lista."""

IMPRIMIR, REENVIAR, EMITIR_AHORA, CONSULTAR, ENVIAR_EVENTO, REGENERAR = (
	"imprimir", "reenviar", "emitir_ahora", "consultar", "enviar_evento", "regenerar")
FUERA_DE_TOLERANCIA = "DTE-FECHA-02"


def del_dte(estado, motivo_espera=None, *, es_evento=False, es_administrador=False):
	"""Lista ordenada de acciones. Imprimir y reenviar son de quien lee la factura; el resto, del Administrador DTE
	o del técnico. Un DTE Pendiente que salió de la tolerancia de fecha no se emite: se cancela la factura."""
	acciones = []
	if estado in ("Procesado", "Contingencia") and not es_evento:
		acciones += [IMPRIMIR, REENVIAR]
	if not es_administrador:
		return acciones
	if estado == "Pendiente" and motivo_espera != FUERA_DE_TOLERANCIA:
		acciones.append(EMITIR_AHORA)
	if estado == "Rechazado" and es_evento:
		acciones.append(ENVIAR_EVENTO)
	if estado in ("Transmitiendo", "Contingencia") and not es_evento:
		acciones.append(CONSULTAR)
	if estado == "Procesado" and not es_evento:
		acciones.append(REGENERAR)
	return acciones
