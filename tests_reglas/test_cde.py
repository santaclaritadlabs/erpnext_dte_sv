"""Comprobante de donación (ESP-015): el ejemplo de la fundación, sus revisiones, los textos de sus mensajes, el asiento
del efectivo y su representación gráfica. Los donantes son ficticios."""

import datetime
import json
import re
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import cde, estados, factura, plazos, respuesta, validacion
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_fe import EMISOR, IDENT

CATALOGOS = {
	"unidades": {59, 99},
	"formas_pago": {"01", "05"},
	"actividades": {"62010"},
	"documentos": {"03", "13", "36", "37"},
	"distritos": {("06", "20", "01")},
	"paises": {"US", "SV"},
}
CAFE = {
	"nombre": "Café La Cumbre, S.A. de C.V.",
	"tipo_documento": "36",
	"numero": "0614-030303-103-3",
	"nrc": "123456-7",
	"cod_actividad": "62010",
	"desc_actividad": "Elaboración de café",
	"direccion": EMISOR["direccion"],
	"telefono": "2310-0100",
	"correo": "rsc@example.com",
	"cod_pais": "SV",
	"en_el_salvador": True,
}
EXTRANJERA = {
	"nombre": "Sarah Johnson",
	"tipo_documento": "03",
	"numero": "X12345678",
	"nrc": None,
	"cod_actividad": None,
	"desc_actividad": None,
	"direccion": None,
	"telefono": None,
	"correo": "sarah.j@example.com",
	"cod_pais": "US",
	"en_el_salvador": False,
}
RESOLUCION = {"identificacion": " Resolución 10001-NEX-0123-2025, del 15/03/2025 ", "descripcion": None}
CARTA = {"identificacion": "Carta de donación CLC-2027-003", "descripcion": "Carta del donante"}


def linea(tipo, valor, cantidad=1, unidad=59, depreciacion=0, **kw):
	return cde.completar(
		{
			"tipo": tipo,
			"cantidad": D(str(cantidad)),
			"unidad": unidad,
			"valor_unitario": D(str(valor)),
			"depreciacion": D(str(depreciacion)),
			"codigo": None,
			"descripcion": "Aporte",
			**kw,
		}
	)


EFECTIVO = linea(cde.EFECTIVO, 500)
COMPUTADORA = linea(cde.BIEN, 900, depreciacion=300, codigo="PC-1", descripcion="Computadora usada")
CONSULTA = linea(cde.SERVICIO, 250, cantidad=3)


def comprobante(donante=CAFE, lineas=(EFECTIVO, COMPUTADORA), pagos=(("05", D(500)),), **kw):
	return cde.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-15-M001P001-000000000000012"},
			"emisor": EMISOR,
			"receptor": cde.receptor(donante)[0],
			"resolucion": RESOLUCION,
			"documentos": [CARTA],
			"lineas": lineas,
			"pagos": pagos,
			**kw,
		}
	)


# --- Líneas ---


def test_columnas_fijas_y_valor_donado_por_tipo():
	efectivo = linea(cde.EFECTIVO, 500, cantidad=7, unidad=59, depreciacion=20)
	assert (efectivo["cantidad"], efectivo["unidad"], efectivo["depreciacion"]) == (1, 99, 0)
	assert efectivo["valor"] == 500
	assert (COMPUTADORA["cantidad"], COMPUTADORA["unidad"], COMPUTADORA["valor"]) == (1, 59, 600)
	servicio = linea(cde.SERVICIO, 250, cantidad=3, unidad=59, depreciacion=20)
	assert (servicio["cantidad"], servicio["unidad"], servicio["depreciacion"]) == (3, 99, 0)
	assert servicio["valor"] == 750
	assert linea(cde.BIEN, "0.333333335", cantidad=1)["valor"] == D("0.33333334")
	assert linea(None, 5, cantidad=2)["valor"] == 10  # todavía sin tipo


