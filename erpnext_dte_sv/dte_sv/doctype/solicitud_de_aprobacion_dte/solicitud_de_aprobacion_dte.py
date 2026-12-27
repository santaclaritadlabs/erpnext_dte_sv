import frappe
from frappe.model.document import Document

from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG, del_conector


class SolicituddeAprobacionDTE(Document):
	"""La escribe solo el conector (aprobacion.py): dice quién pidió y quién aprobó."""

	def onload(self):
		# Un correo que falló después de quedar en la cola.
		fallo = {"reference_doctype": self.doctype, "reference_name": self.name, "status": "Error"}
		self.set_onload("correo_con_error", bool(frappe.db.exists("Email Queue", fallo)))

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
