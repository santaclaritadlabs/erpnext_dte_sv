"""«Estado del conector» (ESP-017): una fila por dato, con lo que se marca y por qué. Reglas puras: los datos llegan ya
leídos."""

import datetime
from typing import NamedTuple

from erpnext_dte_sv.reglas import archivo, contingencia, estados
from erpnext_dte_sv.reglas.autenticacion import CONECTADO, SIN_PROBAR
from erpnext_dte_sv.reglas.estados import GRIS, NARANJA, ROJO, VERDE
from erpnext_dte_sv.reglas.firma import UMBRALES

COLA_ATRASADA = datetime.timedelta(hours=1)
VERIFICACION_COMPLETA_CADA = datetime.timedelta(days=7)
EN_COLA = (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA, estados.RECHAZADO)
CAMBIAR_API, REEMPLAZAR_CERTIFICADO = "Cambiar contraseña de la API", "Reemplazar certificado"


class Fila(NamedTuple):
	"""situacion: en pocas palabras; el color solo la acompaña. enlace: (DocType, nombre) de lo que la explica, o None."""

	dato: str
	situacion: str
	color: str
	detalle: str = ""
	accion: str | None = None
	enlace: tuple | None = None


def hay_problema(fila):
	return fila.color in (ROJO, NARANJA)


def _fecha(valor):
	return f"{valor:%d/%m/%Y %H:%M}" if valor else "nunca"


def conexion(ambiente, estado, respuesta, abierta):
	"""estado: el de la conexión en el Emisor DTE; respuesta: la hora de la última «Respuesta del MH»; abierta: (nombre, estado)
	de una contingencia sin cerrar, o None."""
	detalle = f"Ambiente de {ambiente.lower()} · Última respuesta del MH: {_fecha(respuesta)}"
	if abierta:
		texto = f"Contingencia: {abierta[1][0].lower()}{abierta[1][1:]}"
		return Fila(
			"Conexión con el MH", texto, NARANJA, detalle, CAMBIAR_API, (contingencia.DOCTYPE, abierta[0])
		)
	estado = estado or SIN_PROBAR
	if estado.startswith(CONECTADO):
		return Fila("Conexión con el MH", CONECTADO, VERDE, detalle, CAMBIAR_API)
	# «Credenciales rechazadas el 24/12/2026 10:15: …»
	situacion, color = estado.partition(" el ")[0], GRIS if estado == SIN_PROBAR else ROJO
	return Fila("Conexión con el MH", situacion, color, detalle, CAMBIAR_API)


def certificado(vence, hoy):
	if not vence:
		return Fila("Certificado", "Sin certificado", ROJO, accion=REEMPLAZAR_CERTIFICADO)
	dias, detalle = (vence - hoy).days, f"Vence el {vence:%d/%m/%Y}"
	if dias < 0:
		situacion, color = "Vencido", ROJO
	elif dias <= max(UMBRALES):
		situacion = {0: "Vence hoy", 1: "Vence mañana"}.get(dias, f"Vence en {dias} días")
		color = NARANJA
	else:
		situacion, color = "Vigente", VERDE
	return Fila("Certificado", situacion, color, detalle, REEMPLAZAR_CERTIFICADO)


def cola(cuantos, desde, ahora):
	"""cuantos: {estado: cantidad}; los rechazados se dicen, pero ya no esperan en la cola. desde: la fecha del más antiguo en Pendiente o Transmitiendo, o None."""
	partes = [f"{estado}: {cuantos[estado]}" for estado in EN_COLA if cuantos.get(estado)]
	total = sum(n for estado, n in cuantos.items() if estado != estados.RECHAZADO)
	if not total:
		return Fila("Cola", "Vacía", VERDE, partes[0] if partes else "")
	atrasada = desde and ahora - desde > COLA_ATRASADA
	if desde:
		partes.append(f"El más antiguo: {_fecha(desde)}")
	situacion = f"{total} DTE" + (", con más de una hora" if atrasada else "")
	return Fila("Cola", situacion, NARANJA if atrasada else GRIS, " · ".join(partes))


def revision(ultima, ahora):
	"""La revisión de cada 5 minutos: si no corre, el programador de Frappe está detenido."""
	detenida = not ultima or ahora - ultima > contingencia.SIN_REVISION
	situacion, color = ("Detenida", ROJO) if detenida else ("Al día", VERDE)
	return Fila("Revisión periódica", situacion, color, f"Última: {_fecha(ultima)}")


def bitacora(diaria, completa, ahora):
	"""diaria y completa: (fecha, si salió bien) de la última verificación de cada clase, o None."""
	hechas = [v for v in (diaria, completa) if v]
	detalle = f"Diaria: {_fecha(diaria and diaria[0])} · Completa: {_fecha(completa and completa[0])}"
	if any(not bien for _, bien in hechas):
		return Fila("Bitácora", "Con diferencias", ROJO, detalle)
	if not completa or ahora - completa[0] > VERIFICACION_COMPLETA_CADA:
		return Fila("Bitácora", "Falta la verificación completa", NARANJA, detalle)
	return Fila("Bitácora", "Sin diferencias", VERDE, detalle)


def copia_externa(opcion, pendientes, errores, ultima):
	if opcion == archivo.SIN_COPIA:
		return Fila("Copia externa", archivo.SIN_COPIA, GRIS)
	detalle = f"Pendientes: {pendientes} · Última copia: {_fecha(ultima)}"
	if errores:
		return Fila(
			"Copia externa", f"{errores} {'archivo' if errores == 1 else 'archivos'} con error", ROJO, detalle
		)
	return Fila(
		"Copia externa", "Pendiente" if pendientes else "Al día", GRIS if pendientes else VERDE, detalle
	)


def versiones(conector, frappe, erpnext, chrome):
	"""chrome: su versión, o None si no se encontró."""
	detalle = (
		f"Conector {conector} · Frappe {frappe} · ERPNext {erpnext} · Chrome {chrome or 'no encontrado'}"
	)
	situacion, color = ("Completas", VERDE) if chrome else ("Falta el Chrome de los PDF", ROJO)
	return Fila("Versiones", situacion, color, detalle)


def en_una_linea(filas):
	"""Lo que Inicio dice en su primera línea: la conexión y la cola, y además todo lo que tenga un problema."""
	return [f for f in filas if f.dato in ("Conexión con el MH", "Cola") or hay_problema(f)]
