import datetime
import hashlib
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import archivo, bitacora, respuesta, resumenes
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_fe import doc, l

# --- Bitácora ---


def lineas(n):
	return [
		{
			"fecha": f"2026-12-18 10:0{i}",
			"usuario": "u",
			"empresa": "E",
			"dte": None,
			"tipo": "Firma",
			"resultado": "OK",
			"detalle": "{}",
			"cadena": "E",
		}
		for i in range(n)
	]


def test_canonico_y_calcular():
	linea = {"tipo": "Firma", "numero": 1, "otro": "no entra", "detalle": "ñ"}
	texto = bitacora.canonico(linea)
	assert b"otro" not in texto and "ñ".encode() in texto
	assert texto.startswith(b'{"cadena":null,"detalle":"\xc3\xb1","dte":null')
	assert bitacora.calcular(linea, None) == hashlib.sha256(texto + bitacora.CEROS.encode()).hexdigest()
	assert bitacora.calcular(linea, "a") != bitacora.calcular(linea, "b")
	assert b'"fecha":"2026-12-18 10:00:00"' in bitacora.canonico(
		{"fecha": datetime.datetime(2026, 12, 18, 10, 0)}
	)


def test_encadenar_y_verificar():
	ls = lineas(3)
	numero, ultimo = bitacora.encadenar(ls, 0, bitacora.CEROS)
	assert numero == 3 and ultimo == ls[-1]["hash"]
	assert [x["numero"] for x in ls] == [1, 2, 3]
	assert ls[0]["hash_anterior"] == bitacora.CEROS and ls[1]["hash_anterior"] == ls[0]["hash"]
	assert bitacora.primera_rota(ls) is None
	assert bitacora.primera_rota(ls[1:], 1, ls[0]["hash"]) is None
	alterada = [dict(x) for x in ls]
	alterada[1]["resultado"] = "Error"
	assert bitacora.primera_rota(alterada) == 2
	assert bitacora.primera_rota([ls[0], ls[2]]) == 2
	falso = [dict(x) for x in ls]
	falso[2]["hash_anterior"] = "x"
	assert bitacora.primera_rota(falso) == 3
	renumerada = [dict(x) for x in ls]
	renumerada[0]["numero"] = 9
	assert bitacora.primera_rota(renumerada) == 1


def test_sin_secretos():
	detalle = {"Contrasena_API": "x", "datos": [{"token": "t", "ok": 1}], "nombre": "n", "Llave_Privada": "k"}
	assert bitacora.sin_secretos(detalle) == {
		"Contrasena_API": "cambiada",
		"datos": [{"token": "cambiada", "ok": 1}],
		"nombre": "n",
		"Llave_Privada": "cambiada",
	}
	assert bitacora.sin_secretos("texto") == "texto"


def test_cambios_y_roles():
	assert bitacora.cambios(
		{"a": 1, "b": None, "c": 3}, {"a": 2, "b": "", "d": 4, "c": 3}, ocultos=("d",)
	) == {"a": [1, 2]}
	assert bitacora.cambios({}, {"x": 1}) == {"x": [None, 1]}
	assert bitacora.roles_cambiados(["A", "B", "Z"], ["B", "C", "Y"], ["A", "B", "C"]) == (["C"], ["A"])


# --- Archivo ---


def test_rutas():
	f = datetime.date(2026, 3, 5)
	assert archivo.ruta("0614", "00", f, "x.json") == "0614/00/2026/03/x.json"
	assert archivo.ruta_recibido("0614", "00", f, "x.json") == "0614/00/recibidos/2026/03/x.json"
	assert archivo.ruta_recibido("0614", None, f, "x.pdf") == "0614/recibidos-sin-dte/2026/03/x.pdf"
	assert archivo.ruta_bitacora("0614", f) == "0614/bitacora/2026/03/2026-03-05.jsonl"
	assert archivo.ruta_bitacora("0614", f, True) == "0614/bitacora-sitio/2026/03/2026-03-05.jsonl"


def test_explicar_error_y_comparar():
	assert "«b1»" in archivo.explicar_error("NoSuchBucket", "b1")
	assert archivo.explicar_error("AccessDenied", "b") == archivo.ERRORES_S3["AccessDenied"]
	assert archivo.explicar_error("Otro", "b").startswith("El almacenamiento devolvió un error.")
	assert archivo.comparar_objeto("h", None) == "subir"
	assert archivo.comparar_objeto("h", "h") == archivo.COPIADO
	assert archivo.comparar_objeto("h", "g") == "distinto"


