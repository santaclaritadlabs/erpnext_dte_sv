"""«Documentos recibidos» (ESP-017): lee el JSON de un DTE o de un evento de un proveedor, decide si se guarda y a qué se enlaza, y
tiene los textos DTE-REC."""

import base64
import datetime
import json
import re
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from erpnext_dte_sv.reglas import documento, estados
from erpnext_dte_sv.reglas.configuracion import (
	AMBIENTES,
	CREDITO_FISCAL,
	EXPORTACION,
	FACTURA,
	LIQUIDACION,
	NOMBRES,
	NOTA_CREDITO,
	NOTA_DEBITO,
	PRODUCCION,
	PRUEBAS,
	REMISION,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
)
from erpnext_dte_sv.reglas.cre import CODIGO_DE_GENERACION
from erpnext_dte_sv.reglas.descarga import CON_MARCA
from erpnext_dte_sv.reglas.documento import CERO
from erpnext_dte_sv.reglas.formatos import solo_digitos

DOCTYPE = "Documento Recibido"
SERIE = "REC-"
# (lo que no se hace, qué pasa en su lugar), para «Formato del MH»
NO_SE_HACE = (
	(
		"Comprobar que la firma, el sello o la invalidación de un proveedor sean auténticos.",
		"Los datos del archivo tienen que ser los de su copia firmada; el sello se lee del archivo. "
		"«Consultar en el MH» abre la consulta pública con ese DTE.",
	),
	(
		"Leer los datos del PDF de una factura del exterior o de un documento en papel.",
		"Se toman de su factura de compra.",
	),
)

MAX_JSON = 10 * 1024 * 1024  # un DTE con 2,000 líneas y descripciones de 1,000 letras pasa de 5 MB

DTE, EVENTO, DEL_EXTERIOR, EN_PAPEL = "DTE", "Evento", "Factura del exterior", "Documento en papel"
CLASES = (DTE, EVENTO, DEL_EXTERIOR, EN_PAPEL)
SIN_DTE = (DEL_EXTERIOR, EN_PAPEL)  # se guardan con su PDF y los datos de la compra
INVALIDACION = "Evento de Invalidación"

CON_SELLO, SIN_SELLO, INVALIDADO = "Con sello", "Sin sello", estados.INVALIDADO
CON_PDF, COMPRA_CANCELADA = "Con PDF", "Compra cancelada"
COLOR = {
	CON_SELLO: estados.VERDE,
	SIN_SELLO: estados.NARANJA,
	INVALIDADO: estados.GRIS,
	CON_PDF: estados.VERDE,
	COMPRA_CANCELADA: estados.GRIS,
}

COMPRA, RECEPCION, VENTA, ASIENTO = "Purchase Invoice", "Purchase Receipt", "Sales Invoice", "Journal Entry"
CONTABLE_DE_LIQUIDACION = "09"
# A qué se enlaza cada tipo, además de un asiento contable. Lo que entrega un cliente es de una venta.
ENLACE = {
	FACTURA: COMPRA,
	CREDITO_FISCAL: COMPRA,
	NOTA_CREDITO: COMPRA,
	NOTA_DEBITO: COMPRA,
	EXPORTACION: COMPRA,
	REMISION: RECEPCION,
	RETENCION: VENTA,
	LIQUIDACION: VENTA,
}
SIN_NUMERO = "Sin número"
SELLO = re.compile(r"[A-Z0-9]{40}")
JWS = re.compile(r"[\w-]+\.([\w-]+)\.[\w-]+")
MAX_TOTAL = Decimal(10) ** 11


# --- Leer el JSON ---


class Leido(NamedTuple):
	"""Lo que dice el JSON. sello: None si no lo trae. relacionado: el código del DTE que invalida o retorna un evento."""

	clase: str
	tipo_dte: str | None
	tipo: str
	numero: str | None
	codigo: str
	fecha: datetime.date
	hora: str | None
	ambiente: str
	sello: str | None
	emisor: str  # solo los dígitos de su documento
	emisor_nombre: str
	receptores: tuple  # los dígitos con que nombra al receptor: (NIT u otro documento, NRC)
	total: Decimal
	liquidado: tuple  # (valor sin IVA, IVA) de lo que liquidó un consignatario; en cero en los demás
	relacionado: str | None


