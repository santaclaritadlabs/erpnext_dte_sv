"""Ventas de caja y su cierre (ESP-007 y ESP-009): qué ventas esperan al MH al cerrar y cómo se corrige, en un turno
abierto, una venta de una caja ya cerrada que el MH no aceptó."""

from erpnext_dte_sv.reglas import factura
from erpnext_dte_sv.reglas.documento import dentro_de_tolerancia
from erpnext_dte_sv.reglas.estados import CONTINGENCIA, PENDIENTE, PROCESADO, RECHAZADO, TRANSMITIENDO
from erpnext_dte_sv.reglas.invalidacion import lleva_reemplazo
from erpnext_dte_sv.reglas.plazos import mes
from erpnext_dte_sv.reglas.respuesta import conserva_codigo

VENTAS_EN_SEGUNDO_PLANO = 10  # de ERPNext, en consolidate_pos_invoices
BOTON = "Corregir venta de caja cerrada"
NO_SE_PUEDE_CORREGIR = (
	f"Esta venta ya no se puede corregir con «{BOTON}»: la corrigió otra persona, cambió el estado de su DTE o no "
	"tienes permiso. Recarga la página para ver cómo quedó."
)
TURNO_CERRADO = (
	"Esa caja ya no tiene el turno abierto: la cerraron mientras corregías la venta. No se registró nada. Repite la "
	"corrección en otro turno abierto."
)
CON_DEVOLUCION = (
	f"El MH no aceptó esta venta y «{BOTON}» no aplica: la venta ya tiene una devolución, y la corrección devuelve la "
	"venta entera. Registra a mano la devolución de lo que falta y una venta nueva con los datos correctos."
)


def _cerrada_y_no_aceptada(c):
	efecto = factura.en_el_cierre_de_caja(c["estado"], c["motivo_espera"])
	return efecto == factura.BLOQUEA_EL_CIERRE and c["en_cierre"]


def puede_corregir(c):
	"""Si «Corregir venta de caja cerrada» aplica. c: estado y motivo_espera del DTE, en_cierre (la venta está en un cierre
	validado o consolidada), devuelta (ya tiene una devolución), es_encargado (cancela ventas y abre la caja), turnos
	abiertos hoy en la empresa y mismo_modo (el sitio todavía guarda las ventas de caja en ese documento)."""
	return bool(
		_cerrada_y_no_aceptada(c)
		and not c["devuelta"]
		and c["es_encargado"]
		and c["turnos"]
		and c["mismo_modo"]
	)


def por_que_no(c):
	"""Por qué no aparece el botón cuando lo único que lo impide es una devolución; si no, None. c: como en
	puede_corregir."""
	return CON_DEVOLUCION if c["devuelta"] and puede_corregir({**c, "devuelta": False}) else None


def devolucion_sin_dte(c):
	"""Si la devolución que una persona registra de la venta solo la deshace en ERPNext: el MH no la aceptó, su caja cerró y
	el botón no puede corregirla, ni ahora ni en otro turno. Si el botón puede, o la caja sigue abierta, no: la venta se
	corrige de la forma normal. c: como en puede_corregir."""
	return bool(_cerrada_y_no_aceptada(c) and (c["devuelta"] or not c["mismo_modo"]))


def msg_devolucion_sin_dte(venta):
	return (
		f"Esta devolución no se envía al MH, porque el MH no aceptó la venta {venta}. Falta registrar la venta con los datos "
		"correctos, que llevará un DTE nuevo. Si es de un artículo con lote o serie, regístrala después de cerrar esta caja."
	)


def conserva_dte(rechazado, emision, ahora):
	"""Si la venta corregida lleva el mismo DTE, con su código, número y fecha (NCT 10): rechazado, dentro de «Corregir
	hasta» y con una fecha de emisión que el MH todavía acepta. rechazado: como en respuesta.conserva_codigo, y estado."""
	return (
		rechazado["estado"] == RECHAZADO
		and conserva_codigo(rechazado, rechazado, ahora)
		and dentro_de_tolerancia(emision, ahora)
	)


def corregida_por(venta):
	return f"Corregida por {venta}"


def error_total(antes, despues):
	"""La devolución y la venta corregida se compensan: la gaveta no puede cambiar."""
	if antes == despues:
		return None
	return (
		f"Con ese cambio la venta pasaría de ${antes:,.2f} a ${despues:,.2f} y la caja no cuadraría. Esta corrección solo "
		"cambia datos de la venta, no su total."
	)


def msg_no_aceptada(venta, *, rechazada):
	"""El aviso en la pantalla de caja. rechazada: por el MH; si no, el DTE salió de la tolerancia de fecha."""
	return f"{_que_paso(venta, rechazada=rechazada)} Avisa a tu encargado para que la corrija."


