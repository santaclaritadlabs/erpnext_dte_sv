"""La propina y los cargos sin impuesto (ESP-020)."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import calculo, cargos, relacionados, validacion
from erpnext_dte_sv.reglas import documento as rd
from tests_reglas import test_ccf, test_fe
from tests_reglas.test_fe import l
from tests_reglas.test_relacionados import NOTA_A

PROPINA = {"descripcion": "Propina", "monto": D(3)}
LAMPARA = {"descripcion": "Indemnización por la lámpara", "monto": D("20.005")}
CENA = l(30)
A_CREDITO = {"condicion": "2", "saldo": D(1), "dias": 30}


def factura(lineas, **kw):
	return test_fe.doc(
		lineas, iva_incluido=False, receptor=test_ccf.receptor(), cargos=[PROPINA], **A_CREDITO, **kw
	)


def credito_fiscal(lineas, **kw):
	return test_ccf.documento_ccf(lineas, cargos=[PROPINA], **A_CREDITO, **kw)


@pytest.mark.parametrize(("armar", "iva"), [(factura, {"ivaItem": 0}), (credito_fiscal, {})])
def test_la_propina_es_un_item_sin_venta(armar, iva):
	d = armar([CENA])
	assert d["cuerpoDocumento"][1] == {
		"numItem": 2,
		"tipoItem": 2,
		"numeroDocumento": None,
		"cantidad": 1,
		"codigo": None,
		"codTributo": None,
		"uniMedida": 99,
		"descripcion": "Propina",
		"precioUni": 0,
		"montoDescu": 0,
		"ventaNoSuj": 0,
		"ventaExenta": 0,
		"ventaGravada": 0,
		"tributos": None,
		"psv": 0,
		"noGravado": D("3.00"),
		**iva,
	}
	r = d["resumen"]
	assert (r["montoTotalOperacion"], r["totalNoGravado"], r["totalPagar"]) == (
		D("33.90"),
		D("3.00"),
		D("36.90"),
	)
	assert validacion.revisar(rd.compacto(d), test_ccf.CATALOGOS) == []


def test_los_cargos_no_entran_en_ninguna_base():
	"""Ni en el IVA, ni en la retención, ni en el descuento de la factura."""
	d = {"lineas": [l(200)], "iva_incluido": False, "descuento": D(20), "descuento_con_iva": False}
	_, sin = calculo.calcular({**d, "porcentaje": D(10)}, con_iva=False)
	cuerpo, con = calculo.calcular({**d, "porcentaje": D(10), "cargos": [PROPINA, LAMPARA]}, con_iva=False)
	assert [(c["numItem"], c["noGravado"]) for c in cuerpo] == [(1, 0), (2, D("3.00")), (3, D("20.01"))]
	assert con == {**sin, "totalNoGravado": D("23.01")}
	assert sin["totalNoGravado"] == 0


def test_la_revision_local_suma_los_cargos():
	d = factura([CENA])
	d["resumen"]["totalNoGravado"] = D(2)
	assert validacion.reglas(rd.leer(rd.compacto(d)), test_ccf.CATALOGOS) == [
		(
			"resumen.totalPagar",
			"no es el monto total más el IVA percibido y los cargos sin impuesto, menos el IVA y la renta retenidos",
		),
		("resumen.totalNoGravado", "no es la suma de las líneas"),
	]


def test_un_cargo_no_sale_de_una_nota_de_remision():
	cuerpo = [{"noGravado": D(0)}, {"noGravado": D(3), "numeroDocumento": None}]
	relacionados.citar(cuerpo, [NOTA_A])
	assert [c["numeroDocumento"] for c in cuerpo] == [NOTA_A.codigo, None]


@pytest.mark.parametrize(
	("modo", "con_cuenta", "se_ofrece"),
	[
		(cargos.MANUAL, "Propinas", True),
		(cargos.SUGERIDA, "Propinas", True),
		(cargos.SIN_PROPINA, "Propinas", False),
		(None, "Propinas", False),
		(cargos.SUGERIDA, None, False),
	],
)
def test_cuando_se_ofrece(modo, con_cuenta, se_ofrece):
	assert cargos.se_ofrece(modo, con_cuenta=con_cuenta) is se_ofrece


def sugerida(lineas, porcentaje=10, **kw):
	d = {"lineas": lineas, "iva_incluido": False, "descuento": D(0), "descuento_con_iva": False, **kw}
	return cargos.sugerida(*calculo.calcular({"porcentaje": D(0), **d}, con_iva=False), porcentaje)


def test_propina_sugerida():
	assert sugerida([CENA]) == D("3.00")
	assert sugerida([l("33.90")], iva_incluido=True) == D("3.00")  # sobre el precio sin IVA
	assert sugerida([l(10), l(20, tasa=0), l(30, tasa=0, no_sujeta=True)], porcentaje=12.5) == D("7.50")
	assert sugerida([CENA], descuento=D(15)) == D("1.50")  # después del descuento
	assert sugerida([CENA], porcentaje=None) == 0
	assert sugerida([l(0)]) == 0


@pytest.mark.parametrize(
	("es_nueva", "escrita", "propina", "propuesta", "queda"),
	[
		(True, 0, 0, D(3), True),  # la API no la cobró
		(True, 0, 3.0, D(3), False),  # la que propuso la pantalla
		(True, 0, 0, None, False),
		(True, 1, 3.0, D(3), True),
		(False, 0, 0, D(3), False),  # se agregaron artículos a un borrador que no tenía
		(False, 1, 0, D(3), True),
	],
)
def test_quien_decidio_la_propina(es_nueva, escrita, propina, propuesta, queda):
	assert (
		cargos.quedo_escrita(es_nueva=es_nueva, escrita=escrita, propina=propina, propuesta=propuesta)
		is queda
	)


def test_errores_de_configuracion():
	for bueno in (0.01, 10, 100):
		assert cargos.error_porcentaje(cargos.SUGERIDA, bueno) is None
	for malo in (0, None, -1, 100.01):
		assert (
			cargos.error_porcentaje(cargos.SUGERIDA, malo)
			== "El porcentaje sugerido de propina va de 0.01 a 100."
		)
	assert cargos.error_porcentaje(cargos.MANUAL, 0) is None
	assert cargos.error_sin_cuenta(cargos.SIN_PROPINA, "Hotel", con_cuenta=None) is None
	assert cargos.error_sin_cuenta(cargos.MANUAL, "Hotel", con_cuenta="Propinas") is None
	for modo in (cargos.MANUAL, cargos.SUGERIDA):
		assert cargos.error_sin_cuenta(modo, "Hotel", con_cuenta=None) == (
			"Para cobrar propina, elige antes la «Cuenta de propinas por pagar» en el Emisor DTE de Hotel."
		)
	assert cargos.error_cuenta_en_uso(None) is None
	assert cargos.error_cuenta_en_uso("P001 · Caja 1") == (
		"El punto de venta P001 · Caja 1 cobra propina y necesita la «Cuenta de propinas por pagar». Cámbialo antes a «Sin propina»."
	)


def test_errores_de_las_cuentas():
	assert cargos.error_cuenta_de_propinas("Ventas - H", es_pasivo=True) is None
	assert cargos.error_cuenta_de_propinas("Ventas - H", es_pasivo=False) == (
		"La «Cuenta de propinas por pagar» tiene que ser de pasivo, porque ese dinero es de los empleados. Cambia la cuenta Ventas - H."
	)
	assert cargos.error_cuenta("59", 0) is None
	assert cargos.error_cuenta(None, 1) is None
	assert cargos.error_cuenta("59", 1) == (
		"Una cuenta con «Tributo del MH» no puede ser también «Cargo sin impuesto». Quita uno de los dos."
	)


def test_filas_de_propina_cambiadas():
	assert cargos.error_fila_de_propina(D(3), D(3), None) is None
	assert cargos.error_fila_de_propina(D(3), D(3), "Servicio") == (
		"DTE-CARGO-07: La fila de impuestos «Servicio» usa la cuenta de propinas. Quítala y escribe el monto en «Propina»."
	)
	assert cargos.error_fila_de_propina(D(0), D(50), None) == (
		"DTE-CARGO-07: El campo «Propina» dice USD 0.00 y su fila de impuestos USD 50.00. Guarda la factura antes de validarla."
	)


def test_un_descuento_mayor_que_lo_vendido():
	resumen = {"totalNoGravado": D("1.37"), "subTotalVentas": D("0.35"), "subTotal": D(0)}
	assert cargos.error_descuento_mayor(resumen) is None
	assert cargos.error_descuento_mayor({}) is None
	resumen["subTotal"] = D("-0.34")
	assert cargos.error_descuento_mayor(resumen) == (
		"DTE-CARGO-08: El descuento de la factura (USD 0.69) pasa de lo vendido (USD 0.35), porque se calculó también sobre los "
		"cargos sin impuesto. Baja el descuento."
	)
	assert cargos.error_descuento_mayor({**resumen, "totalNoGravado": D(0)}) is None


def test_errores_de_la_venta():
	assert cargos.error_sin_ventas({"totalNoGravado": D(3), "subTotalVentas": D(0)}) == (
		"DTE-CARGO-01: Esta factura solo tiene cargos sin impuesto. El MH pide al menos un artículo con precio mayor que cero."
	)
	assert cargos.error_sin_ventas({"totalNoGravado": D(3), "subTotalVentas": D(1)}) is None
	assert cargos.error_sin_ventas({"totalNoGravado": D(0), "subTotalVentas": D(0)}) is None
	assert cargos.error_sin_ventas({}) is None
	fijo = "DTE-CARGO-03: El cargo «Propina» tiene que ser un monto fijo mayor que cero."
	assert cargos.error_monto_fijo("Propina", D("-0.01"), fijo=True) == fijo
	assert cargos.error_monto_fijo("Propina", D(1), fijo=False) == fijo
	assert cargos.error_monto_fijo("Propina", D(0), fijo=True) is None
	assert cargos.error_propina_no_ofrecida("03", "Caja 1") == (
		"DTE-CARGO-05: El punto de venta Caja 1 no cobra propina. Quita la propina o pide al administrador DTE que la active en "
		"ese punto de venta."
	)
	assert cargos.error_propina_no_ofrecida("11", "Caja 1") == (
		"DTE-CARGO-05: Un documento de tipo «Factura de exportación electrónica» no lleva propina. Quita la propina."
	)


# --- Devoluciones ---


def con(*items):
	"""Un DTE con esos cargos: (descripción, monto)."""
	linea = {"descripcion": "Cena", "noGravado": D(0)}
	return {"cuerpoDocumento": [linea, *({"descripcion": d, "noGravado": D(m)} for d, m in items)]}


def test_lo_que_queda_por_devolver_de_cada_cargo():
	original = con(("Propina", 3), ("Lámpara", 20), ("Lámpara", 5))
	assert cargos.por_devolver(original, []) == {"Propina": 3, "Lámpara": 25}
	previas = [con(("Lámpara", 10)), con(("Lámpara", 1), ("Propina", 3))]
	assert cargos.por_devolver(original, previas) == {"Propina": 0, "Lámpara": 14}
	assert cargos.por_devolver(con(), []) == {}


def test_la_propina_que_se_propone_devolver():
	quedan = {"Propina": D(3)}
	assert cargos.propina_que_vuelve(quedan, vuelve_todo=True) == 3
	assert cargos.propina_que_vuelve(quedan, vuelve_todo=False) == 0
	assert cargos.propina_que_vuelve({}, vuelve_todo=True) == 0


def test_los_cargos_copiados_bajan_a_lo_que_queda():
	quedan = {"Lámpara": D(12), "Llave": D(0)}
	assert cargos.rebajar([("Lámpara", D(10)), ("Lámpara", D(10)), ("Llave", D(5))], quedan) == [10, 2, 0]
	larga = "x" * 2000  # el DTE la corta
	assert cargos.rebajar([(larga, D(9))], {rd.texto(larga, rd.MAX_DESCRIPCION): D(1)}) == [1]
	assert cargos.rebajar([("Lámpara", D(4)), ("Toalla", D(6))], quedan) == [4, 6]  # la agregó una persona


def test_no_se_devuelve_mas_de_lo_que_queda():
	quedan = {"Propina": D(3), "Lámpara": D(0)}
	assert cargos.error_tope({"Propina": D(3)}, quedan) is None
	assert cargos.error_tope({}, quedan) is None
	assert cargos.error_tope({"Propina": D(5)}, quedan) == (
		"DTE-CARGO-02: La propina que devuelves (USD 5.00) pasa de la que queda por devolver (USD 3.00). Escribe 3.00 o menos."
	)
	assert cargos.error_tope({"Propina": D(1), "Lámpara": D(20)}, quedan) == (
		"DTE-CARGO-02: El cargo «Lámpara» que devuelves (USD 20.00) pasa de lo que queda por devolver (USD 0.00). Quita ese monto."
	)
	assert cargos.error_tope({"Toalla": D(1)}, quedan).endswith("(USD 0.00). Quita ese monto.")


def test_una_devolucion_solo_de_cargos():
	sin_ventas, propina = {"subTotalVentas": D(0)}, {"Propina": D(3)}
	assert cargos.error_devolucion_sin_ventas({"subTotalVentas": D(1)}, propina, None) is None
	assert cargos.error_devolucion_sin_ventas(sin_ventas, {}, None) is None
	assert cargos.error_devolucion_sin_ventas(sin_ventas, propina, None) == (
		"DTE-CARGO-04: Esta devolución solo tiene propina. El MH pide devolver al menos un artículo. Usa «Invalidar DTE» en la "
		"factura original y emite otra sin la propina."
	)
	assert cargos.error_devolucion_sin_ventas(sin_ventas, propina, datetime.date(2027, 3, 15)) == (
		"DTE-CARGO-04: Esta devolución solo tiene propina. El MH pide devolver al menos un artículo y el plazo para invalidar la "
		"factura venció el 15/03/2027. Consulta con tu contador cómo registrar el reembolso."
	)
	assert cargos.error_devolucion_sin_ventas(sin_ventas, {**propina, "Lámpara": D(1)}, None) == (
		"DTE-CARGO-04: Esta devolución solo tiene cargos sin impuesto. El MH pide devolver al menos un artículo. Usa «Invalidar DTE» "
		"en la factura original y emite otra sin esos cargos."
	)


def test_los_cargos_de_una_nota():
	assert cargos.error_monto_fijo("Lámpara", D(-1), fijo=True, devolucion=True) == (
		"DTE-CARGO-03: En una devolución, el cargo «Lámpara» tiene que ser un monto fijo menor que cero."
	)
	assert cargos.error_en_nota_de_debito("Lámpara") == (
		"DTE-CARGO-06: Una nota de débito no lleva cargos sin impuesto. Quita el cargo «Lámpara» y cóbralo en una factura nueva."
	)


def test_la_parte_del_descuento_que_vuelve():
	"""El 10 % de 272.90, que incluye 3.00 de propina, sobre 269.90 de ventas: le tocan 11.93 de 118.00."""
	assert cargos.descuento_que_vuelve(D("27.29"), D("269.90"), D(-118)) == D("-11.93")
	assert cargos.descuento_que_vuelve(D(0), D(0), D(0)) == 0
