"""ESP-013: la venta que el consignatario ya liquidó con su comprobante no da un DTE."""

from erpnext_dte_sv.reglas import consignacion as rc

CLE = "7F3C2A10-5B6D-4E8F-9A1B-2C3D4E5F6071"
BIEN = {
	"cliente": "Librería X",
	"almacenes": ["Consignación - FC"],
	"codigo": CLE,
	"actualiza_inventario": 1,
	"lineas": [("Cemento", "Consignación - FC", 1)],
}


def error(**kw):
	return rc.error({**BIEN, **kw})


def test_una_venta_liquidada_se_valida():
	assert error() is None
	assert rc.situacion(CLE) == f"Sin DTE: venta liquidada con el CLE {CLE}"


def test_no_se_ofrece():
	assert error(almacenes=[]) == (
		"DTE-NRE-07: Esta factura no puede ser una «Venta en consignación liquidada». Esa operación es de una venta a un cliente que "
		"tiene un almacén en consignación, no de una venta de caja, una devolución, una nota de débito o la factura que reemplaza a "
		"otra. En «Operación», elige «Venta»."
	)


def test_el_codigo():
	for codigo in (None, "", "123", CLE.lower(), CLE + "0"):
		assert error(codigo=codigo) == (
			"DTE-NRE-07: Falta el «CLE recibido» o no es un código de generación. Copia los 36 caracteres del comprobante de "
			"liquidación que te entregó el consignatario, por ejemplo 7F3C2A10-5B6D-4E8F-9A1B-2C3D4E5F6071."
		)


def test_un_cle_repetido_se_avisa():
	assert rc.msg_cle_repetido(CLE, ["FV-1"]) == (
		f"El CLE {CLE} ya está en la factura validada FV-1. Si es la misma liquidación, no la registres otra vez: contarías dos veces el "
		"ingreso y la salida del inventario."
	)
	assert f"El CLE {CLE} ya está en las facturas validadas FV-1, FV-2. Si es" in rc.msg_cle_repetido(
		CLE, ["FV-1", "FV-2"]
	)


def test_sale_del_inventario_en_consignacion():
	assert error(actualiza_inventario=0) == (
		"DTE-NRE-07: Los bienes de una venta liquidada salen del almacén en consignación con esta factura. Marca «Actualizar el "
		"Inventario»."
	)
	otra = (
		"DTE-NRE-07: La línea de Flete no sale de un almacén en consignación de Librería X, y el comprobante de liquidación solo "
		"ampara lo que el cliente vendió de esos bienes. Pasa esa línea a otra factura, que lleva su propio DTE."
	)
	assert error(lineas=[*BIEN["lineas"], ("Flete", "Bodega - FC", 1)]) == otra
	assert error(lineas=[("Flete", "Consignación - FC", 0)]) == otra
