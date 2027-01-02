"""Documentos recibidos (ESP-017): qué dice el JSON de un proveedor, si se guarda, a qué se enlaza y los textos DTE-REC."""

import base64
import datetime
import json
from decimal import Decimal

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, respuesta
from erpnext_dte_sv.reglas import recibidos as rr

CODIGO, OTRO = "AAAAAAAA-1111-4222-8333-BBBBBBBBBBBB", "CCCCCCCC-1111-4222-8333-DDDDDDDDDDDD"
SELLO = "2027" + "A1B2C3D4E5F6" * 3
NIT, NIT_PROVEEDOR = "0614-010190-101-1", "06140101901013"
CONTROL = "DTE-03-M001P001-000000000000123"


def dte(**kw):
	return {
		"identificacion": {
			"ambiente": "01",
			"tipoDte": "03",
			"numeroControl": CONTROL,
			"codigoGeneracion": CODIGO,
			"fecEmi": "2027-01-12",
			"horEmi": "10:15:30",
		}
		| kw.pop("ident", {}),
		"emisor": {"nit": NIT_PROVEEDOR, "nombre": "Ferretería El Clavo"},
		"receptor": {"nit": "06140101901011", "nrc": "1234567", "nombre": "Café La Cumbre"},
		"resumen": {"montoTotalOperacion": 113, "totalPagar": 113.00},
		"selloRecibido": SELLO,
	} | kw


def invalidacion(**kw):
	return {
		"identificacion": {
			"ambiente": "01",
			"codigoGeneracion": OTRO,
			"fecEmi": "2027-01-20",
			"horEmi": "08:00:00",
		},
		"emisor": {"nit": NIT_PROVEEDOR, "nombre": "Ferretería El Clavo"},
		"documento": {
			"tipoDte": "03",
			"codigoGeneracion": CODIGO.lower(),
			"selloRecibido": SELLO,
			"numDocumento": "06140101901011",
		},
		"motivo": {"tipoAnulacion": 2},
	} | kw


def jws(contenido):
	return f"eyJhbGciOiJSUzUxMiJ9.{base64.urlsafe_b64encode(contenido).decode().rstrip('=')}.Zmlyb-Fk"


def con_firma(documento, /, **fuera):
	"""El archivo del proveedor: sus datos, la copia firmada de esos datos y lo que va fuera de la firma, como el sello."""
	firmado = {k: v for k, v in documento.items() if k.lower() not in ("sellorecibido", "respuestamh")}
	return documento | {"firmaElectronica": jws(json.dumps(firmado).encode())} | fuera


def leer(contenido):
	leido, error = rr.leer("compra.json", json.dumps(con_firma(contenido)).encode())
	assert error is None
	return leido


def error_de(contenido):
	contenido = contenido if isinstance(contenido, bytes) else json.dumps(con_firma(contenido)).encode()
	leido, error = rr.leer("compra.json", contenido)
	assert leido is None
	return error


def test_lee_un_dte():
	assert leer(dte()) == rr.Leido(
		clase="DTE",
		tipo_dte="03",
		tipo="03 · Comprobante de crédito fiscal electrónico",
		numero=CONTROL,
		codigo=CODIGO,
		fecha=datetime.date(2027, 1, 12),
		hora="10:15:30",
		ambiente="Producción",
		sello=SELLO,
		emisor=NIT_PROVEEDOR,
		emisor_nombre="Ferretería El Clavo",
		receptores=("06140101901011", "1234567"),
		total=Decimal("113.00"),
		liquidado=(0, 0),
		relacionado=None,
	)


@pytest.mark.parametrize(
	("cuerpo", "iva"),
	[
		([{"ivaItem": 13.0}, {"ivaItem": 6.505}, {}, 5], "19.51"),
		([], "0"),
		({"ivaItem": 13}, "0"),
		(None, "0"),
	],
)
def test_de_un_comprobante_de_liquidacion_lee_lo_que_liquida(cuerpo, iva):
	resumen = {"subTotalVentas": 150.0, "total": 169.5}
	cle = dte(ident={"tipoDte": "08"}, resumen=resumen, cuerpoDocumento=cuerpo)
	assert leer(cle).liquidado == (Decimal("150.00"), Decimal(iva))
	assert leer(dte(resumen=resumen, cuerpoDocumento=cuerpo)).liquidado == (0, 0)


