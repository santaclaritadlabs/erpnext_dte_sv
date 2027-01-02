"""Carga masiva de lo que se perdió (ESP-026): qué trae cada Excel, cuándo un documento puede entrar y cuándo se puede validar la carga.
Reglas puras."""

import datetime

from erpnext_dte_sv.reglas import documento, estados, plazos

CAMPO = "dte_carga"  # «Carga de recuperación»: en Data Import es la marca; en un documento, el nombre de su Data Import
REVISION = "dte_revision"
DESHACER = "deshacer"  # en la última revisión: por qué no se deshizo lo último que se pidió
IMPORTACION = "Data Import"
# La columna del Excel de compras: R si ya estaba registrada antes del daño, o vacía si es nueva.
CAMPO_RECUPERADA, RECUPERADA, R = "dte_recuperada", "Recuperada", "R"
VENTA, COMPRA, PAGO = "Sales Invoice", "Purchase Invoice", "Payment Entry"
CLIENTE, PROVEEDOR = "Customer", "Supplier"
CLIENTES, PROVEEDORES, COMPRAS, VENTAS = "Clientes", "Proveedores", "Compras", "Ventas"
NOTAS, NOTAS_DE_VENTA, PAGOS = "Notas de proveedores", "Notas y devoluciones de clientes", "Pagos"
# El nombre de la hoja de cada Excel, en el orden en que se cargan, y lo que crea.
HOJAS = {
	CLIENTES: CLIENTE,
	PROVEEDORES: PROVEEDOR,
	COMPRAS: COMPRA,
	VENTAS: VENTA,
	NOTAS_DE_VENTA: VENTA,
	NOTAS: COMPRA,
	PAGOS: PAGO,
}
# Los que entran como borrador y llevan el nombre de su carga.
DOCUMENTOS = (VENTA, COMPRA, PAGO)

# Lo que la persona tiene que corregir o mirar va arriba de la lista.
PRIMERO = (estados.ROJO, estados.NARANJA, estados.GRIS, estados.VERDE)
SIN_COMPARAR = "Lista, sin DTE para comparar"
MARCA = "DTE-CARGA-01: Solo «Subir Excel», en «Por atender», marca un documento como parte de una carga."
NO_SE_BORRA = (
	"DTE-CARGA-03: Esta carga no se puede borrar, porque dice qué documentos se recuperaron con ella."
)
EMITE = "DTE-CARGA-06: Este documento no tiene su DTE recuperado, y validarlo enviaría otro al MH."
CON_RENTA = (
	"DTE-CARGA-07: Tiene renta retenida, y el proveedor ya recibió su constancia. Escribe su número en «Constancia de renta que ya tiene "
	"el proveedor»."
)
SIN_REVISION = (
	"DTE-CARGA-08: La carga tiene errores o cambió después de la última revisión. Pulsa «Revisar» otra vez."
)
CHOQUE = (
	"DTE-CARGA-12: Otra persona guardaba lo mismo en ese momento, por ejemplo una venta nueva. Pulsa «Revisar» otra vez, mejor fuera del "
	"horario de venta."
)
SIN_LA_R = "DTE-CARGA-13: El DTE de esta compra lo emitió la empresa cuando la registró, así que no es nueva. Escribe R en «Recuperada»."
NUEVA_CON_CONSTANCIA = (
	"DTE-CARGA-20: Una compra nueva todavía no tiene constancia de renta. Si ya estaba registrada, escribe R en «Recuperada»; si no, borra "
	"el número de la constancia."
)
NOTA_CON_RENTA = (
	"DTE-CARGA-21: Esta devolución cambia la renta retenida, y el proveedor recibiría otra constancia. Bórrala de la carga y regístrala "
	"aparte, desde su compra."
)
EN_CURSO = "DTE-CARGA-09: Esta carga ya se está revisando o validando."


def msg_valida_la_carga(documento_, carga):
	return f"DTE-CARGA-02: {documento_} entró con la carga {carga} y se valida ahí, con «Validar carga»."


def msg_no_es_de_la_carga(archivo):
	return (
		f"DTE-CARGA-04: {archivo} no es un Excel de «Por atender». Descárgalo ahí y complétalo sin cambiar el nombre de su hoja ni sus "
		"columnas."
	)


def msg_nada_que_cargar(hoja):
	return f"No hay nada que cargar en «{hoja}»."


def msg_repetida(que, otra):
	"""que: «La factura 15 de …» o «Un pago igual»."""
	return f"DTE-CARGA-05: {que} ya está en {otra}."


def msg_sin_referencia(otro):
	return f"Sin referencia, y {otro} es igual: del mismo día y por el mismo monto. Comprueba que sean dos pagos."


def msg_sin_numero(otra):
	return (
		f"Sin número, y {otra} es igual: del mismo día y por el mismo monto. Comprueba que sean dos compras."
	)


def r_de(fecha, dano):
	"""Lo que el Excel trae en «Recuperada»: R si el documento no es posterior al día del daño. dano: None si nadie lo anotó."""
	return R if dano and fecha <= dano else None


def fecha_contable(escrita, del_proveedor, hoy):
	"""La de una compra nueva: la de hoy si nadie cambió la que trae el Excel, que es la del proveedor."""
	return hoy if escrita == del_proveedor else escrita


def msg_fecha_anterior(contable, del_proveedor):
	return f"La fecha contable, {documento.fecha_sv(contable)}, es anterior a la del documento, {documento.fecha_sv(del_proveedor)}."


def msg_sin_r(cuantas, del_dano):
	"""cuantas compras de este Excel quedaron sin R, y cuántas de ellas son del día del daño o de antes."""
	quedaron = "1 compra quedó" if cuantas == 1 else f"{cuantas} compras quedaron"
	son = f"; {del_dano} {'es' if del_dano == 1 else 'son'} del día del daño o de antes" if del_dano else ""
	return f"{quedaron} sin R, fuera de la carga{son}."


def meses(fechas):
	"""[(primer día, último día, «diciembre de 2026»)] de los meses de esas fechas, en orden."""
	primeros = sorted({f.replace(day=1) for f in fechas})
	return [(p, plazos.mes_siguiente(p) - datetime.timedelta(days=1), plazos.periodo(p)) for p in primeros]


# --- Revisar y validar ---


def orden(d):
	"""El orden en que se prueban y se validan los documentos de una carga. d: posting_date, posting_time (None en un pago) y creation."""
	return (d["posting_date"], d.get("posting_time") or datetime.timedelta(), d["creation"])


def resultado(docstatus, revisado, modificado):
	"""(texto, color) de un documento de la carga. revisado: lo que dijo la última revisión, {modificado, error, avisos, comparado}, o None;
	modificado: cuándo cambió el borrador por última vez."""
	if docstatus:
		return ("Validado", estados.VERDE) if docstatus == 1 else ("Cancelado", estados.GRIS)
	if not revisado or revisado["modificado"] != modificado:
		return "Por revisar", estados.GRIS
	if revisado["error"]:
		return revisado["error"], estados.ROJO
	if revisado["avisos"]:
		return " ".join(revisado["avisos"]), estados.NARANJA
	return ("Lista" if revisado["comparado"] else SIN_COMPARAR), estados.VERDE


def se_puede_validar(revision, borradores):
	"""Si la última revisión probó justo los borradores que hay, como están, y sin errores. revision: {nombre: {modificado, error, avisos, comparado}};
	borradores: {nombre: modificado}."""
	return (
		bool(borradores)
		and borradores == {nombre: r["modificado"] for nombre, r in revision.items() if nombre in borradores}
		and not any(revision[nombre]["error"] for nombre in borradores)
	)