def test_texto_bloqueo():
	hoy = datetime.date(2026, 12, 18)
	assert archivo.texto_bloqueo(None, None, hoy).startswith("No se pudo comprobar")
	assert "no tiene bloqueo" in archivo.texto_bloqueo("COMPLIANCE", None, hoy)
	corto = archivo.texto_bloqueo("COMPLIANCE", datetime.date(2036, 12, 17), hoy)
	assert "la retención llega hasta el 17/12/2036" in corto
	ok = archivo.texto_bloqueo("COMPLIANCE", datetime.date(2036, 12, 18), hoy)
	assert (
		ok
		== "Bloqueo comprobado: los archivos nuevos quedan protegidos hasta el 18/12/2036 (modo COMPLIANCE)."
	)
	assert archivo.texto_bloqueo("GOVERNANCE", datetime.date(2037, 1, 1), hoy).endswith(
		"puede quitar el bloqueo."
	)
	bisiesto = datetime.date(2028, 2, 29)
	assert archivo.texto_bloqueo("COMPLIANCE", datetime.date(2038, 2, 28), bisiesto).startswith(
		"Bloqueo comprobado"
	)
	assert "llega hasta" in archivo.texto_bloqueo("COMPLIANCE", datetime.date(2038, 2, 27), bisiesto)


def test_hasta_por_regla():
	hoy = datetime.date(2026, 12, 18)
	assert archivo.hasta_por_regla(anos=10, hoy=hoy) == datetime.date(2036, 12, 18)
	assert archivo.hasta_por_regla(dias=3650, hoy=hoy) == hoy + datetime.timedelta(days=3650)
	assert archivo.hasta_por_regla(hoy=hoy) is None


def test_color():
	assert archivo.error_color(None) is None
	assert archivo.error_color("#2F3338") is None
	assert archivo.error_color("2F3338").startswith("Escribe el color")
	assert archivo.error_color("#2F333").startswith("Escribe el color")
	assert archivo.error_color("#FFFF00").startswith("DTE-EMISOR-08")
	assert archivo.contraste_con_blanco("#FFFFFF") == pytest.approx(1)
	assert archivo.contraste_con_blanco("#000000") == pytest.approx(21)
	assert archivo.contraste_con_blanco("#767676") == pytest.approx(4.54, abs=0.01)
	assert archivo.error_color("#767676") is None
	assert archivo.error_color("#777777") is not None


def test_iniciales_archivo():
	assert archivo.iniciales("empresa de prueba") == "ED"
	assert archivo.iniciales("") == "?"


# --- Representación gráfica ---

NOMBRES = {
	("unidad", "59"): "Unidad",
	("forma_pago", "01"): "Billetes y monedas",
	("condicion", "1"): "Contado",
	("condicion", "2"): "A crédito",
	("documento", "13"): "DUI",
	("distrito", "06-20-01"): "San Salvador Centro",
	("municipio", "06-20"): "San Salvador Centro",
	("departamento", "06"): "San Salvador",
	("forma_pago", "13"): "Cuentas",
	("documento", "36"): "NIT",
	("motivo", "1"): "Error en la Información del Documento Tributario Electrónico a invalidar.",
	("motivo", "2"): "Rescindir de la operación realizada.",
	("motivo", "3"): "Otro",
}


def nombres(catalogo, codigo):
	return NOMBRES.get((catalogo, codigo))


def archivo_dte(**kw):
	return respuesta.archivo_dte(rd._a_json(doc([l(113)], **kw)), "a.b.c", "SELLO")


def test_ayudas():
	assert rg.url_consulta({"ambiente": "00", "codigoGeneracion": "C", "fecEmi": "2026-12-18"}) == (
		"https://admin.factura.gob.sv/consultaPublica?ambiente=00&codGen=C&fechaEmi=2026-12-18"
	)
	assert rg.codigo_y_nombre("01", "Factura") == "01 · Factura"
	assert rg.codigo_y_nombre(5, None) == "5"
	assert (rg.solo_nombre("01", "Factura"), rg.solo_nombre(5, None)) == ("Factura", "5")
	assert rg.fecha_dmy("2026-12-05") == "05/12/2026"
	assert rg.codigos_mh({"identificacion": {"numeroControl": "DTE-01-M001P002-000000000000001"}}) == (
		"M001",
		"P002",
	)
	assert rg.documento_del_receptor("13", "012345678") == "01234567-8"
	assert rg.documento_del_receptor("36", "06140101901011") == "06140101901011"
	assert rg.documento_del_receptor("13", None) == rg.GUION


