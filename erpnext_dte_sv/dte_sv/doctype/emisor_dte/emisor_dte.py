import base64

import frappe
from frappe.model.document import Document
from frappe.utils import format_date, get_link_to_form, nowdate
from frappe.utils.password import set_encrypted_password

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas.correlativo import ejercicio
from erpnext_dte_sv.reglas.formatos import solo_digitos


class EmisorDTE(Document):
	def validate(self):
		datos.error(reglas.error_empresa_con_emisor(
			self.empresa, self.is_new() and frappe.db.exists("Emisor DTE", self.empresa)
		))

		antes = self.get_doc_before_save()
		datos.error(reglas.error_confirmacion(
			self.empresa,
			antes and antes.ambiente,
			self.ambiente,
			antes.activo if antes else 1,
			self.activo,
			self.confirmar_cambio,
		))
		self.confirmar_cambio = 0
		self.codigo_ambiente = reglas.codigo_ambiente(self.ambiente)
		self.usuario_api = solo_digitos(self.nit)

		filas = [(r.tipo_documento, r.doctype_origen) for r in self.tipos_dte]
		for tipo, _ in filas:
			datos.error(reglas.error_tipo_no_soportado(tipo))
		datos.error(reglas.error_filas_repetidas(filas))
		datos.error(reglas.error_cambio_numeracion(
			antes and antes.numeracion,
			self.numeracion,
			datos.hay_numeros_en_el_ano(self.empresa, ejercicio(frappe.utils.getdate())),
		))
		datos.error(reglas.error_caja_01(self.activo, datos.tiene_cajas(self.empresa), datos.doc_ventas_caja(), filas))
		self._avisos(filas)
		self._guardar_certificado()

	def on_trash(self):
		frappe.throw(reglas.MSG_BORRAR_EMISOR)

	def _avisos(self, filas):
		datos.aviso(reglas.aviso_datos_de_empresa(
			get_link_to_form("Company", self.empresa), self.nit, self.nrc, self.nombre_empresa, self.actividad_economica
		))
		datos.aviso(reglas.aviso_sin_factura_de_venta(self.empresa, self.activo, filas))
		datos.aviso(reglas.aviso_zona_horaria(frappe.utils.get_system_timezone()))
		for est in frappe.get_all("Establecimiento DTE", filters={"emisor": self.name, "activo": 1}, fields=["name", "codigo_mh"]):
			datos.aviso(reglas.aviso_establecimiento_sin_puntos_de_venta(
				est.codigo_mh, frappe.db.exists("Punto de Venta DTE", {"establecimiento": est.name, "activo": 1})
			))

	def _guardar_certificado(self):
		"""Guarda el contenido cifrado, como las contraseñas, y borra el archivo subido (RNF-050)."""
		if not self.certificado_archivo:
			return
		datos.error(reglas.error_certificado_publico(self.certificado_archivo))
		archivo = frappe.get_doc("File", {"file_url": self.certificado_archivo})
		contenido = archivo.get_content()
		if isinstance(contenido, str):
			contenido = contenido.encode()
		datos.error(reglas.error_certificado(len(contenido)))
		set_encrypted_password(self.doctype, self.empresa, base64.b64encode(contenido).decode(), "certificado")
		self.certificado_cargado = f"Certificado cargado el {format_date(nowdate())} ({archivo.file_name})"
		self.certificado_archivo = None
		# Subido dos veces, Frappe guarda un solo archivo en disco con varios registros, y solo lo borra
		# del disco (al confirmar la transacción) con el último.
		filtro = {"content_hash": archivo.content_hash} if archivo.content_hash else {"file_url": archivo.file_url}
		for nombre in frappe.get_all("File", filters=filtro, pluck="name"):
			frappe.delete_doc("File", nombre, ignore_permissions=True)


@frappe.whitelist()
def filas_propuestas():
	"""Filas con las que viene un emisor nuevo: la factura desde el documento de las ventas de caja."""
	return [{"tipo_documento": t, "doctype_origen": d} for t, d in reglas.filas_propuestas(datos.doc_ventas_caja())]