@pytest.mark.parametrize(("ventas", "iva"), [(-500, 13), (150, "x")])
def test_un_comprobante_de_liquidacion_con_montos_ilegibles_no_se_guarda(ventas, iva):
	resumen = {"subTotalVentas": ventas, "total": 169.5}
	cle = dte(ident={"tipoDte": "08"}, resumen=resumen, cuerpoDocumento=[{"ivaItem": iva}])
	assert "tiene un monto que no se puede leer" in error_de(cle)


@pytest.mark.parametrize(
	("excluido", "domiciliado", "tipo", "es"),
	[(1, 1, "", True), (1, 0, "", False), (0, 1, "14", True), (0, 1, "07", False), (None, 0, None, False)],
)
def test_la_emite_la_empresa(excluido, domiciliado, tipo, es):
	assert rr.la_emite_la_empresa(excluido, domiciliado, tipo) is es


def test_lee_una_invalidacion_con_su_propio_sello():
	"""El sello de «documento» es el del DTE que invalida, no el del evento."""
	leido = leer(invalidacion())
	assert (leido.clase, leido.tipo, leido.tipo_dte) == ("Evento", "Evento de Invalidación", None)
	assert (leido.codigo, leido.relacionado, leido.sello, leido.numero) == (OTRO, CODIGO, None, None)
	assert (leido.fecha, leido.hora) == (datetime.date(2027, 1, 20), "08:00:00")
	assert leido.receptores == ("06140101901011", "")
	assert leido.total == 0
	assert leer(invalidacion(selloRecibido=SELLO)).sello == SELLO


def test_lee_una_invalidacion_del_esquema_anterior():
	ident = {
		"ambiente": "01",
		"codigoGeneracion": OTRO,
		"fecAnula": "2027-01-20",
		"horAnula": "08:00:00",
	}
	leido = leer(invalidacion(identificacion=ident))
	assert (leido.fecha, leido.hora) == (datetime.date(2027, 1, 20), "08:00:00")


def test_lee_un_retorno():
	retorno = dte(
		ident={"tipoEvento": "18", "tipoDte": None},
		documentoRelacionado=[{"codigoGeneracion": OTRO}],
		documento={"numDocumento": "06140101901011"},
	)
	leido = leer(retorno)
	assert (leido.clase, leido.tipo, leido.relacionado) == ("Evento", "Evento de Retorno", OTRO)


FALTA = "DTE-REC-01: compra.json no es un DTE: {}. Pide al proveedor el archivo JSON del DTE."


@pytest.mark.parametrize(
	("contenido", "motivo"),
	[
		(b"%PDF-1.7", "no es un archivo JSON válido"),
		(b"\xff\xfe", "no es un archivo JSON válido"),
		(b'{"a": NaN}', "no es un archivo JSON válido"),
		(b"[" * 200_000, "no es un archivo JSON válido"),
		(b"[]", "le falta el código de generación"),
		(b"{}", "le falta el código de generación"),
		(b'"' + b"a" * rr.MAX_JSON, "es demasiado grande"),
		(dte(identificacion="texto"), "le falta el código de generación"),
		(dte(ident={"codigoGeneracion": "123"}), "le falta el código de generación"),
		(dte(ident={"codigoGeneracion": CODIGO + "0"}), "le falta el código de generación"),
		(dte(ident={"tipoDte": None}), "le falta el tipo de documento"),
		(dte(ident={"tipoDte": "99"}), "le falta el tipo de documento"),
		(dte(ident={"tipoDte": "18"}), "le falta el tipo de documento"),
		(dte(ident={"tipoDte": ["03"]}), "le falta el tipo de documento"),
		(dte(ident={"fecEmi": "12/01/2027"}), "le falta la fecha de generación"),
		(dte(ident={"fecEmi": None}), "le falta la fecha de generación"),
		(dte(ident={"ambiente": "02"}), "le falta el ambiente"),
		(dte(ident={"numeroControl": None}), "le falta el número de control"),
		(dte(emisor={"nombre": "Ferretería"}), "le falta el NIT del emisor"),
		(invalidacion(documento={}), "le falta el código del documento al que se refiere"),
		(dte(ident={"tipoEvento": "18"}), "le falta el código del documento al que se refiere"),
		(
			dte(ident={"tipoEvento": "18"}, documentoRelacionado=[]),
			"le falta el código del documento al que se refiere",
		),
		(
			dte(ident={"tipoEvento": "18"}, documentoRelacionado=["x"]),
			"le falta el código del documento al que se refiere",
		),
		# Un Evento de Contingencia lleva «detalleDTE», no el documento de una compra.
		(
			{**invalidacion(), "documento": None, "motivo": None, "detalleDTE": []},
			"le falta el tipo de documento",
		),
	],
)
def test_dte_rec_01(contenido, motivo):
	assert error_de(contenido) == FALTA.format(motivo)


