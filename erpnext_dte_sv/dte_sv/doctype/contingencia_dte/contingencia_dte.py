import frappe
from frappe.model.document import Document

from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG, del_conector


class ContingenciaDTE(Document):
	"""Solo lo escribe el conector (o sus botones); nadie lo crea, cambia ni borra a mano."""

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
