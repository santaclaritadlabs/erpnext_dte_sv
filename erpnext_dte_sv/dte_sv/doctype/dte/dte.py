import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos, invalidados
from erpnext_dte_sv.reglas import representacion
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, RETORNO

MSG = "Este registro no se crea, modifica ni borra a mano: lo escribe el conector."


def del_conector():
	return bool(frappe.flags.dte_conector)


class DTE(Document):
	"""Inalterable desde formularios y API (RNF-041, RNF-053): solo lo escribe el conector."""

	def onload(self):
		# «Retornar hasta» solo se muestra si la empresa emite retornos.
		self.set_onload("con_retorno", RETORNO in datos.tipos(self.empresa))
		if self.invalidado_por:
			self.set_onload("dte_reemplazo", frappe.db.get_value("DTE", self.invalidado_por, "dte_reemplazo"))
		if invalidados.se_marca(self.name):
			ident = {
				"ambiente": AMBIENTES[self.ambiente],
				"codigoGeneracion": self.name,
				"fecEmi": str(self.fecha_emision),
			}
			self.set_onload("se_marca_invalidado", representacion.url_consulta(ident))

	def validate(self):
		if not del_conector():
			frappe.throw(MSG, frappe.PermissionError)

	def on_trash(self):
		frappe.throw(MSG, frappe.PermissionError)


def on_doctype_update():
	# «DTE y eventos» se abre siempre por empresa y mes.
	frappe.db.add_index("DTE", ["empresa", "fecha_emision"])
	# Inicio, Por atender y Estado del conector cuentan y leen por estado.
	frappe.db.add_index("DTE", ["empresa", "ambiente", "estado"])
	# «Buscar un DTE» encuentra una parte de estos campos leyendo solo el índice.
	frappe.db.add_index("DTE", ["empresa", "sello", "numero_control", "documento", "receptor"])
	# Los DTE de un documento de origen: su formulario y la «Conciliación».
	frappe.db.add_index("DTE", ["documento"])