@pytest.mark.parametrize(
	"valor,con",
	[
		(None, False),
		("", False),
		("  ", False),
		("x", True),
		(0, False),
		(0.0, False),
		(D("0.00"), False),
		(D("0.01"), True),
		(5, True),
	],
)
def test_con_dato(valor, con):
	assert resumenes.con_dato(valor) is con


def test_direccion():
	d = {"departamento": "06", "municipio": "20", "distrito": "01", "complemento": "Calle 1"}
	assert rg.direccion(d, nombres) == (
		"Calle 1. Distrito San Salvador Centro, municipio San Salvador Centro, departamento San Salvador"
	)
	assert rg.direccion(None, nombres) is None


def test_resumen():
	r = rd._a_json(doc([l(113)], agente_retencion=True))["resumen"]
	filas = dict(resumenes.resumen(r))
	assert filas["Total de operaciones gravadas"] == "113.00"
	assert filas["Sub total"] == "113.00"
	assert filas["IVA 13% (incluido en ventas gravadas)"] == "13.00"
	assert filas["IVA retenido"] == "−1.00"
	assert "Descuento global a ventas gravadas" not in filas
	assert "Total cargos/abonos que no afectan la base imponible" not in filas
	con_desc = rd._a_json(doc([l(113)], descuento=D(13)))["resumen"]
	assert dict(resumenes.resumen(con_desc))["Descuento global a ventas gravadas"] == "−13.00"
	assert "IVA retenido" not in dict(resumenes.resumen(con_desc))
	extra = {**r, "totalNoGravado": 2, "tributos": [{"descripcion": "Turismo", "valor": 3}]}
	filas = dict(resumenes.resumen(extra))
	assert (
		filas["Turismo"] == "3.00" and filas["Total cargos/abonos que no afectan la base imponible"] == "2.00"
	)
	orden = [f[0] for f in resumenes.resumen(r)]
	assert (
		orden.index("Suma de operaciones")
		< orden.index("Sub total")
		< orden.index("Monto total de la operación")
	)


def test_pagos_y_credito():
	r = rd._a_json(doc([l(113)], cobros=[("01", D(113), "R1")]))["resumen"]
	assert rg.pagos(r, nombres) == [
		{"forma": "Billetes y monedas", "monto": "113.00", "referencia": "R1", "plazo": rg.GUION}
	]
	assert rg.credito(r) is None
	credito = rd._a_json(doc([l(113)], condicion="2", saldo=D(113), dias=30))["resumen"]
	assert rg.pagos(credito, nombres) == [
		{"forma": rg.GUION, "monto": "0.00", "referencia": rg.GUION, "plazo": "30 días"}
	]
	assert rg.credito(credito) == "A crédito: USD 113.00 a 30 días"
	otro = rd._a_json(doc([l(113)], condicion="3", cobros=[("01", D(13), None)], saldo=D(100), dias=15))[
		"resumen"
	]
	assert rg.credito(otro) == "Saldo a crédito: USD 100.00 a 15 días"
	assert rg.pagos({"pagos": None}, nombres) == []


def test_item():
	i = rd._a_json(doc([l(113, cantidad="1.5", precio="75.3333")]))["cuerpoDocumento"][0]
	it = rg.item(i, nombres)
	assert (it["n"], it["cantidad"], it["unidad"], it["codigo"]) == (1, "1.5", "Unidad", "A1")
	assert (it["precio"], it["descuento"]) == ("75.3333", "0.00")
	assert it["montos"] == ["0.00", "0.00", "113.00"]
	assert it["extras"] == []
	assert rg.item({**i, "codigo": None, "noGravado": 2}, nombres)["codigo"] == rg.GUION
	assert rg.item({**i, "noGravado": 2}, nombres, ["noGravado"])["extras"] == ["2.00"]


def test_iniciales():
	assert rg.iniciales("EMPRESA PRUEBA, S.A. DE C.V.") == "EP"
	assert rg.iniciales("la tienda") == "LA"


