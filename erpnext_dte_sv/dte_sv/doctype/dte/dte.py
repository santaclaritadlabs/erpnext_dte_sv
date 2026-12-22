import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas.configuracion import RETORNO

MSG = "Este registro no se crea, modifica ni borra a mano: lo escribe el conector."


def del_conector():
	return bool(frappe.flags.dte_conector)


class DTE(Document):
	"""Inalterable desde formularios y API (RNF-041, RNF-053): solo lo escribe el conector."""

	def onload(self):
		# «Retornar hasta» solo se muestra si la empresa emite retornos.
		self.set_onload("con_retorno", RETORNO in datos.tipos(self.empresa))

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)
