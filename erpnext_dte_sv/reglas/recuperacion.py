"""Cuándo un documento de ERPNext se une a un DTE recuperado (ESP-022): los dos dicen lo mismo."""

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import montos
from erpnext_dte_sv.reglas.configuracion import AJUSTES, NOMBRES
from erpnext_dte_sv.reglas.formatos import solo_digitos

NUM_03 = "DTE-NUM-03"
# Los campos del documento que escribe el conector al unirlo.
DEL_DTE = ("dte", "dte_codigo_generacion", "dte_estado", "dte_situacion", "dte_numero_control")
CLIENTE = "el documento del cliente o proveedor"
# Cómo se nombra cada monto del registro DTE en el mensaje.
MONTOS = {
	"monto_gravado": "lo gravado",
	"monto_exento": "lo exento",
	"monto_no_sujeto": "lo no sujeto",
	"monto_exportacion": "lo exportado",
	"monto_otro": "el valor",
	"monto_iva": "el IVA",
	"monto_turismo": "el turismo",
	"monto_cargos": "la propina y otros cargos",
	"monto_iva_percibido": "el IVA percibido",
	"monto_iva_retenido": "el IVA retenido",
	"monto_renta_retenida": "la renta retenida",
}


def lo_que_dice(documento, fecha):
	"""[(campo, valor)] de lo que se compara. documento: el JSON de un DTE, con los números como Decimal."""
	tipo, receptor = rd.tipo(documento), rd.receptor_de(documento)
	filas = [
		("el tipo de DTE", NOMBRES[tipo]),
		(CLIENTE, solo_digitos(receptor.get("numDocumento") or receptor.get("nit"))),
		("la fecha", f"{fecha:%d/%m/%Y}"),
		("el total", _dinero(rd.total(documento["resumen"]))),
		*((MONTOS[campo], _dinero(valor)) for campo, valor in montos.del_documento(documento).items()),
	]
	if tipo in AJUSTES:
		filas.append(("el DTE que ajusta", _relacionados(documento)))
	return filas


def _dinero(valor):
	return f"${valor:,.2f}"


def _relacionados(documento):
	codigos = (
		d.get("codigoGeneracion") or d.get("numeroDocumento") for d in documento["documentoRelacionado"]
	)
	return ", ".join(sorted(codigos))


def error_distinto(numero, propio, recuperado):
	"""DTE-NUM-03 con la primera diferencia, o None. propio y recuperado: lo_que_dice de cada uno. El cliente no se compara si el DTE no
	trae su documento."""
	dte = dict(recuperado)
	for campo, valor in propio:
		if valor != dte.get(campo) and not (campo == CLIENTE and not dte[campo]):
			return (
				f"{NUM_03}: La factura no coincide con el DTE recuperado {numero}: {campo} dice {valor or 'vacío'} y el DTE dice "
				f"{dte.get(campo, 'vacío')}."
			)
	return None


def error_no_sale_de_aqui(numero, tipo):
	return f"{NUM_03}: El DTE recuperado {numero} es de tipo «{NOMBRES[tipo]}» y no puede salir de este documento."


def error_no_disponible(numero, estado, *, sirve, ocupado_por):
	"""sirve: si está sellado y es de la empresa y el ambiente del documento. ocupado_por: el documento validado que ya lo lleva."""
	if not sirve:
		return f"{NUM_03}: El DTE {numero} no se puede unir: está {estado} o es de otra empresa o ambiente."
	if ocupado_por:
		return f"{NUM_03}: El DTE recuperado {numero} ya está unido a {ocupado_por}."
	return None


def msg_falta_el_segundo(tipo):
	"""Una compra, o su devolución, que da dos DTE."""
	return (
		f"{NUM_03}: Este documento lleva además otro DTE, de tipo «{NOMBRES[tipo]}», y no hay uno recuperado que coincida. Recupera "
		"primero ese DTE."
	)


MSG_SOLO_RECUPERADOS = f"{NUM_03}: Solo se suelta el DTE de un documento que tiene «DTE recuperado»."
