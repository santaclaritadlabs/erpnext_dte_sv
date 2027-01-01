"""«Conciliación» (ESP-017): en qué situación está cada DTE que un documento de ERPNext debe llevar, y por qué los demás no llevan
uno."""

import datetime
from typing import NamedTuple

from erpnext_dte_sv.reglas import estados, factura
from erpnext_dte_sv.reglas.configuracion import (
	CONTRAPARTE,
	PRODUCCION,
	PRUEBAS,
	TRANSFERENCIA,
	en_corto,
)


class Situacion(NamedTuple):
	texto: str
	color: str
	cifra: str | None = None  # en cuál de las cifras cuenta; None si en ninguna
	abre: str | None = None  # qué abre su botón; None si no pide nada


CON_SELLO, EN_CAMINO, RECHAZADOS = "Con sello", "En camino", "Rechazados"
NO_EXISTEN, NO_COINCIDEN = "No existen", "No coinciden"
ESPERADOS = (CON_SELLO, EN_CAMINO, RECHAZADOS, NO_EXISTEN)  # suman los DTE esperados
FALTAN_RECIBIDOS = "Falta el documento recibido"
APARTE = (NO_COINCIDEN, FALTAN_RECIBIDOS)  # cada una con su número, fuera de esa suma
SALDOS_INICIALES = "Saldos iniciales, sin DTE"
DOCUMENTO, DTE = "documento", "dte"
SUBIR, SUBIR_PDF, AGREGAR_PDF = "Subir documento", "Subir PDF", "Agregar PDF"

SELLADO = Situacion("Con sello", estados.VERDE, CON_SELLO)
CAMINO = Situacion("En camino", estados.AZUL, EN_CAMINO)
RECHAZO = Situacion("Rechazado", estados.ROJO, RECHAZADOS, DOCUMENTO)
FALTA = Situacion("Falta el DTE", estados.ROJO, NO_EXISTEN, DOCUMENTO)
DTE_VIGENTE = Situacion("No coinciden", estados.NARANJA, NO_COINCIDEN, DTE)
DTE_INVALIDADO = Situacion("No coinciden", estados.NARANJA, NO_COINCIDEN, DOCUMENTO)
SIN_DOCUMENTO = Situacion("Sin documento", estados.NARANJA, FALTAN_RECIBIDOS, SUBIR)
SIN_CLE = Situacion("Falta el CLE", estados.NARANJA, FALTAN_RECIBIDOS, SUBIR)
SIN_PDF = Situacion("Falta el PDF", estados.NARANJA, FALTAN_RECIBIDOS, SUBIR_PDF)
SIN_PDF_DEL_DTE = Situacion("Falta el PDF", estados.NARANJA, FALTAN_RECIBIDOS, AGREGAR_PDF)
MOTIVO_DEL_RECIBIDO = {
	SIN_DOCUMENTO: "El proveedor no lo ha entregado",
	SIN_CLE: "Venta en consignación sin su comprobante de liquidación",
	SIN_PDF: "Factura del exterior sin su archivo",
	SIN_PDF_DEL_DTE: "Solo está el JSON del proveedor",
}
NO_LLEVA = Situacion("No lleva DTE", estados.GRIS)
# Lo que hay que resolver primero va arriba.
ORDEN = (FALTA, RECHAZO, DTE_VIGENTE, DTE_INVALIDADO, *MOTIVO_DEL_RECIBIDO, CAMINO, NO_LLEVA, SELLADO)

SIN_INTENTO = "Nunca se intentó emitir"
DESACTIVADO = "Emisor desactivado al validar"
SOLO_PRUEBAS = "Emitido solo en Pruebas"
SIN_INVALIDAR = "Documento cancelado"
SIN_CANCELAR = "DTE invalidado"
MOTIVO_DEL_ESTADO = {
	estados.PENDIENTE: "En cola",
	estados.TRANSMITIENDO: "Enviando al MH",
	estados.CONTINGENCIA: "En contingencia",
}
# Cuál de los DTE del mismo tipo vale: una entrega corregida tiene el invalidado y el vigente.
PREFERIDOS = (
	estados.PROCESADO,
	estados.CONTINGENCIA,
	estados.TRANSMITIENDO,
	estados.PENDIENTE,
	estados.RECHAZADO,
	estados.INVALIDADO,
	estados.DESCARTADO,
)

