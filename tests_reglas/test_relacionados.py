"""Documentos relacionados (ESP-013): la sección, su cita por línea, los topes y el plazo para facturar una entrega."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import plazos, validacion
from erpnext_dte_sv.reglas import relacionados as rr
from tests_reglas.test_ccf import documento_ccf
from tests_reglas.test_fe import doc, l
from tests_reglas.test_fex import CATALOGOS as DE_EXPORTACION
from tests_reglas.test_fex import documento_fex
from tests_reglas.test_nre import CEMENTO, documento_nre

F = datetime.date
A, B = "B90DD6E1-1B1D-425C-A339-D40BAAE408F3", "C90DD6E1-1B1D-425C-A339-D40BAAE408F3"
NOTA_A, NOTA_B = rr.Relacionado("04", A, F(2027, 1, 4)), rr.Relacionado("04", B, F(2027, 1, 5))
ASUETOS = plazos.Asuetos("MH 2027", F(2027, 1, 1), F(2027, 12, 31), frozenset({F(2027, 5, 3)}))


def _factura(lineas, **kw):
	return doc(lineas, cobros=[("01", D(452), None)], **kw)


@pytest.mark.parametrize("armar", [_factura, documento_ccf])
def test_la_factura_relaciona_las_notas_de_sus_entregas(armar):
	lineas = [l(113)] * 4
	d = armar(lineas, relacionados=[NOTA_B, NOTA_A, None, NOTA_B])
	assert [x["numeroDocumento"] for x in d["cuerpoDocumento"]] == [B, A, None, B]
	assert d["documentoRelacionado"] == [
		{"tipoDocumento": "04", "tipoGeneracion": 2, "numeroDocumento": B, "fechaEmision": "2027-01-05"},
		{"tipoDocumento": "04", "tipoGeneracion": 2, "numeroDocumento": A, "fechaEmision": "2027-01-04"},
	]
	assert validacion.revisar(rd.compacto(d), DE_EXPORTACION) == []
	assert rr.por_sellar(d) == {B: "04", A: "04"}
	assert armar(lineas, relacionados=[None] * 4)["documentoRelacionado"] is None


def test_una_exportacion_relaciona_sus_notas():
	d = documento_fex(relacionados=[NOTA_A] * len(documento_fex()["cuerpoDocumento"]))
	assert validacion.revisar(rd.compacto(d), DE_EXPORTACION) == []
	assert {x["numeroDocumento"] for x in d["cuerpoDocumento"]} == {A}


def test_la_nota_relaciona_la_factura():
	d = documento_nre([l(**CEMENTO)], relacionados=[rr.Relacionado("01", A, F(2027, 1, 4))])
	assert validacion.revisar(rd.compacto(d), DE_EXPORTACION) == []
	assert d["cuerpoDocumento"][0]["numeroDocumento"] == d["documentoRelacionado"][0]["numeroDocumento"] == A
	assert rr.por_sellar(d) == {A: "01"}


def test_lo_que_no_se_espera():
	"""El comprobante de liquidación ya tenía sello al validar, y una nota de crédito espera a su original con otra regla."""
	liquidacion = doc([l(113)], relacionados=[rr.Relacionado("08", A, F(2027, 1, 4))])
	assert rr.por_sellar(liquidacion) == rr.por_sellar(doc([l(113)])) == {}
	assert rr.por_sellar({"identificacion": {"tipoEvento": "18"}, "documentoRelacionado": None}) == {}
	assert [rr.vigente(e) for e in (None, "Invalidado", "Descartado", "Pendiente", "Procesado")] == [
		False,
		False,
		False,
		True,
		True,
	]


def test_topes_y_tipos():
	def notas(n):
		return [rr.Relacionado("04", str(i), F(2027, 1, 4)) for i in range(n)]

	assert rr.error_de_la_factura([None, *notas(50), *notas(50)], cobra_liquidacion=False) is None
	assert rr.error_de_la_factura(notas(51), cobra_liquidacion=False) == (
		"DTE-NRE-02: Esta factura junta 51 entregas con nota de remisión, y el MH acepta 50 como máximo. Parte la factura en "
		"dos."
	)
	assert rr.error_de_la_factura([None], cobra_liquidacion=True) is None
	assert rr.error_de_la_factura([NOTA_A], cobra_liquidacion=True) == (
		"DTE-NRE-02: El MH no acepta en una misma factura notas de remisión y un comprobante de liquidación. Cobra la "
		"liquidación en otra factura."
	)
	fe, fe_2, ccf = (rr.Relacionado(t, c, F(2027, 1, 4)) for t, c in (("01", A), ("01", B), ("03", B)))
	assert rr.error_de_la_entrega([fe, None, fe_2]) is None
	assert rr.error_de_la_entrega([ccf, None, fe]) == (
		"DTE-NRE-04: Esta entrega junta líneas de facturas de tipos distintos: Factura electrónica, Comprobante de crédito "
		"fiscal electrónico. El MH solo acepta un tipo por nota de remisión. Haz una entrega por tipo de factura."
	)


def test_el_relacionado_que_no_tendra_sello():
	assert rr.error_rechazado("Delivery Note", "DN-1", "Pendiente") is None
	assert rr.error_rechazado("Delivery Note", "DN-1", "Rechazado") == (
		"DTE-NRE-08: El DTE de la entrega DN-1 quedó Rechazado, y este documento lo relaciona. Corrige primero esa entrega y "
		"crea este documento de nuevo desde ella; si ya está validado, cancélalo antes."
	)
	assert "de la factura SI-1 quedó Invalidado" in rr.msg_sin_sello("Sales Invoice", "SI-1", "Invalidado")


def test_plazo_para_facturar():
	"""El ejemplo de ESP-013: marzo de 2027 se factura hasta el lunes 05/04, sea la nota del 5 o del 31."""
	assert rr.limite(F(2027, 3, 5), ASUETOS) == rr.limite(F(2027, 3, 31), None) == F(2027, 4, 5)
	assert rr.limite(F(2027, 4, 1), ASUETOS) == F(2027, 5, 6)  # el lunes 3 de mayo es asueto
	assert rr.limite(F(2028, 2, 29), ASUETOS) == F(2028, 3, 3)
	entregas = {"DN-1": F(2027, 3, 5), "DN-2": F(2027, 4, 1)}
	assert rr.aviso_fuera_de_plazo(entregas, F(2027, 4, 5), ASUETOS) is None
	assert rr.aviso_fuera_de_plazo(entregas, F(2027, 4, 6), ASUETOS) == (
		"DTE-NRE-03: Venció el plazo para facturar DN-1 (hasta el 05/04/2027). La factura se puede emitir y el MH la sella con "
		"la observación «FECHA FUERA DE PLAZO PERMITIDO», pero puede haber multa (Código Tributario, art. 262-A)."
	)


def test_el_plazo_cuenta_los_asuetos():
	abril = {"DN-1": F(2027, 4, 1), "DN-2": F(2027, 4, 2)}  # hasta el 06/05: el lunes 3 de mayo es asueto
	assert rr.aviso_fuera_de_plazo(abril, F(2027, 5, 6), ASUETOS) is None
	assert "facturar DN-1 (hasta el 06/05/2027), DN-2 (hasta el 06/05/2027). La" in rr.aviso_fuera_de_plazo(
		abril, F(2027, 5, 7), ASUETOS
	)
	assert rr.msg_sin_factura(["DN-1"], F(2027, 4, 30), ASUETOS).endswith("tardar el 06/05/2027.")


def test_una_linea_sin_su_relacionado_es_un_error():
	with pytest.raises(ValueError, match="shorter"):
		rr.citar([{}, {}], [NOTA_A])


def test_aviso_antes_del_plazo():
	abril = [F(2027, 4, d) for d in range(1, 31)]
	assert [dia for dia in abril if rr.mes_por_facturar(dia, ASUETOS)] == [F(2027, 4, 1)]
	assert rr.mes_por_facturar(F(2027, 4, 1), ASUETOS) == F(2027, 3, 31)
	assert rr.mes_por_facturar(F(2027, 5, 3), None) == F(2027, 4, 30)
	assert rr.mes_por_facturar(F(2027, 5, 3), ASUETOS) is None
	assert rr.msg_sin_factura(["DN-1", "DN-2"], F(2027, 3, 31), ASUETOS) == (
		"DTE-NRE-06: Estas entregas de marzo de 2027 tienen nota de remisión y todavía no están facturadas por completo: DN-1, "
		"DN-2. Factúralas a más tardar el 05/04/2027."
	)


def test_entregas_sin_nota_vigente():
	assert rr.aviso_sin_nota([], alguna_con_nota=True) is None
	assert rr.aviso_sin_nota(["DN-1"], alguna_con_nota=False) == (
		"Esta entrega no tiene una nota de remisión vigente. La factura saldrá sin relacionar ninguna."
	)
	varias = "Estas entregas no tienen una nota de remisión vigente: DN-1{}. Sus líneas saldrán sin relacionar ninguna."
	assert rr.aviso_sin_nota(["DN-1"], alguna_con_nota=True) == varias.format("")
	assert rr.aviso_sin_nota(["DN-1", "DN-2"], alguna_con_nota=False) == varias.format(", DN-2")
