import frappe
from frappe.model.document import Document


class AmbientedelsitioDTE(Document):
	"""Un solo ambiente para todo el sitio. Cada Emisor DTE lleva una copia, que es la que lee el resto del conector."""

	def validate(self):
		frappe.throw("El ambiente del sitio se elige en el Emisor DTE.")

	def on_trash(self):
		frappe.throw("El ambiente del sitio no se puede borrar.")
