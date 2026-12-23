import copy
import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta, validacion
from tests_reglas.test_fe import doc, l

CATALOGOS = {
	"unidades": {59, 99},
	"formas_pago": {"01", "13"},
	"actividades": {"62010"},
	"documentos": {"13", "36"},
	"distritos": {("06", "20", "01")},
}


def problemas(d):
	return validacion.revisar(rd.compacto(d), CATALOGOS)


def rutas(d):
	return [r for r, _ in validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)]


def test_documento_armado_pasa_las_dos_revisiones():
	assert (
		problemas(doc([l(113), l(50, tasa=0), l(20, tasa=0, no_sujeta=1)], cobros=[("01", D(183), None)]))
		== []
	)


def test_esquema_detecta_campo_faltante():
	d = doc([l(113)])
	del d["receptor"]["nombre"]
	p = problemas(d)
	assert p and p[0][0] == "receptor"
	assert "nombre" in p[0][1]


def test_etiquetas():
	assert validacion.ruta_generica("cuerpoDocumento.3.cantidad") == "cuerpoDocumento.cantidad"
	nombre = validacion.etiqueta("cuerpoDocumento.3.cantidad")
	assert nombre and nombre.endswith(" 4")
	assert validacion.etiqueta("resumen.totalPagar")
	assert validacion.etiqueta("resumen.noExiste.otro") == validacion.etiqueta("resumen")
	assert validacion.etiqueta("zzz") is None


def test_reglas_textos_y_catalogos():
	d = doc([l(113)])
	d["receptor"]["nombre"] = " Cliente"
	d["emisor"]["codActividad"] = "99999"
	d["emisor"]["direccion"]["distrito"] = "09"
	d["receptor"]["tipoDocumento"] = "02"
	d["receptor"]["codActividad"] = "62010"
	d["cuerpoDocumento"][0]["uniMedida"] = 1
	d["resumen"]["pagos"][0]["codigo"] = "99"
	r = rutas(d)
	for esperado in (
		"receptor.nombre",
		"emisor.codActividad",
		"emisor.direccion.distrito",
		"receptor.tipoDocumento",
		"cuerpoDocumento.0.uniMedida",
		"resumen.pagos.0.codigo",
	):
		assert esperado in r
	assert "receptor.codActividad" not in r


def test_reglas_caracter_de_control():
	d = doc([l(113)])
	d["receptor"]["nombre"] = "Cli\x01ente"
	assert "receptor.nombre" in rutas(d)


def test_reglas_aritmetica_de_linea():
	d = doc([l(113)])
	d["cuerpoDocumento"][0]["precioUni"] = D("120")
	d["cuerpoDocumento"][0]["ivaItem"] = D("14")
	assert rutas(d)[:2] == ["cuerpoDocumento.0.precioUni", "cuerpoDocumento.0.ivaItem"]
	ex = doc([l(50, tasa=0)], cobros=[("01", D(50), None)])
	ex["cuerpoDocumento"][0]["ivaItem"] = D("0.01")
	assert "cuerpoDocumento.0.ivaItem" in rutas(ex)
	ok = doc([l(113)])
	ok["cuerpoDocumento"][0]["precioUni"] = D("113.01")
	assert rutas(ok) == []


def test_reglas_resumen():
	for campo in (
		"totalGravada",
		"totalExenta",
		"totalNoSuj",
		"subTotalVentas",
		"totalDescu",
		"subTotal",
		"totalIva",
		"totalPagar",
	):
		d = doc([l(113)])
		d["resumen"][campo] = d["resumen"][campo] + D("0.02")
		assert f"resumen.{campo}" in rutas(d), campo


def test_reglas_iva_con_descuento_de_la_factura():
	"""El IVA del descuento de la factura se resta con la tasa exacta (13/113): con un descuento grande, otra tasa se nota."""
	d = doc([l(11300)], descuento=D("1130"), porcentaje=10)
	assert d["resumen"]["descuGravada"] == D("1130.00")
	assert "resumen.totalIva" not in rutas(d)


def test_reglas_pagos():
	d = doc([l(113)], cobros=[("01", D(100), None)])
	assert "resumen.pagos" in rutas(d)
	credito = doc([l(113)], condicion="2", saldo=D(113), dias=30)
	assert rutas(credito) == []
	credito["resumen"]["pagos"][0]["codigo"] = "01"
	assert "resumen.pagos" in rutas(credito)
	otro = doc([l(113)], condicion="3", cobros=[("01", D(13), None)], saldo=D(100), dias=30)
	assert rutas(otro) == []
	sin_pagos = doc([l(113)], cobros=[])
	assert rutas(sin_pagos) == []


def test_reglas_umbral_de_identificacion():
	d = doc([l(25000)], cobros=[("01", D(25000), None)])
	assert "receptor.numDocumento" in rutas(d)
	d["receptor"].update(tipoDocumento="13", numDocumento="012345678")
	assert "receptor.numDocumento" not in rutas(d)
	menor = doc([l("24999.99")], cobros=[("01", D("24999.99"), None)])
	assert rutas(menor) == []


