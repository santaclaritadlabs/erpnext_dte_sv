"""Documentos relacionados de una factura o de una nota de remisión (ESP-013): la factura relaciona las notas de sus entregas,
y la nota, las facturas de la entrega. Aquí se arma la sección y se decide cuántos caben, de qué tipo y hasta cuándo."""

import datetime
from typing import NamedTuple

from erpnext_dte_sv.reglas import plazos
from erpnext_dte_sv.reglas.configuracion import NOMBRES, REMISION, VENTAS, en_corto
from erpnext_dte_sv.reglas.estados import DESCARTADO, INVALIDADO, RECHAZADO

GENERACION_ELECTRONICA = 2  # CAT-007
MAXIMO = 50  # maxItems de documentoRelacionado
# La factura se genera en el mes de la nota o dentro de los tres días hábiles siguientes (Código Tributario, arts. 109 y 10).
DIAS_PARA_FACTURAR = 3
AVISO_ANTES = 2
SIN_SELLO, FUERA_DE_PLAZO, SIN_FACTURA = "DTE-NRE-08", "DTE-NRE-03", "DTE-NRE-06"
ESPERAS = {
	REMISION: "Esperando el sello de la nota de remisión",
	**dict.fromkeys(VENTAS, "Esperando el sello de la factura"),
}


class Relacionado(NamedTuple):
	tipo: str
	codigo: str
	fecha: datetime.date


def seccion(por_linea):
	"""documentoRelacionado: cada documento una vez, en el orden de las líneas; None sin ninguno. por_linea: el Relacionado de
	cada línea, o None."""
	return [
		{
			"tipoDocumento": d.tipo,
			"tipoGeneracion": GENERACION_ELECTRONICA,
			"numeroDocumento": d.codigo,
			"fechaEmision": str(d.fecha),
		}
		for d in dict.fromkeys(filter(None, por_linea))
	] or None


def citar(cuerpo, por_linea):
	"""Cada línea del cuerpo lleva el código de su documento (Anexo IV, campo 80, regla 2). Los cargos sin impuesto, que van después de
	las líneas, no salen de un documento."""
	if por_linea:
		lineas = (c for c in cuerpo if not c.get("noGravado"))
		for item, d in zip(lineas, por_linea, strict=True):
			item["numeroDocumento"] = d and d.codigo


def por_sellar(documento):
	"""{código: tipo} de los relacionados cuyo sello hay que esperar (NCT 9.2): las notas de una factura y las facturas de una
	nota. Lo que ajusta una nota de crédito o un retorno lo espera su propia regla."""
	es_remision = documento["identificacion"].get("tipoDte") == REMISION
	return {
		d["numeroDocumento"]: d["tipoDocumento"]
		for d in documento.get("documentoRelacionado") or []
		if es_remision or d["tipoDocumento"] == REMISION
	}


def vigente(estado):
	"""Si un DTE en ese estado se relaciona. estado: None si el documento no tiene DTE."""
	return estado not in (None, INVALIDADO, DESCARTADO)


# --- Revisiones al validar (mensajes DTE-NRE) ---


def error_rechazado(doctype, nombre, estado):
	return msg_sin_sello(doctype, nombre, estado) if estado == RECHAZADO else None


def msg_sin_sello(doctype, nombre, estado):
	"""DTE-NRE-08: el DTE relacionado no va a tener sello. doctype y nombre: los de su documento."""
	corto = en_corto(doctype)
	return (
		f"{SIN_SELLO}: El DTE de la {corto} {nombre} quedó {estado}, y este documento lo relaciona. Corrige primero esa "
		f"{corto} y crea este documento de nuevo desde ella; si ya está validado, cancélalo antes."
	)


def error_de_la_factura(por_linea, *, cobra_liquidacion):
	"""DTE-NRE-02. por_linea: la nota de cada línea, o None."""
	notas = set(filter(None, por_linea))
	if len(notas) > MAXIMO:
		return (
			f"DTE-NRE-02: Esta factura junta {len(notas)} entregas con nota de remisión, y el MH acepta {MAXIMO} como máximo. "
			"Parte la factura en dos."
		)
	if notas and cobra_liquidacion:
		return (
			"DTE-NRE-02: El MH no acepta en una misma factura notas de remisión y un comprobante de liquidación. Cobra la "
			"liquidación en otra factura."
		)
	return None


def error_de_la_entrega(por_linea):
	"""DTE-NRE-04. por_linea: la factura de cada línea, o None."""
	tipos = sorted({d.tipo for d in filter(None, por_linea)})
	if len(tipos) < 2:
		return None
	return (
		f"DTE-NRE-04: Esta entrega junta líneas de facturas de tipos distintos: {', '.join(NOMBRES[t] for t in tipos)}. El MH "
		"solo acepta un tipo por nota de remisión. Haz una entrega por tipo de factura."
	)


# --- El plazo para facturar una entrega ---


def limite(fecha, asuetos):
	"""El último día para relacionar una nota de esa fecha: el tercer día hábil del mes siguiente. asuetos: la lista o None."""
	return plazos.limite(fecha, asuetos, DIAS_PARA_FACTURAR)[0]


def mes_por_facturar(hoy, asuetos):
	"""El último día del mes pasado si hoy se avisa de sus entregas sin factura, dos días hábiles antes del límite; si no, None."""
	mes = hoy.replace(day=1) - datetime.timedelta(days=1)
	return mes if hoy == plazos.limite(mes, asuetos, DIAS_PARA_FACTURAR - AVISO_ANTES)[0] else None


def aviso_fuera_de_plazo(entregas, hoy, asuetos):
	"""DTE-NRE-03, o None. entregas: {nombre: fecha de su nota}."""
	vencidas = {nombre: ultimo for nombre, f in entregas.items() if (ultimo := limite(f, asuetos)) < hoy}
	if not vencidas:
		return None
	lista = ", ".join(f"{nombre} (hasta el {ultimo:%d/%m/%Y})" for nombre, ultimo in vencidas.items())
	return (
		f"{FUERA_DE_PLAZO}: Venció el plazo para facturar {lista}. La factura se puede emitir y el MH la sella con la "
		"observación «FECHA FUERA DE PLAZO PERMITIDO», pero puede haber multa (Código Tributario, art. 262-A)."
	)


def aviso_sin_nota(sin_nota, *, alguna_con_nota):
	"""Las entregas de la factura que no tienen una nota vigente, o None. Solo advierte."""
	if not sin_nota:
		return None
	if not alguna_con_nota and len(sin_nota) == 1:
		return "Esta entrega no tiene una nota de remisión vigente. La factura saldrá sin relacionar ninguna."
	return (
		f"Estas entregas no tienen una nota de remisión vigente: {', '.join(sin_nota)}. Sus líneas saldrán sin relacionar "
		"ninguna."
	)


def msg_sin_factura(entregas, fecha, asuetos):
	"""DTE-NRE-06. entregas: los nombres de las de ese mes que valida una persona y no tienen factura."""
	return (
		f"{SIN_FACTURA}: Estas entregas de {plazos.periodo(fecha)} tienen nota de remisión y todavía no están facturadas por "
		f"completo: {', '.join(entregas)}. Factúralas a más tardar el {limite(fecha, asuetos):%d/%m/%Y}."
	)
