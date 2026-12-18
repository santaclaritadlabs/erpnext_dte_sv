import frappe
from frappe.model.document import Document


class CabezaBitacoraDTE(Document):
	def validate(self):
		frappe.throw("La cabeza de la bitácora solo la escribe el conector.", frappe.PermissionError)

	def on_trash(self):
		frappe.throw("La cabeza de la bitácora solo la escribe el conector.", frappe.PermissionError)
