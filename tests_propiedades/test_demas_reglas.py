"""Propiedades de las reglas que no calculan una venta: liquidación, retención, donación, total en letras, JSON, plazos,
bitácora y contingencia."""

import copy
import datetime
from decimal import Decimal as D

from hypothesis import assume, given
from hypothesis import strategies as st

from erpnext_dte_sv.reglas import bitacora, cde, cle, contingencia, cre, plazos
from erpnext_dte_sv.reglas import documento as rd
from tests_propiedades.estrategias import decimales, ventas
from tests_propiedades.test_montos import TIPOS, guardado, problemas
from tests_reglas import test_cde, test_cle, test_cre

FECHAS = st.dates(datetime.date(2026, 1, 1), datetime.date(2035, 12, 31))


# --- Liquidación, retención y donación ---


@st.composite
def renglones(draw):
	armar, _ = TIPOS[draw(st.sampled_from(["factura", "credito fiscal"]))]
	return test_cle.renglon(armar(draw(ventas(alojamiento=True))), invalidado=False)


@given(st.lists(renglones(), min_size=1, max_size=5))
def test_toda_liquidacion_pasa_la_revision_del_mh_y_suma_sus_renglones(filas):
	documento = test_cle.liquidacion(*filas)
	assert problemas(documento) == []
	assert documento["resumen"]["total"] == cle.saldo(filas)


@given(ventas(alojamiento=True), st.sampled_from(["factura", "credito fiscal"]))
def test_un_dte_y_su_invalidacion_se_liquidan_en_cero(venta, tipo):
	documento = TIPOS[tipo][0](venta)
	filas = [test_cle.renglon(documento, invalidado=invalidado) for invalidado in (False, True)]
	assert cle.saldo(filas) == 0


@given(
	st.sampled_from([cre.CREDITO_DEL_PROVEEDOR, cre.FACTURA_DEL_PROVEEDOR]),
	st.lists(st.tuples(decimales(0, 5000, 2), st.sampled_from([D(13), D(0), None])), min_size=1, max_size=6),
)
def test_toda_retencion_pasa_la_revision_del_mh(documento, lineas):
	retencion = cre.retencion(cre.UNO, documento, lineas)
	if retencion is None:
		assert cre.base(cre.UNO, documento, lineas) < rd.UMBRAL_RETENCION
	else:
		assert problemas(test_cre.documento_cre(retencion=retencion, documento=documento)) == []


@given(
	st.lists(
		st.builds(
			test_cde.linea,
			st.sampled_from([cde.EFECTIVO, cde.BIEN, cde.SERVICIO]),
			decimales("0.01", 9999, 2),
			cantidad=decimales("0.001", 100, 3),
			depreciacion=decimales(0, 100, 2),
		),
		min_size=1,
		max_size=5,
	)
)
def test_toda_donacion_pasa_la_revision_del_mh(lineas):
	assume(cde.error_lineas(lineas) is None and cde.total(lineas) > 0)
	efectivo = cde.efectivo(lineas)
	pagos = (("05", efectivo),) if efectivo else ()
	assert cde.error_pagos(efectivo, [monto for _, monto in pagos]) is None
	assert problemas(test_cde.comprobante(lineas=lineas, pagos=pagos)) == []


# --- Letras y JSON ---

VALORES = {
	**{palabra: n for n, palabra in enumerate(rd.UNIDADES) if palabra},
	**{palabra: n * 10 for n, palabra in enumerate(rd.DECENAS) if palabra},
	**{palabra: n * 100 for n, palabra in enumerate(rd.CENTENAS) if palabra},
	**{"CERO": 0, "CIEN": 100, "UN": 1, "VEINTIUN": 21, "Y": 0},
}


def de_letras(texto):
	"""El número que dicen las palabras, para leer de vuelta lo que escribe en_letras."""
	total = grupo = 0
	for palabra in texto.split():
		if palabra == "MIL":
			total, grupo = total + (grupo or 1) * 1000, 0
		elif palabra in ("MILLON", "MILLONES"):
			total, grupo = (total + grupo) * 1_000_000, 0
		else:
			grupo += VALORES[palabra]
	return total + grupo