COPIAS_DISTINTAS = "DTE-REC-10: Los datos de este archivo no coinciden con los que firmó el proveedor. Pídele el JSON original."
SIN_FIRMA = "DTE-REC-11: Este archivo no trae la firma del proveedor. Pídele el JSON completo."


def leer(archivo, contenido):
	"""(Leido, None), o (None, error): DTE-REC-01 si no es un DTE ni un evento de invalidación o de retorno, DTE-REC-11 si no trae
	su copia firmada y DTE-REC-10 si sus datos no son los de esa copia. Los datos salen de la copia firmada; el sello, que el MH pone
	después de la firma, de fuera de ella."""
	try:
		json_ = _abrir(contenido)
		firmado = _firmado(json_)
		leido = _leer(firmado or json_, _sello(json_))
	except _NoEsUnDTE as e:
		return None, f"DTE-REC-01: {archivo} no es un DTE: {e}. Pide al proveedor el archivo JSON del DTE."
	if not firmado:
		return None, SIN_FIRMA
	# Lo que el sistema del proveedor agrega fuera de la firma, como «estado», no cuenta.
	if any(campo not in json_ or json_[campo] != valor for campo, valor in firmado.items()):
		return None, COPIAS_DISTINTAS
	return leido, None


def datos_firmados(contenido):
	"""El JSON que firmó el proveedor, de un archivo que leer() ya aceptó."""
	return _firmado(_abrir(contenido))


class _NoEsUnDTE(Exception):
	pass


def _leer(json_, sello):
	ident, emisor = _seccion(json_, "identificacion"), _seccion(json_, "emisor")
	codigo = _texto(ident.get("codigoGeneracion")).upper()
	if not CODIGO_DE_GENERACION.fullmatch(codigo):
		raise _NoEsUnDTE("le falta el código de generación")
	clase, tipo_dte, tipo, relacionado = _que_es(json_, ident)
	fecha = _fecha(ident.get("fecEmi") or ident.get("fecAnula"))
	if not fecha:
		raise _NoEsUnDTE("le falta la fecha de generación")
	ambiente = next((a for a, codigo_mh in AMBIENTES.items() if codigo_mh == ident.get("ambiente")), None)
	if not ambiente:
		raise _NoEsUnDTE("le falta el ambiente")
	nit = solo_digitos(_texto(emisor.get("nit") or emisor.get("numDocumento")))
	if not nit:
		raise _NoEsUnDTE("le falta el NIT del emisor")
	numero = documento.texto(_texto(ident.get("numeroControl")), 40)
	if clase == DTE and not numero:
		raise _NoEsUnDTE("le falta el número de control")
	receptores = _receptores(json_, clase)
	if clase == DTE and tipo_dte != FACTURA and not any(receptores):
		raise _NoEsUnDTE("le falta el receptor")
	return Leido(
		clase=clase,
		tipo_dte=tipo_dte,
		tipo=tipo,
		numero=numero or None,
		codigo=codigo,
		fecha=fecha,
		hora=_hora(ident.get("horEmi") or ident.get("horAnula")),
		ambiente=ambiente,
		sello=sello,
		emisor=nit,
		emisor_nombre=documento.texto(_texto(emisor.get("nombre")), 250),
		receptores=receptores,
		total=_total(json_),
		liquidado=_liquidado(json_) if tipo_dte == LIQUIDACION else (CERO, CERO),
		relacionado=relacionado,
	)


def _abrir(contenido):
	if len(contenido) > MAX_JSON:
		raise _NoEsUnDTE("es demasiado grande")
	try:
		json_ = _cargar(contenido)
	except ValueError, RecursionError, InvalidOperation:
		raise _NoEsUnDTE("no es un archivo JSON válido") from None
	if not isinstance(json_, dict):
		raise _NoEsUnDTE("le falta el código de generación")
	return json_


def _firmado(json_):
	"""El JSON que va dentro de «firmaElectronica», o None si no la trae o no se puede leer. No comprueba la firma: haría falta el
	certificado del proveedor."""
	jws = JWS.fullmatch(_texto(json_.get("firmaElectronica")))
	if not jws:
		return None
	try:
		firmado = _cargar(base64.urlsafe_b64decode(jws[1] + "=="))
	except ValueError, RecursionError, InvalidOperation:
		return None
	return firmado if isinstance(firmado, dict) else None


def _cargar(contenido):
	return json.loads(contenido.decode(CON_MARCA), parse_float=Decimal, parse_constant=_no_es_un_numero)