def test_los_datos_firmados_no_traen_lo_de_fuera():
	assert rr.datos_firmados(json.dumps(con_firma(dte(), estado="x")).encode()) == {
		k: v for k, v in dte().items() if k.lower() not in ("sellorecibido", "respuestamh")
	}


def test_un_archivo_del_tamano_maximo_se_lee():
	contenido = json.dumps(con_firma(dte())).encode()
	assert rr.leer("x", contenido.ljust(rr.MAX_JSON))[1] is None


def test_acepta_la_marca_de_utf_8():
	assert rr.leer("x", b"\xef\xbb\xbf" + json.dumps(con_firma(dte())).encode())[0].codigo == CODIGO


def test_un_dte_de_2000_lineas_con_descripciones_largas_se_lee():
	cuerpo = [{"numItem": n, "descripcion": "A" * 1000} for n in range(2000)]
	assert leer(dte(cuerpoDocumento=cuerpo)).codigo == CODIGO


DISTINTAS = "DTE-REC-10: Los datos de este archivo no coinciden con los que firmó el proveedor. Pídele el JSON original."
SIN_FIRMA = "DTE-REC-11: Este archivo no trae la firma del proveedor. Pídele el JSON completo."


def sin(documento, campo):
	return {k: v for k, v in documento.items() if k != campo}


@pytest.mark.parametrize(
	"archivo",
	[
		con_firma(dte(), resumen={"montoTotalOperacion": 113, "totalPagar": 1130}),
		con_firma(dte(), resumen={"montoTotalOperacion": 113, "totalPagar": 113.0, "totalIva": 13}),
		con_firma(dte(), receptor={"nit": NIT}),
		con_firma(dte(), emisor=None),
		sin(con_firma(dte()), "receptor"),
		sin(con_firma(dte(extension=None)), "extension"),
		con_firma(invalidacion(), motivo={"tipoAnulacion": 1}),
		con_firma(invalidacion(), documento={"codigoGeneracion": OTRO, "numDocumento": "06140101901011"}),
	],
)
def test_dte_rec_10(archivo):
	assert rr.leer("compra.json", json.dumps(archivo).encode()) == (None, DISTINTAS)


def con_un_dato_cambiado(valor):
	"""Una copia por cada dato del documento, con solo ese dato cambiado."""
	if isinstance(valor, dict):
		return [valor | {k: otro} for k, v in valor.items() for otro in con_un_dato_cambiado(v)]
	return ["otro"]


@pytest.mark.parametrize("documento", [dte(), invalidacion()])
def test_cambiar_cualquier_dato_firmado_da_dte_rec_10(documento):
	firmado = sin(documento, "selloRecibido")
	cambiados = con_un_dato_cambiado(firmado)
	assert len(cambiados) > 10
	for cambiado in cambiados:
		archivo = json.dumps(con_firma(documento, **cambiado)).encode()
		assert rr.leer("compra.json", archivo) == (None, DISTINTAS)


def test_lee_el_archivo_que_arma_el_conector():
	firmado = sin(dte(), "selloRecibido")
	archivo = respuesta.archivo_dte(firmado, jws(json.dumps(firmado).encode()), SELLO)
	leido, error = rr.leer("compra.json", rd.compacto(archivo))
	assert (error, leido.codigo, leido.sello) == (None, CODIGO, SELLO)


@pytest.mark.parametrize(
	"firma",
	[
		None,
		"",
		5,
		{"firma": "a.b.c"},
		"firma",
		jws(b"{}"),
		jws(b"[1]"),
		jws(b"texto"),
		jws(b"\xff\xfe"),
		jws(b"[" * 200_000),
		jws(json.dumps(dte()).encode()).rpartition(".")[0],
		jws(json.dumps(dte()).encode()).rpartition(".")[0] + ".",
		"." + jws(json.dumps(dte()).encode()).partition(".")[2],
	],
)
def test_dte_rec_11(firma):
	for documento in (dte(), invalidacion()):
		archivo = json.dumps(con_firma(documento, firmaElectronica=firma)).encode()
		assert rr.leer("compra.json", archivo) == (None, SIN_FIRMA)
	assert rr.leer("compra.json", json.dumps(dte()).encode()) == (None, SIN_FIRMA)