def test_totales():
	lineas = [EFECTIVO, linea(cde.EFECTIVO, "0.505"), COMPUTADORA, CONSULTA]
	assert cde.efectivo(lineas) == D("500.51")
	assert cde.total(lineas) == D("1850.51")
	assert cde.efectivo([COMPUTADORA]) == 0


# --- Mensajes ---


def test_depreciacion_mayor_que_el_valor():
	assert cde.error_lineas([EFECTIVO, linea(cde.BIEN, 900, depreciacion=900)]) is None
	assert cde.error_lineas([EFECTIVO, linea(cde.BIEN, 450, cantidad=2, depreciacion="900.01")]) == (
		"DTE-CDE-04: En la línea 2, la depreciación (USD 900.01) es mayor que el valor del bien (USD 900.00). Revisa el "
		"valor unitario o la depreciación."
	)


def test_formas_de_pago_del_efectivo():
	assert cde.error_pagos(D(500), [D(300), D(200)]) is None
	assert cde.error_pagos(D(0), []) is None
	assert cde.error_pagos(D(500), [D(300), D("199.99")]) == (
		"DTE-CDE-03: Las formas de pago suman USD 499.99 y el efectivo donado es USD 500.00. Corrige la tabla «Formas de "
		"pago» para que sumen lo mismo."
	)
	assert cde.error_pagos(D(0), [D(20)]) == (
		"DTE-CDE-03: Esta donación no tiene líneas en efectivo y lleva formas de pago por USD 20.00. Quita las formas de pago "
		"o agrega la línea del efectivo."
	)
	assert cde.error_pagos(D(500), []).startswith("DTE-CDE-03: Las formas de pago suman USD 0.00")


def test_datos_del_donante():
	assert cde.error_donante("Ana", cde.receptor(CAFE)[0]) is None
	sin_numero = cde.receptor({**CAFE, "numero": None})[0] | {"tipoDocumento": "36"}
	assert cde.error_donante("Ana", sin_numero) == (
		"DTE-CDE-02: Para emitir el comprobante de donación a Ana falta su número de documento («ID Fiscal»). Complétalo en el "
		"cliente."
	)
	dos = cde.error_donante("Ana", {"nombre": "Ana", "tipoDocumento": None, "numDocumento": None})
	assert "a Ana faltan su tipo de documento" in dos and dos.endswith("Complétalos en el cliente.")
	nada = {"nombre": None, "tipoDocumento": None, "numDocumento": None}
	assert cde.error_donante("Ana", nada) == (
		"DTE-CDE-02: Para emitir el comprobante de donación a Ana faltan su nombre, su tipo de documento de identificación y su "
		"número de documento («ID Fiscal»). Complétalos en el cliente."
	)


def test_documentos_del_donante():
	assert cde.error_documentos([]) is None and cde.error_documentos([CARTA] * 9) is None
	assert cde.error_documentos([CARTA] * 10) == (
		"DTE-JSON-01: «Documentos del donante» admite hasta 9 filas."
	)
	error = cde.error_documentos([CARTA, {**CARTA, "descripcion": "x"}])
	assert error.startswith("DTE-JSON-01: En «Documentos del donante», fila 2: ")


def test_lo_que_pide_el_emisor():
	assert cde.error_emisor(["01"], None, None, None) is None
	assert cde.error_emisor(["15"], "Res. 1", None, "Donaciones - X") is None
	assert cde.error_emisor(["15"], "Res. 1", "Del 15/03/2025", "Donaciones - X") is None
	assert cde.error_emisor(["01", "15"], " ", None, "Donaciones - X") == (
		"DTE-CDE-01: Para emitir comprobantes de donación escribe la «Resolución de donatario (art. 6 LISR)», que va en cada "
		"uno. Pide al contador su número y su fecha."
	)
	assert cde.error_emisor(["15"], "Res. 1", None, None) == (
		"DTE-CDE-05: Para emitir comprobantes de donación elige la «Cuenta de ingresos por donaciones», donde el conector "
		"registra las donaciones en efectivo. Pregunta al contador cuál es."
	)
	assert "«Resolución de donatario" in cde.error_emisor(["15"], "R" * 101, None, "C")
	assert "«Detalle de la resolución»" in cde.error_emisor(["15"], "Res. 1", "R" * 301, "C")