def _no_es_un_numero(_):
	raise ValueError


def _texto(valor):
	return "" if valor is None else str(valor).strip()


def _seccion(json_, nombre):
	seccion = json_.get(nombre)
	return seccion if isinstance(seccion, dict) else {}


def _que_es(json_, ident):
	"""(clase, tipo de DTE, cómo se nombra, código del DTE al que se refiere)."""
	if ident.get("tipoEvento") == RETORNO:
		relacionados = json_.get("documentoRelacionado")
		primero = next(iter(relacionados), None) if isinstance(relacionados, list) else None
		return EVENTO, None, NOMBRES[RETORNO], _codigo_de(primero)
	if isinstance(json_.get("motivo"), dict) and "documento" in json_:
		return EVENTO, None, INVALIDACION, _codigo_de(_seccion(json_, "documento"))
	tipo = ident.get("tipoDte")
	if not isinstance(tipo, str) or tipo not in NOMBRES or tipo == RETORNO:
		raise _NoEsUnDTE("le falta el tipo de documento")
	return DTE, tipo, f"{tipo} · {NOMBRES[tipo]}", None


def _codigo_de(relacionado):
	codigo = relacionado.get("codigoGeneracion") if isinstance(relacionado, dict) else None
	codigo = _texto(codigo).upper()
	if not CODIGO_DE_GENERACION.fullmatch(codigo):
		raise _NoEsUnDTE("le falta el código del documento al que se refiere")
	return codigo


def _fecha(texto):
	try:
		return datetime.date.fromisoformat(texto)
	except TypeError, ValueError:
		return None


def _hora(texto):
	try:
		return f"{datetime.time.fromisoformat(texto):%H:%M:%S}"
	except TypeError, ValueError:
		return None


def _sello(json_):
	"""El de «selloRecibido» (Anexo I 4.1), que algunos sistemas escriben con otras mayúsculas o dejan dentro de la respuesta del MH.
	El de «documento» no es de un evento, sino del DTE que invalida. Uno que no tiene la forma del que da el MH no cuenta."""
	partes = [json_, *(v for k, v in json_.items() if isinstance(v, dict) and k != "documento")]
	sellos = (
		str(v).strip().upper() for parte in partes for k, v in parte.items() if k.lower() == "sellorecibido"
	)
	return next((sello for sello in sellos if SELLO.fullmatch(sello)), None)


def _receptores(json_, clase):
	receptor = _seccion(json_, "documento" if clase == EVENTO else "receptor")
	numeros = (receptor.get("nit") or receptor.get("numDocumento"), receptor.get("nrc"))
	return tuple(solo_digitos(_texto(n)) for n in numeros)


def _total(json_):
	"""El total del documento. El documento contable de liquidación lo lleva en su cuerpo; una invalidación no tiene."""
	resumen = _seccion(json_, "resumen")
	campos = ("totalPagar", "totalIvaRetenido", "total", "valorTotal", "montoTotalOperacion")
	valor = next((resumen[c] for c in campos if c in resumen), None)
	if valor is None:
		valor = _seccion(json_, "cuerpoDocumento").get("liquidoApagar")
	return _monto(valor)


def _liquidado(json_):
	cuerpo = json_.get("cuerpoDocumento")
	lineas = [l for l in cuerpo if isinstance(l, dict)] if isinstance(cuerpo, list) else []
	iva = sum(_monto(l.get("ivaItem")) for l in lineas)
	return _monto(_seccion(json_, "resumen").get("subTotalVentas")), _monto(iva)


def _monto(valor):
	"""Un monto del JSON. Lo que no trae vale cero; uno que no se puede leer no se guarda como cero."""
	if valor is None:
		return CERO
	if isinstance(valor, bool) or not isinstance(valor, int | Decimal) or not 0 <= valor < MAX_TOTAL:
		raise _NoEsUnDTE("tiene un monto que no se puede leer")
	return documento.r(valor)


# --- De quién es y si se guarda ---


def es_para(leido, nit, nrc):
	"""Si el receptor es la empresa: por su documento o, si no lo trae, por su NRC. Una factura sin receptor puede ser de cualquiera,
	menos de quien la emitió."""
	numero, registro = leido.receptores
	if leido.emisor == solo_digitos(nit):
		return False
	if numero:
		return numero == solo_digitos(nit)
	return not registro or registro == solo_digitos(nrc)