def test_lo_que_no_es_un_dte_lo_dice_aunque_no_traiga_firma():
	assert rr.leer("compra.json", b"{}") == (None, FALTA.format("le falta el código de generación"))


def test_lo_escrito_de_otra_forma_es_lo_mismo():
	"""El orden, los ceros de más y lo que el sistema del proveedor agrega fuera de la firma no cambian los datos."""
	documento = con_firma(dte(resumen={"totalPagar": 22.6}), estado="PROCESADO", observaciones=[])
	contenido = json.dumps(dict(reversed(documento.items()))).replace("22.6", "22.60").encode()
	leido, error = rr.leer("compra.json", contenido)
	assert (error, leido.total, leido.sello) == (None, Decimal("22.60"), SELLO)


def test_los_datos_salen_de_la_copia_firmada():
	"""Un campo que la firma no cubre no cuenta como dato del DTE."""
	archivo = con_firma(dte(ident={"tipoDte": "01"}, resumen={"totalPagar": 5}, receptor=None))
	firmado = sin(sin(archivo, "firmaElectronica"), "resumen")
	archivo["firmaElectronica"] = jws(json.dumps(sin(firmado, "selloRecibido")).encode())
	leido, error = rr.leer("compra.json", json.dumps(archivo).encode())
	assert (error, leido.total) == (None, 0)


@pytest.mark.parametrize(
	("campos", "esperado"),
	[
		({"selloRecibido": SELLO.lower()}, SELLO),
		({"selloRecibido": None, "SelloRecibido": f" {SELLO} "}, SELLO),
		({"selloRecibido": None, "respuestaMH": {"selloRecibido": SELLO}}, SELLO),
		({"selloRecibido": None}, None),
		({"selloRecibido": "PENDIENTE"}, None),
		({"selloRecibido": SELLO + "A"}, None),
	],
)
def test_sello(campos, esperado):
	assert leer(dte(**campos)).sello == esperado


@pytest.mark.parametrize(
	("campos", "esperado"),
	[
		({"resumen": {"totalIvaRetenido": 1.13}}, "1.13"),
		({"resumen": {"total": 200}}, "200.00"),
		({"resumen": {"valorTotal": 50}}, "50.00"),
		({"resumen": {"montoTotalOperacion": 80}}, "80.00"),
		({"resumen": None, "cuerpoDocumento": {"liquidoApagar": 95.5}}, "95.50"),
		({"resumen": None}, "0.00"),
		({"resumen": {"totalPagar": 0}}, "0.00"),
		({"resumen": {"totalPagar": 10**11 - 1}}, "99999999999.00"),
	],
)
def test_total(campos, esperado):
	assert f"{leer(dte(**campos)).total:.2f}" == esperado


@pytest.mark.parametrize("total", ["113", True, -1, 10**11])
def test_un_total_que_no_se_lee_no_se_guarda_en_cero(total):
	assert error_de(dte(resumen={"totalPagar": total})) == (
		"DTE-REC-01: compra.json no es un DTE: tiene un monto que no se puede leer. Pide al proveedor el archivo JSON del DTE."
	)


def test_solo_una_factura_puede_no_decir_a_quien():
	sin = dte(receptor=None)
	assert error_de(sin) == (
		"DTE-REC-01: compra.json no es un DTE: le falta el receptor. Pide al proveedor el archivo JSON del DTE."
	)
	assert leer(dte(receptor={"nrc": "1234567"})).receptores == ("", "1234567")
	assert leer(dte(ident={"tipoDte": "01"}, receptor=None)).receptores == ("", "")


def test_lo_que_no_se_puede_leer_queda_vacio():
	leido = leer(dte(ident={"horEmi": "tarde"}, emisor={"numDocumento": "01234567-8", "nombre": None}))
	assert (leido.hora, leido.emisor, leido.emisor_nombre) == (None, "012345678", "")
	assert leer(dte(ident={"horEmi": None})).hora is None
	largo = leer(dte(emisor={"nit": NIT_PROVEEDOR, "nombre": "A" * 300}, ident={"numeroControl": "B" * 50}))
	assert (len(largo.emisor_nombre), len(largo.numero)) == (250, 40)


