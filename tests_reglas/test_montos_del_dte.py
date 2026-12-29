"""«Resumen del período» (ESP-017): los montos que se copian de cada tipo de DTE, su grupo y su signo, y las tablas."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import montos, panel
from tests_reglas import test_nota_retencion as de_retencion
from tests_reglas.test_ccf import documento_ccf
from tests_reglas.test_cde import comprobante
from tests_reglas.test_cle import factura, liquidacion, renglon
from tests_reglas.test_cre import documento_cre
from tests_reglas.test_fe import doc, l
from tests_reglas.test_fex import documento_fex
from tests_reglas.test_fse import compra, documento_fse
from tests_reglas.test_notas import nota
from tests_reglas.test_nre import documento_nre
from tests_reglas.test_retorno import bien_y_servicio, er, vuelve
from tests_reglas.test_retorno_de_exportacion import er as er_de_exportacion


def copiados(documento):
	"""Solo los que no son cero, desde el JSON como queda guardado."""
	todos = montos.del_documento(rd.leer(rd.compacto(documento)))
	assert set(todos) == set(montos.CAMPOS) and None not in todos.values()
	return {campo.removeprefix("monto_"): monto for campo, monto in todos.items() if monto}


@pytest.mark.parametrize(
	("documento", "esperado"),
	[
		(factura(), {"gravado": 100, "iva": 13}),
		(doc([l(113), l(20, tasa=0)]), {"gravado": 100, "exento": 20, "iva": 13}),
		(er(), {"gravado": 50, "iva": D("6.5")}),
		(liquidacion(renglon(factura())), {"otro": 100, "iva": 13}),
		(documento_cre(), {"otro": 1000, "iva_retenido": 10}),
		(de_retencion.nota(), {"otro": 200, "iva_retenido": 2}),
		(documento_nre(), {"otro": D("406.8")}),
		(comprobante(), {"otro": 1100}),
		(documento_fse([compra(1, 300, 300, tipo=2)], renta=D(30)), {"otro": 300, "renta_retenida": 30}),
	],
)
def test_montos_de_cada_tipo(documento, esperado):
	assert copiados(documento) == esperado


def test_credito_fiscal_y_su_nota():
	"""El IVA va aparte de la venta, con su percepción o su retención."""
	for d in (documento_ccf(percibe=True), documento_ccf(agente_retencion=True), nota()):
		r, c = d["resumen"], copiados(d)
		assert c["gravado"] == r["totalGravada"] - r.get("descuGravada", 0)
		assert c["iva"] == r["tributos"][0]["valor"]
		assert c.get("iva_percibido", 0) == r["ivaPerci"]
		assert c.get("iva_retenido", 0) == r["ivaRete"]
	assert copiados(documento_ccf(percibe=True))["iva_percibido"] > 0
	assert copiados(documento_ccf(agente_retencion=True))["iva_retenido"] > 0


def test_el_turismo_y_la_propina_van_aparte_de_la_venta():
	noche, propina = l(100, turismo=True, tipo=2), [{"descripcion": "Propina", "monto": D(3)}]
	venta = {"gravado": 100, "iva": 13, "turismo": 5}
	for d in (
		doc([noche], iva_incluido=False, cargos=propina),
		documento_ccf([noche], cargos=propina),
	):
		assert copiados(d) == venta | {"cargos": 3}
	# El comprobante de liquidación no informa la propina.
	assert copiados(liquidacion(renglon(d))) == {"otro": 100, "iva": 13, "turismo": 5}


def test_una_exportacion_y_su_retorno_llevan_su_seguro_y_su_flete():
	venta, retorno = documento_fex(), er_de_exportacion(seguro=D("-0.80"), flete=D("-3.50"))
	assert copiados(venta) == {"exportacion": venta["resumen"]["montoTotalOperacion"]}
	assert copiados(retorno) == {"exportacion": D("504.30")}


def test_retorno_de_una_compra_a_un_sujeto_excluido():
	d = er([vuelve(1, tasa_renta="0.10")], original=bien_y_servicio(), iva_incluido=False)
	assert copiados(d) == {"otro": 100, "renta_retenida": 10}


# --- Grupo y signo ---


def con(**kw):
	return dict.fromkeys(montos.CAMPOS, D(0)) | {
		f"monto_{campo}": D(str(monto)) for campo, monto in kw.items()
	}


@pytest.mark.parametrize(
	("tipo", "valores", "con_mandante", "esperado"),
	[
		("01", con(gravado=1), False, montos.CONSUMIDOR),
		("01", con(gravado=1), True, montos.TERCEROS),
		("03", con(gravado=1), False, montos.CONTRIBUYENTES),
		("04", con(otro=1), True, montos.OTROS),
		("05", con(gravado=1), False, montos.CONTRIBUYENTES),
		("05", con(otro=1), False, montos.RETENCIONES),
		("06", con(gravado=1), False, montos.CONTRIBUYENTES),
		("07", con(otro=1), False, montos.RETENCIONES),
		("08", con(otro=1), True, montos.TERCEROS),
		("11", con(exportacion=1), False, montos.EXPORTACIONES),
		("14", con(otro=1), False, montos.EXCLUIDOS),
		("15", con(otro=1), False, montos.OTROS),
		("18", con(gravado=1), False, montos.CONSUMIDOR),
		("18", con(exportacion=1), False, montos.EXPORTACIONES),
		("18", con(exportacion=1), True, montos.TERCEROS),
		("18", con(otro=1), False, montos.EXCLUIDOS),
	],
)
def test_grupo(tipo, valores, con_mandante, esperado):
	assert montos.grupo(tipo, valores, con_mandante=con_mandante) == esperado


def test_signo():
	"""Una invalidación deshace lo que hizo su DTE: la de una nota de crédito suma."""
	assert [montos.signo(t) for t in ("01", "03", "05", "06", "18")] == [1, 1, -1, 1, -1]
	assert [montos.signo(t, invalidado=True) for t in ("01", "05")] == [-1, 1]


def test_filtros_de_cada_linea():
	assert montos.filtros("01", montos.CONSUMIDOR) == {"tipo_dte": "01", "mandante": ["is", "not set"]}
	assert montos.filtros("18", montos.CONSUMIDOR) == {
		"tipo_dte": "18",
		"monto_exportacion": ["=", 0],
		"monto_otro": ["=", 0],
		"mandante": ["is", "not set"],
	}
	assert montos.filtros("05", montos.RETENCIONES) == {"tipo_dte": "05", "monto_otro": [">", 0]}
	assert montos.filtros("05", montos.TERCEROS) == {"tipo_dte": "05", "mandante": ["is", "set"]}
	assert montos.filtros("08", montos.TERCEROS) == {"tipo_dte": "08"}


# --- Tablas ---


def movimiento(tipo, cuantos=1, *, con_mandante=False, tarde=False, evento=None, valores):
	de_evento = {"nombre": evento[0], "de": evento[1]} if evento else {}
	return {
		"tipo": tipo,
		"cuantos": cuantos,
		"con_mandante": con_mandante,
		"tarde": tarde,
		**valores,
		**de_evento,
	}


def lineas(movimientos, sin_sello=0):
	filas, cifras = montos.resumen(movimientos, sin_sello)
	return [
		(f["documento"], f.get("cantidad"), f.get("valor"), f.get("monto_iva"), f.get("total")) for f in filas
	], cifras


DICIEMBRE = datetime.date(2026, 12, 28)


def test_ventas_a_consumidor_final_de_enero():
	"""El ejemplo de la especificación."""
	filas, cifras = lineas(
		[
			movimiento("01", 310, valores=con(gravado=9650, iva="1254.50")),
			movimiento("18", 4, valores=con(gravado=120, iva="15.60")),
			movimiento("01", evento=("EV", DICIEMBRE), valores=con(gravado=50, iva="6.50")),
		]
	)
	assert filas == [
		("Ventas a consumidor final", None, None, None, None),
		("Facturas", 310, 9650, D("1254.50"), D("10904.50")),
		("Eventos de retorno", 4, -120, D("-15.60"), D("-135.60")),
		("Invalidado, generado el 28/12/2026", 1, -50, D("-6.50"), D("-56.50")),
		("Total", None, 9480, D("1232.40"), D("10712.40")),
	]
	assert cifras == (
		("Contribuyentes, con IVA", 0),
		("Consumidor final, con IVA", D("10712.40")),
		("IVA de las dos", D("1232.40")),
		("Exportaciones", 0),
	)


def test_el_turismo_de_las_ventas_propias():
	"""La agencia no declara el del hotel. Lo devuelto e invalidado se resta, y el total no lo incluye."""
	valores = con(gravado=100, iva=13, turismo=5, cargos=3)
	filas, cifras = montos.resumen(
		[
			movimiento("01", 4, valores=con(gravado=400, iva=52, turismo=20, cargos=12)),
			movimiento("18", valores=valores),
			movimiento("03", 2, valores=con(gravado=200, iva=26, turismo=10)),
			movimiento("03", evento=("A", None), valores=con(gravado=100, iva=13, turismo=5)),
			movimiento("01", con_mandante=True, valores=valores),
		],
		0,
	)
	assert [
		(f["monto_turismo"], f["monto_cargos"], f["total"]) for f in filas if f["documento"] == "Total"
	] == [
		(5, None, 113),
		(15, 9, 339),
	]
	assert cifras[-1] == ("Turismo", 20)


def test_el_total_de_lo_que_se_anula_entre_si_es_cero_y_no_vacio():
	total = montos.resumen(
		[
			movimiento("03", valores=con(gravado=100, iva=13)),
			movimiento("03", evento=("A", None), valores=con(gravado=100, iva=13)),
		],
		0,
	)[0][-1]
	assert (total["documento"], total["valor"], total["monto_iva"], total["total"]) == ("Total", 0, 0, 0)
	assert total["monto_iva_percibido"] is None


def test_invalidados_del_periodo_y_de_otro():
	filas = montos.resumen(
		[
			movimiento("03", 2, valores=con(gravado=300, iva=39)),
			movimiento("03", evento=("A", None), valores=con(gravado=100, iva=13)),
			movimiento("05", evento=("B", None), valores=con(gravado=10, iva="1.30")),
			movimiento("03", evento=("C", DICIEMBRE), valores=con(gravado=5, iva="0.65")),
			movimiento("03", evento=("D", DICIEMBRE), valores=con(gravado=5, iva="0.65")),
		],
		0,
	)[0]
	assert [(f["documento"], f["valor"], f["nivel"], f.get("filtros")) for f in filas[2:]] == [
		("Invalidados", -90, 1, {"name": ["in", ["A", "B"]]}),
		("Invalidados, generados en otro período", -10, 1, {"name": ["in", ["C", "D"]]}),
		("Total", 200, 0, None),
	]


def test_grupos_que_no_se_suman_o_no_llevan_total():
	filas, cifras = lineas(
		[
			movimiento("01", con_mandante=True, valores=con(gravado=100, iva=13)),
			movimiento("08", con_mandante=True, valores=con(otro=100, iva=13)),
			movimiento(None, valores=con(otro=200, iva=26)) | {"linea": montos.SIN_CLE},
			movimiento(None, 2, valores=con(otro=100, iva=13)) | {"linea": montos.CLE_RECIBIDO},
			movimiento("07", 2, valores=con(otro=1200, iva_retenido=12)),
			movimiento("05", valores=con(otro=200, iva_retenido=2)),
			movimiento("04", 8, valores=con(otro=3100)),
		]
	)
	assert filas == [
		("Retenciones hechas a proveedores", None, None, None, None),
		("Notas de crédito", 1, -200, None, None),
		("Comprobantes de retención", 2, 1200, None, None),
		("Total", None, 1000, None, None),
		("Ventas por cuenta de terceros", None, None, None, None),
		("Facturas", 1, 100, 13, 113),
		("Comprobantes de liquidación", 1, 100, 13, 113),
		("Ventas en consignación liquidadas", None, None, None, None),
		("Comprobantes de liquidación recibidos", 2, 100, 13, 113),
		("Facturas liquidadas, falta su CLE", 1, 200, 26, 226),
		("Total", None, 300, 39, 339),
		("Otros documentos", None, None, None, None),
		("Notas de remisión", 8, 3100, None, None),
	]
	assert {monto for _, monto in cifras} == {0}


def test_sellados_despues_del_cierre_y_sin_sello():
	filas, _ = lineas(
		[
			movimiento("01", 9, valores=con(gravado=900, iva=117)),
			movimiento("01", 2, tarde=True, valores=con(gravado=200, iva=26)),
			movimiento("03", tarde=True, evento=("A", None), valores=con(gravado=50, iva="6.50")),
		],
		3,
	)
	assert filas[1] == ("Invalidados", 1, -50, D("-6.50"), D("-56.50"))
	assert filas[3] == ("Facturas", 11, 1100, 143, 1243)
	assert filas[4:] == [
		("Sellados después del cierre", 3, None, None, None),
		("Ventas a contribuyentes", 1, -50, D("-6.50"), D("-56.50")),
		("Ventas a consumidor final", 2, 200, 26, 226),
		("Sin sello todavía", 3, None, None, None),
	]
	assert lineas([]) == ([], lineas([])[1])


def test_cada_fila_dice_su_nivel_y_que_dte_abre():
	filas = montos.resumen(
		[movimiento("07", tarde=True, valores=con(otro=100)), movimiento("05", valores=con(otro=10))], 1
	)[0]
	assert [(f["documento"], f["nivel"], f.get("filtros"), f.get("total")) for f in filas] == [
		("Retenciones hechas a proveedores", 0, None, None),
		("Notas de crédito", 1, {"tipo_dte": "05", "monto_otro": [">", 0]}, None),
		("Comprobantes de retención", 1, {"tipo_dte": "07"}, None),
		("Total", 0, None, None),
		("Sellados después del cierre", 0, None, None),
		("Retenciones hechas a proveedores", 1, None, None),
		("Sin sello todavía", 0, None, None),
	]


def test_cantidades():
	assert montos.cantidades(
		[
			("Evento de Invalidación", None, "Procesado", 1),
			("Documento", "03", "Procesado", 5),
			("Documento", "01", "Procesado", 300),
			("Documento", "01", "Rechazado", 2),
			("Evento de Retorno", "18", "Procesado", 4),
		]
	) == [
		{
			"documento": "01 · Facturas",
			"filtros": {"clase": "Documento", "tipo_dte": "01"},
			"total": 302,
			"Procesado": 300,
			"Rechazado": 2,
		},
		{
			"documento": "03 · Comprobantes de crédito fiscal",
			"filtros": {"clase": "Documento", "tipo_dte": "03"},
			"total": 5,
			"Procesado": 5,
		},
		{
			"documento": "Evento de Retorno",
			"filtros": {"clase": "Evento de Retorno", "tipo_dte": "18"},
			"total": 4,
			"Procesado": 4,
		},
		{
			"documento": "Evento de Invalidación",
			"filtros": {"clase": "Evento de Invalidación"},
			"total": 1,
			"Procesado": 1,
		},
	]


def test_rango_de_fechas():
	enero = datetime.date(2027, 1, 1)
	assert panel.error_de_rango(enero, enero) is None
	assert panel.error_de_rango(enero, datetime.date(2027, 12, 31)) is None
	assert (
		panel.error_de_rango(enero, datetime.date(2028, 1, 1))
		== "DTE-PANEL-02: Elige un rango de 12 meses como máximo."
	)
	assert panel.error_de_rango(enero, DICIEMBRE) == "La fecha «Hasta» es anterior a la fecha «Desde»."


def test_letrero_de_pruebas():
	assert panel.letrero("Pruebas") == "Ambiente de pruebas: sin validez tributaria"
	assert panel.letrero("Producción") is None
