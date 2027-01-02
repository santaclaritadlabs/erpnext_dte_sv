import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import getdate

from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG, del_conector
from erpnext_dte_sv.reglas.constancia_renta import SERIE


class Constanciaderetencionderenta(Document):
	"""La escribe solo el conector (constancia_renta.py): es el comprobante que ya tiene el proveedor."""

	def autoname(self):
		# La que el proveedor ya tenía conserva su número.
		self.name = self.flags.numero or make_autoname(f"{SERIE}{getdate(self.fecha_emision).year}-.#####")

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