def es_el_mismo(leido, guardado):
	"""Si el archivo es el del DTE que ya está guardado. guardado: emisor_nit, fecha_emision y total del registro."""
	return (leido.emisor, leido.fecha, leido.total) == (
		guardado["emisor_nit"],
		guardado["fecha_emision"],
		documento.r(str(guardado["total"] or 0)),
	)


def estado_de(sello, *, invalidado=False):
	if invalidado:
		return INVALIDADO
	return CON_SELLO if sello else SIN_SELLO


def error_de_ambiente(del_archivo, de_la_empresa):
	"""DTE-REC-05, o None."""
	if del_archivo == PRUEBAS and de_la_empresa == PRODUCCION:
		return "DTE-REC-05: Este DTE es del ambiente de pruebas del MH y no tiene validez. No se guardó."
	return None


def msg_de_otro(empresa):
	return f"DTE-REC-02: Este DTE no es para {empresa}: el receptor es otro contribuyente."


def msg_ya_esta(fecha):
	return f"DTE-REC-03: Este DTE ya está guardado desde el {documento.fecha_sv(fecha)}."


def msg_otros_datos(leido, guardado):
	"""guardado: emisor_nombre, fecha_emision y total del registro que tiene ese código."""
	antes, ahora = (
		f"{nombre}, {documento.fecha_sv(fecha)}, ${total:,.2f}"
		for nombre, fecha, total in (
			(guardado["emisor_nombre"], guardado["fecha_emision"], guardado["total"] or 0),
			(leido.emisor_nombre, leido.fecha, leido.total),
		)
	)
	return f"DTE-REC-03: Este DTE ya está guardado con otros datos. Guardado: {antes}. Este archivo: {ahora}. ¿Reemplaza al guardado?"


SIN_SU_SELLO = (
	"DTE-REC-04: El archivo no trae el sello de recepción del MH. Se guardó como «Sin sello»; el gasto no es deducible hasta que lo "
	"tenga. Pide al proveedor el archivo con sello y súbelo aquí."
)
EVENTO_DE_OTRO = "DTE-REC-07: Este evento no lo emitió el proveedor del DTE que dice invalidar. No se guardó."


EN_OTRA_EMPRESA = "DTE-REC-03: Este DTE ya está guardado en otra empresa."
PDF_YA_ESTA = "Ese PDF ya está guardado en su documento."


def error_al_reemplazar(leido, guardado):
	"""DTE-REC-03 si el archivo no puede ocupar el lugar del guardado con su código, o None. guardado: tipo, sello y lo que compara
	es_el_mismo."""
	if leido.tipo != guardado["tipo"]:
		return f"DTE-REC-03: Ese código ya está guardado como «{guardado['tipo']}» y este archivo es «{leido.tipo}». No se guardó."
	if guardado["sello"] and not leido.sello and not es_el_mismo(leido, guardado):
		return "DTE-REC-03: Este DTE ya está guardado con sello. Este archivo tiene otros datos y no trae sello. No se guardó."
	return None


def msg_en_otra_empresa(empresa):
	return f"Se guardó en {empresa}, que es quien lo recibe, y no se enlazó a esta compra."


def msg_no_es_de_compra(tipo):
	return f"Se guardó, pero no se enlazó: «{tipo}» no es el documento de una factura de compra."


def msg_ya_tiene(compra):
	return f"La compra {compra} ya tiene su documento o no lo lleva."


def msg_invalidado(persona):
	return f"Leído del archivo que subió {persona}; el conector no lo comprobó."


def es_pdf(contenido):
	"""Por su contenido: la marca puede venir después de algunos bytes."""
	return b"%PDF-" in contenido[:1024]


def msg_no_es_pdf(archivo):
	return f"DTE-REC-08: {archivo} no es un PDF. Sube la factura del proveedor en PDF."


def msg_repetido(que, compra, *, pregunta=True):
	"""que: «PDF» o «DTE»."""
	texto = f"DTE-REC-09: Este {que} ya está en la compra {compra}."
	return f"{texto} ¿También es de esta compra?" if pregunta else texto


def nombre_original(nombre):
	"""El nombre con que llegó un archivo, como se guarda: sin lo que una página leería como HTML."""
	return documento.texto(re.sub("[<>]", "", nombre or ""), 140) or None


