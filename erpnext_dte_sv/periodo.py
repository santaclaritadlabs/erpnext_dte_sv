"""Lo que se elige en los filtros de los reportes de «Cierre del mes» (ESP-017), ya revisado."""

import frappe
from frappe.utils import add_days, getdate

from erpnext_dte_sv import datos, panel
from erpnext_dte_sv.reglas import panel as limites
from erpnext_dte_sv.reglas.configuracion import PRODUCCION


class Periodo:
	"""Lo que se eligió en los filtros, ya revisado: la empresa, sus fechas, el ambiente y, si se eligió, el establecimiento."""

	def __init__(self, filtros):
		panel.revisar_acceso(filtros["empresa"])
		self.empresa = filtros["empresa"]
		self.desde, self.hasta = getdate(filtros["desde"]), getdate(filtros["hasta"])
		datos.error(limites.error_de_rango(self.desde, self.hasta))
		self.ambiente_en_uso = frappe.db.get_value(panel.EMISOR, self.empresa, "ambiente")
		# Un emisor que todavía está en Pruebas no tiene otro ambiente que elegir.
		en_produccion = self.ambiente_en_uso == PRODUCCION
		self.ambiente = (en_produccion and filtros.get("ambiente")) or self.ambiente_en_uso
		self.establecimiento = filtros.get("establecimiento")
		self.siguiente = add_days(self.hasta, 1)

	def filtros(self):
		"""Los de la lista «DTE y eventos»."""
		return {
			"empresa": self.empresa,
			"ambiente": self.ambiente,
			"fecha_emision": ["Between", [str(self.desde), str(self.hasta)]],
			**({"establecimiento": self.establecimiento} if self.establecimiento else {}),
		}

	def de(self, t):
		"""La condición sobre el registro t."""
		condicion = (
			(t.empresa == self.empresa)
			& (t.ambiente == self.ambiente)
			& t.fecha_emision.between(self.desde, self.hasta)
		)
		return condicion & (t.establecimiento == self.establecimiento) if self.establecimiento else condicion
