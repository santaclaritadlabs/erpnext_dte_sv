import frappe
from frappe.model.document import Document

from erpnext_dte_sv import recibidos
from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG


class DocumentoRecibido(Document):
	"""Lo escribe el conector (recibidos.py). Una persona solo cambia el proveedor o cliente y los documentos enlazados."""

	def onload(self):
		self.set_onload("recibido", recibidos.para_el_registro(self))

	def validate(self):
		recibidos.validar(self)

	def on_update(self):
		recibidos.al_guardar(self)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)


def on_doctype_update():
	# La lista se abre por empresa y mes.
	frappe.db.add_index("Documento Recibido", ["empresa", "fecha_emision"])