def test_mensaje():
	m = validacion.mensaje([("resumen.totalPagar", "no cuadra")])
	assert m.startswith("DTE-JSON-01: El DTE no pasa la revisión del formato del MH.<br>")
	assert "no cuadra. <small>(resumen.totalPagar)</small>" in m
	assert "Un dato del documento: x" in validacion.mensaje([("zzz", "x")])
	muchos = validacion.mensaje([("zzz", str(i)) for i in range(12)])
	assert muchos.endswith("<br>Y 2 problemas más.") and "Un dato del documento: 9." in muchos
	assert "Un dato del documento: 10." not in muchos
	assert "más" not in validacion.mensaje([("zzz", str(i)) for i in range(10)])


# --- Respuesta del MH ---


def test_clasificar():
	sellado = {"estado": "PROCESADO", "selloRecibido": "S"}
	assert respuesta.clasificar(["A-1"], 200, sellado) == (respuesta.PROCESADO, sellado)
	assert (
		respuesta.clasificar(["A-1"], 200, {"estado": "procesado", "selloRecibido": "S"})[0]
		== respuesta.PROCESADO
	)
	assert (
		respuesta.clasificar(["A-1"], 200, {"estado": "PROCESADO", "selloRecibido": None})[0]
		== respuesta.SIN_RESPUESTA
	)
	assert respuesta.clasificar(["A-1"], 400, {"estado": "RECHAZADO"})[0] == respuesta.RECHAZADO
	assert respuesta.clasificar(["A-1"], None, sellado) == (respuesta.SIN_RESPUESTA, None)
	assert respuesta.clasificar(["A-1"], 500, "<html>") == (respuesta.SIN_RESPUESTA, None)
	assert respuesta.clasificar(["A-1"], 200, {"x": 1}) == (respuesta.SIN_RESPUESTA, {"x": 1})
	assert respuesta.clasificar(["A-1"], 401, {"x": 1}, True) == (respuesta.TOKEN, {"x": 1})


@pytest.mark.parametrize("estado", ["PROCESADO", "RECHAZADO"])
def test_la_respuesta_de_otro_documento_no_decide(estado):
	cuerpo = {"estado": estado, "selloRecibido": "S"}
	for codigo in ("a-1", "B-2", None):
		r = {**cuerpo, "codigoGeneracion": codigo}
		assert respuesta.clasificar(["A-1", "B-2"], 200, r)[1] == r
	otro = {**cuerpo, "codigoGeneracion": "C-3"}
	assert respuesta.clasificar(["A-1", "B-2"], 200, otro) == (respuesta.SIN_RESPUESTA, None)


def test_fechas_y_reloj():
	f = respuesta.fecha_procesamiento(" 18/12/2026  15:20:04 ")
	assert f == datetime.datetime(2026, 12, 18, 15, 20, 4)
	assert respuesta.fecha_procesamiento("2026-12-18") is None
	assert respuesta.fecha_procesamiento(None) is None
	assert respuesta.corregir_hasta(f) == f + datetime.timedelta(hours=24)
	assert respuesta.corregir_hasta(None) is None
	assert respuesta.reloj_desfasado(f, f + datetime.timedelta(minutes=20)) is None
	assert respuesta.reloj_desfasado(f, f + datetime.timedelta(minutes=21)) == 21
	assert respuesta.reloj_desfasado(f, f - datetime.timedelta(minutes=25)) == 25
	assert respuesta.reloj_desfasado(None, f) is None
	assert respuesta.msg_hora_01(25).startswith("DTE-HORA-01: La hora del servidor está desfasada 25 minutos")


def etiqueta(ruta):
	return {"resumen.totalPagar": "Total a pagar"}.get(ruta)


def test_observaciones_con_otra_forma():
	for sin_forma in (True, "texto", {"a": 1}):
		assert respuesta.observaciones({"codigoMsg": "001", "observaciones": sin_forma}, etiqueta) == []


def test_explicar():
	assert respuesta._rutas("[resumen.totalPagar] CALCULO INCORRECTO") == ["resumen.totalPagar"]
	assert respuesta._rutas("resumen.totalPagar no cuadra") == ["resumen.totalPagar"]
	assert respuesta._rutas("SIN RUTA") == []
	campo, explicacion = respuesta.explicar("[resumen.totalPagar] X", "020", etiqueta)
	assert campo == "Total a pagar"
	assert explicacion == respuesta.EXPLICACIONES.get(
		"020", "Revisa ese dato en la factura o en el registro de donde sale."
	)
	assert respuesta.explicar("nada", "zzz", etiqueta) == (None, respuesta.SIN_EXPLICACION)
	assert respuesta.explicar("[resumen.totalPagar] X", "zzz", etiqueta)[1] == (
		"Revisa ese dato en la factura o en el registro de donde sale."
	)


