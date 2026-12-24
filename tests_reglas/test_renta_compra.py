"""ESP-016: la renta de cada línea, su motivo y los avisos de la compra y del anticipo."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.reglas import renta_compra as t

HOY = datetime.date(2027, 3, 14)
QUIEN = dict.fromkeys(("tasas", "hasta", "convenio", "pais", "asistencia", "lugar", "ano", "razon", "motivo"))
ESPANA = {
	renta.INTANGIBLES: (10, "convenio con España, art. 12"),
	renta.DESDE_EL_EXTERIOR: (0, "convenio con España, art. 7"),
}


def quien(grupo, **kw):
	return {**QUIEN, "grupo": grupo, **kw}


def test_el_tipo_que_retiene():
	assert t.tipo_que_retiene(renta.SERVICIOS) == renta.SERVICIOS
	assert t.tipo_que_retiene(renta.SERVICIOS, t.AQUI) == renta.SERVICIOS
	assert t.tipo_que_retiene(renta.SERVICIOS, t.DESDE_EL_EXTERIOR) == renta.DESDE_EL_EXTERIOR
	assert t.tipo_que_retiene(renta.INTANGIBLES, t.DESDE_EL_EXTERIOR) == renta.INTANGIBLES
	assert t.tipo_que_retiene(renta.NINGUNO) is None
	assert t.tipo_que_retiene(None) is None


def test_cuando_se_pregunta_el_lugar():
	assert t.pregunta_el_lugar(renta.SERVICIOS, con_certificado=True)
	assert not t.pregunta_el_lugar(renta.SERVICIOS, con_certificado=False)
	assert not t.pregunta_el_lugar(renta.INTANGIBLES, con_certificado=True)


def test_es_un_bien():
	assert t.es_bien(renta.NINGUNO, con_inventario=False)
	assert t.es_bien(None, con_inventario=True)
	assert not t.es_bien(None, con_inventario=False)
	assert not t.es_bien(renta.SERVICIOS, con_inventario=True)


@pytest.mark.parametrize(
	("tipo", "datos", "texto"),
	[
		(renta.SERVICIOS, quien(renta.NATURAL), "10 %: persona natural del país, art. 156"),
		(renta.INTANGIBLES, quien(renta.EMPRESA), "5 %: empresa del país, art. 156-A b)"),
		(renta.SERVICIOS, quien(renta.EMPRESA), "0 %: empresa del país, sin retención en este tipo de renta"),
		(renta.BIEN_EN_EL_PAIS, quien(renta.PARAISO), "20 %: bien que ya estaba en el país, art. 158"),
		(renta.TRANSPORTE, quien(renta.NO_DOMICILIADO), "5 %: tasa reducida, art. 158 a)"),
		(renta.TRANSPORTE, quien(renta.PARAISO), "5 %: tasa reducida, art. 158-A d)"),
		(
			renta.INTANGIBLES,
			quien(renta.NO_DOMICILIADO, tasas=ESPANA, hasta=HOY, convenio="España", pais="España"),
			"10 %: convenio con España, art. 12, certificado válido hasta el 14/03/2027",
		),
		(
			renta.SERVICIOS,
			quien(renta.NO_DOMICILIADO, tasas=ESPANA, hasta=HOY, convenio="España", pais="España"),
			"20 %: domiciliada en España; el convenio no baja este tipo de renta",
		),
		(
			renta.SERVICIOS,
			quien(renta.NO_DOMICILIADO, convenio="España", pais="España"),
			"20 %: domiciliada en España, sin certificado vigente",
		),
		(
			renta.SERVICIOS,
			quien(renta.NO_DOMICILIADO, pais="Costa Rica", asistencia=True),
			"20 %: domiciliada en Costa Rica, país con convenio",
		),
		(renta.SERVICIOS, quien(renta.NO_DOMICILIADO), "20 %: no domiciliado; su dirección no dice el país"),
		(
			renta.SERVICIOS,
			quien(renta.NO_DOMICILIADO, pais="Canadá", razon="Canadá no está en la lista"),
			"20 %: no domiciliado; Canadá no está en la lista",
		),
		(
			renta.SERVICIOS,
			quien(renta.NO_DOMICILIADO, pais="Canadá", razon="otra", motivo="lo confirmó el contador"),
			"20 %: no domiciliado; lo confirmó el contador",
		),
		(
			renta.SERVICIOS,
			quien(renta.PARAISO, lugar="Delaware", ano=2027),
			"25 %: dirección en Delaware, lista del MH para 2027",
		),
		(
			renta.SERVICIOS,
			quien(renta.PARAISO, lugar="Delaware", ano=2027, motivo="Constituida en Delaware"),
			"25 %: paraíso fiscal, constituida en Delaware",
		),
		(renta.SERVICIOS, quien(renta.PARAISO), "25 %: paraíso fiscal"),
	],
)
def test_el_motivo_de_la_tasa(tipo, datos, texto):
	assert t.motivo(tipo, datos) == texto


def test_lo_que_pide_la_tabla():
	natural = quien(renta.NATURAL)
	assert t.esperada([(renta.SERVICIOS, D(300)), (renta.INTANGIBLES, D(200)), (None, D(500))], natural) == D(
		50
	)
	assert t.esperada([(renta.SERVICIOS, D("33.33"))], natural) == D("3.33")
	# Se redondea la suma de cada tipo, no cada línea
	assert t.esperada([(renta.SERVICIOS, D("0.05")), (renta.SERVICIOS, D("0.05"))], natural) == D("0.01")
	assert t.esperada([(renta.SERVICIOS, D(30)), (renta.SERVICIOS, D(30))], natural) == D(6)
	assert t.esperada([(renta.INTANGIBLES, D(100))], quien(renta.NO_DOMICILIADO, tasas=ESPANA)) == D(10)
	nada = t.esperada([], natural)
	assert nada == 0 and isinstance(nada, D)


def test_retencion_distinta_de_la_tabla():
	aviso = t.aviso_distinta
	assert aviso(D("30.01"), D(30), [], con_anticipo=False) is None
	assert aviso(D(20), D(30), [], con_anticipo=False) == (
		"DTE-RENTA-03: La renta de esta compra es de $20.00 y la tabla de tasas pide $30.00. Revise el cambio. Puede validar igual."
	)
	assert aviso(D("29.44"), D(30), [], con_anticipo=True) == (
		"DTE-RENTA-03: La renta de esta compra es de $29.44 y la tabla de tasas pide $30.00. La diferencia puede venir de un anticipo que "
		"se asignó solo en parte. Revise el cambio. Puede validar igual."
	)
	assert aviso(D(30), D(30), ["línea 1 (Techo)", "línea 2 (Pared)"], con_anticipo=True) == (
		"DTE-RENTA-03: La renta de esta compra es de $30.00 y la tabla de tasas pide $30.00. Se cambió la retención de: línea 1 (Techo); "
		"línea 2 (Pared). Revise el cambio. Puede validar igual."
	)
	assert t.aviso_devolucion_distinta(D("12.01"), D(12)) is None
	assert t.aviso_devolucion_distinta(D(10), D(12)) == (
		"DTE-RENTA-03: Esta devolución revierte $10.00 de renta y a lo devuelto le tocan $12.00, según lo que retuvo la compra. Revise las "
		"retenciones de las dos. Puede validar igual."
	)


def test_devolucion_que_revierte_de_mas():
	assert t.error_devuelve_de_mas("Servicios", D("10.01"), D(10), devoluciones=1) is None
	assert t.error_devuelve_de_mas("Servicios", D("10.02"), D(10), devoluciones=2) is None
	assert t.error_devuelve_de_mas("Servicios", D("10.02"), D(10), devoluciones=1) is not None
	assert t.error_devuelve_de_mas("Servicios", D(50), D(10), devoluciones=1) == (
		"DTE-RENTA-19: Esta devolución revierte $50.00 de renta por «Servicios» y de la compra quedan $10.00 por revertir. Corrija la "
		"cantidad o el precio de las líneas."
	)
	assert "quedan $0.00 por" in t.error_devuelve_de_mas("Servicios", D(5), D("-0.01"), devoluciones=2)
	assert "quedan $0.50 por" in t.error_devuelve_de_mas("Servicios", D(5), D("0.50"), devoluciones=2)


def test_cancelar_un_anticipo_que_ya_uso_una_compra():
	assert t.error_anticipo_usado([]) is None
	assert t.error_anticipo_usado(["C-1", "C-2"]) == (
		"DTE-RENTA-18: La renta de este anticipo ya se descontó en: C-1, C-2. Sin el anticipo, esa parte quedaría sin retener. Cancele "
		"primero esos documentos y después el anticipo."
	)


def test_datos_que_faltan_en_el_proveedor():
	tiene = dict.fromkeys(("pais", "numero", "domicilio", "distrito"), "x")
	enlaces = {t.EN_EL_PROVEEDOR: "FICHA", t.EN_LA_DIRECCION: "DIRECCIÓN"}
	assert t.error_datos_del_proveedor("Juan Pérez", tiene, enlaces) is None
	assert t.error_datos_del_proveedor("Juan Pérez", {**tiene, "distrito": None}, enlaces) == (
		"DTE-RENTA-01: Este documento lleva retención de renta, y la constancia (Código Tributario, art. 145) lleva los datos de Juan "
		"Pérez: falta el distrito de su dirección. Llénalo en DIRECCIÓN."
	)
	texto = t.error_datos_del_proveedor("Juan Pérez", dict.fromkeys(tiene), enlaces)
	assert (
		"faltan su país, su número de identificación, su domicilio y el distrito de su dirección. Llénalos en"
		in texto
	)
	assert texto.endswith("en DIRECCIÓN y en FICHA.")


def test_articulo_sin_tipo():
	assert t.aviso_sin_tipo([]) is None
	assert t.aviso_sin_tipo(["Asesoría", "Flete"]) == (
		"DTE-RENTA-02: Sin inventario y sin «Tipo de renta»: Asesoría, Flete. Si es un servicio, un alquiler o una licencia, elija el tipo "
		"en el artículo. Si no lleva renta, elija «Ninguno: es un bien»."
	)


def test_anticipos():
	assert t.aviso_anticipo_sin_asignar([]) is None
	assert t.aviso_anticipo_sin_asignar([("PAGO-1", D(10)), ("PAGO-2", D(5))]) == (
		"DTE-RENTA-04: Hay anticipos a este proveedor que ya retuvieron renta y no están asignados a esta compra: PAGO-1 ($10.00) y PAGO-2 "
		"($5.00). Si son de esta compra, asígnelos en «Anticipos»: si no, la renta se retiene dos veces."
	)
	assert t.aviso_anticipo_de_otro_tipo("Servicios", D(100), D(100)) is None
	assert t.aviso_anticipo_de_otro_tipo("Servicios", D(100), D("99.99")) is None
	assert t.aviso_anticipo_de_otro_tipo("Servicios", D(100), D("99.98")) is not None
	assert t.aviso_anticipo_de_otro_tipo("Servicios", D(100), D(0)) == (
		"DTE-RENTA-04: El anticipo asignado es de $100.00 por «Servicios» y la compra tiene $0.00 de ese tipo de renta. ERPNext solo "
		"descuenta el anticipo de las líneas de su mismo tipo, y retiene de más. Corrija el tipo de renta del artículo o del anticipo."
	)


def test_lista_del_ano():
	assert t.aviso_falta_la_lista(2027, 2027) is None
	assert t.aviso_falta_la_lista(2028, 2027) == (
		"DTE-RENTA-08: El conector no tiene la lista de paraísos fiscales del MH para 2028 y usa la de 2027. Pida al técnico que actualice "
		"el conector."
	)


def test_bien_en_el_pais():
	assert t.aviso_bien_en_el_pais([]) is None
	assert t.aviso_bien_en_el_pais(["Torno", "Sierra"]) == (
		"DTE-RENTA-14: El proveedor no está domiciliado y su dirección es de El Salvador. Si ya estaba en el país: Torno, Sierra, elija en "
		"la línea la categoría de retención «Renta: Bien que ya estaba en el país», que lleva 20 %."
	)


def test_devolucion_en_un_mes_posterior():
	marzo = datetime.date(2027, 3, 31)
	assert t.aviso_otro_mes(D(0), marzo, datetime.date(2027, 4, 1)) is None
	assert t.aviso_otro_mes(D(12), datetime.date(2027, 3, 1), marzo) is None
	assert t.aviso_otro_mes(D(12), datetime.date(2026, 3, 1), datetime.date(2027, 3, 1)) is not None
	assert t.aviso_otro_mes(D(12), datetime.date(2026, 12, 1), datetime.date(2027, 1, 1)) is not None
	assert t.aviso_otro_mes(D(12), marzo, datetime.date(2027, 4, 1)) == (
		"DTE-RENTA-10: La renta de $12.00 se retuvo el 31/03/2027, en un mes anterior, y pudo haberse declarado. No la reste en el F14 de "
		"este mes. El contador presenta la declaración modificatoria y pide la devolución por escrito al MH, a más tardar el 31/03/2029."
	)
	assert "28/03/2029" in t.aviso_otro_mes(D(12), datetime.date(2027, 3, 28), datetime.date(2027, 4, 1))
	assert "29/03/2029" in t.aviso_otro_mes(D(12), datetime.date(2027, 3, 29), datetime.date(2027, 4, 1))
	assert "28/02/2030" in t.aviso_otro_mes(D(12), datetime.date(2028, 2, 29), datetime.date(2028, 3, 1))


def test_textos_fijos():
	assert t.AVISO_INTERESES == (
		"DTE-RENTA-06: Son intereses a una empresa del país y no se les retiene renta. Si son rendimientos de capitales invertidos o de "
		"títulos valores, el Código Tributario, art. 156-B, pide 10 %. Consulte al contador."
	)
	assert t.AVISO_DESDE_EL_EXTERIOR == (
		"DTE-RENTA-07: Un servicio con convenio queda en 0 % porque se prestó desde el exterior. Confirme que nadie vino a El Salvador a "
		"prestarlo, y guarde el contrato y una prueba de dónde se trabajó."
	)
	assert len(renta.NO_SE_HACE) == 7 and all(que and en_su_lugar for que, en_su_lugar in renta.NO_SE_HACE)
