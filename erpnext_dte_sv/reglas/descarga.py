"""«Archivos del mes» y la prueba del respaldo (ESP-017): límites, índice, resultado y mensajes."""

import csv
import io
import math

from erpnext_dte_sv.reglas import plazos
from erpnext_dte_sv.reglas.configuracion import NOMBRES, RETORNO

DOCTYPE = "Descarga DTE"
ARCHIVOS_DEL_MES, PRUEBA_DEL_RESPALDO = "Archivos del mes", "Prueba del respaldo"
EN_PROCESO, COMPLETA, CON_DIFERENCIAS, INTERRUMPIDA = (
	"En proceso",
	"Completa",
	"Con diferencias",
	"Interrumpida",
)
DOCUMENTOS_POR_ZIP = 1000
HORAS_DEL_ZIP = 24
MAX_DIFERENCIAS = 1000  # las que lista el registro; la cantidad las cuenta todas
MEGA = 1024 * 1024
INDICE = "indice.csv"
CON_MARCA = "utf-8-sig"  # para que Excel lea bien las tildes
EMITIDO, RECIBIDO = "Emitido", "Recibido"
AMBOS, SOLO_EMITIDOS, SOLO_RECIBIDOS = "Emitidos y recibidos", "Emitidos", "Recibidos"
SENTIDOS = {AMBOS: (EMITIDO, RECIBIDO), SOLO_EMITIDOS: (EMITIDO,), SOLO_RECIBIDOS: (RECIBIDO,)}
EMITIDOS, RECIBIDOS, SIN_DTE = "emitidos", "recibidos", "recibidos-sin-dte"  # las carpetas del ZIP
# Por qué un archivo no está en el ZIP o no pasó la prueba.
FALTA, NO_COINCIDE = "No está", "No coincide con la bitácora"
COLUMNAS = {
	"sentido": "Emitido o recibido",
	"tipo": "Tipo",
	"numero_control": "Número de control",
	"codigo": "Código de generación",
	"fecha": "Fecha",
	"persona": "Cliente o proveedor",
	"total": "Total",
	"moneda": "Moneda",
	"estado": "Estado",
	"archivo": "Archivo",
	"sha256": "SHA-256",
	"registro": "Registro en ERPNext",
}
SIN_ESPACIO_LIBRE = "El servidor se quedó sin espacio al preparar los archivos."
CORTADA = "El trabajo se cortó antes de terminar."


# --- El período ---


def periodo(desde, hasta):
	"""«Enero de 2027» o «Noviembre de 2026 a enero de 2027»."""
	texto = plazos.periodo(desde)
	if (desde.year, desde.month) != (hasta.year, hasta.month):
		texto += f" a {plazos.periodo(hasta)}"
	return _mayuscula(texto)


def _mayuscula(texto):
	return texto[0].upper() + texto[1:]


def nombres_de_los_zip(desde, hasta, documentos):
	"""Los que hacen falta para esos documentos: 2027-01.zip, o 2027-01-1.zip y 2027-01-2.zip."""
	base = f"{desde:%Y-%m}"
	if (desde.year, desde.month) != (hasta.year, hasta.month):
		base += f"-a-{hasta:%Y-%m}"
	cuantos = math.ceil(documentos / DOCUMENTOS_POR_ZIP)
	return [f"{base}.zip"] if cuantos == 1 else [f"{base}-{n}.zip" for n in range(1, cuantos + 1)]


def ruta(carpeta, fecha, archivo):
	"""Dónde va dentro del ZIP: emitidos/2027/01/<archivo>."""
	return f"{carpeta}/{fecha:%Y}/{fecha:%m}/{archivo}"


# --- El índice ---


def tipo(clase, tipo_dte):
	"""«03 · Comprobante de crédito fiscal electrónico», o el nombre del evento."""
	return f"{tipo_dte} · {NOMBRES[tipo_dte]}" if tipo_dte and tipo_dte != RETORNO else clase


def en_orden(codigo, archivos):
	"""Primero el que representa al documento: el Archivo DTE o, sin sello, el documento firmado o el PDF. Después, los demás."""
	preferidos = [f"{codigo}{fin}" for fin in (".json", "-contingencia.jws", ".jws", ".pdf")]
	return sorted(archivos, key=lambda a: (preferidos.index(a) if a in preferidos else len(preferidos), a))


def archivo_principal(codigo, *, evento_de_contingencia):
	"""El que tiene todo documento con sello: su Archivo DTE o, en un Evento de Contingencia, el documento firmado."""
	return f"{codigo}.jws" if evento_de_contingencia else f"{codigo}.json"


def celda(valor):
	"""El texto de una celda del CSV. Uno que Excel tomaría por fórmula lleva delante un apóstrofo."""
	texto = "" if valor is None else str(valor)
	return f"'{texto}" if texto.startswith(("=", "+", "-", "@", "\t", "\r")) else texto


