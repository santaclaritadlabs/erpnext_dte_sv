"""Evento de Retorno sobre una factura de exportación (ESP-011): el café dañado en el viaje, el reparto del seguro y del
flete, sus revisiones y su representación gráfica."""

import copy
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, fex, retorno, validacion
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_fe import EMISOR, IDENT, l
from tests_reglas.test_fex import CATALOGOS, documento_fex, servicio

FEXE = "6DE1D5FF-41CC-4798-83A2-C9B1D199B839"
C3 = [{"codigo": "C3", "descripcion": fex.NOMBRE_TRIBUTO, "valor": 0}]


def original(*a, **kw):
	d = documento_fex(*a, **kw)
	d["identificacion"]["codigoGeneracion"] = FEXE
	return rd.leer(rd.compacto(d))


def cafe(importe=-500, cantidad=-2, **kw):
	return l(importe, **{"cantidad": cantidad, "precio": 250, "tasa": 0, **kw})


def er(lineas=None, **kw):
	"""Dos quintales de café, sin seguro ni flete."""
	return retorno.armar(
		{
			"identificacion": {campo: valor for campo, valor in IDENT.items() if campo != "numeroControl"},
			"emisor": {**EMISOR, "codEstableMH": "M001", "codPuntoVentaMH": "P001"},
			"original": kw.pop("original", None) or original(),
			"lineas": lineas or [cafe()],
			"iva_incluido": False,
			**kw,
		}
	)


def problemas(d, **catalogos):
	return validacion.revisar(rd.compacto(d), CATALOGOS | catalogos)


def test_dos_quintales_con_su_parte_del_seguro_y_del_flete():
	"""El ejemplo de la especificación: 500.00 de café, 0.80 de seguro y 3.50 de flete."""
	d = er(seguro=D("-0.80"), flete=D("-3.50"))
	(c,), r = d["cuerpoDocumento"], d["resumen"]
	assert (c["ventaGravada"], c["seguro"], c["flete"], c["tributos"]) == (500, D("0.80"), D("3.50"), ["C3"])
	assert [c[k] for k in ("ventaNoSuj", "ventaExenta", "ivaItem", "ivaRete", "compra")] == [0] * 5
	assert c["codigoGeneracion"] == FEXE
	assert (r["totalGravada"], r["totalExenta"], r["subTotalVentas"]) == (500, 0, 500)
	assert (r["totalSeguro"], r["totalFlete"]) == (D("0.80"), D("3.50"))
	assert (r["montoTotalOperacion"], r["totalPagar"]) == (D("504.30"), D("504.30"))
	assert (r["totalIva"], r["ivaRete"], r["tributos"]) == (0, 0, C3)
	assert r["totalLetras"] == "QUINIENTOS CUATRO 30/100 USD"
	assert d["documentoRelacionado"][0]["tipoDocumento"] == "11"
	assert [d["emisor"][k] for k in retorno.DE_EXPORTACION] == ["02", "EX-1", "1000.000", 1]
	assert d["documento"] == {
		"tipoDocumento": "37",
		"numDocumento": "84-1234567",
		"nombre": "Green Coffee Imports LLC",
		"codPais": "US",
		"nombrePais": "Estados Unidos",
		"telefono": "+1 510 555 0100",
		"correo": "compras@example.com",
	}
	assert problemas(d) == []


def test_sin_cargos_van_en_cero():
	d = er()
	assert [d["resumen"][k] for k in ("totalSeguro", "totalFlete", "montoTotalOperacion")] == [0, 0, 500]
	assert (d["cuerpoDocumento"][0]["seguro"], d["cuerpoDocumento"][0]["flete"]) == (0, 0)
	assert problemas(d) == []


@pytest.mark.parametrize(
	"ventas,flete,partes",
	[
		((300, 200), "5.00", ("3.00", "2.00")),
		((100, 100, 100), "0.05", ("0.02", "0.02", "0.01")),
		((100, 100, 100), "1.00", ("0.33", "0.33", "0.34")),
		((1, 1, 1, 1), "0.02", ("0.01", "0.01", "0.00", "0.00")),  # nunca una parte negativa
		((0, 0), "5.00", ("0.00", "5.00")),  # se devuelve solo el flete
	],
)
def test_reparto_del_flete(ventas, flete, partes):
	d = er([cafe(-v, cantidad=-1) for v in ventas], flete=-D(flete))
	assert [c["flete"] for c in d["cuerpoDocumento"]] == [D(p) for p in partes]
	assert d["resumen"]["totalFlete"] == D(flete) and problemas(d) == []


def test_retorno_de_un_servicio():
	o = original([servicio()], seguro=0, flete=0, asociados=[], saldo=2000)
	d = er([l(-2000, tipo=2, cantidad=-1, tasa=0)], original=o)
	assert [d["emisor"][k] for k in retorno.DE_EXPORTACION] == [None, None, None, 2]
	assert problemas(d) == []
	con_flete = er([l(-2000, tipo=2, cantidad=-1, tasa=0)], original=o, flete=D(-5))
	assert problemas(con_flete) == [
		("resumen.totalFlete", "una exportación de servicios no lleva seguro ni flete")
	]


