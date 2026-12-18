import frappe
from frappe.model.document import Document

MSG = "La bitácora solo admite líneas nuevas del conector: nadie la modifica ni la borra."


class BitacoraDTE(Document):
	def validate(self):
		frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
