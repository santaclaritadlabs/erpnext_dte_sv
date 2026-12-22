"""ESP-010: «Retornar hasta» de las facturas que se sellaron antes de que existiera el campo."""

from erpnext_dte_sv.patches.plazos_de_invalidacion import completar
from erpnext_dte_sv.reglas.configuracion import FACTURA


def execute():
	completar("retornar_hasta", [FACTURA])
