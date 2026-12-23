"""«Renta retenida por clientes» (ESP-016): el saldo a favor de la empresa, su constancia, y los datos del informe anual (Código
Tributario, art. 123)."""

from erpnext_dte_sv import renta_cobro

COLUMNAS = (
	("fecha", "Fecha del pago", "Date", None, 100),
	("cliente", "Cliente", "Link", "Customer", 140),
	("nombre", "Nombre", "Data", None, 180),
	("nit", "NIT", "Data", None, 140),
	("factura", "Factura", "Link", "Sales Invoice", 170),
	("codigo_de_generacion", "Código de generación", "Link", "DTE", 300),
	("base", "Monto sujeto", "Currency", "Company:company:default_currency", 120),
	("tasa", "Tasa", "Percent", None, 70),
	("monto", "Renta retenida", "Currency", "Company:company:default_currency", 120),
	("numero_constancia", "Número de la constancia", "Data", None, 160),
	("fecha_constancia", "Fecha de la constancia", "Date", None, 110),
	("constancia", "Constancia", "Data", None, 160),
	("pago", "Pago", "Link", "Payment Entry", 170),
)


def execute(filters=None):
	columnas = [
		{"fieldname": campo, "label": etiqueta, "fieldtype": tipo, "options": opciones, "width": ancho}
		| ({"disable_total": 1} if tipo == "Percent" else {})
		for campo, etiqueta, tipo, opciones, ancho in COLUMNAS
	]
	return columnas, renta_cobro.retenidas(filters or {})