@pytest.mark.parametrize(
	("receptor", "esperado"),
	[
		({"nit": "0614-010190-101-1"}, True),
		({"numDocumento": "06140101901011", "nrc": "9"}, True),
		({"nit": "06140101901099", "nrc": "123456-7"}, False),
		({"nrc": "123456-7"}, True),
		({"nrc": "765432-1"}, False),
		(None, True),
	],
)
def test_es_para(receptor, esperado):
	assert rr.es_para(leer(dte(ident={"tipoDte": "01"}, receptor=receptor)), NIT, "123456-7") is esperado


def test_uno_que_emitio_la_misma_empresa_no_es_recibido():
	assert not rr.es_para(leer(dte(emisor={"nit": "06140101901011"})), NIT, None)


def test_es_el_mismo():
	guardado = {"emisor_nit": NIT_PROVEEDOR, "fecha_emision": datetime.date(2027, 1, 12), "total": 113.0}
	assert rr.es_el_mismo(leer(dte()), guardado)
	assert not rr.es_el_mismo(leer(dte()), guardado | {"total": 114.0})
	assert not rr.es_el_mismo(leer(dte()), guardado | {"emisor_nit": "1"})
	assert not rr.es_el_mismo(leer(dte()), guardado | {"fecha_emision": datetime.date(2027, 1, 13)})
	assert rr.es_el_mismo(leer(dte(resumen={})), guardado | {"total": None})
	assert not rr.es_el_mismo(leer(dte()), guardado | {"total": None})


def test_estado():
	assert rr.estado_de(SELLO) == "Con sello"
	assert rr.estado_de(None) == "Sin sello"
	assert rr.estado_de(SELLO, invalidado=True) == "Invalidado"
	assert set(rr.COLOR) == {"Con sello", "Sin sello", "Invalidado", "Con PDF", "Compra cancelada"}
	assert set(rr.COLOR.values()) <= {estados.VERDE, estados.NARANJA, estados.GRIS}


def test_dte_rec_05():
	assert rr.error_de_ambiente("Pruebas", "Producción") == (
		"DTE-REC-05: Este DTE es del ambiente de pruebas del MH y no tiene validez. No se guardó."
	)
	for del_archivo, de_la_empresa in (
		("Pruebas", "Pruebas"),
		("Producción", "Pruebas"),
		("Producción", "Producción"),
	):
		assert rr.error_de_ambiente(del_archivo, de_la_empresa) is None


def test_textos():
	assert rr.msg_de_otro("Café La Cumbre, S.A. de C.V.") == (
		"DTE-REC-02: Este DTE no es para Café La Cumbre, S.A. de C.V.: el receptor es otro contribuyente."
	)
	assert rr.msg_ya_esta(datetime.date(2027, 1, 12)) == (
		"DTE-REC-03: Este DTE ya está guardado desde el 12/01/2027."
	)
	assert rr.EN_OTRA_EMPRESA == "DTE-REC-03: Este DTE ya está guardado en otra empresa."


@pytest.mark.parametrize(("total", "dice"), [(1100.5, "$1,100.50"), (None, "$0.00")])
def test_dte_rec_03_con_otros_datos(total, dice):
	guardado = {"emisor_nombre": "Otro", "fecha_emision": datetime.date(2027, 1, 13), "total": total}
	assert rr.msg_otros_datos(leer(dte()), guardado) == (
		f"DTE-REC-03: Este DTE ya está guardado con otros datos. Guardado: Otro, 13/01/2027, {dice}. "
		"Este archivo: Ferretería El Clavo, 12/01/2027, $113.00. ¿Reemplaza al guardado?"
	)
	assert rr.SIN_SU_SELLO == (
		"DTE-REC-04: El archivo no trae el sello de recepción del MH. Se guardó como «Sin sello»; el gasto no es deducible "
		"hasta que lo tenga. Pide al proveedor el archivo con sello y súbelo aquí."
	)
	assert rr.EVENTO_DE_OTRO == (
		"DTE-REC-07: Este evento no lo emitió el proveedor del DTE que dice invalidar. No se guardó."
	)
	assert rr.msg_no_es_pdf("factura.docx") == (
		"DTE-REC-08: factura.docx no es un PDF. Sube la factura del proveedor en PDF."
	)
	assert rr.msg_repetido("PDF", "ACC-PINV-2027-00011") == (
		"DTE-REC-09: Este PDF ya está en la compra ACC-PINV-2027-00011. ¿También es de esta compra?"
	)
	assert rr.msg_repetido("DTE", "ACC-PINV-2027-00011", pregunta=False) == (
		"DTE-REC-09: Este DTE ya está en la compra ACC-PINV-2027-00011."
	)


