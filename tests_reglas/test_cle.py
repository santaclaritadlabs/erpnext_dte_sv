"""Comprobante de Liquidación (ESP-014): el renglón de cada tipo de DTE, los totales, el armado, qué DTE entran y sus
mensajes."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import cle, estados, fex, respuesta, validacion
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from erpnext_dte_sv.reglas.plazos import Asuetos
from erpnext_dte_sv.reglas.relacionados import Relacionado
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_ccf import documento_ccf, receptor
from tests_reglas.test_fe import EMISOR, IDENT, doc, l
from tests_reglas.test_fex import CATALOGOS, documento_fex
from tests_reglas.test_notas import nota
from tests_reglas.test_retorno import er
from tests_reglas.test_retorno_de_exportacion import er as er_de_exportacion

CODIGO = "0B3D2C1A-0000-4000-8000-0000000000AB"
FECHA = datetime.date(2027, 1, 29)
IVA = {"codigo": "20", "descripcion": "Impuesto al Valor Agregado 13%"}
TURISMO = {"codigo": "59", "descripcion": "Turismo: por alojamiento (5%)"}
C3 = {"codigo": "C3", "descripcion": fex.NOMBRE_TRIBUTO, "valor": 0}


def factura(total=113, **kw):
	return doc([l(total)], **kw)


def renglon(documento, *, invalidado=False):
	"""Desde el JSON como queda guardado, con los números como Decimal."""
	return cle.renglon(
		{
			"documento": rd.leer(rd.compacto(documento)),
			"codigo": CODIGO,
			"fecha": datetime.date(2027, 1, 4),
			"invalidado": invalidado,
		}
	)


def montos(*args, **kw):
	fila = renglon(*args, **kw)
	return tuple(fila[campo] for campo in (*cle.MONTOS, "ivaItem", "ivaPerci"))


def liquidacion(*renglones, **kw):
	return cle.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-08-M001P001-000000000000001"},
			"emisor": EMISOR,
			"receptor": receptor(),
			"renglones": renglones or [renglon(factura())],
			"condicion": "2",
			**kw,
		}
	)


def problemas(d):
	return validacion.revisar(rd.compacto(d), CATALOGOS)


def test_renglon_de_una_factura():
	"""La factura lleva el IVA incluido: el comprobante informa la base y el IVA aparte."""
	assert renglon(factura()) == {
		"tipoDte": "01",
		"tipoGeneracion": 2,
		"numeroDocumento": CODIGO,
		"fechaEmision": "2027-01-04",
		"ventaNoSuj": 0,
		"ventaExenta": 0,
		"ventaGravada": D("100.00"),
		"exportaciones": 0,
		"tributos": ["20"],
		"ivaItem": D("13.00"),
		"observaciones": None,
		"turismo": 0,
		"ivaPerci": 0,
	}


NOTA_DE_DOS_SILLAS = (0, 0, D("-40.00"), 0, D("-5.20"), 0)


@pytest.mark.parametrize(
	("documento", "esperado"),
	[
		(factura(), (0, 0, D("100.00"), 0, D("13.00"), 0)),
		(factura(descuento=D("11.30")), (0, 0, D("90.00"), 0, D("11.70"), 0)),
		(doc([l(20, tasa=0)]), (0, D("20.00"), 0, 0, 0, 0)),
		(doc([l(20, tasa=0, no_sujeta=True)]), (D("20.00"), 0, 0, 0, 0, 0)),
		(documento_ccf(), (0, 0, D("200.00"), 0, D("26.00"), 0)),
		(documento_ccf(percibe=True), (0, 0, D("200.00"), 0, D("26.00"), D("2.00"))),
		(documento_ccf(descuento=D(20), descuento_con_iva=False), (0, 0, D("180.00"), 0, D("23.40"), 0)),
		(nota(), NOTA_DE_DOS_SILLAS),
		(er(), (0, 0, D("-50.00"), 0, D("-6.50"), 0)),
		(documento_fex(), (0, 0, 0, D("50430.00"), 0, 0)),
		(er_de_exportacion(seguro=D("-0.80"), flete=D("-3.50")), (0, 0, 0, D("-500.00"), 0, 0)),
	],
)
def test_montos_de_cada_tipo_y_su_signo(documento, esperado):
	"""Lo que resta mientras vale suma cuando se invalida, y al revés (campos 90 a 93)."""
	assert montos(documento) == esperado
	assert montos(documento, invalidado=True) == tuple(-monto for monto in esperado)


def test_tributos_de_cada_renglon():
	assert renglon(doc([l(20, tasa=0)]))["tributos"] is None
	assert renglon(nota())["tributos"] == ["20"]
	assert renglon(documento_fex())["tributos"] == renglon(er_de_exportacion())["tributos"] == ["C3"]


def test_un_cero_que_resta_no_lleva_signo():
	assert b":-0" not in rd.compacto(renglon(factura(), invalidado=True))


def test_renglon_invalidado():
	assert renglon(factura(), invalidado=True)["observaciones"] == "DOCUMENTO INVALIDADO"


def test_saldo():
	assert cle.saldo([]) == 0
	assert cle.saldo([renglon(documento_ccf(percibe=True))]) == D("228.00")
	assert cle.saldo([renglon(factura(), invalidado=True)]) == D("-113.00")


def test_resumen_del_mes_con_una_factura_invalidada():
	"""El ejemplo de la especificación: 500.00 del mes menos 20.00 de una factura que se invalidó."""
	r = cle.calcular([renglon(factura(565)), renglon(factura("22.60"), invalidado=True)])
	assert r == {
		"totalNoSuj": 0,
		"totalExenta": 0,
		"totalGravada": D("480.00"),
		"exportacion": 0,
		"subTotalVentas": D("480.00"),
		"tributos": [{**IVA, "valor": D("62.40")}],
		"montoTotalOperacion": D("542.40"),
		"ivaPerci": 0,
		"total": D("542.40"),
		"totalLetras": "QUINIENTOS CUARENTA Y DOS 40/100 USD",
	}


def test_resumen_con_exportacion_exenta_y_percepcion():
	r = cle.calcular(
		[
			renglon(documento_fex()),
			renglon(documento_ccf(percibe=True)),
			renglon(doc([l(20, tasa=0)])),
			renglon(doc([l(30, tasa=0, no_sujeta=True)])),
		]
	)
	assert (r["totalNoSuj"], r["totalExenta"], r["totalGravada"], r["exportacion"]) == (30, 20, 200, 50430)
	assert r["tributos"] == [{**IVA, "valor": D("26.00")}, C3]
	assert (r["subTotalVentas"], r["montoTotalOperacion"], r["ivaPerci"]) == (50680, 50706, 2)
	assert r["total"] == 50708
	assert cle.calcular([renglon(doc([l(20, tasa=0)]))])["tributos"] is None


def test_lo_que_resta_de_mas_va_en_cero():
	"""Campos 129 y 138: ni la suma de operaciones ni el valor de un tributo van en negativo."""
	r = cle.calcular([renglon(factura(), invalidado=True), renglon(doc([l(300, tasa=0)]))])
	assert (r["totalGravada"], r["totalExenta"], r["subTotalVentas"]) == (-100, 300, 200)
	assert r["tributos"] == [{**IVA, "valor": 0}]
	assert r["total"] == 200
	assert cle.calcular([renglon(factura(), invalidado=True)])["subTotalVentas"] == 0


def test_condicion():
	assert cle.condicion("2", D(10)) == "2"
	assert cle.condicion("2", D("0.00")) == "1"


def test_armado():
	d = liquidacion(renglon(factura()), renglon(nota()), observaciones=" Ventas de enero ")
	assert d["identificacion"] == {
		**IDENT,
		"numeroControl": "DTE-08-M001P001-000000000000001",
		"version": 2,
		"tipoDte": "08",
		"tipoModelo": 1,
		"tipoOperacion": 1,
		"tipoMoneda": "USD",
		"fusion": None,
	}
	assert d["receptor"] == {
		"tipoDocumento": "36",
		"numDocumento": "06140101901013",
		"codDomiciliado": 1,
		"nrc": "987654",
		"nombre": "Distribuidora El Sol, S.A. de C.V.",
		"codActividad": "62010",
		"descActividad": "Programación informática",
		"nombreComercial": None,
		"direccion": receptor()["direccion"],
		"telefono": None,
		"correo": "compras@example.com",
	}
	assert [c["numItem"] for c in d["cuerpoDocumento"]] == [1, 2]
	assert "ivaPerci" not in d["cuerpoDocumento"][0]
	assert (d["resumen"]["condicionOperacion"], d["resumen"]["observaciones"]) == (2, "Ventas de enero")
	assert (d["emisor"], d["apendice"]) == (EMISOR, None)
	assert problemas(d) == []


def test_documentos_que_pasan_la_revision():
	todos = [factura(), documento_ccf(percibe=True), documento_fex(), nota(), er(), er_de_exportacion()]
	assert problemas(liquidacion(*(renglon(d) for d in todos))) == []
	assert problemas(liquidacion(renglon(factura(565)), renglon(factura(), invalidado=True))) == []
	en_cero = liquidacion(renglon(factura()), renglon(factura(), invalidado=True))
	assert (en_cero["resumen"]["total"], en_cero["resumen"]["condicionOperacion"]) == (0, 1)
	assert en_cero["resumen"]["observaciones"] is None
	assert problemas(en_cero) == []


@pytest.mark.parametrize(
	("cambio", "ruta", "problema"),
	[
		(
			{"totalNoSuj": D(1)},
			"resumen.totalNoSuj",
			"no es la suma de los renglones",
		),
		({"totalExenta": D(1)}, "resumen.totalExenta", "no es la suma de los renglones"),
		({"totalGravada": D(1)}, "resumen.totalGravada", "no es la suma de los renglones"),
		({"exportacion": D(1)}, "resumen.exportacion", "no es la suma de los renglones"),
		({"subTotalVentas": D(1)}, "resumen.subTotalVentas", "no es la suma de los renglones"),
		({"tributos": None}, "resumen.tributos", "no es la suma de los renglones"),
		({"total": D(1)}, "resumen.total", "no es el monto total más el IVA percibido"),
	],
)
def test_revision_de_los_totales(cambio, ruta, problema):
	d = liquidacion()
	d["resumen"].update(cambio)
	assert problemas(d) == [(ruta, problema)]


def test_revision_del_monto_total_y_de_la_percepcion():
	d = liquidacion()
	d["resumen"].update(montoTotalOperacion=D(100), total=D(100))
	assert problemas(d) == [("resumen.montoTotalOperacion", "no es la suma de operaciones más los tributos")]
	d = liquidacion(renglon(documento_ccf(percibe=True)))
	d["resumen"]["total"] = D(226)
	assert problemas(d) == [("resumen.total", "no es el monto total más el IVA percibido")]


def noche(precio=100, **kw):
	return l(precio, turismo=True, tipo=2, **kw)


def test_el_turismo_que_una_agencia_cobra_por_un_hotel():
	"""El ejemplo de la especificación: 100.00 más 13.00 de IVA y 5.00 de turismo. La propina del DTE no se informa."""
	propina = [{"descripcion": "Propina", "monto": D(3)}]
	for documento in (
		doc([noche()], iva_incluido=False, cargos=propina),
		documento_ccf([noche()], cargos=propina),
	):
		fila = renglon(documento)
		assert (fila["tributos"], fila["ventaGravada"], fila["ivaItem"], fila["turismo"]) == (
			["20", "59"],
			100,
			13,
			5,
		)
		d = liquidacion(fila)
		assert "turismo" not in d["cuerpoDocumento"][0]
		assert d["resumen"]["tributos"] == [{**IVA, "valor": 13}, {**TURISMO, "valor": 5}]
		assert (d["resumen"]["montoTotalOperacion"], d["resumen"]["total"]) == (118, 118)
		assert cle.saldo([fila]) == 118
		assert problemas(d) == []


def test_el_turismo_que_resta():
	estadia = renglon(documento_ccf([noche(200)]))
	original = rd.leer(rd.compacto(documento_ccf([noche(200)])))
	devuelta = renglon(
		nota([l(-100, cantidad=-1, precio=100, turismo=True, tipo=2)], original=original, previas=[])
	)
	assert devuelta["turismo"] == -5
	d = liquidacion(estadia, devuelta)
	assert (d["resumen"]["tributos"][1]["valor"], d["resumen"]["total"]) == (5, 118)
	assert problemas(d) == []
	exenta = documento_ccf([noche(tasa=0)])
	assert renglon(exenta)["tributos"] == ["59"]
	d = liquidacion(renglon(documento_ccf()), renglon(exenta, invalidado=True))
	assert d["resumen"]["tributos"] == [{**IVA, "valor": 26}, {**TURISMO, "valor": 0}]
	assert problemas(d) == []


def test_la_revision_del_turismo():
	d = liquidacion()
	d["resumen"]["tributos"].append({**TURISMO, "valor": D(5)})
	d["resumen"].update(montoTotalOperacion=D(118), total=D(118))
	assert problemas(d) == [
		("resumen.tributos", "no es la suma de los renglones"),
		("resumen.montoTotalOperacion", "no es la suma de operaciones más los tributos"),
	]
	d = liquidacion(renglon(documento_ccf([noche()])))
	d["resumen"].update(montoTotalOperacion=D(113), total=D(113))
	assert problemas(d) == [("resumen.montoTotalOperacion", "no es la suma de operaciones más los tributos")]


def test_nombres_de_los_campos_propios():
	assert (
		validacion.etiqueta("cuerpoDocumento.2.numeroDocumento") == "Documento que se liquida en la línea 3"
	)
	assert validacion.etiqueta("resumen.total") == "Total"


# --- Qué DTE entran ---


def dte(**kw):
	return {
		"codigo": CODIGO,
		"tipo": "01",
		"estado": estados.PROCESADO,
		"fecha": datetime.date(2027, 1, 4),
		"invalidado_el": None,
		"mandante": "Editorial",
		"activo_en": None,
		"invalidado_en": None,
		"se_invalida": False,
		**kw,
	}


INVALIDADO = {"estado": estados.INVALIDADO, "activo_en": "LIQ-1", "invalidado_el": datetime.date(2027, 1, 20)}


def error(**kw):
	return cle.error_de_documento(dte(**kw), "Editorial", FECHA)


@pytest.mark.parametrize("tipo", ["01", "03", "05", "06", "11", "18"])
def test_tipos_que_se_liquidan(tipo):
	assert error(tipo=tipo) is None


NO_SE_PUEDE = (
	f"DTE-CLE-01: El documento {CODIGO} no se puede liquidar: tiene que ser una venta por cuenta de este mandante, con sello "
	"del MH. Pulsa otra vez «Traer documentos»."
)


@pytest.mark.parametrize(
	"cambio",
	[
		{"tipo": "04"},
		{"tipo": "08"},
		{"mandante": "Otra editorial"},
		{"mandante": None},
		{"estado": estados.CONTINGENCIA},
		{"estado": estados.RECHAZADO},
		# Nunca se informó activo y se invalidó en un mes posterior, también con un año de diferencia
		{**INVALIDADO, "activo_en": None, "fecha": datetime.date(2026, 12, 28)},
		{**INVALIDADO, "activo_en": None, "fecha": datetime.date(2026, 1, 20)},
		{**INVALIDADO, "invalidado_el": None},  # lo invalidaron fuera del conector
	],
)
def test_no_se_puede_liquidar(cambio):
	assert error(**cambio) == NO_SE_PUEDE


def test_cada_documento_una_vez_activo_y_una_vez_invalidado():
	assert error(activo_en="LIQ-1") == (
		f"DTE-CLE-01: El documento {CODIGO} ya está en la liquidación LIQ-1. Pulsa otra vez «Traer documentos»."
	)
	assert error(**INVALIDADO) is None
	assert "ya está en la liquidación LIQ-2." in error(**INVALIDADO, invalidado_en="LIQ-2")


def test_espera_la_invalidacion_de_la_liquidacion_que_lo_trajo():
	assert error(se_invalida=True) is None
	assert error(**INVALIDADO, se_invalida=True) == (
		f"DTE-CLE-01: El documento {CODIGO} está en la liquidación LIQ-1, que tiene una invalidación en curso. Espera a que "
		"termine y pulsa otra vez «Traer documentos»."
	)


def test_solo_documentos_del_mes():
	assert error(fecha=datetime.date(2027, 1, 1)) is error(fecha=datetime.date(2027, 1, 31)) is None
	assert error(fecha=datetime.date(2026, 12, 31)) == (
		f"DTE-CLE-03: El documento {CODIGO} es de diciembre de 2026 y esta liquidación es de enero de 2027. El MH no acepta "
		"documentos de otro mes. Pulsa otra vez «Traer documentos»; si el documento es del mes pasado y se ofrece «Liquidar el mes "
		"anterior», marca antes esa casilla."
	)
	assert "es de enero de 2026" in error(fecha=datetime.date(2026, 1, 29))


def test_un_invalidado_va_en_el_mes_de_su_evento():
	"""Factura de diciembre invalidada en enero: enero; crédito fiscal, cuyo evento lleva su fecha: diciembre."""
	diciembre = datetime.date(2026, 12, 28)
	assert error(**INVALIDADO, fecha=diciembre) is None
	assert "es de diciembre de 2026" in error(**{**INVALIDADO, "invalidado_el": diciembre}, fecha=diciembre)


def test_por_liquidar():
	dtes = [dte(codigo="A"), dte(codigo="B", activo_en="LIQ-1"), dte(codigo="C", **INVALIDADO)]
	assert cle.por_liquidar(dtes, "Editorial", FECHA) == ["A", "C"]


def test_invalidado_antes_de_liquidarse_va_en_dos_renglones():
	"""Emitido e invalidado en el mes, sin liquidar: un renglón activo y otro con el signo contrario (campo 92, regla 12)."""
	sin_liquidar = dte(codigo="B", **{**INVALIDADO, "activo_en": None})
	assert cle.por_liquidar([dte(codigo="A"), sin_liquidar], "Editorial", FECHA) == ["A", "B", "B"]
	assert cle.estados_por_informar(sin_liquidar) == (False, True)
	assert cle.estados_por_informar(dte()) == (False,)
	assert cle.estados_por_informar(dte(**INVALIDADO)) == (True,)


def test_los_que_caben(monkeypatch):
	monkeypatch.setattr(cle, "MAXIMO", 3)
	assert cle.los_que_caben(["A", "B", "B"]) == ["A", "B", "B"]
	assert cle.los_que_caben(["A", "A", "B", "C"]) == ["A", "A", "B"]
	assert cle.los_que_caben(["A", "B", "C", "C"]) == ["A", "B"]


def test_quinientos_renglones():
	assert cle.aviso_de_maximo(500, 500) is cle.error_de_maximo(500) is None
	assert cle.aviso_de_maximo(501, 499) == (
		"DTE-CLE-02: Hay 501 renglones por liquidar y el MH acepta 500 por comprobante. Esta liquidación trae los primeros "
		"499: valídala y crea otra del mismo mes para los demás."
	)
	assert cle.error_de_maximo(501) == (
		"DTE-CLE-02: Esta liquidación tiene 501 renglones y el MH acepta 500. Pulsa otra vez «Traer documentos»."
	)


def test_renglones_de_un_documento():
	sin_liquidar = dte(**{**INVALIDADO, "activo_en": None})
	assert cle.error_de_renglones(dte(), 1) is cle.error_de_renglones(sin_liquidar, 2) is None
	assert cle.error_de_renglones(dte(), 2) == (
		f"DTE-CLE-01: El documento {CODIGO} está repetido. Pulsa otra vez «Traer documentos»."
	)
	assert cle.error_de_renglones(sin_liquidar, 1) == (
		f"DTE-CLE-01: El documento {CODIGO} se invalidó antes de liquidarse y va en dos renglones, uno activo y otro "
		"invalidado. Pulsa otra vez «Traer documentos»."
	)


def test_mensajes_sin_datos():
	assert cle.SIN_DOCUMENTOS == "DTE-CLE-01: Esta liquidación no tiene documentos. Pulsa «Traer documentos»."
	assert cle.NADA_POR_LIQUIDAR == "No hay documentos de este mandante por liquidar en el mes."


def test_total_negativo():
	assert cle.error_negativo("Editorial", D(0)) is None
	assert cle.error_negativo("Editorial", D("-22.60")) == (
		"DTE-CLE-05: La liquidación de Editorial quedaría en USD -22.60: los documentos que restan pasan a las ventas, y el MH "
		"no acepta un comprobante de liquidación negativo. Espera a tener más ventas del mes o consulta con tu contador cómo "
		"informarlo al mandante."
	)


# --- Avisos ---


def test_cuando_se_avisa():
	"""Enero de 2027 termina un domingo: el quinto día hábil desde el final es el lunes 25; con el 28 de asueto, el viernes 22."""
	enero = [datetime.date(2027, 1, n) for n in range(1, 32)]
	assert [d.day for d in enero if cle.toca_avisar(d, None)] == [25, 31]
	asuetos = Asuetos("MH", enero[0], enero[-1], frozenset({datetime.date(2027, 1, 28)}))
	assert [d.day for d in enero if cle.toca_avisar(d, asuetos)] == [22, 31]


def test_aviso_de_lo_que_falta_liquidar():
	assert cle.msg_por_liquidar("Editorial", ["03", "01", "01"], datetime.date(2027, 1, 25)) == (
		"DTE-CLE-04: Faltan por liquidar documentos de enero de 2027 vendidos por cuenta de Editorial (facturas: 2 y "
		"comprobantes de crédito fiscal: 1). Emite la liquidación a más tardar el 31/01/2027: el MH no acepta en un comprobante "
		"de liquidación documentos de un mes anterior."
	)


def test_invalidar_un_documento_de_un_mes_cerrado():
	febrero, liquidado = datetime.date(2027, 2, 5), dte(tipo="03", activo_en="LIQ-1")
	enero = datetime.date(2027, 1, 31)

	def aviso(hoy=febrero, atrasada=None, **cambios):
		return cle.aviso_al_invalidar({**liquidado, **cambios}, hoy=hoy, atrasada=atrasada)

	assert aviso(hoy=FECHA) is None
	assert aviso(tipo="01") is None
	assert aviso(activo_en=None) is None
	inicio = (
		f"DTE-CLE-06: El documento {CODIGO} ya se informó al mandante en la liquidación LIQ-1, de enero de 2027, y ese mes ya "
		"terminó. "
	)
	assert aviso() == inicio + (
		"El MH no acepta un comprobante nuevo que lo informe invalidado. Consulta con tu contador cómo informarlo al mandante."
	)
	assert aviso(atrasada=enero) == inicio + (
		"Infórmalo invalidado en una liquidación nueva con «Liquidar el mes anterior», que se ofrece hasta el décimo día hábil de "
		"este mes, o consulta con tu contador cómo informarlo al mandante."
	)


# --- Fin de mes ---

ENERO = datetime.date(2027, 1, 31)


def febrero(dia):
	return datetime.date(2027, 2, dia)


def test_la_fecha_del_mes_anterior_se_admite_hasta_el_decimo_dia_habil():
	"""El décimo día hábil de febrero de 2027 es el viernes 12; con un asueto, el lunes 15."""
	assert cle.fecha_atrasada(febrero(1), None) == ENERO
	assert cle.fecha_atrasada(febrero(12), None) == ENERO
	assert cle.fecha_atrasada(febrero(13), None) is None
	asuetos = Asuetos("MH", ENERO, datetime.date(2027, 12, 31), frozenset({febrero(3)}))
	assert cle.fecha_atrasada(febrero(15), asuetos) == ENERO
	assert cle.fecha_atrasada(febrero(16), asuetos) is None
	assert cle.fecha_atrasada(datetime.date(2027, 1, 4), None) == datetime.date(2026, 12, 31)


def test_el_aviso_del_plazo_vencido_sale_una_vez():
	assert [d for d in range(1, 29) if cle.mes_que_vencio(febrero(d), None)] == [13]
	assert cle.mes_que_vencio(febrero(13), None) == ENERO
	asuetos = Asuetos("MH", ENERO, datetime.date(2027, 12, 31), frozenset({febrero(3)}))
	assert [d for d in range(1, 29) if cle.mes_que_vencio(febrero(d), asuetos)] == [16]


def test_un_borrador_del_mes_anterior_que_se_quedo_atras():
	assert cle.error_mes_anterior(febrero(12), ENERO) is None
	assert cle.error_mes_anterior(febrero(13), None) == (
		"DTE-CLE-03: Ya no se puede liquidar enero de 2027: el plazo es el décimo día hábil del mes siguiente. Quita la marca "
		"«Liquidar el mes anterior» y consulta con tu contador cómo informar esos documentos al mandante."
	)


def test_documentos_que_se_quedaron_sin_liquidar():
	assert cle.msg_mes_sin_liquidar("Editorial", ["01"], ENERO) == (
		"DTE-CLE-06: Quedaron sin liquidar documentos de enero de 2027 vendidos por cuenta de Editorial (facturas: 1), y ya no se "
		"puede emitir un comprobante de liquidación de ese mes. Consulta con tu contador cómo informarlos al mandante."
	)


def test_el_mh_rechaza_la_fecha_del_mes_anterior():
	assert cle.msg_atrasada_rechazada("LIQ-1", ENERO) == (
		"DTE-CLE-06: El MH rechazó la liquidación LIQ-1, que lleva la fecha 31/01/2027 porque sus documentos son de enero de 2027. "
		"Si la rechazó por la fecha, esos documentos quedan sin liquidar: consulta con tu contador cómo informarlos al mandante."
	)


def test_invalidar_una_liquidacion_que_no_se_puede_repetir():
	def aviso(**meses):
		return cle.aviso_al_invalidar_liquidacion("LIQ-1", FECHA, **meses)

	assert aviso(hoy=FECHA, atrasada=None) is None
	assert aviso(hoy=febrero(3), atrasada=ENERO) is None
	assert aviso(hoy=febrero(15), atrasada=None) == (
		"DTE-CLE-06: Los documentos de la liquidación LIQ-1 son de enero de 2027 y ya no se puede emitir otro comprobante de ese "
		"mes. Al invalidarla quedan sin liquidar: consulta con tu contador cómo informarlos al mandante."
	)
	assert aviso(hoy=datetime.date(2027, 3, 1), atrasada=febrero(28))


# --- La factura de la comisión ---


def test_solo_se_relaciona_una_liquidacion_propia_y_con_sello():
	assert cle.error_liquidacion_que_se_cobra("LIQ-1", corresponde=True, estado="Procesado") is None
	esperado = (
		"La liquidación LIQ-1 no se puede relacionar con esta factura: tiene que ser de la misma empresa y del mismo cliente, y "
		"tener el sello del MH. Elige otra en «Liquidación que se cobra»."
	)
	assert cle.error_liquidacion_que_se_cobra("LIQ-1", corresponde=False, estado="Procesado") == esperado
	assert cle.error_liquidacion_que_se_cobra("LIQ-1", corresponde=True, estado="Invalidado") == esperado


@pytest.mark.parametrize("armar", [lambda **kw: doc([l(113)], **kw), documento_ccf])
def test_la_factura_de_la_comision_relaciona_la_liquidacion(armar):
	"""El MH pide citar el documento relacionado en cada línea (Anexo IV, campo 80, regla 2)."""
	d = armar(relacionados=[Relacionado("08", CODIGO, FECHA)])
	assert d["documentoRelacionado"] == [
		{
			"tipoDocumento": "08",
			"tipoGeneracion": 2,
			"numeroDocumento": CODIGO,
			"fechaEmision": "2027-01-29",
		}
	]
	assert {i["numeroDocumento"] for i in d["cuerpoDocumento"]} == {CODIGO}
	assert problemas(d) == []
	assert rg.modelo({**d, "selloRecibido": "SELLO"}, nombres)["relacionados"] == [
		("Comprobante de liquidación", CODIGO, "29/01/2027")
	]
	propia = armar()
	assert propia["documentoRelacionado"] is None
	assert {i["numeroDocumento"] for i in propia["cuerpoDocumento"]} == {None}


def test_las_observaciones_no_pasan_del_maximo():
	assert len(liquidacion(observaciones="a" * 3001)["resumen"]["observaciones"]) == 3000


# --- Representación gráfica ---


def modelo(*renglones, **kw):
	d = rd.leer(rd.compacto(liquidacion(*renglones, **kw)))
	return rg.modelo(respuesta.archivo_dte(d, "a.b.c", "SELLO"), nombres)


def test_representacion_grafica():
	m = modelo(renglon(factura(1130)), renglon(nota()), observaciones="Enero")
	assert m["sin_relacionados"] is True
	assert [i["n"] for i in m["items"]] == list(range(1, len(m["items"]) + 1))
	assert (m["tipo"], m["titulo_emisor"], m["titulo_receptor"]) == (
		"Comprobante de liquidación",
		"Emisor (comisionista)",
		"Receptor (mandante)",
	)
	assert m["columnas"] == [
		"N.º de ítem",
		"Tipo de documento relacionado",
		"Tipo de generación",
		"N.º de documento relacionado",
		"Fecha de generación",
		"Ventas no sujetas",
		"Ventas exentas",
		"Ventas gravadas",
		"Exportaciones",
	]
	assert [i["celdas"] for i in m["items"]] == [
		[1, "Factura", "Electrónico", CODIGO, "04/01/2027", "0.00", "0.00", "1,000.00", "0.00"],
		[2, "Nota de crédito", "Electrónico", CODIGO, "04/01/2027", "0.00", "0.00", "−40.00", "0.00"],
	]
	assert m["resumen"] == [
		("Total de operaciones no sujetas", "0.00"),
		("Total de operaciones exentas", "0.00"),
		("Total de operaciones gravadas", "960.00"),
		("Total de operaciones de exportación", "0.00"),
		("Suma de operaciones", "960.00"),
		("Impuesto al Valor Agregado 13%", "124.80"),
		("Monto total de la operación", "1,084.80"),
		("IVA percibido", "0.00"),
	]
	assert (m["titulo_total"], m["total"], m["observaciones"]) == ("Total", "1,084.80", "Enero")
	assert m["relacionados"] == [] and m["tercero"] is None


def test_la_columna_de_observaciones_solo_si_hay_un_invalidado():
	m = modelo(renglon(factura(226)), renglon(factura(), invalidado=True))
	assert m["columnas"][-1] == "Observaciones"
	assert [i["celdas"][-1] for i in m["items"]] == ["—", "DOCUMENTO INVALIDADO"]
	assert m["observaciones"] == "—"
