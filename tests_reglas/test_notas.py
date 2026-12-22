"""Nota de crédito (ESP-010): cálculo sobre la devolución de ERPNext, armado, cuándo se emite y valor ajustado."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, notas, validacion
from tests_reglas.test_ccf import documento_ccf
from tests_reglas.test_fe import EMISOR, IDENT, l
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

CODIGO = "0B3D2C1A-0000-4000-8000-0000000000AB"
FECHA = datetime.date(2026, 12, 19)


def original(**kw):
	d = documento_ccf(**kw)
	d["identificacion"]["codigoGeneracion"] = CODIGO
	return rd.leer(rd.compacto(d))


def nota(lineas=None, **kw):
	credito_fiscal = kw.pop("original", None) or original()
	return notas.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-05-M001P001-000000000000007"},
			"emisor": EMISOR,
			"original": credito_fiscal,
			"lineas": lineas or [l(-40, cantidad=-2, precio=20)],
			"iva_incluido": False,
			**kw,
		}
	)


def problemas(d):
	return validacion.revisar(rd.compacto(d), CATALOGOS)


def test_dos_sillas_devueltas_con_retencion():
	"""El ejemplo de la especificación: 40.00 + 5.20 de IVA, menos 0.40 retenidos = 44.80, aunque no llegue a USD 100."""
	d = nota(agente_retencion=True)
	r, (silla,) = d["resumen"], d["cuerpoDocumento"]
	assert (silla["cantidad"], silla["precioUni"], silla["ventaGravada"]) == (2, D(20), D(40))
	assert not silla["montoDescu"].is_signed()  # ni cero negativo
	assert (silla["ivaRete"], silla["ivaPerci"], silla["totalIva"]) == (D("0.40"), 0, 0)
	assert silla["numeroDocumento"] == CODIGO and "psv" not in silla
	assert r["tributos"] == [{"codigo": "20", "descripcion": rd.NOMBRE_IVA, "valor": D("5.20")}]
	assert (r["montoTotalOperacion"], r["ivaRete"], r["totalPagar"]) == (D("45.20"), D("0.40"), D("44.80"))
	assert (r["totalIva"], r["codigoRetencionMH"], r["condicionOperacion"]) == (0, None, 2)
	assert problemas(d) == []


def test_datos_que_salen_del_credito_fiscal():
	o = original()
	d = nota(original=o)
	assert d["documentoRelacionado"] == [
		{
			"tipoDocumento": "03",
			"tipoGeneracion": 2,
			"numeroDocumento": CODIGO,
			"fechaEmision": o["identificacion"]["fecEmi"],
		}
	]
	assert (d["receptor"]["tipoDocumento"], d["receptor"]["numDocumento"]) == ("36", o["receptor"]["nit"])
	assert d["receptor"]["nrc"] == o["receptor"]["nrc"] and "nit" not in d["receptor"]
	assert d["identificacion"]["version"] == 4 and d["identificacion"]["tipoDte"] == "05"
	assert d["identificacion"]["fusion"] is None
	assert "otrosDocumentos" not in d and "pagos" not in d["resumen"] and "codEstable" not in d["emisor"]


def test_percepcion_solo_en_bienes():
	d = nota([l(-40, cantidad=-2, precio=20), l(-10, cantidad=-1, precio=10, tipo=2)], percibe=True)
	assert [c["ivaPerci"] for c in d["cuerpoDocumento"]] == [D("0.40"), 0]
	assert (d["resumen"]["ivaPerci"], d["resumen"]["totalPagar"]) == (D("0.40"), D("56.90"))
	assert problemas(d) == []


def test_el_descuento_de_la_factura_se_reparte_en_las_lineas():
	"""Sin IVA incluido, un descuento de 11.30 sobre el total con IVA rebaja 10.00 de los 100.00 de ventas."""
	lineas = [l(-60, cantidad=-3, precio=20), l(-40, cantidad=-1, precio=40)]
	d = nota(lineas, descuento=D("-11.30"))
	assert [c["ventaGravada"] for c in d["cuerpoDocumento"]] == [D(54), D(36)]
	assert [c["montoDescu"] for c in d["cuerpoDocumento"]] == [D(6), D(4)]
	assert (d["resumen"]["totalGravada"], d["resumen"]["totalPagar"]) == (D("90.00"), D("101.70"))
	assert problemas(d) == []
	sobre_la_venta = nota(lineas, descuento=D(-10), descuento_con_iva=False)
	assert sobre_la_venta["resumen"]["totalGravada"] == D("90.00")


def test_descuento_con_lineas_exentas():
	"""El descuento sobre el total pesa el IVA de cada línea: 10 % de 113.00 + 50.00."""
	d = nota(
		[l(-100, cantidad=-1, precio=100), l(-50, cantidad=-1, precio=50, tasa=0)], descuento=D("-16.30")
	)
	assert [(c["ventaGravada"], c["ventaExenta"]) for c in d["cuerpoDocumento"]] == [(D(90), 0), (0, D(45))]
	assert d["cuerpoDocumento"][1]["tributos"] is None and problemas(d) == []


def test_el_precio_es_el_de_la_linea_ya_rebajado():
	"""Una rebaja de 1.00 por silla: cantidad 10 y precio 1.00. El precio de lista no va en la nota."""
	(c,) = nota([l(-10, cantidad=-10, precio=20, descuento=-190)])["cuerpoDocumento"]
	assert (c["cantidad"], c["precioUni"], c["montoDescu"], c["ventaGravada"]) == (10, D(1), 0, D(10))


def test_la_retencion_de_la_linea_conserva_sus_decimales():
	d = nota([l("-10.005", cantidad=-1)], agente_retencion=True, percibe=True)
	(c,) = d["cuerpoDocumento"]
	assert (c["ivaRete"], c["ivaPerci"]) == (D("0.10005"), D("0.10005"))
	assert (d["resumen"]["ivaRete"], d["resumen"]["ivaPerci"]) == (D("0.10"), D("0.10"))


def test_una_devolucion_en_cero_no_falla_al_calcular():
	_, resumen = notas.calcular({"lineas": [l(0, cantidad=0)], "iva_incluido": False})
	assert resumen["totalPagar"] == 0


def test_iva_incluido():
	d = nota([l("-22.60", cantidad=-1, precio="22.60")], iva_incluido=True)
	assert (d["resumen"]["totalGravada"], d["resumen"]["totalPagar"]) == (D("20.00"), D("22.60"))
	assert problemas(d) == []


def test_revisiones_propias_de_la_nota():
	d = nota()
	d["cuerpoDocumento"][0]["numeroDocumento"] = CODIGO.replace(CODIGO[0], "F", 1)
	d["resumen"]["ivaRete"] = D(1)
	assert {
		("cuerpoDocumento.0.numeroDocumento", "no es el documento relacionado de la nota"),
		("resumen.ivaRete", "no es la suma de las líneas"),
	} <= set(problemas(d))


ESTADOS_CON_ERROR = {
	"sin factura": (
		{"factura": None, "estado": None},
		"DTE-NOTA-02: Esta devolución no dice a qué factura corresponde. Créala desde la factura original, con el botón "
		"«Nota de crédito».",
	),
	"sin DTE": (
		{"estado": None},
		"DTE-NOTA-02: La factura SINV-1 no tiene un DTE emitido por el conector, y una devolución solo ajusta uno. "
		"Documenta el ajuste desde el Sitio de Emisores del MH o consulta con tu contador.",
	),
	"otro ambiente": (
		{"mismo_ambiente": False},
		"DTE-NOTA-02: El DTE de la factura SINV-1 es de otro ambiente del MH: una nota se emite en el mismo ambiente.",
	),
	"rechazado": (
		{"estado": estados.RECHAZADO},
		"DTE-NOTA-02: El MH rechazó el crédito fiscal de la factura SINV-1. Corrige primero el crédito fiscal.",
	),
	"invalidado": (
		{"estado": estados.INVALIDADO},
		"DTE-NOTA-02: El crédito fiscal de la factura SINV-1 está invalidado: ya no se ajusta con una nota.",
	),
}


@pytest.mark.parametrize("cambio,mensaje", ESTADOS_CON_ERROR.values(), ids=ESTADOS_CON_ERROR)
def test_error_original(cambio, mensaje):
	o = {"factura": "SINV-1", "estado": estados.PROCESADO, "mismo_ambiente": True}
	assert notas.error_original({**o, **cambio}) == mensaje


def test_original_que_se_puede_ajustar():
	o = {"factura": "SINV-1", "mismo_ambiente": True}
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA, estados.PROCESADO):
		assert notas.error_original({**o, "estado": estado}) is None
	descartado = notas.error_original({**o, "estado": estados.DESCARTADO})
	assert descartado == ESTADOS_CON_ERROR["sin DTE"][1]


def test_plazo_de_tres_meses():
	assert notas.limite(FECHA) == datetime.date(2027, 3, 19)
	assert notas.limite(datetime.date(2026, 11, 30)) == datetime.date(2027, 2, 28)
	assert notas.error_plazo("SINV-1", FECHA, datetime.date(2027, 3, 19)) is None
	assert notas.error_plazo("SINV-1", FECHA, datetime.date(2027, 3, 20)) == (
		"DTE-NOTA-03: El crédito fiscal de la factura SINV-1 es del 19/12/2026, y una nota se emite como máximo tres meses "
		"después: el plazo venció el 19/03/2027. Consulta con tu contador cómo documentar este ajuste."
	)


def test_tope_de_las_notas():
	ccf = original(descuento=D("22.60"))["resumen"]
	assert notas.montos(ccf) == (D("180.00"), D("23.40"))  # las ventas, ya con el descuento de la factura
	una = nota()["resumen"]
	otras = [
		("05", estados.PROCESADO, una),
		("05", estados.PENDIENTE, una),
		("05", estados.RECHAZADO, una),
		("05", estados.INVALIDADO, una),
		("05", estados.DESCARTADO, una),
	]
	assert notas.por_acreditar(ccf, []) == (D("180.00"), D("23.40"))
	assert notas.por_acreditar(ccf, otras) == (D("100.00"), D("13.00"))
	assert notas.error_tope("SINV-1", una, (D("40.00"), D("5.20"))) is None
	mensaje = (
		"DTE-NOTA-04: Esta nota acredita USD 40.00 de ventas y USD 5.20 de IVA, y al crédito fiscal de la factura SINV-1 le "
		"quedan por acreditar USD {} de ventas y USD {} de IVA. Reduce las cantidades o los precios de la nota."
	)
	assert notas.error_tope("SINV-1", una, (D("39.99"), D("5.20"))) == mensaje.format("39.99", "5.20")
	assert notas.error_tope("SINV-1", una, (D("40.00"), D("5.19"))) == mensaje.format("40.00", "5.19")


def test_la_devolucion_completa_no_pasa_por_un_centavo():
	"""El descuento de 19.90, redondeado en el resumen del crédito fiscal y por línea en la nota, daría 3,922.86."""
	precios = [(5, "62.27", 13), (2, "787.04", 13), (6, "333.84", 13), (3, "17.34", 0)]

	def lineas(signo):
		return [l(signo * n * D(p), cantidad=signo * n, precio=p, tasa=t) for n, p, t in precios]

	ccf = original(lineas=lineas(1), descuento=D("19.90"))
	quedan = notas.montos(ccf["resumen"])
	assert quedan[0] == D("3922.85")
	devolucion = {"lineas": lineas(-1), "original": ccf, "descuento": D("-19.90")}
	assert notas.montos(nota(**devolucion)["resumen"])[0] == D("3922.86")
	d = nota(**devolucion, quedan=quedan)
	assert notas.montos(d["resumen"]) == quedan
	assert d["resumen"]["montoTotalOperacion"] == ccf["resumen"]["montoTotalOperacion"]
	assert problemas(d) == [] and notas.error_tope("SINV-1", d["resumen"], quedan) is None


def test_el_centavo_sale_de_la_linea_mayor():
	"""En lineas y precios como vienen de ERPNext: con el IVA incluido, un centavo de ventas son 1.13."""
	lineas = [l("-5.65", precio="5.65"), l("-22.60", precio="22.60"), l("-11.30", precio="11.30")]
	d = nota(lineas, iva_incluido=True, quedan=(D("34.99"), D("4.54")))
	assert [c["ventaGravada"] for c in d["cuerpoDocumento"]] == [D(5), D("19.99"), D(10)]
	assert [c["montoDescu"] for c in d["cuerpoDocumento"]] == [0, D("0.01"), 0]
	assert notas.montos(d["resumen"]) == (D("34.99"), D("4.54"))  # el 13 % es 4.55
	assert d["resumen"]["montoTotalOperacion"] == D("39.53") and problemas(d) == []
	(c,) = nota(quedan=(D("39.99"), D("5.20")))["cuerpoDocumento"]
	assert (c["ventaGravada"], c["montoDescu"]) == (D("39.99"), D("0.01"))
	exenta = nota([l(-50, precio=50, tasa=0)], iva_incluido=True, quedan=(D("49.99"), D(0)))
	assert exenta["cuerpoDocumento"][0]["ventaExenta"] == D("49.99")


@pytest.mark.parametrize("quedan", [(D("39.98"), D("5.20")), (D("40.00"), D("5.18")), (D(50), D(7))])
def test_fuera_de_la_holgura_la_nota_no_cambia(quedan):
	assert notas.montos(nota(quedan=quedan)["resumen"]) == (D("40.00"), D("5.20"))


def test_el_iva_cede_un_centavo_solo_dentro_de_la_holgura():
	d = nota(quedan=(D("40.00"), D("5.19")))
	assert notas.montos(d["resumen"]) == (D("40.00"), D("5.19")) and problemas(d) == []
	assert d["resumen"]["montoTotalOperacion"] == D("45.19")
	hacia_abajo = nota([l("-10.01", precio="10.01")], quedan=(D("10.01"), D("1.29")))  # el 13 % es 1.3013
	assert notas.montos(hacia_abajo["resumen"]) == (D("10.01"), D("1.30"))


def test_montos_sin_iva():
	exenta = nota([l(-50, cantidad=-1, precio=50, tasa=0)])["resumen"]
	assert notas.montos(exenta) == (D("50.00"), 0)


@pytest.mark.parametrize(
	"cambio,ofrece",
	[
		({}, True),
		({"estado": estados.PENDIENTE}, False),
		({"habilitado": False}, False),
		({"puede_crear": False}, False),
		({"en_invalidacion": True}, False),
		({"hoy": datetime.date(2027, 3, 19)}, True),
		({"hoy": datetime.date(2027, 3, 20)}, False),
		({"quedan": (D(0), D(0))}, False),
		({"quedan": (D("0.01"), D(0))}, True),
	],
)
def test_cuando_se_ofrece_la_nota(cambio, ofrece):
	c = {
		"estado": estados.PROCESADO,
		"habilitado": True,
		"puede_crear": True,
		"en_invalidacion": False,
		"emision": FECHA,
		"hoy": FECHA,
		"quedan": (D(100), D(13)),
	}
	assert notas.se_ofrece({**c, **cambio}) is ofrece


def test_espera_del_sello_del_original():
	assert notas.espera(estados.PROCESADO) is None
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA):
		assert notas.espera(estado) == "Esperando el sello del documento original"
	for estado in (estados.RECHAZADO, estados.DESCARTADO, estados.INVALIDADO):
		assert notas.espera(estado) == "DTE-NOTA-05"
	assert notas.msg_nota_05("SINV-2", "SINV-1", estados.RECHAZADO) == (
		"DTE-NOTA-05: La nota SINV-2 esperaba el sello del crédito fiscal de la factura SINV-1, y ese crédito fiscal quedó "
		"Rechazado. Cancela la nota, corrige el crédito fiscal y crea la nota de nuevo desde él."
	)
	assert notas.msg_nota_05("SINV-2", "SINV-1", estados.INVALIDADO) == (
		"DTE-NOTA-05: La nota SINV-2 esperaba el sello del crédito fiscal de la factura SINV-1, y ese crédito fiscal quedó "
		"Invalidado. Cancela la nota: ese crédito fiscal ya no se ajusta."
	)


def test_valor_ajustado():
	assert notas.valor_ajustado(D(226), []) == D(226)
	sobre_la_factura = [
		("05", estados.PROCESADO, D("45.20")),
		("05", estados.CONTINGENCIA, D(10)),
		("05", estados.RECHAZADO, D(100)),
	]
	assert notas.valor_ajustado(D(226), sobre_la_factura) == D("170.80")