def test_error_al_reemplazar():
	guardado = {
		"tipo": "03 · Comprobante de crédito fiscal electrónico",
		"sello": SELLO,
		"emisor_nit": NIT_PROVEEDOR,
		"fecha_emision": datetime.date(2027, 1, 12),
		"total": 113.0,
	}
	otro_total = {"resumen": {"totalPagar": 5000}}
	assert rr.error_al_reemplazar(leer(dte()), guardado) is None
	assert rr.error_al_reemplazar(leer(dte(selloRecibido=None)), guardado) is None
	assert rr.error_al_reemplazar(leer(dte(**otro_total)), guardado) is None
	assert (
		rr.error_al_reemplazar(leer(dte(**otro_total, selloRecibido=None)), guardado | {"sello": None})
		is None
	)
	assert rr.error_al_reemplazar(leer(dte(**otro_total, selloRecibido=None)), guardado) == (
		"DTE-REC-03: Este DTE ya está guardado con sello. Este archivo tiene otros datos y no trae sello. No se guardó."
	)
	assert rr.error_al_reemplazar(leer(invalidacion()), guardado) == (
		"DTE-REC-03: Ese código ya está guardado como «03 · Comprobante de crédito fiscal electrónico» y este archivo es "
		"«Evento de Invalidación». No se guardó."
	)


def test_textos_sin_codigo():
	assert rr.PDF_YA_ESTA == "Ese PDF ya está guardado en su documento."
	assert rr.msg_en_otra_empresa("Café La Cumbre") == (
		"Se guardó en Café La Cumbre, que es quien lo recibe, y no se enlazó a esta compra."
	)
	assert rr.msg_no_es_de_compra("04 · Nota de remisión electrónica") == (
		"Se guardó, pero no se enlazó: «04 · Nota de remisión electrónica» no es el documento de una factura de compra."
	)
	assert rr.msg_ya_tiene("ACC-1") == "La compra ACC-1 ya tiene su documento o no lo lleva."
	assert rr.msg_invalidado("Ana") == "Leído del archivo que subió Ana; el conector no lo comprobó."


def test_es_pdf():
	assert rr.es_pdf(b"%PDF-1.7 ...")
	assert rr.es_pdf(b"\n" * 1019 + b"%PDF-1.7")
	assert not rr.es_pdf(b"\n" * 1020 + b"%PDF-1.7")
	assert not rr.es_pdf(b"PK\x03\x04")


def test_nombre_original():
	assert rr.nombre_original(" Factura  <b>mayo.pdf") == "Factura bmayo.pdf"
	assert len(rr.nombre_original("x" * 200)) == 140
	assert rr.nombre_original(None) is rr.nombre_original("<>") is None


def test_codigo_en_el_nombre():
	assert rr.codigo_en(f"factura {CODIGO.lower()} (1).pdf") == CODIGO
	assert rr.codigo_en("factura.pdf") is None


def test_se_enlaza_a():
	compra, asiento = "Purchase Invoice", "Journal Entry"
	for tipo in ("01", "03", "05", "06", "11"):
		assert rr.se_enlaza_a(rr.DTE, tipo) == (compra, asiento)
	assert rr.se_enlaza_a(rr.DTE, "04") == ("Purchase Receipt", asiento)
	for tipo in ("07", "08"):
		assert rr.se_enlaza_a(rr.DTE, tipo) == ("Sales Invoice", asiento)
	assert rr.se_enlaza_a(rr.DTE, "09") == (asiento,)
	assert rr.se_enlaza_a(rr.EVENTO, None) == (asiento,)
	assert rr.se_enlaza_a(rr.DEL_EXTERIOR, None) == rr.se_enlaza_a(rr.EN_PAPEL, None) == (compra,)


