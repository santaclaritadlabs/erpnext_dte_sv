"""Salidas exactas de las reglas: mensajes, representación gráfica y revisión del JSON.

Lo esperado está en esperado.json, revisado a mano. Si una regla cambia a propósito:
ACTUALIZAR=1 python -m pytest tests_reglas/test_textos_exactos.py, y revisar el diff de esperado.json.
"""

import copy
import datetime
import json
import os
from decimal import Decimal as D
from pathlib import Path

import pytest

from erpnext_dte_sv.reglas import (
	archivo,
	bitacora,
	calculo,
	estados,
	factura,
	fe,
	plazos,
	respuesta,
	resumenes,
	validacion,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_fe import calcular, doc, l, linea
from tests_reglas.test_invalidacion import archivo_del_evento, condiciones, reemplazo
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

ESPERADO = Path(__file__).parent / "esperado.json"
HOY = datetime.date(2026, 12, 18)


def completo():
	"""Gravada con descuento de línea, exenta y no sujeta; descuento de la factura y retención; cobro parcial."""
	lineas = [
		l(226, cantidad="2.125", precio="112.47058824", descuento="12.999", codigo="G-1"),
		l(50, tasa=0, descripcion="  Libro\tde texto "),
		l(50, tasa=0, no_sujeta=1, tipo=rd.SERVICIO),
	]
	d = doc(
		lineas,
		condicion="3",
		descuento=D(20),
		porcentaje=D("6.06"),
		agente_retencion=True,
		cobros=[("01", D(100), "R" * 60)],
		saldo=D(1),
		dias=15,
	)
	d["resumen"]["pagos"][-1]["montoPago"] = d["resumen"]["totalPagar"] - D(100)
	d["receptor"].update(
		{
			"tipoDocumento": "13",
			"numDocumento": "012345678",
			"nrc": "123",
			"telefono": "22220000",
			"codActividad": "62010",
			"descActividad": "Programación",
			"direccion": {"departamento": "06", "municipio": "20", "distrito": "01", "complemento": "Col. X"},
		}
	)
	d["emisor"].update({"codEstable": "E001", "codPuntoVenta": "C2", "nombreComercial": "La Tienda"})
	d["cuerpoDocumento"][2]["noGravado"] = D(0)
	return d


def averiado():
	"""Un problema de cada regla del Anexo IV."""
	d = completo()
	d["receptor"]["nombre"] = " Cliente"
	d["cuerpoDocumento"][1]["descripcion"] = "Libro "
	d["emisor"]["codActividad"] = "99999"
	d["receptor"]["codActividad"] = "11111"
	d["receptor"]["direccion"]["distrito"] = "09"
	d["receptor"]["tipoDocumento"] = "02"
	c = d["cuerpoDocumento"]
	c[0]["uniMedida"] = 1
	c[0]["precioUni"] += 1
	c[0]["ivaItem"] += 1
	c[1]["ivaItem"] = D("0.5")
	r = d["resumen"]
	for campo in (
		"totalNoSuj",
		"totalExenta",
		"totalGravada",
		"subTotalVentas",
		"totalDescu",
		"totalIva",
		"totalPagar",
	):
		r[campo] += 1
	r["subTotal"] += 2
	r["montoTotalOperacion"] = D(30000)
	r["pagos"][0]["codigo"] = "99"
	return d


def salidas():
	s = {}
	d = completo()
	s["armado"] = json.loads(rd.compacto(d))
	s["revision_completo"] = validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)
	s["revision_averiado"] = validacion.reglas(rd.leer(rd.compacto(averiado())), CATALOGOS)
	credito = doc([l(113)], condicion="2", saldo=D(113), dias=30)
	credito["resumen"]["pagos"][0]["codigo"] = "01"
	s["revision_credito"] = validacion.reglas(rd.leer(rd.compacto(credito)), CATALOGOS)
	sin_nombre = copy.deepcopy(d)
	del sin_nombre["receptor"]["nombre"]
	sin_nombre["cuerpoDocumento"][0]["cantidad"] = "1"
	s["esquema"] = validacion.esquema(rd.leer(rd.compacto(sin_nombre)))
	s["mensaje_11"] = validacion.mensaje([("cuerpoDocumento.0.cantidad", f"p{i}") for i in range(11)])
	s["mensaje_10"] = validacion.mensaje([("emisor.direccion.zzz.yyy", f"p{i}") for i in range(10)])
	s["etiquetas"] = {
		r: validacion.etiqueta(r)
		for r in (
			"resumen.totalPagar",
			"cuerpoDocumento.11.ivaItem",
			"emisor.direccion.zzz.yyy",
			"receptor.nombre",
			"zzz",
		)
	}

	a = respuesta.archivo_dte(rd._a_json(d), "a.b.c", "SELLO")
	s["modelo"] = rg.modelo(a, nombres)
	minimo = respuesta.archivo_dte(
		rd._a_json(doc([l(113)], condicion="2", saldo=D(113), dias=30)), "a.b.c", "S"
	)
	minimo["identificacion"]["ambiente"] = "01"
	minimo["receptor"].update({"correo": None, "tipoDocumento": "36", "numDocumento": "012345678"})
	minimo["cuerpoDocumento"][0]["noGravado"] = 2
	minimo["emisor"].update({"nombreComercial": "", "nrc": ""})
	s["modelo_minimo"] = rg.modelo(minimo, nombres)
	s["resumen_con_todo"] = resumenes.resumen(
		{**a["resumen"], "totalNoGravado": 2, "tributos": [{"descripcion": "Turismo", "valor": 3}]}
	)

	s["fe"] = {
		"receptor": rd.receptor(
			{
				"nombre": "C",
				"telefono": "123",
				"correo": "malo",
				"tipo_documento": "36",
				"numero": "0614-010190-101-1",
			}
		),
		"error_fecha": rd.error_fecha(datetime.date(2026, 12, 17), HOY),
		"error_moneda": rd.error_moneda("Empresa", "INR"),
		"error_receptor": fe.error_receptor(D("25000.5"), {}, "Cliente X"),
		"error_agente": fe.error_retencion_sin_documento(True, {}, "Cliente X"),
		"pagos": [
			rd.error_ajuste(D(aj)) or rd.error_pagos(c, D(100), D(s_), dias)
			for c, s_, dias, aj in (
				("1", 0, 0, "0.5"),
				("1", "0.5", 30, 0),
				("2", 60, 30, 0),
				("3", 0, 30, 0),
				("2", "0.5", 0, 0),
				("2", 100, 0, 0),
				("3", "0.5", 1000, 0),
				("3", "0.5", 0, 0),
				("2", 100, 1000, 0),
				("3", "0.5", 30, 0),
				("1", 0, 1000, 0),
			)
		],
		"impuestos": [
			rd.error_impuestos(0, None, None),
			rd.error_impuestos(2, D(13), None),
			rd.error_impuestos(1, D(15), None),
			rd.error_impuestos(1, D(13), 3),
		],
		"tasa_de_linea": rd.error_tasa_de_linea("Art", D(5)),
		"cuadre": rd.error_cuadre(D("100.00"), D("1100.02")),
		"fecha_02": rd.msg_fecha_02(datetime.datetime(2026, 12, 17, 9, 5)),
		"fecha_02_liquidacion": rd.msg_fecha_02(datetime.datetime(2026, 12, 17, 9, 5), "liquidación"),
		"credito": [
			rd.credito_en_palabras(rd.CREDITO, D(1112), 0, 30),
			rd.credito_en_palabras(rd.OTRO, D(1), D(40), 1),
		],
		"letras": [rd.total_en_letras(D("11.99")), rd.total_en_letras(D("21001.01"))],
		"miles": [rd.miles(D("1234.5")), rd.miles(D("1.5"), 0), rd.miles(D("2.5"), 1)],
		"cifras": [rd.cifra(D("3")), rd.cifra(D("3"), 2), rd.cifra(D("0.12345678")), rd.cifra(D("1500"))],
		"fecha_sv": rd.fecha_sv(HOY),
	}
	s["respuesta"] = {
		"hora_01": respuesta.msg_hora_01(25),
		"situacion": [
			respuesta.situacion_rechazo(None, datetime.datetime(2026, 12, 19, 15, 20)),
			respuesta.situacion_rechazo(("texto", None, "e"), datetime.datetime(2026, 12, 19, 15, 20)),
		],
		"observaciones": [
			respuesta.observaciones(
				{
					"estado": "RECHAZADO",
					"codigoMsg": "096",
					"descripcionMsg": "[receptor.numDocumento] MAL",
					"observaciones": ["otra", " ", 5],
				},
				validacion.etiqueta,
			),
			respuesta.observaciones(
				{"estado": "RECHAZADO", "codigoMsg": "020", "descripcionMsg": None, "observaciones": []},
				validacion.etiqueta,
			),
			respuesta.observaciones(
				{"estado": "PROCESADO", "codigoMsg": "002", "descripcionMsg": "AVISO"}, validacion.etiqueta
			),
		],
	}
	s["archivo"] = {
		"errores": {c: archivo.explicar_error(c, "b1") for c in (*archivo.ERRORES_S3, "Otro")},
		"bloqueo": [
			archivo.texto_bloqueo(*x)
			for x in (
				(None, None, HOY),
				("COMPLIANCE", None, HOY),
				("COMPLIANCE", datetime.date(2036, 12, 17), HOY),
				("COMPLIANCE", datetime.date(2036, 12, 18), HOY),
				("GOVERNANCE", datetime.date(2037, 1, 1), HOY),
				("COMPLIANCE", datetime.date(2036, 1, 28), datetime.date(2026, 1, 29)),
				("COMPLIANCE", datetime.date(2038, 2, 28), datetime.date(2028, 2, 29)),
			)
		],
		"color": [archivo.error_color(c) for c in ("#2f3338", "#2F333", "#FFFF00", "#767676")],
		"contraste": [round(archivo.contraste_con_blanco(c), 4) for c in ("#0A0A0A", "#0B0B0B", "#808080")],
	}
	ahora = datetime.datetime(2026, 12, 18, 14, 5)
	s["bitacora"] = [
		bitacora.msg_bit_03("EMPRESA", datetime.datetime(2026, 12, 10, 6, 0)),
		bitacora.msg_bit_03("EMPRESA", None),
	]
	s["contingencia"] = {
		"situacion": {
			e: rc.situacion_contingencia(e, ahora)
			for e in (
				rc.ACTIVA,
				rc.ESPERANDO_INFORME,
				rc.ENVIANDO,
				rc.EVENTO_RECHAZADO,
				rc.DETENIDA,
				rc.CERRADA,
			)
		},
		"situacion_manual": rc.situacion_contingencia(rc.ACTIVA, ahora, manual=True),
		"situacion_cerrada_con_rechazos": rc.situacion_contingencia(rc.CERRADA, ahora, rechazados=2),
		"situacion_dte": rc.SITUACION_DTE,
		"notas": [rc.NOTA_SIN_SELLO, rc.nota_con_sello(HOY), rc.NOTA_ORIGINAL_VALIDO],
		"mensajes": [
			rc.msg_cont_01("CONT-1", ahora, 1),
			rc.msg_cont_01("CONT-1", ahora, 5, "Ana"),
			rc.msg_cont_02("CONT-1"),
			rc.msg_cont_03("CONT-1", "EV", ["a", "b"], ahora),
			rc.msg_cont_04("CONT-1", "el evento", ahora),
			rc.msg_cont_05("CONT-1", "el evento"),
			rc.msg_cont_06("COD", None, "m"),
			rc.msg_cont_06("COD", "NUM", "m"),
			rc.msg_cont_07("COD"),
			rc.msg_cont_08("CONT-1"),
			rc.msg_cont_09(["E1", "E2"]),
			rc.msg_cont_10("L", "m"),
			rc.msg_cont_11("CONT-1"),
			rc.msg_cont_12(ahora),
			rc.msg_cont_12(None),
		],
		"manual": [
			rc.error_contingencia_manual(*x)
			for x in (
				(None, None, None, ahora),
				(9, None, None, ahora),
				(5, None, None, ahora),
				(5, "  corto  ", None, ahora),
				(5, "x" * 501, None, ahora),
				(5, "x" * 10, None, ahora),
				(2, None, ahora, ahora),
				(2, None, ahora + datetime.timedelta(minutes=1), ahora),
			)
		],
		"responsable": [
			rc.error_responsable(*x)
			for x in (
				("13", None),
				("13", " "),
				("13", "01234567-8"),
				("13", "012345678"),
				("36", "0614-010100-123-4"),
				("36", "06140101001234"),
				("03", "A" * 26),
				("03", "A" * 25),
			)
		],
		"numero": [rc.numero_responsable(x) for x in ("  P 123  ", None)],
		"agrupar": rc.agrupar(
			[
				("P2", ahora, "C"),
				("P1", ahora, "B"),
				("P1", ahora - datetime.timedelta(1), "Z"),
				("P1", ahora, "A"),
			]
		),
		"evento": [
			rc.ya_lo_tenia({"mensaje": "Ya existe envento para codigo generacion: ab-1"}, "AB-1"),
			rc.ya_lo_tenia({"mensaje": "Ya existe", "observaciones": ["otro AB-2"]}, "AB-1"),
			rc.observaciones_evento({"mensaje": "M", "observaciones": [" ", "O", 3]}),
			rc.observaciones_evento("texto"),
		],
	}
	s["invalidacion"] = {
		"modelo": rg.modelo_evento(archivo_del_evento(), nombres),
		"modelo_sin_sello_motivo_2": rg.modelo_evento(
			archivo_del_evento(motivo=ri.RESCINDIR, sello=None), nombres
		),
		"modelo_con_todo": rg.modelo_evento(archivo_con_todo(), nombres),
		"por_que_no": [
			ri.por_que_no(condiciones(**c))
			for c in (
				{"es_admin": False},
				{"puede_cancelar": False},
				{"tipo": "09"},
				{"estado": estados.RECHAZADO},
				{"estado": estados.INVALIDADO},
				{"en_curso": "X"},
				{"ahora": ahora + datetime.timedelta(days=9)},
				{"devolucion": "SINV-RET-1"},
				{"sitio_ok": False},
			)
		],
		"solicitud": [
			ri.error_solicitud("01", ri.ERROR, "", []),
			ri.error_solicitud("01", ri.ERROR, "x" * 201, []),
			ri.error_persona("Quién la realiza", "n" * 101, "13", "012345678"),
			ri.error_persona("Quién la realiza", "Ana", "13", "1"),
		],
		"reemplazo": [
			ri.error_reemplazo("01", ri.ERROR, None),
			*(
				ri.error_reemplazo_elegido(reemplazo(**c))
				for c in (
					{"estado": None},
					{"misma_empresa": False},
					{"docstatus": 2, "estado": estados.PROCESADO},
					{"es_la_misma": True},
					{"devolucion": True},
					{"mismo_tipo": False},
					{"mismo_ambiente": False},
					{"reemplaza_a": "SINV-0"},
					{"invalidacion_propia": True},
					{"estado": estados.RECHAZADO},
				)
			),
		],
		"situacion_sin_fecha": ri.situacion(estados.PROCESADO),
		"situacion": [
			ri.situacion(e, f, ahora)
			for e, f in (
				(estados.PENDIENTE, None),
				(estados.PENDIENTE, ri.ESPERA_REEMPLAZO),
				(estados.TRANSMITIENDO, None),
				(estados.PROCESADO, None),
				(estados.RECHAZADO, None),
				(estados.DESCARTADO, None),
			)
		],
		"correo": [
			ri.correo("DTE-01-M001P001-000000000000123", "2026-12-18"),
			ri.correo(
				"DTE-01-M001P001-000000000000123",
				"2026-12-18",
				("DTE-01-M001P001-000000000000130", "2026-12-19"),
			),
		],
		"confirmacion": ri.confirmacion(
			"01", "DTE-01-M001P001-000000000000123", "ACC-SINV-2026-00001", "Sales Invoice"
		),
		"periodo": plazos.periodo(ahora),
		"por_que_no_cancela": [
			ri.por_que_no_cancela(m, "Sales Invoice") for m in ("Cannot cancel: POS Closing Entry X", "raro")
		],
		"pago_sin_asignar": ri.pago_sin_asignar("SINV-1", "SINV-2", 1234.5),
		"situacion_reemplazo": ri.situacion(estados.PENDIENTE, ri.ESPERA_REEMPLAZO, reemplazo="SINV-2"),
		"sin_sello": ri.SIN_SELLO,
		"mensajes": [
			ri.msg_inv_01("texto"),
			ri.msg_inv_01(ri.NO_PUEDES),
			ri.msg_inv_01(ri.no_se_puede_cambiar("Transmitiendo")),
			ri.msg_inv_02(ri.no_existe("SINV-9")),
			ri.msg_inv_02("texto"),
			ri.msg_inv_03(ahora),
			ri.msg_inv_04("NUM", "motivo", ahora),
			ri.msg_inv_04("NUM", "motivo", ahora, medicamentos=True),
			ri.msg_inv_05("NUM", ahora),
			ri.msg_inv_06("NUM", ahora),
			ri.msg_inv_06("NUM", ahora, vencido=True),
			ri.msg_inv_07("SINV-1", "Payment Entry PE-1 is linked", "Sales Invoice"),
			ri.msg_inv_07("SINV-1", "raro", "Sales Invoice", despues_del_sello=True),
			ri.msg_inv_07("SINV-1", "Payment Entry PE-1 is linked", "Sales Invoice", despues_del_sello=True),
			ri.msg_inv_07_por_vencer("SINV-1", ahora, "Sales Invoice"),
			ri.msg_inv_08("NUM"),
			ri.msg_inv_09("NUM"),
			*(
				ri.msg_inv_10("NUM", c)
				for c in (
					ri.RECHAZADO_EN_LOTE,
					ri.REEMPLAZO_BORRADO,
					ri.VENCIO,
					ri.REEMPLAZO_SIN_CORRECCION,
					ri.REEMPLAZO_DESCARTADO,
					ri.YA_INVALIDADO_POR_OTRA,
				)
			),
			ri.msg_inv_11("SINV-2", "SINV-1", ahora),
			ri.msg_json_01([(f"r{i}", "p") for i in range(6)]),
		],
	}
	s["mensajes"] = {
		"rg_01": rg.msg_rg_01("COD", "m" * 301),
		"ent_01": rg.msg_ent_01("COD", "a@b.c", "m"),
		"bit_01": bitacora.msg_bit_01("EMPRESA", 7),
		"bit_02": bitacora.msg_bit_02("EMPRESA", HOY, "e" * 201),
		"verificacion": [
			bitacora.msg_verificacion("EMPRESA", ["EMPRESA: desde la línea 7", "x"]),
			bitacora.msg_verificacion("EMPRESA", []),
		],
		"tx_01": respuesta.msg_tx_01("COD", "s"),
		"tx_02": respuesta.msg_tx_02("COD", "m", ahora),
		"arch": [
			archivo.msg_arch_01(3, "EMPRESA"),
			archivo.msg_arch_02("a.json", "COD"),
			archivo.msg_arch_02_bitacora("clave"),
			archivo.msg_arch_03("a.json", "COD"),
			archivo.msg_arch_04(3, "EMPRESA", "Motivo."),
		],
		"json_01": [
			rc.msg_json_01_evento([(f"r{i}", "p") for i in range(6)]),
			rd.SIN_COPIA_AL_EMITIR,
			rd.SIN_COPIA_AL_VALIDAR,
			rd.SIN_CUENTA_DE_RETENCION,
			rd.IVA_SOBRE_EL_NETO,
		],
		"cancelar": {e: factura.error_al_cancelar(e) for e in estados.ESTADOS},
		"cancelar_liquidacion": {e: factura.error_al_cancelar(e, "liquidación") for e in estados.ESTADOS},
		"caja_05": factura.msg_caja_05(["A", "B"]),
		"emisor_07": archivo.MSG_EMISOR_07,
	}
	return s


