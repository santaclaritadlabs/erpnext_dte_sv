import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas.formatos import error_codigo_establecimiento


class EstablecimientoDTE(Document):
	def autoname(self):
		self.name = f"{frappe.get_cached_value('Company', self.emisor, 'abbr')}-{self.codigo_mh}"

	def validate(self):
		datos.error(error_codigo_establecimiento(self.codigo_mh))
		datos.error(reglas.error_codigo_repetido(
			self.codigo_mh,
			f"la empresa {self.emisor}",
			self.is_new() and frappe.db.exists("Establecimiento DTE", {"emisor": self.emisor, "codigo_mh": self.codigo_mh}),
		))
		direccion = frappe.db.get_value(
			"Address", self.direccion, ["address_title", "dte_departamento", "dte_municipio", "dte_distrito"], as_dict=True
		)
		datos.error(reglas.error_direccion_incompleta(
			direccion.address_title or self.direccion, direccion.dte_departamento, direccion.dte_municipio, direccion.dte_distrito
		))
		self.titulo = f"{self.codigo_mh} · {self.nombre}"