SALDO_INICIAL = "Saldo inicial"
DEL_CIERRE = "Resumen del cierre de caja"
NO_ACEPTADA = "Devuelve una venta que el MH no aceptó"
DEL_REEMPLAZO = "Entrega de un reemplazo"
LIQUIDADA = "Venta en consignación ya liquidada"
SIN_NOTA = "Transferencia sin nota de remisión"
ENTRE_LA_EMPRESA = "Entrega a la misma empresa"
DEL_PROVEEDOR = "El documento es del proveedor"
SIN_ORIGINAL = "Lo que devuelve no tiene DTE"
NO_EMITE = "La empresa no emite ese tipo"


# --- El emisor en cada momento ---


class Cambio(NamedTuple):
	"""Cómo quedó el Emisor DTE desde esa fecha, según la bitácora."""

	desde: datetime.datetime
	activo: bool
	ambiente: str


def historia(lineas):
	"""[Cambio] del más antiguo al más nuevo. lineas: [(fecha, cambios)], en orden, con el {campo: [anterior, nuevo]} de cada cambio
	del Emisor DTE."""
	cambios, activo, ambiente = [], False, PRUEBAS
	for fecha, campos in lineas:
		if "activo" not in campos and "ambiente" not in campos:
			continue
		activo = bool(campos["activo"][1]) if "activo" in campos else activo
		ambiente = campos["ambiente"][1] if "ambiente" in campos else ambiente
		cambios.append(Cambio(fecha, activo, ambiente))
	return cambios


def primera_activacion(cambios):
	return next((c.desde for c in cambios if c.activo), None)


def en_ese_momento(cambios, momento, hoy):
	"""El Cambio que regía. hoy: el del emisor ahora, para uno sin cambios en la bitácora o de antes del primero."""
	return next((c for c in reversed(cambios) if c.desde <= momento), hoy)


# --- La situación ---


def del_tipo(dtes, ambiente):
	"""(Situacion, motivo, DTE) de un documento validado con los DTE que tiene de un tipo. dtes: los registros, con estado,
	ambiente y descripcion_msg."""
	del_ambiente = [d for d in dtes if d["ambiente"] == ambiente]
	if not del_ambiente:
		return FALTA, SOLO_PRUEBAS if ambiente == PRODUCCION else SIN_INTENTO, dtes[0]
	dte = min(del_ambiente, key=lambda d: PREFERIDOS.index(d["estado"]))
	estado = dte["estado"]
	if estado == estados.PROCESADO:
		return SELLADO, None, dte
	if estado in MOTIVO_DEL_ESTADO:
		return CAMINO, MOTIVO_DEL_ESTADO[estado], dte
	if estado == estados.INVALIDADO:
		return DTE_INVALIDADO, SIN_CANCELAR, dte
	return RECHAZO, dte["descripcion_msg"], dte


def del_cancelado(dtes, ambiente):
	"""[(Situacion, motivo, DTE)] de un documento cancelado: solo los DTE que para el MH siguen vigentes."""
	return [
		(DTE_VIGENTE, SIN_INVALIDAR, d)
		for d in dtes
		if d["estado"] == estados.PROCESADO and d["ambiente"] == ambiente
	]


def sin_ninguno(emisor):
	"""(Situacion, motivo, None) de un DTE que el documento debía llevar y no existe. emisor: el Cambio que regía al validarlo."""
	return FALTA, SIN_INTENTO if emisor.activo else DESACTIVADO, None


