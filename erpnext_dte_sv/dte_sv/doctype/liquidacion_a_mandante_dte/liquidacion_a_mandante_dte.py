import frappe
from frappe.model.document import Document
from frappe.utils import getdate

from erpnext_dte_sv import datos, emision, emision_validar, eventos, liquidacion, recuperacion, reemplazo
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.reglas import cle, plazos, tercero
from erpnext_dte_sv.reglas import configuracion as conf


class LiquidacionaMandanteDTE(Document):
	"""Documento de origen del comprobante de liquidación (08). Lo llena el conector; la persona elige a quién y desde dónde."""

	def validate(self):
		eventos.quitar_dte_copiado(self)
		reemplazo.conservar_reemplaza_a(self)
		self._preparar()
		self.flags.renglones = liquidacion.completar(self)

	def _preparar(self):
		"""La fecha y el mes, y que la empresa, el mandante, el establecimiento y el punto de venta correspondan."""
		self.posting_date = ahora_sv().date()
		if self.dte_recuperado:
			self.posting_date = getdate(frappe.db.get_value("DTE", self.dte_recuperado, "fecha_emision"))
		elif self.mes_anterior:
			atrasada = liquidacion.fecha_atrasada(self.company)
			datos.error(cle.error_mes_anterior(self.posting_date, atrasada))
			self.posting_date = atrasada
		self.periodo = plazos.periodo(self.posting_date)
		self.dte_tipo_dte = conf.LIQUIDACION
		habilitados = datos.habilitados(self) if datos.sujeta(self) else []
		datos.error(conf.error_empresa_no_emite(self.company, self.dte_tipo_dte, habilitados))
		datos.error(
			tercero.error_no_es_mandante(
				self.customer_name,
				es_mandante=frappe.db.get_value("Customer", self.customer, "dte_es_mandante"),
			)
		)
		if self.dte_recuperado:
			recuperacion.completar(self)
			return
		eventos.completar_punto_de_venta(self, habilitados)
		eventos.revisar_punto_de_venta(self, habilitados)

	def before_submit(self):
		liquidacion.armar(self, self.flags.renglones)
		if self.dte_recuperado:
			recuperacion.revisar(self, self.flags.dte_documento_validado)

	def on_submit(self):
		if self.dte_recuperado:
			recuperacion.unir(self)
		else:
			emision_validar.al_validar(self)

	def before_cancel(self):
		emision.antes_de_cancelar(self)

	def on_cancel(self):
		# La factura de la comisión que la relaciona sigue vigente (MF VII).
		self.ignore_linked_doctypes = ("Sales Invoice",)
		emision.al_cancelar(self)

	@frappe.whitelist()
	def traer_documentos(self):
		"""Botón «Traer documentos» del borrador, guardado o sin guardar. Devuelve el aviso que se muestra."""
		self.check_permission("create" if self.is_new() else "write")
		self._preparar()
		return liquidacion.traer_documentos(self)
