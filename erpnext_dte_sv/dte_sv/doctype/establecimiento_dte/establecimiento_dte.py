import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos, traslados
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas.formatos import error_codigo_establecimiento


class EstablecimientoDTE(Document):
	def autoname(self):
		self.name = f"{frappe.get_cached_value('Company', self.emisor, 'abbr')}-{self.codigo_mh}"

	def validate(self):
		datos.error(error_codigo_establecimiento(self.codigo_mh))
		datos.error(
			reglas.error_codigo_repetido(
				self.codigo_mh,
				f"la empresa {self.emisor}",
				self.is_new()
				and frappe.db.exists(
					"Establecimiento DTE", {"emisor": self.emisor, "codigo_mh": self.codigo_mh}
				),
			)
		)
		direccion = frappe.db.get_value(
			"Address",
			self.direccion,
			["address_title", "dte_departamento", "dte_municipio", "dte_distrito"],
			as_dict=True,
		)
		datos.error(
			reglas.error_direccion_incompleta(
				direccion.address_title or self.direccion,
				direccion.dte_departamento,
				direccion.dte_municipio,
				direccion.dte_distrito,
			)
		)
		datos.error(
			reglas.error_direccion_de_otra_empresa(
				direccion.address_title or self.direccion,
				datos.empresas_de_la_direccion(self.direccion),
				self.emisor,
			)
		)
		# Responsable del evento de contingencia (ESP-008): va en cada evento que informa ventas de este establecimiento.
		datos.error(rc.error_responsable(self.responsable_tipo_documento, self.responsable_documento))
		self.titulo = f"{self.codigo_mh} · {self.nombre}"
		traslados.validar_establecimiento(self)

	def on_trash(self):
		datos.error(
			reglas.error_borrar(
				"El establecimiento", self.codigo_mh, datos.usos_de_establecimiento(self.name)
			)
		)