def test_modelo():
	a = archivo_dte(agente_retencion=False)
	a["receptor"].update(
		{
			"tipoDocumento": "13",
			"numDocumento": "012345678",
			"nrc": "123",
			"telefono": "22220000",
			"direccion": {"departamento": "06", "municipio": "20", "distrito": "01", "complemento": "Col. X"},
		}
	)
	a["emisor"]["codEstable"] = "E1"
	m = rg.modelo(a, nombres)
	assert m["prueba"] is True
	assert (m["tipo"], m["sello"], m["codigo"]) == (
		"Factura",
		"SELLO",
		a["identificacion"]["codigoGeneracion"],
	)
	assert m["emisor"]["establecimiento"] == "M001 · punto de venta P001 (internos: E1)"
	assert m["emisor"]["iniciales"] == "EP" and m["emisor"]["comercial"] is None
	assert m["emisor"]["nrc"] == "1234567"
	assert dict((k, v) for k, v, _ in m["receptor"]) == {
		"Nombre": "Cliente",
		"Tipo de documento de identificación": "DUI",
		"Número de documento de identificación": "01234567-8",
		"NRC": "123",
		"Teléfono": "22220000",
		"Correo electrónico": "cliente@example.com",
		"Dirección": "Col. X. Distrito San Salvador Centro, municipio San "
		"Salvador Centro, departamento San Salvador",
	}
	assert dict(m["identificacion"])["Modelo de facturación"] == "Modelo Facturación previo"
	assert dict(m["identificacion"])["Tipo de transmisión"] == "Transmisión normal"
	assert dict(m["identificacion"])["Fecha de generación"] == "18/12/2026"
	assert m["condicion"] == "Contado"
	assert (m["total"], m["letras"], m["extras"]) == ("113.00", "CIENTO TRECE 00/100 USD", [])
	assert m["url"].endswith("fechaEmi=2026-12-18")
	assert len(m["items"]) == 1


def test_modelo_de_una_nota():
	from tests_reglas.test_notas import CODIGO, nota

	lineas = [l(-40, cantidad=-2, precio=20), l(-10, cantidad=-1, precio=10, tipo=2)]
	a = {**rd._a_json(nota(lineas, agente_retencion=True, percibe=True)), "selloRecibido": "SELLO"}
	m = rg.modelo(a, nombres)
	assert (m["tipo"], m["condicion"], m["pagos"]) == ("Nota de crédito", "A crédito", [])
	assert m["relacionados"] == [("Comprobante de crédito fiscal", CODIGO, "18/12/2026")]
	assert m["admite_asociados"] is False
	assert ("Actividad económica", "Programación informática", True) in m["receptor"]
	assert [i["descuento"] for i in m["items"]] == ["0.00", "0.00"]
	assert m["extras"] == ["IVA percibido", "IVA retenido"]
	assert [i["extras"] for i in m["items"]] == [["0.40", "0.40"], ["0.00", "0.10"]]
	assert m["resumen"] == [
		("Total de operaciones no sujetas", "0.00"),
		("Total de operaciones exentas", "0.00"),
		("Total de operaciones gravadas", "50.00"),
		("Suma de operaciones", "50.00"),
		("Total de descuentos (informativo, ya restados)", "0.00"),
		("Impuesto al Valor Agregado 13%", "6.50"),
		("Monto total de la operación", "56.50"),
		("Total IVA percibido", "+0.40"),
		("Total IVA retenido", "−0.50"),
	]
	desconocido = {"tipoDocumento": "99", "numeroDocumento": "N", "fechaEmision": "2026-12-18"}
	assert rg.documentos_relacionados([desconocido]) == [("99", "N", "18/12/2026")]
	factura = rg.modelo(archivo_dte(), nombres)
	assert (factura["relacionados"], factura["admite_asociados"]) == ([], True)


def test_modelo_receptor_minimo_y_produccion():
	a = archivo_dte()
	a["identificacion"]["ambiente"] = "01"
	a["emisor"]["nombreComercial"] = "La Tienda"
	m = rg.modelo(a, nombres)
	assert m["prueba"] is False
	assert m["emisor"]["comercial"] == "La Tienda" and m["emisor"]["iniciales"] == "LT"
	assert m["emisor"]["establecimiento"] == "M001 · punto de venta P001"
	assert [k for k, _, _ in m["receptor"]] == [
		"Nombre",
		"Tipo de documento de identificación",
		"Número de documento de identificación",
		"Correo electrónico",
	]
	assert dict((k, v) for k, v, _ in m["receptor"])["Tipo de documento de identificación"] == rg.GUION


