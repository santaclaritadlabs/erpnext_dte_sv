"""Lee de una entrega de ERPNext los datos de su nota de remisión (reglas/nre.py). Sin decisiones de negocio."""

import frappe

from erpnext_dte_sv import datos as base
from erpnext_dte_sv import lectura, relacionados
from erpnext_dte_sv.reglas import nre


def datos(entrega, identificacion, empresa, establecimiento, punto_de_venta):
	"""Lo que pide nre.armar."""
	sin_iva = nre.sin_iva(
		[t.rate for t in lectura.filas_de_iva(entrega)],
		con_precio=bool(entrega.base_grand_total),
		en_el_salvador=base.direccion_en_el_salvador(base.contraparte(entrega)),
	)
	iva = None if sin_iva else lectura.fila_de_iva(entrega)
	return {
		"identificacion": identificacion,
		"emisor": lectura.emisor(empresa, establecimiento, punto_de_venta),
		"receptor": lectura.receptor(entrega)[0],
		"titulo": frappe.db.get_value("Titulo de remision MH", entrega.dte_titulo_bienes, "codigo"),
		"transporte": {campo: entrega.get(campo) for campo in nre.TRANSPORTE},
		"relacionados": relacionados.de_la_entrega(entrega),
		**lectura.ventas(entrega, iva),
	}
