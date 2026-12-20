"""Estados del registro DTE y nombres que varios módulos comparan: se definen aquí una sola vez."""

PENDIENTE, TRANSMITIENDO, CONTINGENCIA, PROCESADO, RECHAZADO, DESCARTADO = (
	"Pendiente",
	"Transmitiendo",
	"Contingencia",
	"Procesado",
	"Rechazado",
	"Descartado",
)
# En el orden en que los muestra el resumen diario.
ESTADOS = (PROCESADO, RECHAZADO, CONTINGENCIA, TRANSMITIENDO, PENDIENTE, DESCARTADO)

# Campo «Documento vigente»: cuál de los dos documentos firmados de un DTE vale.
VIGENTE_ORIGINAL, VIGENTE_CONTINGENCIA = "Original", "Contingencia"

# Usuario que figura en la bitácora cuando actúa el conector y no una persona.
CONECTOR = "Conector"