def test_falta_verificacion_completa():
	ahora = datetime.datetime(2026, 12, 19, 6, 0)
	dias = lambda n: ahora - datetime.timedelta(days=n)  # noqa: E731
	assert not bitacora.falta_completa(dias(8), dias(400), ahora)  # justo 8 días: todavía no
	assert bitacora.falta_completa(dias(8) - datetime.timedelta(seconds=1), dias(400), ahora)
	assert bitacora.falta_completa(None, dias(9), ahora)  # nunca hubo una completa
	assert not bitacora.falta_completa(None, dias(3), ahora)  # cadena nueva
	assert not bitacora.falta_completa(None, None, ahora)  # sin líneas
	assert "verificación completa desde el 10/12/2026." in bitacora.msg_bit_03("E", dias(9))
	assert "verificación completa nunca." in bitacora.msg_bit_03("E", None)


def test_modelo_de_un_credito_fiscal():
	from tests_reglas.test_ccf import documento_ccf

	m = rg.modelo(respuesta.archivo_dte(rd._a_json(documento_ccf(percibe=True)), "a.b.c", "SELLO"), nombres)
	assert m["tipo"] == "Comprobante de crédito fiscal"
	assert [(k, ancho) for k, _, ancho in m["receptor"]] == [
		("Nombre", False),
		("NIT", False),
		("NRC", False),
		("Actividad económica", True),
		("Correo electrónico", True),
		("Dirección", True),
	]
	assert dict((k, v) for k, v, _ in m["receptor"])["NIT"] == "06140101901013"
	assert m["resumen"][-3:] == [
		("Impuesto al Valor Agregado 13%", "26.00"),
		("Monto total de la operación", "226.00"),
		("IVA percibido", "+2.00"),
	]
	assert (m["total"], m["asociados"]) == ("228.00", [])
	orden = {"codDocAsociado": 2, "descDocumento": "OC-1", "detalleDocumento": "Orden", "medico": None}
	con_orden = respuesta.archivo_dte(rd._a_json(documento_ccf(asociados=[orden])), "a.b.c", "SELLO")
	assert rg.modelo(con_orden, nombres)["asociados"][0]["filas"] == [("2", "OC-1", "Orden")]
	retenido = rd._a_json(documento_ccf(agente_retencion=True))["resumen"]
	assert resumenes.resumen(retenido)[-1] == ("IVA retenido", "−2.00")


def test_un_codigo_que_el_catalogo_no_tiene_se_muestra_como_codigo():
	a = archivo_dte(cobros=[("77", D(113), None)])
	a["identificacion"].update({"tipoDte": "77", "tipoModelo": 77, "tipoOperacion": 78})
	a["receptor"].update({"tipoDocumento": "79", "numDocumento": "1"})
	m = rg.modelo(a, lambda *_: None)
	ident = dict(m["identificacion"])
	assert (m["tipo"], ident["Modelo de facturación"], ident["Tipo de transmisión"]) == ("77", "77", "78")
	assert m["receptor"][1][1] == "79"
	assert m["pagos"][0]["forma"] == "77"
	assert (
		rg.pagos({"pagos": [{"codigo": None, "montoPago": 0, "plazo": "77", "periodo": 3}]}, lambda *_: None)[
			0
		]["plazo"]
		== "3 77"
	)


def test_la_ultima_hoja_dice_que_la_carta_esta_completa():
	assert rg.carta_completa("Total a pagar\nPágina 3 de\n3", 3)
	assert not rg.carta_completa("Página 2 de 3", 3)
	assert not rg.carta_completa("Total a pagar", 1)
	assert not rg.carta_completa("Una descripción con Página 1 de 1\nTotal a pagar", 1)


def test_que_archivos_ofrece_la_lista_de_dte():
	que = lambda *archivos: archivo.descargables("A", archivos)  # noqa: E731
	assert que() == ""
	assert que("A.jws") == "JWS"
	assert que("A.jws", "A-respuesta.json", "A.json", "A.pdf") == "JSON, PDF"
	assert que("A.jws", "A.pdf") == "JWS, PDF"
	# Los reemplazados y los de otro no cuentan.
	assert que("A-rechazado-1.jws", "A-anterior-1.pdf", "B.json") == ""
