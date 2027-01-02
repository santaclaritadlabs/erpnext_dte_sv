"""El JSON original de un DTE que ERPNext perdió (ESP-022)."""

import base64
import datetime
import json

import pytest

from erpnext_dte_sv.reglas import originales as o

CODIGO = "0A1B2C3D-0000-4000-8000-00000000ABCD"
NUMERO = "DTE-01-M001P001-000000000000101"


def documento(**kw):
	return {
		"identificacion": {
			"ambiente": "01",
			"tipoDte": "01",
			"numeroControl": NUMERO,
			"codigoGeneracion": CODIGO,
			"fecEmi": "2026-11-30",
			"horEmi": "10:05:00",
		},
		"emisor": {"nit": "06140101901011"},
		"receptor": {"nombre": "Ana"},
		"resumen": {"totalPagar": 45.20},
		**kw,
	}


def firmado(doc):
	parte = base64.urlsafe_b64encode(json.dumps(doc).encode()).decode().rstrip("=")
	return f"e30.{parte}.Zmlyb"


def archivo(doc, **fuera):
	return json.dumps({**doc, "firmaElectronica": firmado(doc), "selloRecibido": "X", **fuera}).encode()


def test_lee_el_json_que_recibio_el_cliente():
	doc = documento()
	original, error = o.leer("ana.json", archivo(doc))
	assert error is None
	assert original == o.Original(
		codigo=CODIGO,
		tipo="01",
		numero=NUMERO,
		ambiente="Producción",
		nit="06140101901011",
		fecha=datetime.date(2026, 11, 30),
		hora="10:05:00",
		establecimiento="M001",
		punto_de_venta="P001",
		contenido=json.dumps(doc),
		documento=original.documento,
		jws=firmado(doc),
	)
	assert str(original.documento["resumen"]["totalPagar"]) == "45.2"
	assert original.nombre == NUMERO


def test_un_evento_de_retorno_se_nombra_con_su_codigo():
	ident = documento()["identificacion"]
	del ident["numeroControl"], ident["tipoDte"]
	emisor = {"nit": "06140101901011", "codEstableMH": "M002", "codPuntoVentaMH": "P003"}
	doc = documento(identificacion=ident | {"tipoEvento": "18"}, emisor=emisor, documento={"nombre": "Ana"})
	doc["documentoRelacionado"] = [{"codigoGeneracion": "DE-LA-VENTA"}]
	original, _ = o.leer("retorno.json", archivo(doc))
	assert (original.tipo, original.numero, original.nombre) == ("18", None, CODIGO)
	assert (original.establecimiento, original.punto_de_venta) == ("M002", "P003")
	assert o.relacionado(original.documento) == "DE-LA-VENTA"


def test_el_dte_que_ajusta_una_nota():
	ident = documento()["identificacion"]
	nota = documento(identificacion=ident | {"tipoDte": "05"})
	assert o.relacionado(nota | {"documentoRelacionado": [{"numeroDocumento": "EL-CCF"}]}) == "EL-CCF"
	assert o.relacionado(documento(documentoRelacionado=[{"numeroDocumento": "NRE"}])) is None


@pytest.mark.parametrize(
	"contenido",
	[
		b"\xff",
		b"[]",
		b"{}",
		b'{"firmaElectronica": null}',
		b'{"firmaElectronica": "abc"}',
		b'{"firmaElectronica": "a.b.c"}',
		archivo({"identificacion": {}}),
		archivo(documento(identificacion=documento()["identificacion"] | {"tipoDte": "99"})),
		archivo(documento(identificacion=documento()["identificacion"] | {"codigoGeneracion": "../x"})),
		archivo(documento(identificacion=documento()["identificacion"] | {"fecEmi": "ayer"})),
		archivo(documento(resumen={})),
		archivo(documento(receptor=None)),
	],
)
def test_lo_que_no_es_un_dte(contenido):
	assert o.leer("x.json", contenido) == (None, "DTE-NUM-06: x.json no es el JSON de un DTE.")


def test_un_json_cambiado_despues_de_firmarlo():
	error = "DTE-NUM-06: Los datos de x.json no son los que firmó la empresa. Busca el archivo original."
	assert o.leer("x.json", archivo(documento(), resumen={"totalPagar": 1})) == (None, error)
	sin_receptor = json.loads(archivo(documento()))
	del sin_receptor["receptor"]
	assert o.leer("x.json", json.dumps(sin_receptor).encode()) == (None, error)


