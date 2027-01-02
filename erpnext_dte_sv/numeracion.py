"""El número de un DTE, y detener una serie que puede repetir los que ya se usaron, como la que deja un respaldo restaurado
(ESP-005, «Numeración atrasada»)."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import ambiente_del_sitio, bitacora, conexion, datos
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import (
	falta_respuesta,
	serie,
	siguiente_numero,
)
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import ambiente as ra
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas.bitacora import NUMERACION_DETENIDA
from erpnext_dte_sv.reglas.estados import CONECTOR

CORRELATIVO = "Correlativo DTE"


def asignar(dte):
	"""El siguiente número para un DTE (empresa, ambiente, establecimiento y fecha_emision). Lanza DTE-NUM-01 si la serie está
	detenida, y DTE-AMBIENTE-06 si falta decir de qué número sigue."""
	fecha = getdate(dte.fecha_emision)
	s = serie(dte.empresa, dte.establecimiento, dte.ambiente, fecha)
	if falta_respuesta(s):
		datos.fallar(ra.msg_sin_respuesta(s.empresa, s.ejercicio), ra.AMBIENTE_06)
	fijar_ambiente(dte.ambiente)
	# Primero el número: bloquea la serie, y nadie la detiene mientras tanto.
	numero = siguiente_numero(dte.empresa, dte.establecimiento, dte.ambiente, fecha)
	if frappe.db.get_value(CORRELATIVO, s.nombre, "detenida", for_update=True):
		datos.fallar(reglas.msg_detenida(s.nombre), reglas.NUM_01)
	return numero


def fijar_ambiente(ambiente):
	"""El primer número de control del sitio fija su ambiente y borra las credenciales del otro, en la misma transacción."""
	sitio = ambiente_del_sitio.del_sitio()
	if not (sitio.usado and sitio.ambiente == ambiente):
		sitio = ambiente_del_sitio.del_sitio(bloquear=True)
	codigo, texto = ra.impedimento(sitio._replace(usado=True), ambiente)
	if codigo:
		datos.fallar(texto, codigo)
	if sitio.usado:
		return
	ambiente_del_sitio.guardar(sitio._replace(usado=True))
	for emisor in frappe.get_all("Emisor DTE", pluck="name"):
		conexion.borrar_credenciales(emisor, ra.el_otro(ambiente))


def _serie_de(codigo):
	"""La serie de un DTE que ya existe, y el DTE."""
	dte = frappe.db.get_value(
		DT,
		codigo,
		["empresa", "establecimiento", "ambiente", "fecha_emision", "numero_control"],
		as_dict=True,
	)
	return serie(dte.empresa, dte.establecimiento, dte.ambiente, getdate(dte.fecha_emision)), dte


def detenida(codigo):
	"""Si está detenida la serie de ese DTE."""
	return bool(frappe.db.get_value(CORRELATIVO, _serie_de(codigo)[0].nombre, "detenida"))


def serie_detenida(empresa):
	"""Si la empresa tiene detenida alguna serie del ambiente que usa."""
	ambiente = frappe.db.get_value("Emisor DTE", empresa, "ambiente")
	return bool(frappe.db.exists(CORRELATIVO, {"empresa": empresa, "ambiente": ambiente, "detenida": 1}))


def hubo_restauracion(empresa, creado):
	"""Si al reanudar una numeración de la empresa se escribió la hora de un daño posterior a ese registro."""
	return bool(frappe.db.exists(CORRELATIVO, {"empresa": empresa, "hora_dano": [">", creado]}))


def pudo_perder_constancias(empresa, fecha):
	"""Si una compra o un pago de esa fecha puede tener ya su constancia de renta, de antes de restaurar un respaldo."""
	return serie_detenida(empresa) or hubo_restauracion(empresa, getdate(fecha))


def detener_por_repetido(codigo):
	"""El MH rechazó un DTE porque otro ya usó su número."""
	s, dte = _serie_de(codigo)
	desde = frappe.db.get_value(CORRELATIVO, s.nombre, "reanudada_desde") or 0
	if reglas.toca_detener(reglas.consecutivo(dte.numero_control), desde):
		detener(s)


def detener_si_va_atrasada(codigo):
	"""Apareció un DTE con un número que la serie de este año todavía no ha dado: lo repetiría."""
	s, dte = _serie_de(codigo)
	if not dte.numero_control or s.ejercicio != getdate().year:
		return
	ultimo = frappe.db.get_value(CORRELATIVO, s.nombre, "ultimo_numero") or 0
	if reglas.consecutivo(dte.numero_control) > ultimo:
		detener(s)


def detener(s, usuario=CONECTOR):
	"""Marca la serie y avisa una sola vez. usuario: quien la detuvo. Un respaldo del año anterior no tiene la serie de este: la crea en cero."""
	frappe.db.sql(
		"""insert ignore into `tabCorrelativo DTE`
			(name, empresa, establecimiento, ejercicio, ambiente, ultimo_numero, en_uso, creation, modified, owner, modified_by)
		values (%s, %s, %s, %s, %s, 0, 1, now(6), now(6), 'Administrator', 'Administrator')""",
		(s.nombre, s.empresa, s.establecimiento or None, s.ejercicio, s.ambiente),
	)
	if frappe.db.get_value(CORRELATIVO, s.nombre, "detenida", for_update=True):
		return
	frappe.db.set_value(
		CORRELATIVO, s.nombre, {"detenida": 1, "en_uso": 1}
	)  # en uso: ya no se corrige a mano
	resultado = "Error" if usuario == CONECTOR else "Correcto"
	bitacora.anotar(NUMERACION_DETENIDA, s.empresa, None, resultado, {"correlativo": s.nombre}, usuario)
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[{reglas.NUM_01}] Numeración detenida: {s.nombre}",
		reglas.msg_detenida(s.nombre),
		CORRELATIVO,
		s.nombre,
	)
