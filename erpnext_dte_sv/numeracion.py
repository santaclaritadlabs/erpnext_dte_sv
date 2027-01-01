"""El número de un DTE, sin repetir los que ya se usaron: antes de darlo se compara con la copia externa, que sobrevive a un
respaldo restaurado (ESP-005, «Numeración atrasada»)."""

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import bitacora, conservacion, datos
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import serie, siguiente_numero
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas.bitacora import NUMERACION_DETENIDA
from erpnext_dte_sv.reglas.estados import CONECTOR

CORRELATIVO = "Correlativo DTE"


def asignar(dte):
	"""El siguiente número para un DTE (empresa, ambiente, establecimiento y fecha_emision). Si la serie está detenida, o la
	copia externa ya tiene ese número o uno mayor, la deja detenida y lanza DTE-NUM-01. Hace commit entonces, después de que
	se deshace la transacción."""
	fecha = getdate(dte.fecha_emision)
	s = serie(dte.empresa, dte.establecimiento, dte.ambiente, fecha)
	# Primero el número: bloquea la serie, y todo lo que otro trabajo haya copiado ya es menor.
	numero = siguiente_numero(dte.empresa, dte.establecimiento, dte.ambiente, fecha)
	if frappe.db.get_value(CORRELATIVO, s.nombre, "detenida", for_update=True):
		datos.fallar(reglas.msg_detenida(s.nombre), reglas.NUM_01)
	carpeta = conservacion.carpeta_de_numeros(
		datos.nit(s.empresa), s.ambiente, s.ejercicio, s.establecimiento
	)
	if conservacion.hay_numeros_desde(dte.empresa, carpeta, numero):

		def detener_aparte():
			_detener(s)
			frappe.db.commit()

		frappe.db.after_rollback.add(detener_aparte)
		datos.fallar(reglas.msg_detenida(s.nombre), reglas.NUM_01)
	return numero


def detener_por_repetido(codigo):
	"""El MH rechazó un DTE porque otro ya usó su número: la única señal si la empresa no tiene copia externa."""
	dte = frappe.db.get_value(
		DT,
		codigo,
		["empresa", "establecimiento", "ambiente", "fecha_emision", "numero_control"],
		as_dict=True,
	)
	s = serie(dte.empresa, dte.establecimiento, dte.ambiente, getdate(dte.fecha_emision))
	desde = frappe.db.get_value(CORRELATIVO, s.nombre, "reanudada_desde") or 0
	if reglas.toca_detener(reglas.consecutivo(dte.numero_control), desde):
		_detener(s)


def _detener(s):
	"""Marca la serie y avisa una sola vez. Un respaldo del año anterior no tiene la serie de este: la crea en cero."""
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
	bitacora.anotar(NUMERACION_DETENIDA, s.empresa, None, "Error", {"correlativo": s.nombre}, CONECTOR)
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[{reglas.NUM_01}] Numeración detenida: {s.nombre}",
		reglas.msg_detenida(s.nombre),
		CORRELATIVO,
		s.nombre,
	)