def test_entrada_de_pago():
	pago = {
		"name": "PE-1",
		"docstatus": 1,
		"company": "X",
		"payment_type": "Receive",
		"party_type": "Customer",
		"party": "Ana",
		"mode_of_payment": "Cash",
		"total_allocated_amount": 0,
	}
	assert cde.error_entrada_de_pago(pago, "X", "Ana") is None
	for cambio, razon in (
		({"docstatus": 2}, "no está validada"),
		({"company": "Y"}, "es de otra empresa"),
		({"payment_type": "Pay"}, "no es un cobro"),
		({"party": "Luis"}, "no es de este donante"),
		({"party_type": "Supplier"}, "no es de este donante"),
		({"mode_of_payment": None}, "no tiene forma de pago"),
		({"total_allocated_amount": 0.01}, "ya paga una factura o un pedido, y una donación no paga nada"),
	):
		assert cde.error_entrada_de_pago(pago | cambio, "X", "Ana") == (
			f"La entrada de pago PE-1 {razon}. Elige otra."
		)


def test_entrada_de_pago_repetida():
	assert cde.error_entrada_repetida("PE-1", None) is None
	assert cde.error_entrada_repetida("PE-1", "DON-1") == (
		"DTE-CDE-07: La entrada de pago PE-1 ya está en la donación DON-1, y el mismo dinero no va en dos comprobantes. "
		"Elige otra entrada de pago, o cancela o invalida primero esa donación."
	)


# --- Asiento ---


def test_asiento_del_efectivo():
	pagos = [("Transferencia", D(300)), ("Cash", D("200.50"))]
	cuentas = {"Transferencia": "Banco - X", "Cash": "Caja - X"}
	assert cde.filas_del_asiento(pagos, cuentas, "Donaciones - X") == [
		("Banco - X", D(300), 0),
		("Caja - X", D("200.50"), 0),
		("Donaciones - X", 0, D("500.50")),
	]


def test_forma_de_pago_sin_cuenta():
	assert cde.error_cuentas("X", [], []) is None
	assert cde.error_cuentas("X", ["Cash", "Cash", "Cheque"], ["ana@example.com", "luis@example.com"]) == (
		"DTE-CDE-06: No se puede registrar el efectivo de la donación: falta la cuenta de «Cash» y «Cheque» en la empresa X. "
		"Pide al técnico (System Manager: ana@example.com, luis@example.com) que la agregue en la tabla «Accounts» de la "
		"forma de pago (Mode of Payment)."
	)
	assert "(System Manager: ninguno asignado)" in cde.error_cuentas("X", ["Cash"], [])


# --- El JSON ---


