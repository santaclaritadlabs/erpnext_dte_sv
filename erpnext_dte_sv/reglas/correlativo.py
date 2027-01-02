"""Ejercicio, ambiente, alcance y límite del correlativo, y formato del número de control."""

import datetime
from collections import defaultdict
from zoneinfo import ZoneInfo

from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO, PRODUCCION, PRUEBAS
from erpnext_dte_sv.reglas.estados import INVALIDADO, PENDIENTE, PROCESADO

ZONA_SV = ZoneInfo("America/El_Salvador")
LIMITE = 999_999_999_999_999
MSG_LIMITE = (
	"El correlativo DTE de {serie} llegó a su límite (999 999 999 999 999). No se puede asignar otro número."
)


def ejercicio(fecha_emision):
	"""El ejercicio fiscal es el año calendario de la fecha de emisión, en hora de El Salvador."""
	if isinstance(fecha_emision, datetime.datetime) and fecha_emision.tzinfo:
		fecha_emision = fecha_emision.astimezone(ZONA_SV)
	return fecha_emision.year


def establecimiento_de_la_serie(numeracion, establecimiento):
	"""Con numeración para toda la empresa, la serie no lleva establecimiento."""
	return "" if numeracion == CENTRALIZADO else establecimiento


def nombre_de_la_serie(base, ejercicio, ambiente):
	"""base: la empresa o, si se numera así, el establecimiento. Los DTE de prueba llevan su propia serie."""
	nombre = f"{base}-{ejercicio}"
	return nombre if ambiente == PRODUCCION else f"{nombre}-{ambiente}"


def series_al_actualizar(mayores, en_uso, del_emisor):
	"""(el ambiente al que pasa una serie que numeraba los dos, el último número de la de Pruebas si hay que crearla aparte).
	mayores: {ambiente: el mayor número que usó un DTE}. Sin DTE, un punto de partida es de Producción, y una serie que el
	conector ya marcó en uso, del ambiente del emisor."""
	if PRODUCCION in mayores:
		return PRODUCCION, mayores.get(PRUEBAS)
	if PRUEBAS in mayores or (en_uso and del_emisor == PRUEBAS):
		return PRUEBAS, None
	return PRODUCCION, None


def texto_primer_numero(establecimiento, ultimo):
	"""Lo que muestra el cuadro que confirma el paso a Producción, por cada serie."""
	de = f", {establecimiento}" if establecimiento else ""
	return f"Primer número de control en {PRODUCCION}{de}: {ultimo + 1}"


def extremos(numeros):
	"""[(serie, primer número de control, último)] por el consecutivo, no por el tipo de documento. numeros: pares
	(serie, número de control)."""
	por_serie = defaultdict(list)
	for serie, numero_control in numeros:
		por_serie[serie].append(numero_control)
	return [
		(serie, min(suyos, key=consecutivo), max(suyos, key=consecutivo))
		for serie, suyos in sorted(por_serie.items())
	]


def error_alcance(numeracion, establecimiento):
	if numeracion == CENTRALIZADO and establecimiento:
		return "La empresa numera sus DTE con una sola serie: deja vacío el establecimiento."
	if numeracion != CENTRALIZADO and not establecimiento:
		return "La empresa numera sus DTE por establecimiento: elige el establecimiento."
	return None


def error_establecimiento_ajeno(establecimiento, duena, empresa):
	if duena == empresa:
		return None
	return f"El establecimiento {establecimiento} no es de {empresa}."


def serie_a_la_vista(ultimo, en_uso, previo):
	"""(el último número que muestra el Emisor DTE, si su punto de partida todavía se puede corregir). previo: el que dejó la
	otra forma de numerar."""
	return max(ultimo, previo), not en_uso and not previo


def error_punto_de_partida(ultimo_numero):
	if 0 <= ultimo_numero < LIMITE:
		return None
	return "El último número usado debe estar entre 0 y 999 999 999 999 998."


def error_correlativo_existente(serie, existe):
	if not existe:
		return None
	return (
		f"El correlativo {serie} ya existe. El punto de partida solo se fija antes de que el conector lo use."
	)


def dentro_del_limite(numero):
	return numero <= LIMITE


