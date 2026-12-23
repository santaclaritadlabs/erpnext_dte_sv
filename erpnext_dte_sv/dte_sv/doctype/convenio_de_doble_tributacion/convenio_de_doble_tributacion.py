from frappe.model.document import Document
from frappe.utils import flt

from erpnext_dte_sv import datos, renta_configuracion
from erpnext_dte_sv.reglas import renta


class Conveniodedobletributacion(Document):
	def validate(self):
		datos.error(
			renta.error_convenio(
				renta_configuracion.codigo_del_pais(self.pais),
				[(f.tipo_de_renta, flt(f.tasa)) for f in self.tasas],
			)
		)
		self.validate_from_to_dates("desde", "hasta")
		if self.is_new():
			self.nombre = renta_configuracion.nombre_del_pais(self.pais)
			self.grupo = renta.nombre_del_grupo(self.nombre)
			renta_configuracion.crear_grupo(self.grupo)

	def on_update(self):
		renta_configuracion.preparar()

	def after_delete(self):
		renta_configuracion.preparar()