def test_la_devolucion_completa_no_pasa_por_un_centavo():
	"""La FEXE redondea su descuento en el resumen y el retorno lo reparte por línea."""
	lineas = [cafe("-22.60"), cafe("-10.01", cantidad=-1)]
	cargos = {"seguro": D(-1), "flete": D(-2)}
	d = er(lineas, quedan=(D("35.60"),), **cargos)
	assert [c["ventaGravada"] for c in d["cuerpoDocumento"]] == [D("22.59"), D("10.01")]
	assert d["resumen"]["montoTotalOperacion"] == D("35.60") and problemas(d) == []
	for quedan in ("35.59", "35.61"):
		assert er(lineas, quedan=(D(quedan),), **cargos)["resumen"]["montoTotalOperacion"] == D("35.61")


def test_una_linea_no_sujeta_tambien_va_gravada_a_tasa_cero():
	(c,) = er([cafe(no_sujeta=True)])["cuerpoDocumento"]
	assert (c["ventaGravada"], c["ventaNoSuj"]) == (500, 0)


def test_tope_con_seguro_y_flete():
	fexe, uno = original()["resumen"], er(seguro=D("-0.80"), flete=D("-3.50"))["resumen"]
	assert retorno.por_acreditar(fexe, []) == (50430, 0)
	assert retorno.por_acreditar(fexe, [("18", estados.PROCESADO, uno)]) == (D("49925.70"), 0)


def test_problemas_propios():
	d = er(seguro=D("-0.80"), flete=D("-3.50"))

	def rutas(cambiar, **catalogos):
		otro = copy.deepcopy(d)
		cambiar(otro)
		return [ruta for ruta, _ in problemas(otro, **catalogos)]

	assert problemas(d | {"resumen": d["resumen"] | {"totalSeguro": D(1), "totalFlete": D("3.30")}}) == [
		("resumen.totalSeguro", "no es la suma de las líneas"),
		("resumen.totalFlete", "no es la suma de las líneas"),
	]
	assert rutas(lambda x: x["resumen"].update(montoTotalOperacion=D(500), totalPagar=D(500))) == [
		"resumen.montoTotalOperacion"
	]
	assert rutas(lambda x: x["cuerpoDocumento"][0].update(tributos=None)) == ["cuerpoDocumento.0.tributos"]
	assert rutas(lambda x: x, paises={"SV"}) == ["documento.codPais"]
	assert rutas(lambda x: x, recintos=set()) == ["emisor.recintoFiscal"]


def test_aduana_sin_catalogo():
	emisor = original()["emisor"]

	def error(recintos=("02",), regimenes=("1000.000",)):
		return fex.error_aduana_sin_catalogo("SINV-1", emisor, recintos, regimenes)

	fin = (
		"los catálogos del MH que trae el conector, y su retorno debe repetir los mismos datos. Pide al técnico que actualice "
		"el conector."
	)
	inicio = "DTE-FEX-07: La factura de exportación SINV-1 se emitió con"
	assert error() is None
	assert error(recintos=()) == f"{inicio} el recinto fiscal 02, que ya no está en {fin}"
	assert error(regimenes=()) == f"{inicio} el régimen de exportación 1000.000, que ya no está en {fin}"
	assert error((), ()) == (
		f"{inicio} el recinto fiscal 02 y el régimen de exportación 1000.000, que ya no están en {fin}"
	)
	servicios = {"recintoFiscal": None, "regimen": None}
	assert fex.error_aduana_sin_catalogo("SINV-1", servicios, (), ()) is None


def test_representacion_grafica():
	d = rd.leer(rd.compacto(er(seguro=D("-0.80"), flete=D("-3.50"))))
	m = rg.modelo({**d, "selloRecibido": "SELLO"}, nombres)
	assert (m["titulo_emisor"], m["titulo_receptor"]) == ("Emisor (exportador)", "Receptor (cliente)")
	assert (m["emisor"]["nit"], m["emisor"]["establecimiento"]) == (
		EMISOR["nit"],
		"M001 · punto de venta P001",
	)
	assert [rotulo for rotulo, _ in m["emisor"]["aduana"]] == [
		"Recinto fiscal",
		"Tipo de régimen",
		"Régimen de exportación",
	]
	assert m["receptor"] == [
		("Nombre", "Green Coffee Imports LLC", False),
		("Tipo de documento de identificación", nombres("documento", "37") or "37", False),
		("Número de documento de identificación", "84-1234567", False),
		("País destino de la exportación", "Estados Unidos", False),
		("Teléfono", "+1 510 555 0100", False),
		("Correo electrónico", "compras@example.com", True),
	]
	assert m["relacionados"][0][:2] == ("Factura de exportación", FEXE)
	assert m["extras"] == ["Compras a sujetos excluidos", "Seguro", "Flete"]
	assert m["items"][0]["extras"] == ["0.00", "0.80", "3.50"]
	assert m["resumen"] == [
		("Total de operaciones no sujetas", "0.00"),
		("Total de operaciones exentas", "0.00"),
		("Total de operaciones gravadas", "500.00"),
		("Total compras a sujetos excluidos", "0.00"),
		("Suma de operaciones", "500.00"),
		("Total seguro", "0.80"),
		("Total flete", "3.50"),
		("Impuesto al Valor Agregado (exportaciones) 0%", "0.00"),
		("Total cargos/abonos que no afectan la base imponible", "0.00"),
		("Monto total de la operación", "504.30"),
	]
	assert m["total"] == "504.30"


def test_invalidar_el_retorno_lleva_al_cliente_del_extranjero():
	d = er()
	d["emisor"] |= {"telefono": EMISOR["telefono"], "correo": EMISOR["correo"]}
	assert ri.receptor_de(d)["numDocumento"] == "84-1234567"