def archivo_con_todo():
	"""Evento con los campos B y C llenos: receptor con documento y teléfono, códigos internos y fusión."""
	a = archivo_del_evento()
	a["documento"].update({"tipoDocumento": "36", "numDocumento": "06140101001234", "telefono": "22221111"})
	a["emisor"].update({"codEstable": "0001", "codPuntoVenta": "CAJA-1"})
	a["identificacion"]["fusion"] = "06140101001234"
	return a


def _a_texto(obj):
	return json.loads(json.dumps(obj, default=str, ensure_ascii=False))


def test_salidas_exactas():
	obtenido = _a_texto(salidas())
	if os.environ.get("ACTUALIZAR"):
		ESPERADO.write_text(
			json.dumps(obtenido, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
		)
	esperado = json.loads(ESPERADO.read_text(encoding="utf-8"))
	for clave in esperado:
		assert obtenido[clave] == esperado[clave], clave
	assert obtenido.keys() == esperado.keys()


def test_el_documento_completo_es_coherente():
	d = completo()
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	r = d["resumen"]
	assert all(r[k] for k in ("descuNoSuj", "descuExenta", "descuGravada", "ivaRete", "totalDescu"))


@pytest.mark.parametrize("texto", ["18/12/2026  15:20:04", "18/12/2026 15:20:04 "])
def test_fecha_con_espacios(texto):
	assert respuesta.fecha_procesamiento(texto) == datetime.datetime(2026, 12, 18, 15, 20, 4)


def test_fecha_que_no_es_texto():
	assert respuesta.fecha_procesamiento(5) is None


def test_reloj_en_minutos_enteros():
	f = datetime.datetime(2026, 12, 18, 15, 0)
	assert repr(respuesta.reloj_desfasado(f, f + datetime.timedelta(minutes=21, seconds=30))) == "21"


def test_linea_con_mas_decimales():
	c = linea(l(100, cantidad="1.123", descuento="0.125", descripcion="x" * 1600), True)
	assert c["cantidad"] == D("1.12300000")
	assert c["montoDescu"] == D("0.12500000")
	assert c["ivaItem"] == D("11.50442478")
	assert len(c["descripcion"]) == 1500


def test_calcular_con_ventas_en_cero_y_descuento():
	_, r = calcular([l(0)], True, descuento=D(1))
	assert (r["descuGravada"], r["subTotal"]) == (0, 0)


def test_base_y_condicion_en_bordes():
	_, r = calcular([l(226)], True, descuento=D(13))
	assert calculo.base_de_retencion(r) == D("188.50")
	assert rd.condicion_propuesta(D(100), D("0.5")) == rd.OTRO
	assert rd.pagos(rd.CONTADO, [("01", D(1), "R" * 60)], 0, 0)[0]["referencia"] == "R" * 50


def test_armar_pasa_descuento_porcentaje_y_saldo():
	d = doc(
		[l(113)],
		descuento=D("11.30"),
		descuento_con_iva=False,
		porcentaje=D(10),
		condicion="3",
		saldo=D(5),
		dias=3,
	)
	r = d["resumen"]
	assert (r["descuGravada"], r["porcentajeDescuento"]) == (D("12.77"), D("10.00"))
	assert r["pagos"][-1]["montoPago"] == D("5.00")
	sin = fe.armar(
		{
			"identificacion": d["identificacion"],
			"emisor": {},
			"receptor": {},
			"lineas": [l(1)],
			"iva_incluido": True,
			"condicion": "3",
		}
	)
	assert sin["resumen"]["pagos"][-1]["montoPago"] == 0
	assert sin["resumen"]["descuGravada"] == 0 and sin["resumen"]["porcentajeDescuento"] == D("0.00")


def test_numero_rechaza_otros_tipos_con_su_nombre():
	with pytest.raises(TypeError, match="float"):
		rd._numero(1.5)


def test_iniciales_y_documento():
	assert rg.iniciales("A1 Tienda, Central") == "AT"
	assert rg.iniciales("Una,Dos") == "UD"
	assert rg.documento_del_receptor("36", "012345678") == "012345678"


def test_ent_01_recorta_el_motivo_a_300_caracteres():
	texto = rg.msg_ent_01("COD", "a@b.c", "m" * 301)
	assert "m" * 300 + "." in texto and "m" * 301 not in texto
