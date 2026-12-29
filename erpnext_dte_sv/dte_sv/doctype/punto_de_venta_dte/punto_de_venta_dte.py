import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos
from erpnext_dte_sv.cargos import cuenta_de_propinas
from erpnext_dte_sv.reglas import cargos
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.formatos import error_codigo_punto_venta


class PuntodeVentaDTE(Document):
	def autoname(self):
		self.name = f"{self.establecimiento}-{self.codigo_mh}"

	def validate(self):
		datos.error(error_codigo_punto_venta(self.codigo_mh))
		datos.error(
			reglas.error_codigo_repetido(
				self.codigo_mh,
				f"el establecimiento {self.establecimiento}",
				self.is_new()
				and frappe.db.exists(
					"Punto de Venta DTE",
					{"establecimiento": self.establecimiento, "codigo_mh": self.codigo_mh},
				),
			)
		)
		self.titulo = f"{self.codigo_mh} · {self.nombre}"
		if self.impresion_dte == rd.TICKET and not self.maximo_items_ticket:
			self.maximo_items_ticket = rd.TOPE_TICKET  # vacío, por ejemplo por la API
		datos.error(rd.error_tope_fuera_de_rango(self.impresion_dte, self.maximo_items_ticket or 0))
		datos.error(
			reglas.error_perfil_de_otra_empresa(
				self.pos_profile,
				frappe.db.get_value("POS Profile", self.pos_profile, "company"),
				self.empresa,
			)
		)
		datos.error(
			reglas.error_perfil_en_otro_punto_de_venta(
				self.pos_profile,
				self.pos_profile
				and frappe.db.get_value(
					"Punto de Venta DTE",
					{"pos_profile": self.pos_profile, "name": ["!=", self.name]},
					"titulo",
				),
			)
		)
		datos.error(
			cargos.error_sin_cuenta(
				self.propina,
				self.empresa,
				con_cuenta=cuenta_de_propinas(self.empresa),
			)
		)
		datos.error(cargos.error_porcentaje(self.propina, self.porcentaje_propina))
		tipos = [r.tipo_documento for r in self.tipos_dte]
		del_emisor = datos.tipos(self.empresa)
		for tipo in tipos:
			datos.error(reglas.error_empresa_no_emite(self.empresa, tipo, del_emisor))
		datos.error(reglas.error_tipo_repetido(tipos))
		datos.error(reglas.error_caja_06(self.pos_profile, tipos))
		usuarios = [r.usuario for r in self.usuarios]
		datos.error(reglas.error_usuario_repetido(usuarios))
		for usuario in reglas.usuarios_a_revisar(self.activo, usuarios):
			otro = datos.punto_de_venta_del_usuario(self.empresa, usuario, excluir=self.name)
			datos.error(
				reglas.error_usuario_en_otro_punto_de_venta(
					frappe.utils.get_fullname(usuario),
					otro and frappe.db.get_value("Punto de Venta DTE", otro, "titulo"),
				)
			)

	def on_trash(self):
		datos.error(
			reglas.error_borrar("El punto de venta", self.codigo_mh, datos.usos_de_punto_de_venta(self.name))
		)


@frappe.whitelist()
def tipos_del_emisor(empresa):
	"""Los tipos que ofrece la lista «Tipos de DTE que emite»."""
	frappe.has_permission("Punto de Venta DTE", "write", throw=True)
	return datos.tipos(empresa)