def indice(filas):
	"""El CSV, una línea por archivo. filas: [{columna: valor}]."""
	salida = io.StringIO()
	escritor = csv.writer(salida)
	escritor.writerow(COLUMNAS.values())
	escritor.writerows([celda(fila[columna]) for columna in COLUMNAS] for fila in filas)
	return salida.getvalue().encode(CON_MARCA)


def documentos(contenido):
	"""[{columna: texto}] del índice, una por documento: la de su primer archivo."""
	lineas = csv.DictReader(io.StringIO(contenido.decode(CON_MARCA)), list(COLUMNAS))
	next(lineas)  # los encabezados
	por_registro = {}
	for fila in lineas:
		por_registro.setdefault(fila["registro"], fila)
	return list(por_registro.values())


def buscar(filas, texto, tipo_elegido, sentido):
	"""Las que tienen ese texto en cualquier columna y son de ese tipo y de ese sentido. Vacío no filtra."""
	texto = (texto or "").strip().lower()
	return [
		f
		for f in filas
		if (not tipo_elegido or f["tipo"] == tipo_elegido)
		and (not sentido or f["sentido"] == sentido)
		and (not texto or any(texto in valor.lower() for valor in f.values()))
	]


def resumen(filas):
	"""[(tipo, emitidos, recibidos)] de las filas del índice, cada documento una vez: los DTE por su código y después los demás."""
	por_tipo = {}
	for fila in filas:
		por_tipo.setdefault(fila["tipo"], {EMITIDO: set(), RECIBIDO: set()})[fila["sentido"]].add(
			fila["registro"]
		)
	return [(t, len(de[EMITIDO]), len(de[RECIBIDO])) for t, de in sorted(por_tipo.items())]


# --- El resultado ---


def resultado(motivos):
	return CON_DIFERENCIAS if motivos else COMPLETA


def cantidad(n, singular):
	return f"{n:,} {singular}{'' if n == 1 else 's'}"


def _cual(clase, periodo_):
	"""«la descarga de enero de 2027»."""
	nombres = {ARCHIVOS_DEL_MES: "la descarga", PRUEBA_DEL_RESPALDO: "la prueba del respaldo"}
	return f"{nombres[clase]} de {periodo_[0].lower()}{periodo_[1:]}"


def asunto(clase, periodo_, estado):
	fin = {COMPLETA: "terminó", CON_DIFERENCIAS: "terminó con diferencias"}.get(estado, "se interrumpió")
	return f"{_mayuscula(_cual(clase, periodo_))} {fin}"


def msg_lista(periodo_, documentos_, zips, se_borra_el):
	return (
		f"DTE-PANEL-03: {_mayuscula(_cual(ARCHIVOS_DEL_MES, periodo_))} está lista: {cantidad(documentos_, 'documento')} en {zips} ZIP. "
		f"Se borra el {se_borra_el:%d/%m/%Y} a las {se_borra_el:%H:%M}."
	)


def msg_diferencias(clase, periodo_, motivos):
	"""DTE-PANEL-04. motivos: por qué falló cada archivo; vacío si todos pasaron."""
	cual = _mayuscula(_cual(clase, periodo_))
	if not motivos:
		return f"DTE-PANEL-04: {cual} terminó sin diferencias."
	donde = "en la copia externa" if clase == PRUEBA_DEL_RESPALDO else "en el servidor"
	faltan, cambiaron = motivos.count(FALTA), motivos.count(NO_COINCIDE)
	partes = []
	if faltan:
		partes.append(f"{cantidad(faltan, 'archivo')} no {'está' if faltan == 1 else 'están'} {donde}")
	if cambiaron:
		cuantos = f"{cambiaron:,}" if partes else cantidad(cambiaron, "archivo")
		partes.append(f"{cuantos} no {'coincide' if cambiaron == 1 else 'coinciden'} con la bitácora")
	return f"DTE-PANEL-04: {cual} terminó con {cantidad(len(motivos), 'diferencia')}: {' y '.join(partes)}."


def msg_interrumpida(clase, periodo_, motivo):
	return f"{_mayuscula(_cual(clase, periodo_))} se interrumpió. {motivo}"


def error_de_espacio(necesarios, libres):
	"""DTE-PANEL-05, o None si caben. En bytes."""
	if necesarios < libres:
		return None
	return (
		f"DTE-PANEL-05: No hay espacio en el servidor para preparar la descarga: hacen falta unos {math.ceil(necesarios / MEGA):,} "
		"MB. Elige un período más corto o pide al técnico que libere espacio."
	)


def msg_alterado(archivo, periodo_):
	return (
		f"DTE-ARCH-03: El archivo {archivo} de {_cual(ARCHIVOS_DEL_MES, periodo_)} cambió después de guardarse y no se entrega. "
		"Prepara la descarga otra vez."
	)
