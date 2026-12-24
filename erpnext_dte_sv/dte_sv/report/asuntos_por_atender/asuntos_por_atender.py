"""«Por atender» como reporte (ESP-017): los mismos asuntos, para exportarlos e imprimirlos."""

from erpnext_dte_sv import panel, pendientes

COLUMNAS = (
	("vence", "Vence", "Datetime", None, 160),
	("problema", "Problema", "Data", None, 420),
	("persona", "Cliente o proveedor", "Data", None, 200),
	("tipo", "Tipo de documento", "Data", None, 150),
	("nombre", "Documento", "Dynamic Link", "tipo", 190),
	("accion", "Qué hacer", "Data", None, 170),
)


def execute(filters=None):
	empresa = (filters or {}).get("empresa")
	panel.revisar_acceso(empresa)
	return (
		[
			{"fieldname": campo, "label": etiqueta, "fieldtype": tipo, "options": opciones, "width": ancho}
			for campo, etiqueta, tipo, opciones, ancho in COLUMNAS
		],
		[a._asdict() for a in pendientes.asuntos(empresa)],
	)
