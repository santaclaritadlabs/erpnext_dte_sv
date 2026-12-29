"""Notas de crédito y de débito (ESP-010): cálculo sobre el documento de ERPNext, armado, cuándo se emite y valor ajustado."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, nde, notas, validacion
from tests_reglas.erpnext import con_total
from tests_reglas.test_ccf import documento_ccf
from tests_reglas.test_fe import EMISOR, IDENT, l
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

CODIGO = "0B3D2C1A-0000-4000-8000-0000000000AB"
FECHA = datetime.date(2026, 12, 19)


def original(**kw):
	d = documento_ccf(**kw)
	d["identificacion"]["codigoGeneracion"] = CODIGO
	return rd.leer(rd.compacto(d))


def nota(lineas=None, regla=notas, **kw):
	credito_fiscal = kw.pop("original", None) or original()
	tipo = regla.FIJOS["tipoDte"][0]
	return regla.armar(
		{
			"identificacion": {**IDENT, "numeroControl": f"DTE-{tipo}-M001P001-000000000000007"},
			"emisor": EMISOR,
			"original": credito_fiscal,
			**con_total({"lineas": lineas or [l(-40, cantidad=-2, precio=20)], "iva_incluido": False, **kw}),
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


def test_recargo_por_pago_atrasado():
	"""El ejemplo de la maqueta: un cargo de 4.48, con su IVA y la retención del crédito fiscal."""
	d = nota([l("4.48", cantidad=1, precio="4.48", tipo=2)], nde, agente_retencion=True)
	r = d["resumen"]
	assert (r["totalGravada"], r["tributos"][0]["valor"], r["ivaRete"]) == (D("4.48"), D("0.58"), D("0.04"))
	assert r["totalPagar"] == D("5.02") and r["numPagoElectronico"] is None
	assert (d["identificacion"]["tipoDte"], d["identificacion"]["version"]) == ("06", 4)
	assert d["cuerpoDocumento"][0]["numeroDocumento"] == CODIGO
	assert "numPagoElectronico" not in nota()["resumen"]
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


@pytest.mark.parametrize("regla,signo", [(notas, -1), (nde, 1)])
def test_ajuste_de_precio_con_cantidad_cero(regla, signo):
	"""ERPNext cobra como una unidad la línea con cantidad 0."""
	d = nota([l(signo * 5, cantidad=0, precio=5)], regla)
	(c,) = d["cuerpoDocumento"]
	assert (c["cantidad"], c["precioUni"], c["ventaGravada"]) == (1, D(5), D(5))
	assert problemas(d) == []


def test_la_retencion_de_la_linea_conserva_sus_decimales():
	d = nota([l("-10.005", cantidad=-1)], agente_retencion=True, percibe=True)
	(c,) = d["cuerpoDocumento"]
	assert (c["ivaRete"], c["ivaPerci"]) == (D("0.10005"), D("0.10005"))
	assert (d["resumen"]["ivaRete"], d["resumen"]["ivaPerci"]) == (D("0.10"), D("0.10"))


def test_una_devolucion_en_cero_no_falla_al_calcular():
	_, resumen = notas.calcular({"lineas": [l(0, cantidad=0)], "iva_incluido": False, "total": D(0)})
	assert resumen["totalPagar"] == 0


def test_iva_incluido():
	d = nota([l("-22.60", cantidad=-1, precio="22.60")], iva_incluido=True)
	assert (d["resumen"]["totalGravada"], d["resumen"]["totalPagar"]) == (D("20.00"), D("22.60"))
	assert problemas(d) == []


def test_revisiones_propias_de_la_nota():
	d = nota()
	d["cuerpoDocumento"][0]["numeroDocumento"] = CODIGO.replace(CODIGO[0], "F", 1)
	d["resumen"] |= {"ivaRete": D(1), "ivaPerci": D(1)}
	assert {
		("cuerpoDocumento.0.numeroDocumento", "no es el documento relacionado"),
		("resumen.ivaRete", "no es la suma de las líneas"),
		("resumen.ivaPerci", "no es la suma de las líneas"),
	} <= set(problemas(d))


ORIGINAL = {
	"condicion": conf.DEVOLUCION,
	"factura": "SINV-1",
	"tipo": "03",
	"mismo_cliente": True,
	"mismo_ambiente": True,
}
ESTADOS_CON_ERROR = {
	"sin factura": (
		{"factura": None, "estado": None},
		"DTE-NOTA-02: Esta devolución no dice a qué factura corresponde. Créala desde la factura original, con el botón "
		"«Nota de crédito» o «Retorno».",
	),
	"sin DTE": (
		{"estado": None},
		"DTE-NOTA-02: La factura SINV-1 no tiene un DTE emitido por el conector, y una devolución solo ajusta uno. "
		"Documenta el ajuste desde el Sitio de Emisores del MH o consulta con tu contador.",
	),
	"cargo sin factura": (
		{"factura": None, "estado": None, "condicion": conf.DEBITO},
		"DTE-NOTA-02: Esta nota de débito no dice a qué factura corresponde. Créala desde la factura original, con el botón "
		"«Nota de débito».",
	),
	"cargo sin DTE": (
		{"estado": None, "condicion": conf.DEBITO},
		"DTE-NOTA-02: La factura SINV-1 no tiene un DTE emitido por el conector, y una nota de débito solo ajusta uno. "
		"Documenta el ajuste desde el Sitio de Emisores del MH o consulta con tu contador.",
	),
	"una nota sobre otra": (
		{"tipo": "06"},
		"DTE-NOTA-02: La factura SINV-1 es una nota, y una nota solo ajusta un crédito fiscal. Haz el ajuste desde el "
		"crédito fiscal, o invalida esa nota.",
	),
	"una nota sobre un retorno": (
		{"tipo": "18", "condicion": conf.DEBITO},
		"DTE-NOTA-02: La factura SINV-1 es un retorno, que no se ajusta. Si está mal, invalida ese retorno.",
	),
	"otro cliente": (
		{"mismo_cliente": False},
		"DTE-NOTA-02: La factura SINV-1 es de otro cliente o de otra empresa. Usa el cliente y la empresa de la factura "
		"original.",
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
	assert notas.error_original({**ORIGINAL, "estado": estados.PROCESADO, **cambio}) == mensaje


def test_original_que_se_puede_ajustar():
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA, estados.PROCESADO):
		assert notas.error_original({**ORIGINAL, "estado": estado}) is None
	descartado = notas.error_original({**ORIGINAL, "estado": estados.DESCARTADO})
	assert descartado == ESTADOS_CON_ERROR["sin DTE"][1]


def test_una_factura_no_admite_nota_de_debito():
	assert notas.error_sin_nota_de_debito(conf.DEVOLUCION, "SINV-1", conf.FACTURA) is None
	assert notas.error_sin_nota_de_debito(conf.DEBITO, "SINV-1", conf.CREDITO_FISCAL) is None
	assert notas.error_sin_nota_de_debito(conf.DEBITO, "SINV-1", conf.FACTURA) == (
		"DTE-NOTA-01: La factura SINV-1 tiene un DTE de tipo factura, que no admite notas de débito. Si se cobró de menos, "
		"invalida esa factura con el motivo 3 y emite otra con el valor correcto."
	)
	assert "tiene un DTE de tipo factura de exportación, que no admite" in notas.error_sin_nota_de_debito(
		conf.DEBITO, "SINV-1", conf.EXPORTACION
	)


def test_plazo_de_tres_meses():
	assert notas.limite(FECHA) == datetime.date(2027, 3, 19)
	assert notas.limite(datetime.date(2026, 11, 30)) == datetime.date(2027, 2, 28)
	hasta = datetime.date(2027, 3, 19)
	assert notas.error_plazo("SINV-1", FECHA, hasta, hasta) is None
	assert notas.error_plazo("SINV-1", FECHA, datetime.date(2027, 3, 20), hasta) == (
		"DTE-NOTA-03: El crédito fiscal de la factura SINV-1 es del 19/12/2026, y una nota se emite como máximo tres meses "
		"después: el plazo venció el 19/03/2027. Consulta con tu contador cómo documentar este ajuste."
	)


def test_tope_de_las_notas():
	ccf = original(descuento=D("22.60"))["resumen"]
	assert notas.montos(ccf) == (D("180.00"), D("23.40"), 0)  # las ventas, ya con el descuento de la factura
	una = nota()["resumen"]
	otras = [
		("05", estados.PROCESADO, una),
		("05", estados.PENDIENTE, una),
		("05", estados.RECHAZADO, una),
		("05", estados.INVALIDADO, una),
		("05", estados.DESCARTADO, una),
		("06", estados.PROCESADO, una),  # una nota de débito no cambia lo que se puede acreditar
	]
	assert notas.por_acreditar(ccf, []) == (D("180.00"), D("23.40"), 0)
	assert notas.por_acreditar(ccf, otras) == (D("100.00"), D("13.00"), 0)
	assert notas.error_tope("SINV-1", una, (D("40.00"), D("5.20"), 0)) is None
	mensaje = (
		"DTE-NOTA-04: Esta nota acredita USD 40.00 de ventas y USD 5.20 de IVA, y al crédito fiscal de la factura SINV-1 le "
		"quedan por acreditar USD {} de ventas y USD {} de IVA. Reduce las cantidades o los precios de la nota."
	)
	assert notas.error_tope("SINV-1", una, (D("39.99"), D("5.20"), 0)) == mensaje.format("39.99", "5.20")
	assert notas.error_tope("SINV-1", una, (D("40.00"), D("5.19"), 0)) == mensaje.format("40.00", "5.19")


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
	d = nota(**devolucion, previas=[])
	assert notas.montos(d["resumen"]) == quedan
	assert d["resumen"]["montoTotalOperacion"] == ccf["resumen"]["montoTotalOperacion"]
	assert problemas(d) == [] and notas.error_tope("SINV-1", d["resumen"], quedan) is None


def por_partes(cantidades, regla=nota, montos=notas.montos, **venta):
	"""Los montos de devoluciones sucesivas de una venta, y los que deja sin ajustar."""
	precio, tasa = D(venta.pop("precio")), venta.pop("tasa", 13)

	def linea(n):
		return [l(n * precio, cantidad=n, precio=precio, tasa=tasa)]

	o = venta.pop("original")(lineas=linea(sum(cantidades)), **venta)
	previas = []
	for n in cantidades:
		d = regla(linea(-n), original=o, previas=previas, iva_incluido=venta["iva_incluido"])
		assert problemas(d) == []
		previas.append(d)
	partes = [montos(p["resumen"]) for p in previas]
	return partes, [total - sum(parte[i] for parte in partes) for i, total in enumerate(montos(o["resumen"]))]


def test_las_devoluciones_parciales_suman_el_credito_fiscal():
	"""El 13 % de 12.50 es 1.625: si cada nota lo redondeara por su cuenta, la cuarta no cabría."""
	partes, falta = por_partes([1, 1, 1, 1], original=original, precio="12.50", iva_incluido=False)
	assert [iva for _, iva, _ in partes] == [D("1.63"), D("1.62"), D("1.63"), D("1.62")]
	assert falta == [0, 0, 0]


@pytest.mark.parametrize("precio", ["3.50", "12.50", "0.03", "7.77", "19.99"])
@pytest.mark.parametrize("cantidades", [[1] * 9, [4, 1, 3], [2, 5, 5]])
def test_con_el_iva_incluido_las_notas_tambien_suman_el_credito_fiscal(precio, cantidades):
	partes, falta = por_partes(cantidades, original=original, precio=precio, iva_incluido=True)
	assert falta == [0, 0, 0]
	for n, (ventas, iva, _) in zip(cantidades, partes, strict=True):
		assert abs(ventas + iva - n * D(precio)) <= rd.DOS  # si no, DTE-JSON-01


@pytest.mark.parametrize(
	"precio,cantidades,esperado",
	[
		("1.50", [1, 1], [("1.33", "0.17"), ("1.32", "0.17")]),
		("1.26", [1, 2], [("1.12", "0.14"), ("2.23", "0.29")]),
	],
)
def test_el_centavo_del_total_se_reparte_entre_ventas_e_iva(precio, cantidades, esperado):
	partes, _ = por_partes(cantidades, original=original, precio=precio, iva_incluido=True)
	assert partes == [(D(ventas), D(iva), 0) for ventas, iva in esperado]


def test_devolver_una_parte_con_iva_incluido_y_descuento():
	"""De 11 unidades a 3.22 con 3.21 % de descuento vuelven 7: son 21.81. Con 19.31 de ventas el IVA sería 2.50, a más de un
	centavo del 13 %: el centavo pasa al IVA."""
	venta = {"iva_incluido": True, "descuento_con_iva": False, "porcentaje": D("3.21")}
	o = original(lineas=[l("35.42", cantidad=11, precio="3.22")], descuento=D("1.01"), **venta)
	assert notas.montos(o["resumen"]) == (D("30.34"), D("3.94"), 0)
	siete = nota(
		[l("-22.54", cantidad=-7, precio="3.22")], original=o, previas=[], descuento=D("-0.64"), **venta
	)
	assert notas.montos(siete["resumen"]) == (D("19.30"), D("2.51"), 0) and problemas(siete) == []
	assert siete["resumen"]["montoTotalOperacion"] == D("21.81")
	resto = nota(
		[l("-12.88", cantidad=-4, precio="3.22")], original=o, previas=[siete], descuento=D("-0.37"), **venta
	)
	assert notas.montos(resto["resumen"]) == (D("11.04"), D("1.43"), 0) and problemas(resto) == []


@pytest.mark.parametrize(
	"precio,descuento,su_descuento,esperado",
	[("5.14", "0.77", "0.51", ("9.76", "1.27")), ("6.68", "1.00", "0.67", ("12.70", "1.65"))],
)
def test_el_centavo_pasa_de_las_ventas_al_iva_o_al_reves(precio, descuento, su_descuento, esperado):
	"""Dos de tres unidades con 5 % de descuento, sin IVA en el precio."""
	p, venta = D(precio), {"descuento_con_iva": False, "porcentaje": D(5)}
	o = original(lineas=[l(3 * p, cantidad=3, precio=p)], descuento=D(descuento), **venta)
	d = nota([l(-2 * p, cantidad=-2, precio=p)], original=o, previas=[], descuento=-D(su_descuento), **venta)
	assert notas.montos(d["resumen"]) == (*map(D, esperado), 0) and problemas(d) == []


def test_las_lineas_de_la_nota_no_cambian_por_el_centavo():
	o = original(lineas=[l(50, precio=50, tasa=0), l(50, precio=50)])
	o["resumen"]["totalExenta"] = o["resumen"]["totalGravada"] = D("49.99")
	o["resumen"]["tributos"][0]["valor"] = D("6.49")
	d = nota([l(-50, precio=50, tasa=0), l(-50, precio=50)], original=o, previas=[])
	assert [c["ventaExenta"] + c["ventaGravada"] for c in d["cuerpoDocumento"]] == [50, 50]
	assert (d["resumen"]["totalExenta"], d["resumen"]["totalGravada"]) == (D("49.99"), D("49.99"))
	assert notas.montos(d["resumen"]) == (D("99.98"), D("6.49"), 0) and problemas(d) == []
	assert d["resumen"]["montoTotalOperacion"] == D("106.47")


def test_las_notas_se_reparten_los_centavos_que_faltan():
	"""El crédito fiscal quedó un centavo por debajo de sus líneas en ventas y otro en IVA: cada nota cede uno."""
	o = original(lineas=[l(100, cantidad=2, precio=50)])
	o["resumen"]["totalGravada"], o["resumen"]["tributos"][0]["valor"] = D("99.99"), D("12.99")
	una = nota([l(-50, precio=50)], original=o, previas=[])
	otra = nota([l(-50, precio=50)], original=o, previas=[una])
	assert [notas.montos(n["resumen"]) for n in (una, otra)] == [
		(D("49.99"), D("6.50"), 0),
		(50, D("6.49"), 0),
	]


def test_fuera_de_la_holgura_la_nota_no_se_valida():
	o = original(lineas=[l(50, precio=50)])
	o["resumen"]["totalGravada"], o["resumen"]["tributos"][0]["valor"] = D("49.98"), D("6.49")
	r = nota([l(-50, precio=50)], original=o, previas=[])["resumen"]
	assert notas.montos(r) == (D("49.99"), D("6.49"), 0)
	assert notas.error_tope("SINV-1", r, (D("49.98"), D("6.49"), 0))


def test_sin_saldo_la_nota_muestra_sus_montos_sin_ajustar():
	o = original(lineas=[l(50, precio=50)])
	casos = (("50.02", "50.01", "6.50"), ("50.03", "50.03", "6.50"), ("60", "60", "7.80"))
	for cuanto, ventas, iva in casos:
		r = nota([l(-D(cuanto), precio=D(cuanto))], original=o, previas=[])["resumen"]
		assert notas.montos(r) == (D(ventas), D(iva), 0)
		assert notas.error_tope("SINV-1", r, notas.montos(o["resumen"]))


def test_la_nota_no_pasa_de_un_centavo_sobre_sus_lineas():
	"""56.51 con IVA son 50.00885 sin él: aunque al crédito fiscal le queden 50.03, la nota llega a 50.01."""
	o = original(lineas=[l("56.51", precio="56.51")], iva_incluido=True)
	o["resumen"]["totalGravada"] = D("50.03")
	r = nota([l("-56.51", precio="56.51")], original=o, previas=[], iva_incluido=True)["resumen"]
	assert notas.montos(r) == (D("50.01"), D("6.50"), 0)


def test_un_descuento_cambiado_a_mano_no_sigue_al_original():
	"""El original rebajó 10.00: hasta dos centavos de diferencia son redondeos de ERPNext."""
	o = original(lineas=[l(100, precio=100, tasa=0)], descuento=D(10))
	for descuento, venta in (("-10.02", "90"), ("-10.03", "89.97"), ("-60", "40")):
		d = nota([l(-100, precio=100, tasa=0)], original=o, previas=[], descuento=D(descuento))
		assert d["cuerpoDocumento"][0]["ventaExenta"] == D(venta)


def test_el_porcentaje_de_descuento_se_reparte_sin_redondear():
	"""El 5 % de 12.30 es 0.615 y ERPNext resta 0.62 en cada devolución: cuatro suman 2.48, y la factura descontó 2.46."""
	o = original(
		lineas=[l("49.20", cantidad=4, precio="12.30")], descuento=D("2.46"), descuento_con_iva=False
	)
	previas = []
	for _ in range(4):
		una = {"descuento": D("-0.62"), "descuento_con_iva": False, "porcentaje": D(5)}
		previas.append(nota([l("-12.30", precio="12.30")], original=o, previas=previas, **una))
	assert previas[0]["cuerpoDocumento"][0]["ventaGravada"] == D("11.685")
	partes = [notas.montos(n["resumen"]) for n in previas]
	assert [ventas for ventas, *_ in partes] == [D("11.69"), D("11.68"), D("11.69"), D("11.68")]
	assert (
		tuple(map(sum, zip(*partes, strict=True))) == notas.montos(o["resumen"]) == (D("46.74"), D("6.08"), 0)
	)


def test_un_descuento_cambiado_a_mano_no_sigue_el_porcentaje():
	d = nota([l(-100, precio=100)], descuento=D(-7), descuento_con_iva=False, porcentaje=D(5))
	assert d["cuerpoDocumento"][0]["ventaGravada"] == D(93)
	d = nota([l("-12.30", precio="12.30")], descuento=D("-0.12"), descuento_con_iva=False)
	assert d["cuerpoDocumento"][0]["ventaGravada"] == D("12.18")


def test_el_iva_cede_justo_un_centavo():
	o = original(lineas=[l(50, precio=50)])
	o["resumen"]["tributos"][0]["valor"] = D("6.49")
	assert notas.montos(nota([l(-50, precio=50)], original=o, previas=[])["resumen"]) == (50, D("6.49"), 0)


def test_el_centavo_que_sobra_entre_dos_columnas():
	"""Al crédito fiscal le quedan 0.02 menos en ventas exentas: ceden un centavo cada una, o solo una si a la otra le sobra."""
	o = original(lineas=[l(50, precio=50, tasa=0), l(50, precio=50)])
	o["resumen"]["totalExenta"] = D("49.98")
	for gravada, partes in (("50", ("49.99", "49.99")), ("50.01", ("49.99", "50"))):
		o["resumen"]["totalGravada"] = D(gravada)
		r = nota([l(-50, precio=50, tasa=0), l(-50, precio=50)], original=o, previas=[])["resumen"]
		assert (r["totalExenta"], r["totalGravada"]) == tuple(map(D, partes))
		assert r["subTotalVentas"] == sum(map(D, partes))


def test_montos_sin_iva():
	exenta = nota([l(-50, cantidad=-1, precio=50, tasa=0)])["resumen"]
	assert notas.montos(exenta) == (D("50.00"), 0, 0)


@pytest.mark.parametrize(
	"cambio,ofrece",
	[
		({}, ["05", "06"]),
		({"estado": estados.PENDIENTE}, []),
		({"habilitadas": []}, []),
		({"habilitadas": ["06"]}, ["06"]),
		({"puede_crear": False}, []),
		({"en_invalidacion": True}, []),
		({"hoy": datetime.date(2027, 3, 19)}, ["05", "06"]),
		({"hoy": datetime.date(2027, 3, 20)}, []),
		({"quedan": (D(0), D(0), 0)}, ["06"]),
		({"quedan": (D("0.01"), D(0), 0)}, ["05", "06"]),
		({"habilitadas": ["18"], "quedan": (D("0.01"),)}, ["18"]),
		({"habilitadas": ["18"], "quedan": (D(0),)}, []),
	],
)
def test_notas_que_se_ofrecen(cambio, ofrece):
	c = {
		"estado": estados.PROCESADO,
		"habilitadas": ["05", "06"],
		"puede_crear": True,
		"en_invalidacion": False,
		"limite": datetime.date(2027, 3, 19),
		"hoy": FECHA,
		"quedan": (D(100), D(13), 0),
	}
	assert notas.se_ofrecen({**c, **cambio}) == ofrece


def test_espera_del_sello_del_original():
	assert notas.espera(estados.PROCESADO) is None
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA):
		assert notas.espera(estado) == "Esperando el sello del documento original"
	for estado in (estados.RECHAZADO, estados.DESCARTADO, estados.INVALIDADO):
		assert notas.espera(estado) == notas.NO_HABRA_SELLO
	assert notas.msg_original_rechazado("SINV-2", "SINV-1", estados.RECHAZADO) == (
		"DTE-NOTA-05: La nota SINV-2 esperaba el sello del crédito fiscal de la factura SINV-1, y ese crédito fiscal quedó "
		"Rechazado. Cancela la nota, corrige el crédito fiscal y crea la nota de nuevo desde él."
	)
	assert notas.msg_original_rechazado("SINV-2", "SINV-1", estados.INVALIDADO) == (
		"DTE-NOTA-05: La nota SINV-2 esperaba el sello del crédito fiscal de la factura SINV-1, y ese crédito fiscal quedó "
		"Invalidado. Cancela la nota: ese crédito fiscal ya no se ajusta."
	)


def test_valor_ajustado():
	assert notas.valor_ajustado(D(226), []) == D(226)
	sobre_la_factura = [
		("05", estados.PROCESADO, D("45.20")),
		("05", estados.CONTINGENCIA, D(10)),
		("06", estados.PROCESADO, D(5)),
		("05", estados.RECHAZADO, D(100)),
	]
	assert notas.valor_ajustado(D(113), [("18", estados.PROCESADO, D(13))]) == D(100)
	assert notas.valor_ajustado(D(226), sobre_la_factura) == D("175.80")