def test_el_020_de_una_invalidacion_no_habla_de_precios():
	rechazo = {"estado": "RECHAZADO", "codigoMsg": "020", "descripcionMsg": "DATO INCORRECTO"}
	assert respuesta.observaciones(rechazo, etiqueta, respuesta.EXPLICACIONES_DE_INVALIDACION) == [
		(
			"DATO INCORRECTO",
			None,
			"El MH no aceptó un dato de la invalidación. Revisa el que indica el mensaje.",
		)
	]
	assert respuesta.observaciones(rechazo, etiqueta)[0][2] == (
		"El MH calculó un valor distinto. Revisa precios, descuentos e impuestos de la factura."
	)


def test_observaciones():
	rechazo = {
		"estado": "RECHAZADO",
		"codigoMsg": "020",
		"descripcionMsg": "[resumen.totalPagar] MAL",
		"observaciones": ["otra", " ", 5],
	}
	filas = respuesta.observaciones(rechazo, etiqueta)
	assert [f[0] for f in filas] == ["[resumen.totalPagar] MAL", "otra"]
	assert filas[0][1] == "Total a pagar"
	sellado = {
		"estado": "PROCESADO",
		"codigoMsg": "002",
		"descripcionMsg": "RECIBIDO CON OBSERVACIONES",
		"observaciones": ["obs 1"],
	}
	assert [f[0] for f in respuesta.observaciones(sellado, etiqueta)] == ["obs 1"]
	sin_obs = {"estado": "PROCESADO", "codigoMsg": "002", "descripcionMsg": "AVISO", "observaciones": None}
	assert [f[0] for f in respuesta.observaciones(sin_obs, etiqueta)] == ["AVISO"]
	recibido = {"estado": "PROCESADO", "codigoMsg": "001", "descripcionMsg": "RECIBIDO", "observaciones": []}
	assert respuesta.observaciones(recibido, etiqueta) == []


def test_situacion_y_cuerpos():
	hasta = datetime.datetime(2026, 12, 19, 15, 20)
	assert respuesta.situacion_rechazo(("t", "Total a pagar", "e"), hasta) == (
		"Rechazado por el MH: Total a pagar. Se puede corregir hasta el 19/12/2026 15:20."
	)
	assert "por el MH: t." in respuesta.situacion_rechazo(("t", None, "e"), hasta)
	assert "sin motivo" in respuesta.situacion_rechazo(None, hasta)
	assert respuesta.situacion_rechazo(("t", "Total", "e"), None) == "Rechazado por el MH: Total."
	assert respuesta.msg_tx_02_del_segundo("ABC", "dato", "DTE-14-1") == (
		"DTE-TX-02: El MH rechazó el DTE ABC. Motivo: dato<br>El documento tiene otro DTE con sello, DTE-14-1: para corregirlo, "
		"invalida ese DTE y registra el documento de nuevo con el dato correcto."
	)
	assert len(respuesta.situacion_rechazo(("x" * 300, None, ""), hasta)) == 140
	assert respuesta.cuerpo_recepcion("00", 7, "01", "jws", "C") == {
		"ambiente": "00",
		"idEnvio": 7,
		"version": 2,
		"tipoDte": "01",
		"documento": "jws",
		"codigoGeneracion": "C",
	}
	d = {"a": 1}
	assert respuesta.archivo_dte(d, "f", "s") == {"a": 1, "firmaElectronica": "f", "selloRecibido": "s"}
	assert d == {"a": 1}


def test_copia_no_altera_el_documento():
	d = doc([l(113)])
	antes = copy.deepcopy(d)
	problemas(d)
	assert d == antes


def test_correccion_no_reutiliza_si_el_mh_ya_tiene_el_codigo_o_el_numero():
	assert respuesta.se_puede_reutilizar("096", "[receptor.numDocumento] VALOR NO VALIDO")
	assert not respuesta.se_puede_reutilizar(
		"004", "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR"
	)
	assert respuesta.se_puede_reutilizar(None, None)
	assert not respuesta.se_puede_reutilizar("004", "REGISTRO DUPLICADO")
	assert not respuesta.se_puede_reutilizar("020", "[identificacion.codigoGeneracion] CODIGO YA EXISTE")
	assert not respuesta.se_puede_reutilizar("020", "NUMEROCONTROL YA EXISTE")
	assert respuesta.se_puede_reutilizar("020", "CODIGO DE ACTIVIDAD INVALIDO")
	assert respuesta.se_puede_reutilizar("020", "YA EXISTE")


def test_todo_tipo_con_documento_de_origen_tiene_esquema_y_revisiones():
	tipos = {tipo for _, _, tipo in conf.ORIGENES}
	assert tipos == set(validacion.ESQUEMAS) == set(validacion.REVISIONES)
	assert tipos <= conf.TIPOS_SOPORTADOS