def codigo_en(nombre):
	"""El código de generación que lleva el nombre de un archivo, o None."""
	encontrado = CODIGO_DE_GENERACION.search(nombre.upper())
	return encontrado and encontrado.group()


# --- El enlace ---


def se_enlaza_a(clase, tipo_dte):
	"""Los DocType a los que se puede enlazar, el propio primero."""
	if clase in SIN_DTE:
		return (COMPRA,)
	propio = ENLACE.get(tipo_dte)
	return (propio, ASIENTO) if propio else (ASIENTO,)


def lo_entrega(tipo_dte):
	"""«Customer» o «Supplier»."""
	return "Customer" if ENLACE.get(tipo_dte) == VENTA else "Supplier"


def coinciden(recibido, factura):
	"""Si el documento y la factura son de la misma persona y por el mismo total. recibido: emisor_nit y total; factura: nit (vacío si
	la ficha no lo tiene) y totales, los que puede traer su documento."""
	nit = solo_digitos(factura["nit"])
	total = documento.r(str(recibido["total"]))
	return (not nit or nit == recibido["emisor_nit"]) and total in {
		documento.r(str(t)) for t in factura["totales"]
	}


def msg_no_coinciden(recibido, factura, *, pregunta):
	"""DTE-REC-06. factura: de (cómo se llama, «factura de compra»), nombre de la persona y totales, el propio primero."""
	total, suyo = (documento.miles(v) for v in (str(recibido["total"]), str(factura["totales"][0])))
	de_otro = f" de {factura['nombre']}" if factura["nit"] and not _es_de(factura, recibido) else ""
	texto = (
		f"DTE-REC-06: El DTE es de {recibido['emisor_nombre']} por ${total} y la {factura['de']} es{de_otro} "
		f"{'por' if de_otro else 'de'} ${suyo}."
	)
	return f"{texto} ¿Enlazarlos de todos modos?" if pregunta else texto


def _es_de(factura, recibido):
	return solo_digitos(factura["nit"]) == recibido["emisor_nit"]


def el_de_la_compra(recibidos):
	"""Cuál de los documentos enlazados muestra la compra: uno que vale antes que uno invalidado, y un DTE antes que un PDF. recibidos:
	[{name, clase, estado}], del más nuevo al más antiguo."""
	candidatos = [r for r in recibidos if r["clase"] != EVENTO]
	return min(
		candidatos, key=lambda r: (r["estado"] == INVALIDADO, r["clase"] != DTE), default={"name": None}
	)["name"]


# --- El documento del proveedor en la factura de compra ---

ADJUNTAR_DTE, ADJUNTAR_PAPEL, ADJUNTAR_DEL_EXTERIOR = "dte", "papel", "exterior"
AGREGAR_PDF = "agregar_pdf"


def la_emite_la_empresa(excluido, domiciliado, tipo_dte):
	"""Si el DTE de la compra lo emite la empresa, y no el proveedor: la factura de sujeto excluido."""
	return bool(excluido and domiciliado) or tipo_dte == SUJETO_EXCLUIDO


def tiene_pdf(descargables):
	"""descargables: lo que ofrece la lista de un registro, «JSON, PDF»."""
	return bool(descargables) and "PDF" in descargables


def botones(compra):
	"""Lo que ofrece la compra. compra: es_nuestro (la empresa emite su DTE), domiciliado, y clase y con_pdf, los del documento vigente
	que ya tiene."""
	if compra["es_nuestro"]:
		return ()
	if compra["clase"] == DTE:
		return () if compra["con_pdf"] else (AGREGAR_PDF,)
	if not compra["domiciliado"]:
		return () if compra["clase"] else (ADJUNTAR_DEL_EXTERIOR,)
	return (ADJUNTAR_DTE,) if compra["clase"] else (ADJUNTAR_DTE, ADJUNTAR_PAPEL)


def datos_de_la_compra(compra):
	"""Los campos del registro de una factura del exterior o de un documento en papel. compra: bill_no, bill_date, posting_date, total,
	moneda, nombre y nit del proveedor."""
	return {
		"numero": documento.texto(compra["bill_no"], 140) or SIN_NUMERO,
		"fecha_emision": compra["bill_date"] or compra["posting_date"],
		"total": compra["total"],
		"moneda": compra["moneda"],
		"emisor_nombre": compra["nombre"],
		"emisor_nit": solo_digitos(compra["nit"]),
	}