def test_ejemplo_de_la_fundacion():
	d = comprobante()
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	assert d["identificacion"] == {
		"version": 2,
		"ambiente": "00",
		"tipoDte": "15",
		"numeroControl": "DTE-15-M001P001-000000000000012",
		"codigoGeneracion": IDENT["codigoGeneracion"],
		"tipoModelo": 1,
		"tipoOperacion": 1,
		"fecEmi": "2026-12-18",
		"horEmi": "10:00:00",
		"tipoMoneda": "USD",
	}
	assert (d["emisor"]["tipoDocumento"], d["emisor"]["numDocumento"]) == ("36", EMISOR["nit"])
	assert "nit" not in d["emisor"] and d["emisor"]["nrc"] == EMISOR["nrc"]
	assert d["otrosDocumentos"] == [
		{
			"codDocAsociado": 1,
			"descDocumento": "Resolución 10001-NEX-0123-2025, del 15/03/2025",
			"detalleDocumento": "Calificación como donataria, art. 6 LISR",
		},
		{
			"codDocAsociado": 2,
			"descDocumento": "Carta de donación CLC-2027-003",
			"detalleDocumento": "Carta del donante",
		},
	]
	assert d["cuerpoDocumento"][1] == {
		"numItem": 2,
		"tipoDonacion": 2,
		"cantidad": 1,
		"codigo": "PC-1",
		"uniMedida": 59,
		"descripcion": "Computadora usada",
		"tipoDepreciacion": 300,
		"valorUni": 900,
		"valor": 600,
	}
	assert d["resumen"] == {
		"valorTotal": 1100,
		"totalLetras": "MIL CIEN 00/100 USD",
		"pagos": [{"codigo": "05", "montoPago": 500, "referencia": None}],
	}
	assert d["apendice"] is None
	assert rd.total(d["resumen"]) == 1100
	assert (d["receptor"]["codDomiciliado"], d["receptor"]["codPais"]) == (1, "SV")
	assert (d["receptor"]["tipoDocumento"], d["receptor"]["numDocumento"]) == ("36", "06140303031033")


def test_fijos_coinciden_con_el_armado():
	d = json.loads(rd.compacto(comprobante()))
	for campo in ("version", "tipoDte", "tipoModelo", "tipoOperacion", "tipoMoneda"):
		assert d["identificacion"][campo] == cde.FIJOS[campo][0]
	assert d["apendice"] == cde.FIJOS["apendice"][0]


def test_donacion_de_un_servicio_de_una_extranjera():
	sin_nrc = {**EMISOR, "nrc": ""}
	detalle = {**RESOLUCION, "descripcion": "Vence en 2028"}
	d = comprobante(EXTRANJERA, (CONSULTA,), (), documentos=[], resolucion=detalle, emisor=sin_nrc)
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	assert d["emisor"]["nrc"] is None
	assert d["resumen"]["pagos"] is None and d["resumen"]["valorTotal"] == 750
	assert [o["detalleDocumento"] for o in d["otrosDocumentos"]] == ["Vence en 2028"]
	assert (d["receptor"]["codDomiciliado"], d["receptor"]["codPais"]) == (2, "US")
	assert d["receptor"]["direccion"] is None and d["receptor"]["nrc"] is None


def test_donante_sin_direccion_es_de_el_salvador():
	assert cde.receptor({**CAFE, "cod_pais": None})[0]["codPais"] == "SV"


def test_decimales_y_largo_de_la_linea():
	bien = linea(cde.BIEN, "1.23456789", "2.5", depreciacion="0.00000001", descripcion="x" * 1501)
	cuerpo, _ = cde.calcular({"lineas": [bien], "pagos": []})
	assert (cuerpo[0]["cantidad"], cuerpo[0]["valorUni"]) == (D("2.5"), D("1.23456789"))
	assert cuerpo[0]["tipoDepreciacion"] == D("0.00000001")
	assert len(cuerpo[0]["descripcion"]) == rd.MAX_DESCRIPCION
	exacta = linea(cde.BIEN, 1, cantidad="1.0625")
	assert cde.calcular({"lineas": [exacta], "pagos": []})[0][0]["cantidad"] == D("1.0625")


def test_codigo_de_articulo_largo_no_va():
	largo = linea(cde.BIEN, 1, codigo="A" * 26)
	justo = linea(cde.BIEN, 1, codigo="A" * 25)
	cuerpo, _ = cde.calcular({"lineas": [largo, justo], "pagos": []})
	assert [c["codigo"] for c in cuerpo] == [None, "A" * 25]


VALOR = "no es la cantidad por el valor unitario menos la depreciación"
FIJA = "no es el valor fijo de su tipo de donación"
FUERA = r"el código \w+ no está en el catálogo.*"


