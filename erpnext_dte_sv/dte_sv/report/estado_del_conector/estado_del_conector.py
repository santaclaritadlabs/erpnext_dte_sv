"""«Estado del conector» (ESP-017): una fila por dato de la empresa."""

from erpnext_dte_sv import panel

COLUMNAS = (
	("dato", "Dato", 170),
	("situacion", "Situación", 230),
	("accion", "Acción", 230),
	("detalle", "Detalle", 520),
)


def execute(filters=None):
	empresa = (filters or {}).get("empresa")
	return (
		[{"fieldname": c, "label": e, "fieldtype": "Data", "width": a} for c, e, a in COLUMNAS],
		[f._asdict() for f in panel.estado(empresa)] if empresa else [],
	)
