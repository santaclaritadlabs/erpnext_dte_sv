"""A qué DTE recibido pertenece cada PDF de un proveedor (ESP-017), por su nombre y por el código de generación y el número de control que
trae impresos."""

import re
from pathlib import PurePath
from typing import NamedTuple

from erpnext_dte_sv.reglas import documento
from erpnext_dte_sv.reglas.cre import CODIGO_DE_GENERACION
from erpnext_dte_sv.reglas.recibidos import codigo_en

MAX_PAGINAS = 3  # los datos del documento van al inicio
MAX_CONTENIDO = 1024 * 1024  # bytes descomprimidos por página: una con más tardaría minutos en leerse
MAX_SEGUNDOS = 10
GUIONES = re.compile("[\u00ad\u2010-\u2015\u2212]")
NUMERO_DE_CONTROL = re.compile(r"DTE-\d{2}-[A-Z0-9]{8}-\d{15}")

POR_NOMBRE = "El nombre trae su código"
POR_TEXTO = "El PDF trae su código"
POR_IGUAL = "Se llama igual que su JSON"
SE_CONTRADICE = "El código de su nombre no es el del PDF"
SIN_SU_JSON = "Falta el JSON de este DTE"
SIN_CODIGO = "No se encontró su código"
YA_HAY_OTRO = "Otro PDF de la lista es de ese DTE"


class DelPdf(NamedTuple):
	"""Lo que identifica al DTE en el texto de su PDF, en el orden en que aparece."""

	codigos: tuple = ()
	numeros: tuple = ()


def del_texto(texto):
	"""Un PDF puede partir el código en dos renglones o escribirlo con otros guiones."""
	junto = GUIONES.sub("-", re.sub(r"\s", "", texto)).upper()
	return DelPdf(
		tuple(dict.fromkeys(m.group() for m in CODIGO_DE_GENERACION.finditer(junto))),
		tuple(dict.fromkeys(NUMERO_DE_CONTROL.findall(junto))),
	)


def es_de_otro(del_pdf, codigo, numero):
	"""Si el PDF dice ser de otro DTE. El código propio va primero: si va después, puede ser el de la factura que cita una nota, y solo
	cuenta con su número de control. Un PDF que no se puede leer no dice nada."""
	con_su_numero = numero in del_pdf.numeros
	otro_codigo = del_pdf.codigos and codigo != del_pdf.codigos[0]
	otro_numero = del_pdf.numeros and numero and not con_su_numero
	return bool(otro_numero or (otro_codigo and not (con_su_numero and codigo in del_pdf.codigos)))


def msg_de_otro(archivo, del_pdf, codigo):
	suyo = next((c for c in del_pdf.codigos if c != codigo), None) or del_pdf.numeros[0]
	return f"DTE-REC-12: {archivo} dice ser del DTE {suyo}, no del {codigo}. ¿Guardarlo de todos modos?"


def msg_intercambiar(destino):
	return f"El DTE {destino} ya tiene un PDF. ¿Intercambiar los PDF de los dos DTE?"


def proponer(pdfs, dtes):
	"""Para cada PDF, (código de su DTE o None, por qué). pdfs: [(nombre del archivo, DelPdf)]. dtes: [{codigo, numero, archivo}], archivo
	es el nombre de su JSON, o None si ya estaba guardado. Nunca propone el mismo DTE dos veces."""
	por_codigo = {d["codigo"]: d for d in dtes}
	tomados, propuestas = set(), []
	for archivo, del_pdf in pdfs:
		codigo, motivo = _el_suyo(archivo, del_pdf, por_codigo)
		if codigo in tomados:
			codigo, motivo = None, YA_HAY_OTRO
		elif codigo:
			tomados.add(codigo)
		propuestas.append((codigo, motivo))
	return propuestas


def _el_suyo(archivo, del_pdf, dtes):
	def puede(codigo):
		return codigo in dtes and not es_de_otro(del_pdf, codigo, dtes[codigo]["numero"])

	en_el_nombre = codigo_en(archivo)
	if en_el_nombre in dtes:
		return (en_el_nombre, POR_NOMBRE) if puede(en_el_nombre) else (None, SE_CONTRADICE)
	# Una nota cita el código del documento que modifica: el propio va primero.
	if del_pdf.codigos and puede(del_pdf.codigos[0]):
		return del_pdf.codigos[0], POR_TEXTO
	iguales = [c for c, d in dtes.items() if d["archivo"] and _base(d["archivo"]) == _base(archivo)]
	if len(iguales) == 1 and puede(iguales[0]):
		return iguales[0], POR_IGUAL
	return None, SIN_SU_JSON if en_el_nombre or del_pdf.codigos else SIN_CODIGO


def _base(archivo):
	return PurePath(archivo).stem.strip().casefold()


def rotulo(dte):
	"""Cómo se ofrece un DTE para escogerlo."""
	partes = (
		dte["emisor"],
		dte["fecha"],
		f"${documento.miles(str(dte['total']))}",
		dte["numero"] or dte["tipo"],
	)
	return " · ".join(partes)