@given(decimales(0, "99999999999.99", 2))
def test_el_total_en_letras_dice_el_mismo_numero(total):
	letras, _, centavos = rd.total_en_letras(total).removesuffix("/100 USD").rpartition(" ")
	assert de_letras(letras) + D(centavos) / 100 == total
	assert len(letras) <= 200


@given(decimales(0, 9_999_999, 8), decimales(0, "99999999999.99", 2))
def test_el_json_conserva_los_montos_exactos(por_linea, total):
	"""Un monto de línea con sus 8 decimales, menor que 10 millones, y un total con centavos."""
	documento = {"linea": por_linea, "total": total}
	assert guardado(documento) == documento


# --- Plazos ---


@given(FECHAS, FECHAS, st.integers(1, 24))
def test_una_fecha_posterior_nunca_vence_antes(una, otra, meses):
	una, otra = sorted((una, otra))
	assert plazos.mas_meses(una, meses) <= plazos.mas_meses(otra, meses)
	assert plazos.limite(una, None) <= plazos.limite(otra, None)


@given(FECHAS, st.sets(st.integers(0, 60), max_size=15))
def test_el_plazo_en_dias_habiles_cuenta_diez(sello, asuetos):
	primero = plazos.mes_siguiente(sello)
	dias = frozenset(primero + datetime.timedelta(days=n) for n in asuetos)
	lista = plazos.Asuetos("MH", datetime.date(2026, 1, 1), datetime.date(2037, 12, 31), dias)
	ultimo, cubierto = plazos.limite(sello, lista)
	contados = [
		dia
		for n in range((ultimo - primero).days + 1)
		if (dia := primero + datetime.timedelta(days=n)).weekday() < 5 and dia not in dias
	]
	assert cubierto and len(contados) == 10 and contados[-1] == ultimo
	assert plazos.limite(sello, None)[0] <= ultimo


# --- Bitácora y contingencia ---


@given(st.lists(st.text(max_size=20), min_size=1, max_size=8), st.data())
def test_cambiar_borrar_o_mover_una_linea_rompe_la_cadena(detalles, data):
	lineas = [{"tipo": "Prueba", "detalle": texto} for texto in detalles]
	bitacora.encadenar(lineas, 0, bitacora.CEROS)
	assert bitacora.primera_rota(lineas) is None
	n = data.draw(st.integers(0, len(lineas) - 1))
	cambiadas = copy.deepcopy(lineas)
	cambiadas[n]["detalle"] += "x"
	assert bitacora.primera_rota(cambiadas) == n + 1
	if n < len(lineas) - 1:
		assert bitacora.primera_rota(lineas[:n] + lineas[n + 1 :]) == n + 1
		movidas = [*lineas[:n], lineas[n + 1], lineas[n], *lineas[n + 2 :]]
		assert bitacora.primera_rota(movidas) == n + 1


@given(st.lists(st.tuples(st.sampled_from("AB"), st.integers(0, 5)), max_size=2300))
def test_los_eventos_y_los_lotes_llevan_cada_dte_una_vez(dtes):
	dtes = [(pdv, emision, f"{n:05d}") for n, (pdv, emision) in enumerate(dtes)]
	eventos = contingencia.agrupar(dtes)
	assert sorted(codigo for _, codigos in eventos for codigo in codigos) == [codigo for *_, codigo in dtes]
	de_quien = {codigo: pdv for pdv, _, codigo in dtes}
	for pdv, codigos in eventos:
		assert 1 <= len(codigos) <= contingencia.MAX_POR_EVENTO and {de_quien[c] for c in codigos} == {pdv}
		lotes = contingencia.lotes(codigos)
		assert [c for lote in lotes for c in lote] == codigos and all(
			len(lote) <= contingencia.MAX_POR_LOTE for lote in lotes
		)