def test_lo_entrega():
	assert [rr.lo_entrega(t) for t in ("03", "07", "08", "09", None)] == [
		"Supplier",
		"Customer",
		"Customer",
		"Supplier",
		"Supplier",
	]


RECIBIDO = {"emisor_nit": NIT_PROVEEDOR, "emisor_nombre": "Ferretería El Clavo", "total": 113.0}
COMPRA = {"nit": "0614-010190-101-3", "nombre": "El Clavo", "de": "factura de compra", "totales": [131.0]}


def test_coinciden():
	assert rr.coinciden(RECIBIDO, COMPRA | {"totales": [131.0, 113.0]})
	assert rr.coinciden(RECIBIDO, COMPRA | {"totales": [113], "nit": None})
	assert not rr.coinciden(RECIBIDO, COMPRA)
	assert not rr.coinciden(RECIBIDO, COMPRA | {"totales": [113.0], "nit": "1"})


def test_dte_rec_06():
	inicio = "DTE-REC-06: El DTE es de Ferretería El Clavo por $113.00 y la factura de compra es "
	assert rr.msg_no_coinciden(RECIBIDO, COMPRA, pregunta=True) == (
		f"{inicio}de $131.00. ¿Enlazarlos de todos modos?"
	)
	assert rr.msg_no_coinciden(RECIBIDO, COMPRA | {"nit": None}, pregunta=False) == f"{inicio}de $131.00."
	de_otro = COMPRA | {"nit": "1", "nombre": "La Tuerca"}
	assert rr.msg_no_coinciden(RECIBIDO, de_otro, pregunta=False) == f"{inicio}de La Tuerca por $131.00."


def test_el_de_la_compra():
	def r(name, clase, estado="Con sello"):
		return {"name": name, "clase": clase, "estado": estado}

	papel, dte_, invalidado = r("p", rr.EN_PAPEL), r("d", rr.DTE), r("i", rr.DTE, "Invalidado")
	assert rr.el_de_la_compra([papel, dte_]) == "d"
	assert rr.el_de_la_compra([invalidado, dte_]) == "d"
	assert rr.el_de_la_compra([papel, invalidado]) == "p"
	assert rr.el_de_la_compra([invalidado]) == "i"
	assert rr.el_de_la_compra([r("e", rr.EVENTO), papel]) == "p"
	assert rr.el_de_la_compra([r("e", rr.EVENTO)]) is None
	assert rr.el_de_la_compra([]) is None


@pytest.mark.parametrize(
	("compra", "esperado"),
	[
		({}, ("dte", "papel")),
		({"clase": rr.EN_PAPEL}, ("dte",)),
		({"clase": rr.DTE}, ("agregar_pdf",)),
		({"clase": rr.DTE, "con_pdf": True}, ()),
		({"es_nuestro": True}, ()),
		({"domiciliado": False}, ("exterior",)),
		({"domiciliado": False, "clase": rr.DEL_EXTERIOR}, ()),
	],
)
def test_botones(compra, esperado):
	assert (
		rr.botones({"es_nuestro": False, "domiciliado": True, "clase": None, "con_pdf": False} | compra)
		== esperado
	)


def test_tiene_pdf():
	assert [rr.tiene_pdf(d) for d in ("JSON, PDF", "PDF", "JSON", "", None)] == [
		True,
		True,
		False,
		False,
		False,
	]


def test_datos_de_la_compra():
	compra = {
		"bill_no": " 2027-0154 ",
		"bill_date": datetime.date(2027, 1, 12),
		"posting_date": datetime.date(2027, 1, 15),
		"total": 120.0,
		"moneda": "USD",
		"nombre": "Lumen Software GmbH",
		"nit": None,
	}
	assert rr.datos_de_la_compra(compra) == {
		"numero": "2027-0154",
		"fecha_emision": datetime.date(2027, 1, 12),
		"total": 120.0,
		"moneda": "USD",
		"emisor_nombre": "Lumen Software GmbH",
		"emisor_nit": "",
	}
	sin_datos = rr.datos_de_la_compra(compra | {"bill_no": None, "bill_date": None, "nit": "0614-1"})
	assert (sin_datos["numero"], sin_datos["fecha_emision"], sin_datos["emisor_nit"]) == (
		"Sin número",
		datetime.date(2027, 1, 15),
		"06141",
	)
	assert len(rr.datos_de_la_compra(compra | {"bill_no": "9" * 200})["numero"]) == 140
