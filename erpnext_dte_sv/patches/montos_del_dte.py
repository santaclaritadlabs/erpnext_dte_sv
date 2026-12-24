"""ESP-017: los montos del documento firmado, en los DTE que ya existen."""

import frappe

from erpnext_dte_sv import conservacion, lectura
from erpnext_dte_sv.registro import DE_ORIGEN, DT, jws_vigente
from erpnext_dte_sv.reglas import montos


def execute():
	for nombre in frappe.get_all(DT, filters={"clase": ["in", DE_ORIGEN]}, pluck="name"):
		if not conservacion.existe(nombre, jws_vigente(nombre)):
			continue  # todavía no se firma: los montos se guardan al firmarlo
		try:
			copiados = montos.del_documento(lectura.firmado_vigente(nombre))
		except ValueError, KeyError, OSError, frappe.ValidationError:
			# un archivo ilegible no detiene la actualización: ese DTE queda sin montos y se revisa a mano
			frappe.log_error(
				"Montos del DTE", f"No se pudo leer el documento firmado de {nombre}", DT, nombre
			)
			continue
		frappe.db.set_value(DT, nombre, copiados, update_modified=False)
