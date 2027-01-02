"""Respuesta del MH a la recepción y a la consulta de un DTE (MT 4.2.1 y 4.3.1).

La salida se decide por estado y sello, nunca por el código HTTP.
"""

import datetime
import json
import re
from pathlib import Path

from erpnext_dte_sv.reglas.configuracion import VERSIONES
from erpnext_dte_sv.reglas.estados import PROCESADO, RECHAZADO

# Salidas de una respuesta del MH: las dos primeras son también el estado en que queda el DTE.
SIN_RESPUESTA, TOKEN = "Sin respuesta", "Token"
EXPLICACIONES = json.loads(
	(Path(__file__).parent.parent / "esquemas" / "explicaciones-mh.json").read_text(encoding="utf-8")
)
# En una invalidación no se corrige la factura, sino la solicitud.
EXPLICACIONES_DE_INVALIDACION = {
	**EXPLICACIONES,
	"020": "El MH no aceptó un dato de la invalidación. Revisa el que indica el mensaje.",
}
SIN_EXPLICACION = "El MH no explicó el motivo con un campo. Lee el texto original o consulta a soporte."
PLAZO_CORRECCION = datetime.timedelta(hours=24)
DESFASE_RELOJ = datetime.timedelta(minutes=20)
TIEMPO_DE_EMISION = 300  # segundos que puede durar el trabajo de emisión de un DTE
REVISION_CADA = 5  # minutos entre revisiones del planificador (hooks.py)
ESPERA_DEL_SELLO_EN_CAJA = 15  # segundos; el mismo valor está en public/js/punto_de_venta.js
CODIGO_DUPLICADO = "004"


def clasificar(codigos, http, cuerpo, es_error_de_token=False):
	"""(salida, respuesta). codigos: los códigos de generación de los que puede hablar la respuesta. Sello presente con
	estado PROCESADO = sellado; estado RECHAZADO = rechazado; todo lo demás (sin respuesta, 5xx, HTML, JSON sin estado, la
	respuesta de otro documento) = sin respuesta."""
	if es_error_de_token:
		return TOKEN, cuerpo
	if http is None or not isinstance(cuerpo, dict) or _de_otro(cuerpo, codigos):
		return SIN_RESPUESTA, None
	estado = str(cuerpo.get("estado")).upper()
	if estado == "PROCESADO" and cuerpo.get("selloRecibido"):
		return PROCESADO, cuerpo
	if estado == "RECHAZADO":
		return RECHAZADO, cuerpo
	return SIN_RESPUESTA, cuerpo


def _de_otro(cuerpo, codigos):
	"""Una respuesta sin código sí vale: el ejemplo «con observaciones» del MT 4.2.1 no lo trae."""
	codigo = cuerpo.get("codigoGeneracion")
	return bool(codigo) and str(codigo).upper() not in codigos


def fecha_procesamiento(texto):
	"""«18/12/2026 15:20:04», en hora de El Salvador, a datetime sin zona. None si no se entiende."""
	try:
		return datetime.datetime.strptime(
			texto.strip(), "%d/%m/%Y %H:%M:%S"
		)  # un espacio del formato acepta varios
	except AttributeError, ValueError:
		return None


def corregir_hasta(procesado):
	return procesado + PLAZO_CORRECCION if procesado else None


def reloj_desfasado(procesado, ahora):
	"""Minutos de diferencia entre el MH y el servidor si pasan de 20 (DTE-HORA-01); si no, None."""
	if not procesado:
		return None
	diferencia = abs(ahora - procesado)
	return int(diferencia.total_seconds()) // 60 if diferencia > DESFASE_RELOJ else None


def msg_hora_01(minutos):
	return (
		f"DTE-HORA-01: La hora del servidor está desfasada {minutos} minutos respecto del MH. Si llega a 30, el MH "
		"rechazará los DTE del último día del período. Sincronice el reloj del servidor."
	)


def _rutas(texto):
	"""Campos que menciona el MH: entre corchetes ([resumen.totalPagar]) o como ruta al inicio."""
	rutas = re.findall(r"\[([A-Za-z]+(?:\.[A-Za-z0-9]+)+)\]", texto)
	inicio = re.match(r"\s*([a-z][A-Za-z]*(?:\.[A-Za-z0-9]+)+)\b", texto)
	return rutas or ([inicio.group(1)] if inicio else [])


def numero_repetido(cuerpo):
	"""El 004 del número de control: otro DTE ya lo usó. El del código de generación es un envío repetido."""
	return (
		str(cuerpo.get("codigoMsg")) == CODIGO_DUPLICADO
		and "NUMEROCONTROL" in str(cuerpo.get("descripcionMsg")).upper()
	)


def codigo_repetido(cuerpo):
	"""El 004 del código de generación: el MH ya tiene sellado un DTE con ese código."""
	return (
		str(cuerpo.get("codigoMsg")) == CODIGO_DUPLICADO
		and "CODIGOGENERACION" in str(cuerpo.get("descripcionMsg")).upper()
	)


