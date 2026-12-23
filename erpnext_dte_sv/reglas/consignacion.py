"""La venta que un consignatario ya hizo y liquidó con su comprobante (ESP-013): la factura la registra en ERPNext y no da un DTE."""

from erpnext_dte_sv.reglas.cre import CODIGO_DE_GENERACION

NRE_07 = "DTE-NRE-07"
VENTA_NORMAL = "Venta"
LIQUIDADA = "Venta en consignación liquidada (no se envía al MH)"
OPERACIONES = (VENTA_NORMAL, LIQUIDADA)
TITULO_DEL_ALMACEN = "Consignación"


def error(v):
	"""Por qué la factura no se valida como venta liquidada, o None. v: cliente, almacenes (los que tiene en consignación, vacío si la
	factura no puede llevar esa operación), codigo, actualiza_inventario y lineas: [(artículo, almacén, si lleva inventario)]."""
	if not v["almacenes"]:
		return NO_SE_OFRECE
	if not CODIGO_DE_GENERACION.fullmatch(str(v["codigo"])):
		return CODIGO
	if not v["actualiza_inventario"]:
		return SIN_INVENTARIO
	for articulo, almacen, con_inventario in v["lineas"]:
		if not con_inventario or almacen not in v["almacenes"]:
			return msg_otra_linea(articulo, v["cliente"])
	return None


NO_SE_OFRECE = (
	f"{NRE_07}: Esta factura no puede ser una «Venta en consignación liquidada». Esa operación es de una venta a un cliente que tiene un "
	"almacén en consignación, no de una venta de caja, una devolución, una nota de débito o la factura que reemplaza a otra. En "
	f"«Operación», elige «{VENTA_NORMAL}»."
)
CODIGO = (
	f"{NRE_07}: Falta el «CLE recibido» o no es un código de generación. Copia los 36 caracteres del comprobante de liquidación que te "
	"entregó el consignatario, por ejemplo 7F3C2A10-5B6D-4E8F-9A1B-2C3D4E5F6071."
)
SIN_INVENTARIO = f"{NRE_07}: Los bienes de una venta liquidada salen del almacén en consignación con esta factura. Marca «Actualizar el Inventario»."


def msg_otra_linea(articulo, cliente):
	return (
		f"{NRE_07}: La línea de {articulo} no sale de un almacén en consignación de {cliente}, y el comprobante de liquidación solo "
		"ampara lo que el cliente vendió de esos bienes. Pasa esa línea a otra factura, que lleva su propio DTE."
	)


def msg_cle_repetido(codigo, facturas):
	"""Avisa sin bloquear: la normativa no dice que un comprobante se registre en una sola factura."""
	una = len(facturas) == 1
	return (
		f"El CLE {codigo} ya está en {'la factura validada' if una else 'las facturas validadas'} {', '.join(facturas)}. Si es la misma "
		"liquidación, no la registres otra vez: contarías dos veces el ingreso y la salida del inventario."
	)


def situacion(codigo):
	return f"Sin DTE: venta liquidada con el CLE {codigo}"