def test_de_quien_es_el_archivo():
	assert o.error_de_empresa("x.json", "0614") == (
		"DTE-NUM-06: x.json es del NIT 0614, que no es de una empresa de este ERPNext que emita DTE."
	)
	assert o.error_de_ambiente("x.json", "El Sol", "Pruebas", "Pruebas") is None
	assert o.error_de_ambiente("x.json", "El Sol", "Pruebas", "Producción") == (
		"DTE-NUM-06: x.json es de Pruebas y El Sol emite en Producción."
	)
	assert o.error_de_firma("x.json", "El Sol") == (
		"DTE-NUM-06: x.json no está firmado con el certificado que El Sol tiene cargado."
	)


def test_lo_que_contesta_el_mh():
	assert o.respuesta("Procesado", {}) == o.SELLADO
	assert o.respuesta("Rechazado", {}) == o.NO_VALE
	assert o.respuesta("Sin respuesta", {"codigoMsg": "999"}) == o.NO_VALE
	assert o.respuesta("Sin respuesta", None) == o.SIN_RESPUESTA
	assert o.FINALES == ("Procesado", "Invalidado")


def test_una_venta_de_otro_mes_la_revisa_el_contador():
	"""Si ya se declaró, facturarla hoy declara dos veces su IVA."""
	hoy, noviembre = datetime.date(2027, 1, 5), datetime.date(2026, 11, 30)
	solo = f"DTE-NUM-06: El MH no tiene sellado el DTE {NUMERO}. Esa venta se factura de nuevo."
	assert o.msg_no_vale(NUMERO, datetime.date(2027, 1, 1), hoy) == solo
	assert o.msg_no_vale(NUMERO, noviembre, hoy) == (
		f"{solo} Es del 30/11/2026: antes, el contador revisa si ya se declaró en ese mes, porque el IVA se declararía dos veces."
	)


def test_los_avisos():
	assert o.msg_distinta("SI-1", "DTE-NUM-03: otro total.") == (
		"DTE-NUM-03: otro total. Cancela SI-1 y registra otra con los datos del DTE."
	)
	assert o.msg_resumen(3, 0, []) == "DTE recuperados: 3."
	assert o.msg_resumen(0, 0, [], invalidaciones=2) == "DTE recuperados: 0. Invalidaciones recuperadas: 2."
	assert o.msg_resumen(3, 2, ["7", "9"]) == (
		"DTE recuperados: 3. Por comprobar en el MH: 2. El conector sigue preguntando. Sin recuperar: 7, 9. Busca sus archivos JSON "
		"y usa «Subir DTE»."
	)


EVENTO = "0A1B2C3D-0000-4000-8000-00000000EEEE"


def invalidacion(**dte):
	return {
		"identificacion": {
			"ambiente": "01",
			"codigoGeneracion": EVENTO,
			"fecEmi": "2026-12-02",
			"horEmi": "11:00:00",
		},
		"emisor": {"nit": "06140101901011"},
		"documento": {"codigoGeneracion": CODIGO, "numeroControl": NUMERO, "nombre": "Ana"} | dte,
		"motivo": {"tipoAnulacion": 2},
	}


def test_lee_una_invalidacion():
	doc = invalidacion()
	ev = o.leer_invalidacion(archivo(doc))
	assert ev == o.Invalidacion(
		codigo=EVENTO,
		invalidado=CODIGO,
		numero=NUMERO,
		ambiente="Producción",
		nit="06140101901011",
		fecha=datetime.date(2026, 12, 2),
		hora="11:00:00",
		sello="X",
		documento=doc,
		jws=firmado(doc),
		contenido=json.dumps(
			{**doc, "firmaElectronica": firmado(doc), "selloRecibido": "X"}, separators=(",", ":")
		).encode(),
	)
	assert ev.nombre == f"Invalidación del DTE {NUMERO}"
	sin_numero = o.leer_invalidacion(
		archivo(invalidacion(numeroControl=None, nombre="Peña"), selloRecibido=None)
	)
	assert (sin_numero.nombre, sin_numero.sello) == (f"Invalidación del DTE {CODIGO}", None)
	assert "Peña".encode() in sin_numero.contenido