@pytest.mark.parametrize(
	"cambiar, ruta, problema",
	[
		(lambda d: d["cuerpoDocumento"][1].update(valor=D("600.01")), "cuerpoDocumento.1.valor", VALOR),
		(
			lambda d: d["cuerpoDocumento"][0].update(cantidad=2, valor=D(1000)),
			"cuerpoDocumento.0.cantidad",
			FIJA,
		),
		(lambda d: d["cuerpoDocumento"][0].update(uniMedida=59), "cuerpoDocumento.0.uniMedida", FIJA),
		(
			lambda d: d["cuerpoDocumento"][0].update(tipoDepreciacion=D(1), valor=D(499)),
			"cuerpoDocumento.0.tipoDepreciacion",
			FIJA,
		),
		(lambda d: d["cuerpoDocumento"][1].update(uniMedida=1), "cuerpoDocumento.1.uniMedida", FUERA),
		(lambda d: d["cuerpoDocumento"][1].update(tipoDonacion=4), "cuerpoDocumento.1.tipoDonacion", FUERA),
		(
			lambda d: d["resumen"].update(valorTotal=D(1101)),
			"resumen.valorTotal",
			"no es la suma de las líneas",
		),
		(
			lambda d: d["resumen"].update(pagos=None),
			"resumen.pagos",
			"los pagos no suman el efectivo donado",
		),
		(lambda d: d["resumen"]["pagos"][0].update(codigo="77"), "resumen.pagos.0.codigo", FUERA),
		(lambda d: d["receptor"].update(codPais="ZZ"), "receptor.codPais", FUERA),
		(lambda d: d["receptor"].update(tipoDocumento="99"), "receptor.tipoDocumento", FUERA),
	],
)
def test_revision_local(cambiar, ruta, problema):
	d = comprobante()
	cambiar(d)
	problemas = validacion.revisar(rd.compacto(d), CATALOGOS)
	assert problemas[0][0] == ruta and validacion.etiqueta(ruta)
	assert re.fullmatch(problema, problemas[0][1])


def test_revision_de_todas_las_lineas():
	"""Un tipo desconocido no impide revisar las líneas que siguen, y el redondeo a ocho decimales no es un error."""
	d = comprobante()
	d["cuerpoDocumento"][0]["tipoDonacion"] = 4
	d["cuerpoDocumento"][1]["valor"] = D("600.01")
	rutas = [ruta for ruta, _ in validacion.revisar(rd.compacto(d), CATALOGOS)]
	assert rutas[:2] == ["cuerpoDocumento.0.tipoDonacion", "cuerpoDocumento.1.valor"]
	d = comprobante()
	d["cuerpoDocumento"][1]["valor"] = D("600.00000001")
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_una_donacion_sin_valor_no_se_emite():
	d = comprobante(lineas=(linea(cde.BIEN, 900, depreciacion=900),), pagos=())
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == [
		("resumen.valorTotal", "tiene que ser mayor que cero")
	]
	un_centavo = comprobante(lineas=(linea(cde.BIEN, "0.01"),), pagos=())
	assert validacion.revisar(rd.compacto(un_centavo), CATALOGOS) == []


# --- Plazos, contingencia y cancelación ---


def test_nunca_entra_en_contingencia():
	assert conf.DONACION not in rc.ADMITEN and conf.DONACION in conf.TIPOS_SOPORTADOS
	# Sin respuesta después de los reenvíos, espera; sale cuando el MH contesta que no lo tiene.
	assert rc.siguiente_paso("Sin respuesta", rc.MAX_ENVIOS, admite=rc.admite(conf.DONACION)) == rc.ESPERAR
	assert factura.error_al_cancelar(estados.TRANSMITIENDO, conf.en_corto(conf.DONACION_RECIBIDA)).startswith(
		"DTE-ORIGEN-01: El DTE de esta donación se envió al MH"
	)


