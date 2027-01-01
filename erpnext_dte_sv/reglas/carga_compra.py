"""Una compra de la carga frente al DTE de su proveedor (ESP-026). Reglas puras."""

from decimal import Decimal
from typing import NamedTuple

from erpnext_dte_sv.reglas import cre, documento
from erpnext_dte_sv.reglas.configuracion import FACTURA, NOTA_CREDITO
from erpnext_dte_sv.reglas.documento import CERO, TRIBUTO_IVA
from erpnext_dte_sv.reglas.formatos import solo_digitos


def msg_no_coincide(que, compra, dte):
	return f"DTE-CARGA-10: {que} no coincide: la compra dice {compra} y el DTE {dte}."


def msg_dte_sin_usar(codigo, estado):
	"""estado: el del documento recibido, o None si nadie lo subió."""
	if not estado:
		return (
			f"DTE-CARGA-11: El DTE {codigo} no está en «Documentos recibidos». Sube primero su archivo JSON."
		)
	return f"DTE-CARGA-11: El DTE {codigo} está «{estado}», y solo se carga uno con sello y vigente."


class Montos(NamedTuple):
	"""Sin signo. exento: lo exento y lo no sujeto, que una compra de ERPNext no distingue."""

	iva: Decimal
	gravado: Decimal
	exento: Decimal


MONTOS = ("El crédito fiscal", "Lo gravado", "Lo exento y no sujeto")


def monto(seccion, *campos):
	return sum((Decimal(str(seccion.get(campo) or 0)) for campo in campos), CERO)


def montos_del_dte(tipo_dte, resumen):
	"""Los Montos del DTE, o None en una factura: su IVA va dentro del precio y no da crédito fiscal."""
	if tipo_dte == FACTURA:
		return None
	iva = sum(
		(monto(t, "valor") for t in resumen.get("tributos") or [] if t.get("codigo") == TRIBUTO_IVA), CERO
	)
	return Montos(
		iva,
		monto(resumen, "totalGravada") - monto(resumen, "descuGravada"),
		monto(resumen, "totalExenta", "totalNoSuj") - monto(resumen, "descuExenta", "descuNoSuj"),
	)


def _mismo_tipo(compra, tipo_dte):
	if compra["devolucion"] or tipo_dte == NOTA_CREDITO:
		return compra["devolucion"] and tipo_dte == NOTA_CREDITO
	return cre.TIPOS.get(compra["documento"]) == (tipo_dte if tipo_dte in cre.TIPOS.values() else None)


def comparar(recibido, resumen, compra):
	"""(errores, avisos) de una compra frente al DTE de su proveedor. recibido: tipo_dte, tipo, emisor_nit, fecha_emision y total de su
	Documento Recibido; resumen: el de su JSON. compra: documento (el del proveedor), devolucion, nit, fecha, totales (los que puede traer
	su DTE), retenido, otros_impuestos (los montos que no son IVA) y montos."""
	errores, avisos = [], []
	suyo = "devolución" if compra["devolucion"] else compra["documento"] or "ninguno"
	if not _mismo_tipo(compra, recibido["tipo_dte"]):
		errores.append(msg_no_coincide("El tipo de documento", suyo, recibido["tipo"]))
	if (nit := solo_digitos(compra["nit"])) != recibido["emisor_nit"]:
		errores.append(msg_no_coincide("El NIT del proveedor", nit or "ninguno", recibido["emisor_nit"]))
	if compra["fecha"] != recibido["fecha_emision"]:
		fecha = documento.fecha_sv(compra["fecha"]) if compra["fecha"] else "ninguna"
		errores.append(
			msg_no_coincide("La fecha del documento", fecha, documento.fecha_sv(recibido["fecha_emision"]))
		)

	def igualar(destino, que, suyo, del_dte):
		if documento.r(suyo) != documento.r(del_dte):
			destino.append(msg_no_coincide(que, f"${documento.miles(suyo)}", f"${documento.miles(del_dte)}"))

	total = documento.r(str(recibido["total"]))
	aceptados = {documento.r(t) for t in compra["totales"]}
	igualar(errores, "El total", total if total in aceptados else compra["totales"][0], total)
	if retenido := monto(resumen, "ivaRete1"):
		igualar(errores, "El IVA retenido", compra["retenido"], retenido)
	if percibido := monto(resumen, "ivaPerci1"):
		esta = documento.r(percibido) in map(documento.r, compra["otros_impuestos"])
		igualar(errores, "El IVA percibido", percibido if esta else CERO, percibido)
	if montos := montos_del_dte(recibido["tipo_dte"], resumen):
		for que, suyo, del_dte in zip(MONTOS, compra["montos"], montos, strict=True):
			igualar(avisos, que, suyo, del_dte)
	return errores, avisos