def por_que_no_lleva(d):
	"""Por qué el conector no emitió nada. d: doctype, es_devolucion, los campos de factura.SIN_DTE, saldo_inicial, liquidada, interna
	y con_tipos (si la empresa emite algún tipo que salga de ese documento)."""
	causas = (
		(d["saldo_inicial"], SALDO_INICIAL),
		(d[factura.CONSOLIDADA], DEL_CIERRE),
		(d[factura.CORRECCION_NO_ACEPTADA], NO_ACEPTADA),
		(d[factura.ENTREGA_DEL_REEMPLAZO], DEL_REEMPLAZO),
		(d["liquidada"], LIQUIDADA),
		(CONTRAPARTE[d["doctype"]] == "supplier", DEL_PROVEEDOR),
		(not d["con_tipos"], NO_EMITE),
		(d["interna"], ENTRE_LA_EMPRESA),
		(d["doctype"] == TRANSFERENCIA, SIN_NOTA),
		(d["es_devolucion"], SIN_ORIGINAL),
	)
	return next((motivo for es, motivo in causas if es), NO_EMITE)


def reemplazada_por(documento):
	return f"Reemplazada por {documento}"


def accion(situacion, doctype):
	"""El texto del botón, o None si no hay nada que hacer."""
	if situacion.abre in (None, SUBIR, SUBIR_PDF, AGREGAR_PDF):
		return situacion.abre
	return "Abrir DTE" if situacion.abre == DTE else f"Abrir {en_corto(doctype)}"


def se_muestra(situacion, *, tambien_sin_dte):
	return situacion != SELLADO and (situacion != NO_LLEVA or tambien_sin_dte)


COLORES = {
	CON_SELLO: estados.VERDE,
	EN_CAMINO: estados.AZUL,
	NO_COINCIDEN: estados.NARANJA,
	FALTAN_RECIBIDOS: estados.NARANJA,
	SALDOS_INICIALES: None,
}


def _cuantos(situaciones):
	return {cifra: sum(s.cifra == cifra for s in situaciones) for cifra in (*ESPERADOS, *APARTE)}


def cifras(situaciones, saldos):
	"""[(etiqueta, cuántos, color)] de arriba. Las cuatro de ESPERADOS siempre suman la primera; las demás solo aparecen si hay."""
	cuantos = _cuantos(situaciones)
	lista = [(cifra, cuantos[cifra]) for cifra in ESPERADOS]
	lista += [par for par in (*((c, cuantos[c]) for c in APARTE), (SALDOS_INICIALES, saldos)) if par[1]]
	return [
		("DTE esperados", sum(cuantos[cifra] for cifra in ESPERADOS), None),
		*((cifra, n, COLORES.get(cifra, estados.ROJO) if n else None) for cifra, n in lista),
	]


def como_va(situaciones):
	"""(texto, color) del paso «Conciliación» en Inicio: lo primero que falta resolver."""
	cuantos = _cuantos(situaciones)
	if faltan := cuantos[NO_EXISTEN] + cuantos[RECHAZADOS]:
		return f"Falta{'n' if faltan > 1 else ''} {faltan} DTE", estados.ROJO
	if cuantos[NO_COINCIDEN]:
		return (
			f"{cuantos[NO_COINCIDEN]} no coincide{'n' if cuantos[NO_COINCIDEN] > 1 else ''}",
			estados.NARANJA,
		)
	if cuantos[EN_CAMINO]:
		return f"{cuantos[EN_CAMINO]} en camino", estados.AZUL
	return "Completa", estados.VERDE


def que_recibido_falta(*, domiciliado, tiene, con_pdf):
	"""La situación de una compra a la que le falta algo de su proveedor, o None. tiene: si ya está su documento; con_pdf: si trae PDF."""
	if tiene:
		return None if con_pdf else SIN_PDF_DEL_DTE
	return SIN_DOCUMENTO if domiciliado else SIN_PDF


def como_van_los_recibidos(situaciones):
	"""(texto, color) del paso «Documentos recibidos» en Inicio."""
	faltan = _cuantos(situaciones)[FALTAN_RECIBIDOS]
	return (
		(f"Falta{'n' if faltan > 1 else ''} {faltan}", estados.NARANJA)
		if faltan
		else ("Completos", estados.VERDE)
	)