def msg_al_encargado(venta, *, rechazada):
	"""El mismo aviso, para los encargados del establecimiento."""
	return (
		f"{_que_paso(venta, rechazada=rechazada)} Es de una caja ya cerrada: con un turno abierto, abre la venta y pulsa "
		f"«{BOTON}»."
	)


def _que_paso(venta, *, rechazada):
	return (
		f"El MH rechazó la venta {venta}."
		if rechazada
		else f"La venta {venta} ya no se puede enviar al MH con su fecha."
	)


def msg_esperan(cantidad, total, enlaces):
	"""Aviso del cierre: ventas que cuentan en él y todavía no tienen la respuesta del MH."""
	cuantas = "1 factura" if cantidad == 1 else f"{cantidad} facturas"
	verbo = "espera" if cantidad == 1 else "esperan"
	return (
		f"{cuantas} por ${total:,.2f} {verbo} la confirmación del MH: {enlaces}. El cierre las cuenta. Si el MH no acepta "
		f"alguna después, el cierre no se rehace: se corrige en un turno abierto con «{BOTON}»."
	)


def fecha_del_dte(fecha, hoy, *, reemplazo_de_caja):
	"""La de la factura. El reemplazo de una venta de caja lleva la fecha del turno de esa venta, que pudo abrir ayer, para
	entrar en su cierre; su DTE se genera hoy."""
	return hoy if reemplazo_de_caja else fecha


def msg_caja_07(venta, fecha_venta, fecha_dte):
	"""None si el DTE nuevo quedó en el mismo mes que la venta."""
	if (fecha_venta.year, fecha_venta.month) == (fecha_dte.year, fecha_dte.month):
		return None
	mes_de_la_venta = mes(fecha_venta)
	return (
		f"DTE-CAJA-07: La venta {venta} es de {mes_de_la_venta} y su DTE nuevo es de {mes(fecha_dte)}. Según la Ley del "
		f"IVA, art. 8, el IVA se causó en {mes_de_la_venta}: inclúyala en el F07 de {mes_de_la_venta}."
	)


def fuera_del_cierre(v):
	"""Si el cierre deja fuera una venta que se está reemplazando: su dinero ya lo cuenta el reemplazo. v: evento (estado de
	su invalidación), tipo_dte, motivo, reemplazo_validado y estado_reemplazo (de su DTE). El reemplazo está en el mismo cierre. Con
	el evento Procesado, falta solo que ERPNext la cancele; con el evento Rechazado, que se corrija y se envíe de nuevo."""
	return bool(
		v["evento"] in (PENDIENTE, TRANSMITIENDO, RECHAZADO, PROCESADO)
		and lleva_reemplazo(v["tipo_dte"], v["motivo"])
		and v["reemplazo_validado"]
		and v["estado_reemplazo"] in (PROCESADO, TRANSMITIENDO, CONTINGENCIA)
	)


def msg_fuera_del_cierre(venta, total, reemplazo):
	return (
		f"Fuera de este cierre: {venta}, ${total:,.2f}, reemplazada por {reemplazo}; se cancela cuando el MH confirme su "
		"invalidación."
	)


def msg_reemplazo_fuera_del_cierre(venta, total, corregida):
	return (
		f"Fuera de este cierre: {venta}, ${total:,.2f}, reemplaza a {corregida}, que se consolidó al corregirla; se "
		"consolida cuando el MH confirme la invalidación."
	)


def msg_correccion_fuera_del_cierre(venta, devolucion, corregida):
	"""devolucion y corregida: nombre y total de cada documento."""
	return (
		f"Corrección de {venta}: devolución {devolucion[0]} por -${abs(devolucion[1]):,.2f} y venta {corregida[0]} por "
		f"${corregida[1]:,.2f}, consolidadas al corregir."
	)


def msg_sobra_en_el_cierre(ventas):
	return (
		f"Este cierre cuenta dos veces una venta: la original ({', '.join(ventas)}) y su factura de reemplazo. Crea el "
		"cierre de nuevo."
	)


def error_cierre_grande(cierre, ventas):
	"""Desde VENTAS_EN_SEGUNDO_PLANO ventas de «POS Invoice», ERPNext deshace el cierre en otro trabajo: no cabe en la
	misma transacción que la cancelación."""
	if ventas < VENTAS_EN_SEGUNDO_PLANO:
		return None
	return (
		f"El cierre {cierre} tiene {ventas} ventas y ERPNext lo deshace en segundo plano. Cancélalo; cuando termine, se "
		"cancela esta factura, y después crea de nuevo el cierre con la fecha del anterior."
	)


def msg_turno_del_reemplazo(venta):
	return (
		f"La venta {venta} es de una caja que ya cerró: su reemplazo tenía que entrar en ese mismo cierre. Para reemplazarla, "
		"primero cancela el cierre de esa caja."
	)


CAJA_08 = "DTE-CAJA-08: La caja tuvo una corrección mientras se cerraba. Crea el cierre de nuevo."