def numero_de_control(tipo, establecimiento, punto_de_venta, numero):
	return f"DTE-{tipo}-{establecimiento}{punto_de_venta}-{numero:015d}"


def nombre_tras_renombrar(nombre, anterior, nuevo):
	"""La serie centralizada empieza con «<empresa>-<ejercicio>»."""
	return nuevo + nombre[len(anterior) :] if nombre.startswith(f"{anterior}-") else nombre


def error_correccion(en_uso):
	if not en_uso:
		return None
	return "Este correlativo ya asignó números: su punto de partida ya no se corrige."


# --- Numeración atrasada, como la que deja un respaldo restaurado ---

NUM_01 = "DTE-NUM-01"
SITUACION_DETENIDA = "En espera: la numeración está detenida. Saldrá solo cuando un técnico la reanude."


def msg_detenida(serie):
	return (
		f"DTE-NUM-01: La numeración {serie} está detenida: puede que ERPNext no tenga los últimos DTE que emitió, "
		"como pasa al restaurar un respaldo. Para no repetir números, no sale ningún DTE de esta serie. El técnico abre el "
		"correlativo y pulsa «Reanudar numeración»."
	)


NUM_04 = "DTE-NUM-04"
NUM_05 = "DTE-NUM-05"
SITUACION_POR_COMPROBAR = (
	"Por comprobar: el MH todavía no dice si tiene este DTE. El conector le vuelve a preguntar."
)
NO_SE_ENVIA = (NUM_04, NUM_05)  # espera algo del MH o de una persona: no se firma ni se manda
MH_LO_TIENE_Y_ESTA_DETENIDA = "El MH ya lo selló. El sello se revisa al reanudar la numeración."
SITUACION_SIN_ORIGINAL = f"{NUM_04}: El MH ya lo selló con otro archivo. Falta el JSON original."


def msg_sin_original(codigo, documento):
	return (
		f"DTE-NUM-04: El MH ya tiene sellado el DTE {codigo} de {documento}, pero con un archivo distinto del que guarda "
		"ERPNext, como pasa al restaurar un respaldo. No se envía otra vez ni se guarda ese sello. Busca el JSON original en el "
		"correo que recibió el cliente o en el correo de respaldo de la empresa. No factures esa venta otra vez."
	)


def toca_detener(numero, reanudada_desde):
	"""El MH rechazó ese número por repetido. Los asignados antes de reanudar ya se sabía que podían repetirse."""
	return numero > reanudada_desde


def consecutivo(numero_control):
	"""«DTE-01-M001P001-000000000000012» → 12"""
	return int(numero_control.rpartition("-")[2])


def falta_en_erpnext(estado, numero_control, *, sellado):
	"""Si hay que recuperar un DTE que la nube tiene. estado y numero_control: los de ERPNext, None si no lo tiene. Uno pendiente y sin
	número salió después del respaldo; cualquier otro sin terminar cuenta si en la nube ya tiene sello."""
	if estado in (PROCESADO, INVALIDADO):
		return False
	return estado is None or sellado or (estado == PENDIENTE and not numero_control)


SIN_NUBE = "La empresa no guarda sus DTE en la nube."


def msg_nube_sin_respuesta(motivo):
	return f"No se pudo leer el último número de la nube. {motivo}"


MARGEN = 10


def error_horas(restaurado, respaldo, dano, ahora):
	"""restaurado: None si el técnico no contestó «¿Se restauró un respaldo?». Una serie se detiene también por un 004, y entonces no hay horas."""
	if restaurado is None:
		return "Indica si se restauró un respaldo."
	if restaurado and not (respaldo and dano):
		return "Escribe la hora del respaldo y la del daño."
	if restaurado and not respaldo <= dano <= ahora:
		return "La hora del respaldo va antes que la del daño, y ninguna puede ser futura."
	return None


def error_al_reanudar(ultimo, minimo, margen):
	"""minimo: el mayor entre el de ERPNext y el de la nube. La nube puede estar atrasada, por eso se acepta uno más alto. margen: los
	números que se saltan por seguridad."""
	if margen < 0:
		return "El margen de seguridad no puede ser negativo."
	if minimo <= ultimo and ultimo + margen < LIMITE:
		return None
	return f"El último número usado debe estar entre {minimo} y 999 999 999 999 998."
