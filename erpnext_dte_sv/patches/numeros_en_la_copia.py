"""Los DTE ya copiados dejan también su número en la copia externa: la próxima copia los revisa, sin subirlos de nuevo."""

import frappe

from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import archivo


def execute():
	frappe.db.sql(
		"""update `tabDTE Archivo` set copia = %s
		where parenttype = %s and copia = %s and nombre = concat(parent, '.jws')""",
		(archivo.PENDIENTE, DT, archivo.COPIADO),
	)