def test_invalidacion():
	assert conf.DONACION in plazos.EN_DIAS_HABILES
	emision = datetime.datetime(2027, 1, 11, 10, 5)
	despues = datetime.datetime(2027, 2, 3, 9, 0)
	assert ri.momento_del_evento(conf.DONACION, emision, despues) == emision
	evento = rei.evento(
		"C",
		emision,
		comprobante(),
		"SELLO",
		{
			"tipo": ri.RESCINDIR,
			"descripcion": "No se hizo",
			"reemplazo": None,
			"realiza": ("Ana", "13", "012345678"),
			"solicita": ("Luis", "13", "012345678"),
		},
	)
	assert evento["emisor"]["nit"] == EMISOR["nit"]
	assert evento["documento"]["numDocumento"] == "06140303031033"
	assert "la donación DON-1 se cancela en ERPNext" in ri.confirmacion(
		"15", "DTE-15-1", "DON-1", conf.DONACION_RECIBIDA
	)


# --- Representación gráfica ---

NOMBRES = {
	("documento", "36"): "NIT",
	("documento", "03"): "Pasaporte",
	("tipo_donacion", "1"): "Efectivo",
	("tipo_donacion", "2"): "Bien",
	("tipo_donacion", "3"): "Servicio",
	("unidad", "59"): "Unidad",
	("unidad", "99"): "Otra",
	("forma_pago", "05"): "Transferencia, depósito bancario",
	("documento_asociado", "1"): "Emisor",
	("documento_asociado", "2"): "Receptor",
	("pais", "US"): "Estados Unidos",
}


def modelo(*args, catalogos=NOMBRES, **kw):
	d = json.loads(rd.compacto(comprobante(*args, **kw)))
	return rg.modelo(respuesta.archivo_dte(d, "a.b.c", "SELLO"), lambda c, k: catalogos.get((c, k)))


def test_representacion_grafica():
	m = modelo()
	assert m["tipo"] == "Comprobante de donación"
	assert (m["titulo_emisor"], m["titulo_receptor"]) == ("Emisor (donatario)", "Receptor (donante)")
	assert (m["documento_emisor"], m["emisor"]["nit"]) == ("NIT", EMISOR["nit"])
	assert m["items"][1] == {
		"n": 2,
		"tipo": "Bien",
		"cantidad": "1",
		"unidad": "Unidad",
		"codigo": "PC-1",
		"descripcion": "Computadora usada",
		"montos": ("900.00", "300.00", "600.00"),
	}
	assert m["formas_de_pago"] == ["Transferencia, depósito bancario · 500.00"]
	assert (m["titulo_total"], m["total"], m["letras"]) == (
		"Total de la donación",
		"1,100.00",
		"MIL CIEN 00/100 USD",
	)
	assert len(m["asociados"][0]["filas"]) == 2
	rotulos = [rotulo for rotulo, _, _ in m["receptor"]]
	assert "Actividad económica" in rotulos and "País" not in rotulos
	assert rg.GUION not in [valor for _, valor, _ in m["receptor"]]
	assert (m["donacion"], m["sin_relacionados"]) == (True, True)


def test_representacion_grafica_de_una_extranjera():
	m = modelo(EXTRANJERA, (CONSULTA,), ())
	assert m["receptor"] == [
		("Nombre", "Sarah Johnson", False),
		("Tipo de documento de identificación", "Pasaporte", False),
		("Número de documento de identificación", "X12345678", False),
		("País", "Estados Unidos", False),
		("Domicilio fiscal", "No domiciliado", False),
		("Correo electrónico", "sarah.j@example.com", True),
		("Teléfono", "—", False),
		("Dirección", "—", False),
	]
	assert m["formas_de_pago"] == ["—"]


def test_un_codigo_que_el_catalogo_no_tiene_se_imprime():
	m = modelo(EXTRANJERA, (CONSULTA,), (), catalogos={})
	assert (m["documento_emisor"], m["items"][0]["tipo"], m["items"][0]["unidad"]) == ("36", "3", "99")
	assert ("País", "US", False) in m["receptor"]
