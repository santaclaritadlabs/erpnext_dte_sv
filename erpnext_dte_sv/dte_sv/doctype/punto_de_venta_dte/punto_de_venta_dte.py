import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas.formatos import error_codigo_punto_venta


class PuntodeVentaDTE(Document):
	def autoname(self):
		self.name = f"{self.establecimiento}-{self.codigo_mh}"

	def validate(self):
		datos.error(error_codigo_punto_venta(self.codigo_mh))
		datos.error(reglas.error_codigo_repetido(
			self.codigo_mh,
			f"el establecimiento {self.establecimiento}",
			self.is_new()
			and frappe.db.exists("Punto de Venta DTE", {"establecimiento": self.establecimiento, "codigo_mh": self.codigo_mh}),
		))
		self.titulo = f"{self.codigo_mh} · {self.nombre}"
		datos.error(reglas.error_perfil_de_otra_empresa(
			self.pos_profile, frappe.db.get_value("POS Profile", self.pos_profile, "company"), self.empresa
		))
		datos.error(reglas.error_perfil_en_otro_punto_de_venta(
			self.pos_profile,
			self.pos_profile
			and frappe.db.get_value("Punto de Venta DTE", {"pos_profile": self.pos_profile, "name": ["!=", self.name]}, "titulo"),
		))
		usuarios = [r.usuario for r in self.usuarios]
		datos.error(reglas.error_usuario_repetido(usuarios))
		# Un punto de venta inactivo no es el predeterminado de nadie.
		for usuario in usuarios if self.activo else []:
			otro = datos.punto_de_venta_del_usuario(self.empresa, usuario, excluir=self.name)
			datos.error(reglas.error_usuario_en_otro_punto_de_venta(
				frappe.utils.get_fullname(usuario), otro and frappe.db.get_value("Punto de Venta DTE", otro, "titulo")
			))
