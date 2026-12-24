import frappe
from frappe.model.document import Document

from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG, del_conector


class DescargaDTE(Document):
	"""La escribe solo el conector (descarga.py): dice qué se entregó, aunque el ZIP ya se haya borrado."""

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
