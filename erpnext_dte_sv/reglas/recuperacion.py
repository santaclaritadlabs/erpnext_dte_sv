"""Cuándo un documento de ERPNext se une a un DTE recuperado (ESP-022): los dos dicen lo mismo."""

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import montos, nre
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	DONACION,
	DONACION_RECIBIDA,
	ENTREGA,
	LIQUIDACION,
	LIQUIDACION_A_MANDANTE,
	NOMBRES,
	NOTA_CREDITO,
	NOTA_DEBITO,
	REMISION,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
	TRANSFERENCIA,
	VENTAS,
)
from erpnext_dte_sv.reglas.formatos import solo_digitos

NUM_03 = "DTE-NUM-03"
# Los campos del documento que escribe el conector al unirlo.
DEL_DTE = ("dte", "dte_codigo_generacion", "dte_estado", "dte_situacion", "dte_numero_control")
# Qué documento se registra otra vez para cada tipo de DTE: su DocType (None si lo dice el que ajusta), cómo se nombra y su botón.
REGISTRO = {
	**dict.fromkeys(VENTAS, ("Sales Invoice", "su factura", "Registrar venta")),
	**dict.fromkeys((SUJETO_EXCLUIDO, RETENCION), ("Purchase Invoice", "su compra", "Registrar compra")),
	REMISION: (ENTREGA, "su entrega", "Registrar entrega"),
	LIQUIDACION: (LIQUIDACION_A_MANDANTE, "su liquidación", "Registrar liquidación"),
	DONACION: (DONACION_RECIBIDA, "su donación", "Registrar donación"),
	**dict.fromkeys((NOTA_CREDITO, RETORNO), (None, "su devolución", "Registrar devolución")),
	NOTA_DEBITO: (None, "su nota de débito", "Registrar nota de débito"),
}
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


def por_registrar(dtes):
	"""Los DTE recuperados que piden un documento. dtes: tipo_dte, fecha_emision, receptor y documento, su JSON leído. Una compra a un no
	inscrito da dos DTE: el de retención se une con ella al registrarla por el otro, y en su devolución pasa lo mismo."""
	principales = {_operacion(d) for d in dtes if d["tipo_dte"] in (SUJETO_EXCLUIDO, RETORNO)}
	return [d for d in dtes if not (_de_retencion(d) and _operacion(d) in principales)]


def _operacion(d):
	return d["tipo_dte"] in AJUSTES, d["fecha_emision"], d["receptor"]


def _de_retencion(d):
	return d["tipo_dte"] == RETENCION or (
		d["tipo_dte"] == NOTA_CREDITO and rd.ajusta_retencion(d["documento"])
	)


def doctype_que_registra(documento):
	"""Una nota de remisión sale de una entrega o de una transferencia, según a qué título van los bienes."""
	doctype = REGISTRO[rd.tipo(documento)][0]
	if doctype == ENTREGA and documento["receptor"]["bienTitulo"] not in nre.DE_LA_ENTREGA:
		return TRANSFERENCIA
	return doctype


def del_receptor(documento):
	"""El número de documento del cliente o del proveedor, solo dígitos; vacío si el DTE no lo trae."""
	receptor = rd.receptor_de(documento)
	return solo_digitos(receptor.get("numDocumento") or receptor.get("nit"))


def lo_que_dice(documento, fecha):
	"""[(campo, valor)] de lo que se compara. documento: el JSON de un DTE, con los números como Decimal."""
	tipo = rd.tipo(documento)
	filas = [
		("el tipo de DTE", NOMBRES[tipo]),
		(CLIENTE, del_receptor(documento)),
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


def msg_falta_la_factura(numero):
	return f"{NUM_03}: El DTE recuperado {numero} ajusta otra factura que no está en ERPNext. Registra primero esa factura."
