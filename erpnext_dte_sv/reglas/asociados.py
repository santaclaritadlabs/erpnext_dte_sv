"""«Documentos asociados» de una venta (otrosDocumentos del JSON; ESP-010 y MF XVI): qué opciones se ofrecen, qué pide cada
una y cómo va en el DTE."""

from erpnext_dte_sv.reglas.documento import msg_json_01, texto
from erpnext_dte_sv.reglas.formatos import solo_digitos

EMISOR, RECEPTOR, MEDICO = "1", "2", "3"  # CAT-021; el 4, Transporte, es solo de la factura de exportación
MAXIMO = 10
TABLA = "Documentos asociados"
DIVISION_DE_SALUD = "86"  # atención de la salud humana, en el catálogo de actividades económicas
LARGO_NIT = 14
# Los campos de la tabla «Documentos asociados»; de_quien y servicio son códigos del MH.
CAMPOS = (
	"de_quien",
	"identificacion",
	"descripcion",
	"medico_nombre",
	"medico_nit",
	"medico_documento",
	"servicio",
)
# (campo de la fila, nombre, mínimo y máximo de caracteres del esquema)
DOCUMENTO = (
	("identificacion", "la identificación del documento", 3, 100),
	("descripcion", "la descripción", 3, 300),
)
NOMBRE_DEL_MEDICO = ("medico_nombre", "el nombre del médico", 1, 100)
DOCUMENTO_DEL_MEDICO = ("medico_documento", "el documento de identificación del médico", 1, 25)


def opciones(actividad, *, exportacion=False):
	"""De quién puede ser el documento, según la actividad económica de la empresa: «Médico» es solo de la salud, y nunca de
	una exportación (NCT Anexo IV, campo 58, regla 4)."""
	de_salud = str(actividad).startswith(DIVISION_DE_SALUD) and not exportacion
	return (EMISOR, RECEPTOR, MEDICO) if de_salud else (EMISOR, RECEPTOR)


def error_de_largo(fila, regla):
	"""Lo que falla en un texto de la fila. regla: (campo, nombre, mínimo, máximo)."""
	campo, nombre, minimo, maximo = regla
	largo = len(texto(fila.get(campo)))
	if not largo:
		return f"falta {nombre}"
	if not minimo <= largo <= maximo:
		return f"{nombre} lleva de {minimo} a {maximo} caracteres"
	return None


def _error_del_medico(fila):
	if error := error_de_largo(fila, NOMBRE_DEL_MEDICO):
		return error
	nit, documento = fila.get("medico_nit"), fila.get("medico_documento")
	if bool(nit) == bool(documento):
		return "escribe el NIT del médico o, si no está domiciliado en el país, su documento de identificación; solo uno"
	if nit and len(solo_digitos(nit)) != LARGO_NIT:
		return f"el NIT del médico lleva {LARGO_NIT} números"
	if documento and (error := error_de_largo(fila, DOCUMENTO_DEL_MEDICO)):
		return error
	return None if fila.get("servicio") else "elige el servicio realizado"


def error_de_la_fila(fila, permitidas):
	if fila.get("de_quien") not in permitidas:
		return "elige de quién es el documento"
	if fila["de_quien"] == MEDICO:
		return _error_del_medico(fila)
	return next(filter(None, (error_de_largo(fila, regla) for regla in DOCUMENTO)), None)


def error_asociados(filas, actividad):
	"""DTE-JSON-01 con lo primero que falta o está mal en la tabla, o None. filas: [{de_quien, identificacion, descripcion,
	medico_nombre, medico_nit, medico_documento, servicio}], con los códigos del MH; actividad: la de la empresa."""
	if len(filas) > MAXIMO:
		return msg_json_01(f"«{TABLA}» admite hasta {MAXIMO} filas.")
	permitidas = opciones(actividad)
	for n, fila in enumerate(filas, 1):
		if error := error_de_la_fila(fila, permitidas):
			return msg_json_01(f"En «{TABLA}», fila {n}: {error}.")
	return None


def armar(filas):
	"""La sección otrosDocumentos; None sin filas. Cada opción lleva solo sus campos y los demás en null (MF XVI)."""
	return [elemento(f) for f in filas] or None


def elemento(fila):
	medico = fila["de_quien"] == MEDICO
	return {
		"codDocAsociado": int(fila["de_quien"]),
		"descDocumento": None if medico else texto(fila["identificacion"]),
		"detalleDocumento": None if medico else texto(fila["descripcion"]),
		"medico": {
			"nombre": texto(fila["medico_nombre"]),
			"nit": solo_digitos(fila.get("medico_nit")) or None,
			"docIdentificacion": texto(fila.get("medico_documento")) or None,
			"tipoServicio": int(fila["servicio"]),
		}
		if medico
		else None,
	}