def test_los_datos_de_una_invalidacion_son_los_firmados():
	"""El archivo puede decir otra cosa fuera de la firma."""
	doc = invalidacion()
	assert o.leer_invalidacion(archivo(doc, documento={"codigoGeneracion": EVENTO})).invalidado == CODIGO


@pytest.mark.parametrize(
	"contenido",
	[
		b"no es un json",
		archivo(documento()),
		archivo(invalidacion(codigoGeneracion="../otro")),
		archivo(invalidacion() | {"motivo": {"tipoAnulacion": "otro"}}),
	],
)
def test_lo_que_no_es_una_invalidacion(contenido):
	assert o.leer_invalidacion(contenido) is None


def test_tipo_firmado():
	assert o.tipo_firmado(firmado(documento())) == "01"
	assert o.tipo_firmado(firmado(invalidacion())) is None


def test_una_invalidacion_sin_sello_no_prueba_nada():
	assert o.error_sin_sello("x.json") == (
		"DTE-NUM-06: x.json no lleva el sello del MH, así que no prueba que el DTE se invalidó."
	)


@pytest.mark.parametrize("falta", [None, "sellado", "es_tecnico", "restaurado"])
def test_se_marca_invalidado(falta):
	datos = {c: c != falta for c in ("sellado", "es_tecnico", "restaurado")}
	assert o.se_marca_invalidado(**datos) is (falta is None)


@pytest.mark.parametrize(
	("respuesta", "estado", "con_factura", "lo_envia"),
	[
		(o.NO_VALE, "Pendiente", True, True),
		(o.NO_VALE, "Transmitiendo", True, True),
		(o.NO_VALE, "Contingencia", True, True),
		(o.NO_VALE, "Contingencia", False, False),
		(o.NO_VALE, "Rechazado", True, False),
		(o.NO_VALE, None, False, False),
		(o.SIN_RESPUESTA, "Pendiente", True, False),
		(o.SIN_RESPUESTA, "Transmitiendo", True, True),
		(o.SIN_RESPUESTA, "Contingencia", True, True),
		(o.SIN_RESPUESTA, "Contingencia", False, False),
		(o.SELLADO, "Contingencia", True, False),
	],
)
def test_el_que_erpnext_todavia_envia(respuesta, estado, con_factura, lo_envia):
	assert o.lo_envia_erpnext(respuesta=respuesta, estado=estado, con_factura=con_factura) is lo_envia


@pytest.mark.parametrize(
	("estado", "consultar", "restaurado", "es_suyo"),
	[
		("Transmitiendo", 0, False, True),
		("Transmitiendo", 0, True, False),
		("Contingencia", 1, False, True),
		("Contingencia", 0, False, False),
		("Contingencia", 1, True, False),
		("Pendiente", 1, False, False),
	],
)
def test_de_que_archivo_es_el_sello(estado, consultar, restaurado, es_suyo):
	assert (
		o.sello_del_enviado(estado=estado, consultar_antes_evento=consultar, restaurado=restaurado) is es_suyo
	)


def test_mensaje_del_que_erpnext_todavia_envia():
	assert o.msg_lo_envia_erpnext(NUMERO) == (
		f"DTE-NUM-06: ERPNext ya tiene el DTE {NUMERO} con su factura y lo envía al MH. No hay que facturar esa venta de nuevo."
	)


@pytest.mark.parametrize(
	("es_tecnico", "tras_restaurar", "rechazada", "error"),
	[
		(True, True, False, None),
		(True, True, True, "DTE-NUM-06: a.json es una invalidación que el MH rechazó."),
		(
			True,
			False,
			False,
			"DTE-NUM-06: a.json es una invalidación. Solo se sube después de restaurar un respaldo que no la tiene.",
		),
		(
			False,
			True,
			False,
			"DTE-NUM-06: a.json es una invalidación. La sube el técnico (System Manager).",
		),
	],
)
def test_cuando_se_acepta_una_invalidacion(es_tecnico, tras_restaurar, rechazada, error):
	assert (
		o.error_de_la_invalidacion(
			"a.json", es_tecnico=es_tecnico, tras_restaurar=tras_restaurar, rechazada=rechazada
		)
		== error
	)
