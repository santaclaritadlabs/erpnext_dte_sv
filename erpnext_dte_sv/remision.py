"""Lee de una entrega de ERPNext los datos de su nota de remisión (reglas/nre.py). Sin decisiones de negocio."""

import frappe

from erpnext_dte_sv import lectura
from erpnext_dte_sv.reglas import nre


def datos(entrega, identificacion, empresa, establecimiento, punto_de_venta):
	"""Lo que pide nre.armar."""
	filas_de_iva = lectura.filas_de_iva(entrega)
	# Una entrega sin precios no necesita la fila de IVA: sale en cero.
	iva = lectura.fila_de_iva(entrega) if filas_de_iva or entrega.base_grand_total else None
	return {
		"identificacion": identificacion,
		"emisor": lectura.emisor(empresa, establecimiento, punto_de_venta),
		"receptor": lectura.receptor(entrega)[0],
		"titulo": frappe.db.get_value("Titulo de remision MH", entrega.dte_titulo_bienes, "codigo"),
		"transporte": {campo: entrega.get(campo) for campo in nre.TRANSPORTE},
		**lectura.ventas(entrega, iva),
	}