def sello_de_otro_archivo(procesado, firmado):
	"""El MH selló el DTE antes de que se firmara el archivo que tiene ERPNext, como el que se firma otra vez después de restaurar un
	respaldo. Sin una de las dos horas no se sabe."""
	return bool(procesado and firmado) and procesado < firmado - DESFASE_RELOJ


def se_puede_reutilizar(codigo_msg, descripcion):
	"""Una corrección conserva el código y el número del rechazado, salvo que el MH ya tenga uno de los dos (004)."""
	texto = (descripcion or "").upper()
	return str(codigo_msg) != CODIGO_DUPLICADO and not (
		"EXISTE" in texto and ("CODIGO" in texto or "NUMEROCONTROL" in texto)
	)


def conserva_codigo(rechazado, correccion, ahora):
	"""Si la corrección de una factura conserva el código y el número del DTE rechazado: mismo tipo, establecimiento y
	punto de venta, dentro de «Corregir hasta», en el mismo año, y sin que el MH tenga ya el código o el número.
	rechazado: tipo_dte, establecimiento, punto_de_venta, corregir_hasta, ano, codigo_msg, descripcion_msg;
	correccion: tipo_dte, establecimiento, punto_de_venta, ano."""
	mismos = all(
		rechazado[c] == correccion[c] for c in ("tipo_dte", "establecimiento", "punto_de_venta", "ano")
	)
	vigente = bool(rechazado["corregir_hasta"]) and rechazado["corregir_hasta"] >= ahora
	return mismos and vigente and se_puede_reutilizar(rechazado["codigo_msg"], rechazado["descripcion_msg"])


def explicar(texto, codigo, etiqueta, explicaciones=EXPLICACIONES):
	"""(campo en palabras de quien factura, explicación). etiqueta(ruta) traduce la ruta."""
	rutas = _rutas(texto)
	campo = next((e for e in map(etiqueta, rutas) if e), None)
	explicacion = explicaciones.get(codigo)
	if not campo and not explicacion:
		return None, SIN_EXPLICACION
	return campo, explicacion or "Revisa ese dato en la factura o en el registro de donde sale."


def lista(valor):
	"""Un campo del MH que debe ser una lista; vacía si llega con otra forma."""
	return valor if isinstance(valor, list) else []


def observaciones(cuerpo, etiqueta, explicaciones=EXPLICACIONES):
	"""Filas de la tabla de observaciones: [(texto original, campo, explicación)]."""
	filas = []
	codigo = str(cuerpo.get("codigoMsg"))
	textos = [o for o in lista(cuerpo.get("observaciones")) if isinstance(o, str) and o.strip()]
	if cuerpo.get("estado") == "RECHAZADO" or not textos:
		descripcion = str(cuerpo.get("descripcionMsg") or "")
		if descripcion and codigo not in ("001",):
			textos = [descripcion, *textos]
	for t in textos:
		campo, explicacion = explicar(t, codigo, etiqueta, explicaciones)
		filas.append((t, campo, explicacion))
	return filas


def situacion_rechazo(primera, hasta):
	"""hasta: None en el segundo DTE de un documento, que no se corrige con el mismo código."""
	motivo = (primera[1] or primera[0]) if primera else "sin motivo"
	corregir = f" Se puede corregir hasta el {hasta:%d/%m/%Y %H:%M}." if hasta else ""
	return f"Rechazado por el MH: {motivo}.{corregir}"[:140]


def cuerpo_recepcion(ambiente, id_envio, tipo, documento, codigo):
	"""MT 4.2.1: «version» es la del esquema del tipo de DTE."""
	return {
		"ambiente": ambiente,
		"idEnvio": id_envio,
		"version": VERSIONES[tipo],
		"tipoDte": tipo,
		"documento": documento,
		"codigoGeneracion": codigo,
	}


def archivo_dte(documento, firmado, sello):
	"""El Archivo DTE que se entrega (NCT Anexo I 4.1): el documento con firmaElectronica y selloRecibido."""
	return {**documento, "firmaElectronica": firmado, "selloRecibido": sello}


def msg_tx_01(nombre, situacion):
	return (
		f"DTE-TX-01: El DTE {nombre} se envió al MH y no hubo respuesta clara ({situacion}). Cuando las credenciales "
		"estén corregidas, el conector lo consulta solo."
	)


def msg_tx_02_del_segundo(nombre, motivo, primero):
	"""El rechazo del segundo DTE de una compra o de su devolución. primero: el número de control o el código del que ya tiene
	sello, que no deja cancelar el documento."""
	return (
		f"DTE-TX-02: El MH rechazó el DTE {nombre}. Motivo: {motivo}<br>El documento tiene otro DTE con sello, {primero}: para "
		"corregirlo, invalida ese DTE y registra el documento de nuevo con el dato correcto."
	)


def msg_tx_02(nombre, motivo, hasta):
	return (
		f"DTE-TX-02: El MH rechazó el DTE {nombre}. Motivo: {motivo}<br>Se puede corregir (cancelar, corregir y "
		f"validar) hasta el {hasta:%d/%m/%Y %H:%M}."
	)
