"""Estados del registro DTE y nombres que varios módulos comparan: se definen aquí una sola vez."""

PENDIENTE, TRANSMITIENDO, CONTINGENCIA, PROCESADO, RECHAZADO, DESCARTADO, INVALIDADO = (
	"Pendiente",
	"Transmitiendo",
	"Contingencia",
	"Procesado",
	"Rechazado",
	"Descartado",
	"Invalidado",
)
# En el orden en que los muestra el resumen diario.
ESTADOS = (PROCESADO, INVALIDADO, RECHAZADO, CONTINGENCIA, TRANSMITIENDO, PENDIENTE, DESCARTADO)

# Colores con nombre de Frappe. Los estados del DocType DTE llevan los mismos, y de ahí los toman la lista y el registro.
VERDE, AZUL, NARANJA, ROJO, GRIS = "green", "blue", "orange", "red", "gray"
COLOR = {
	PROCESADO: VERDE,
	TRANSMITIENDO: AZUL,
	PENDIENTE: NARANJA,
	CONTINGENCIA: NARANJA,
	RECHAZADO: ROJO,
	INVALIDADO: GRIS,
	DESCARTADO: GRIS,
}

# Campo «Documento vigente»: cuál de los dos documentos firmados de un DTE vale.
VIGENTE_ORIGINAL, VIGENTE_CONTINGENCIA = "Original", "Contingencia"

# Usuario que figura en la bitácora cuando actúa el conector y no una persona.
CONECTOR = "Conector"
