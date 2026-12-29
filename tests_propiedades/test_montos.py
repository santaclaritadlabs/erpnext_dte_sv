"""Propiedades de los montos: lo que tiene que cumplir el DTE de cualquier venta, no solo el de los ejemplos."""

from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, notas, retorno, validacion
from tests_propiedades.estrategias import con_cargos, devolver, ventas
from tests_reglas import test_ccf, test_fe, test_fex, test_fse, test_notas, test_retorno
from tests_reglas.erpnext import total_de_la_factura

CATALOGOS = test_fex.CATALOGOS | {"formas_pago": {"01", "05", "13"}}
A_CREDITO = {"condicion": "2", "saldo": D(1), "dias": 30}
CLIENTE = test_ccf.receptor()


def problemas(documento):
	return validacion.revisar(rd.compacto(documento), CATALOGOS)


def guardado(documento):
	return rd.leer(rd.compacto(documento))


def factura(venta, **kw):
	return test_fe.doc(**{**A_CREDITO, "receptor": CLIENTE, **venta, **kw})


def credito_fiscal(venta, **kw):
	return test_ccf.documento_ccf(**{**A_CREDITO, **venta, **kw})


def exportacion(venta, **kw):
	return test_fex.documento_fex(**{**A_CREDITO, **venta, **kw})


def compra_a_excluido(venta, **kw):
	return test_fse.documento_fse(**{**A_CREDITO, **venta, "renta": D(0), **kw})


DE_BIENES = {"iva_incluido": False, "tasas": (0,), "tipos": (1,), "no_sujetas": False}
de_bienes = ventas(**DE_BIENES)
TIPOS = {
	"factura": (factura, con_cargos(ventas(alojamiento=True))),
	"credito fiscal": (credito_fiscal, con_cargos(ventas(alojamiento=True))),
	"exportacion": (exportacion, de_bienes),
	"sujeto excluido": (compra_a_excluido, de_bienes),
}
cada_tipo = pytest.mark.parametrize(("armar", "de_que"), TIPOS.values(), ids=TIPOS)


@cada_tipo
@given(st.data())
def test_toda_venta_pasa_la_revision_del_mh(armar, de_que, data):
	assert problemas(armar(data.draw(de_que))) == []


@pytest.mark.parametrize("armar", [factura, credito_fiscal])
@given(venta=con_cargos(ventas(alojamiento=True)), retiene=st.booleans(), percibe=st.booleans())
def test_el_total_es_el_de_la_factura_de_erpnext(armar, venta, retiene, percibe):
	"""Con más de un centavo de diferencia, error_cuadre no deja validar la factura."""
	r = armar(venta, agente_retencion=retiene, percibe=percibe)["resumen"]
	assert rd.error_cuadre(r["montoTotalOperacion"], total_de_la_factura(venta)) is None
	cargos = sum(c["monto"] for c in venta["cargos"])
	assert r["totalPagar"] == r["montoTotalOperacion"] + r.get("ivaPerci", 0) - r["ivaRete"] + cargos


ENTERAS = {"cantidades": st.integers(1, 12).map(D)}
de_bienes_enteros = ventas(**DE_BIENES, **ENTERAS)
AJUSTES = {
	"nota de credito": (credito_fiscal, test_notas.nota, notas, ventas(alojamiento=True, **ENTERAS)),
	"retorno de factura": (factura, test_retorno.er, retorno, ventas(alojamiento=True, **ENTERAS)),
	"retorno de exportacion": (exportacion, test_retorno.er, retorno, de_bienes_enteros),
}


@pytest.mark.parametrize(("armar", "nota", "reglas", "de_que"), AJUSTES.values(), ids=AJUSTES)
@given(st.data())
def test_devolver_todo_siempre_se_acepta(armar, nota, reglas, de_que, data):
	"""La devolución completa, con cualquier descuento, no pasa de lo que documentó el original."""
	venta = data.draw(de_que)
	original = guardado(armar(venta))
	quedan = reglas.por_acreditar(original["resumen"], [])
	devolucion = devolver(venta)
	documento = nota(original=original, previas=[], quedan=quedan, **devolucion)
	assert reglas.error_tope("FAC-1", documento["resumen"], quedan) is None
	assert (
		rd.error_cuadre(documento["resumen"]["montoTotalOperacion"], -total_de_la_factura(devolucion)) is None
	)
	assert problemas(documento) == []


def pasa_por_centavos(reglas, nota, quedan, de_erpnext):
	"""El límite conocido de las devoluciones por partes: cada monto tiene su holgura de un centavo (las ventas, el IVA y el
	total de ERPNext), y en la última de varias puede no haber montos que cumplan todas. Se bloquea, pero solo por uno o dos
	centavos."""
	excesos = [abs(nota["montoTotalOperacion"] - de_erpnext)]
	if reglas is notas:
		excesos += [monto - queda for monto, queda in zip(notas.montos(nota), quedan, strict=True)]
	else:
		excesos.append(nota["montoTotalOperacion"] - quedan[0])
	return max(excesos) <= D("0.02")


@pytest.mark.parametrize(("armar", "nota", "reglas", "de_que"), AJUSTES.values(), ids=AJUSTES)
@given(st.data())
def test_devolver_por_partes_llega_hasta_la_ultima_unidad(armar, nota, reglas, de_que, data):
	"""Unidades enteras que vuelven en varias devoluciones: ninguna se bloquea, salvo el límite de pasa_por_centavos."""
	venta = data.draw(de_que)
	original = guardado(armar(venta))
	faltan, previas = [int(f["cantidad"]) for f in venta["lineas"]], []
	while any(faltan):
		vuelven = [data.draw(st.integers(0, n)) for n in faltan]
		if not any(vuelven) or len(previas) == 5:
			vuelven = faltan
		faltan = [n - m for n, m in zip(faltan, vuelven, strict=True)]
		quedan = reglas.por_acreditar(
			original["resumen"], [(rd.tipo(p), estados.PROCESADO, p["resumen"]) for p in previas]
		)
		devolucion = devolver(venta, vuelven)
		documento = nota(original=original, previas=previas, quedan=quedan, **devolucion)
		resumen, de_erpnext = documento["resumen"], -total_de_la_factura(devolucion)
		errores = [
			reglas.error_tope("FAC-1", resumen, quedan),
			rd.error_cuadre(resumen["montoTotalOperacion"], de_erpnext),
			*problemas(documento),
		]
		if previas and any(errores):
			assert pasa_por_centavos(reglas, resumen, quedan, de_erpnext), errores
			assert problemas(documento) == []
			return
		assert not any(errores), errores
		previas.append(guardado(documento))
