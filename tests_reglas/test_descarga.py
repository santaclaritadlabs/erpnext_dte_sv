"""«Archivos del mes» y la prueba del respaldo (ESP-017)."""

import csv
import datetime
import io

import pytest

from erpnext_dte_sv.reglas import descarga as rd

ENERO, FIN_DE_ENERO = datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)
NOVIEMBRE = datetime.date(2026, 11, 1)
FE, CCF = "01 · Factura electrónica", "03 · Comprobante de crédito fiscal electrónico"


def fila(codigo="A", tipo=FE, archivo="A.json", **kw):
	return {
		**dict.fromkeys(rd.COLUMNAS, ""),
		"sentido": "Emitido",
		"tipo": tipo,
		"codigo": codigo,
		"registro": codigo,
		"archivo": archivo,
		**kw,
	}


def test_periodo():
	assert rd.periodo(ENERO, FIN_DE_ENERO) == "Enero de 2027"
	assert rd.periodo(NOVIEMBRE, FIN_DE_ENERO) == "Noviembre de 2026 a enero de 2027"
	assert rd.periodo(datetime.date(2026, 1, 1), FIN_DE_ENERO) == "Enero de 2026 a enero de 2027"


def test_un_zip_lleva_hasta_mil_documentos():
	assert rd.nombres_de_los_zip(ENERO, FIN_DE_ENERO, 1) == ["2027-01.zip"]
	assert rd.nombres_de_los_zip(ENERO, FIN_DE_ENERO, 1000) == ["2027-01.zip"]
	assert rd.nombres_de_los_zip(ENERO, FIN_DE_ENERO, 1001) == ["2027-01-1.zip", "2027-01-2.zip"]
	assert rd.nombres_de_los_zip(NOVIEMBRE, FIN_DE_ENERO, 2) == ["2026-11-a-2027-01.zip"]
	assert rd.nombres_de_los_zip(datetime.date(2026, 1, 1), FIN_DE_ENERO, 2) == ["2026-01-a-2027-01.zip"]


def test_un_documento_va_en_la_carpeta_de_su_mes():
	assert rd.ruta(rd.EMITIDOS, FIN_DE_ENERO, "A.json") == "emitidos/2027/01/A.json"
	assert rd.ruta(rd.SIN_DTE, FIN_DE_ENERO, "R.pdf") == "recibidos-sin-dte/2027/01/R.pdf"


def test_que_incluye():
	assert list(rd.SENTIDOS) == ["Emitidos y recibidos", "Emitidos", "Recibidos"]
	assert [len(s) for s in rd.SENTIDOS.values()] == [2, 1, 1]


def test_tipo():
	assert rd.tipo("Documento", "01") == FE
	assert rd.tipo("Evento de Retorno", "18") == "Evento de Retorno"
	assert rd.tipo("Evento de Invalidación", None) == "Evento de Invalidación"


def test_el_archivo_que_representa_al_documento_va_primero():
	rechazado = "A-rechazado-1.jws"
	todos = ["A.pdf", rechazado, "A-respuesta.json", "A.jws", "A-contingencia.jws", "A.json"]
	assert rd.en_orden("A", todos) == [
		"A.json",
		"A-contingencia.jws",
		"A.jws",
		"A.pdf",
		rechazado,
		"A-respuesta.json",
	]


@pytest.mark.parametrize(
	("valor", "esperado"),
	[
		("=1+1", "'=1+1"),
		("+503", "'+503"),
		("-5", "'-5"),
		("@SUMA(A1)", "'@SUMA(A1)"),
		("\t=1", "'\t=1"),
		("\r=1", "'\r=1"),
		("Café, S.A.", "Café, S.A."),
		("a=1", "a=1"),
		(None, ""),
		(5, "5"),
	],
)
def test_ninguna_celda_se_vuelve_formula(valor, esperado):
	assert rd.celda(valor) == esperado


def test_el_indice_se_escribe_y_se_lee():
	filas = [
		fila(persona='Peña, "La 5"\nS.A.', total="5.00"),
		fila(archivo="A.pdf"),
		fila("B", CCF, "B.json", persona="=HYPERLINK(1)"),
	]
	contenido = rd.indice(filas)
	assert contenido.startswith("\ufeffEmitido o recibido,Tipo,Número de control,".encode())
	lineas = list(csv.reader(io.StringIO(contenido.decode("utf-8-sig"))))
	assert lineas[0] == [
		"Emitido o recibido",
		"Tipo",
		"Número de control",
		"Código de generación",
		"Fecha",
		"Cliente o proveedor",
		"Total",
		"Moneda",
		"Estado",
		"Archivo",
		"SHA-256",
		"Registro en ERPNext",
	]
	assert len(lineas) == 4
	assert rd.documentos(contenido) == [filas[0], {**filas[2], "persona": "'=HYPERLINK(1)"}]


def test_archivo_principal():
	assert rd.archivo_principal("A1", evento_de_contingencia=False) == "A1.json"
	assert rd.archivo_principal("A1", evento_de_contingencia=True) == "A1.jws"


def test_buscar():
	filas = [fila(persona="Hotel Miralvalle"), fila("B", CCF, persona="Tienda El Roble")]
	assert rd.buscar(filas, None, None, None) == rd.buscar(filas, "  ", "", "") == filas
	assert rd.buscar(filas, " MIRAL ", None, None) == filas[:1]
	assert rd.buscar(filas, "", CCF, None) == filas[1:]
	assert rd.buscar(filas, "miral", CCF, None) == []
	filas[1]["sentido"] = rd.RECIBIDO
	assert rd.buscar(filas, None, None, rd.EMITIDO) == filas[:1]


def test_el_resumen_cuenta_cada_documento_una_vez():
	filas = [fila("B", "Evento de Retorno"), fila(), fila(archivo="A.pdf"), fila("C"), fila("D", CCF)]
	filas += [fila("E", CCF, sentido=rd.RECIBIDO), fila("F", rd.RECIBIDO, sentido=rd.RECIBIDO)]
	assert rd.resumen(filas) == [(FE, 2, 0), (CCF, 1, 1), ("Evento de Retorno", 1, 0), (rd.RECIBIDO, 0, 1)]


def test_resultado():
	assert rd.resultado([]) == "Completa"
	assert rd.resultado([rd.FALTA]) == "Con diferencias"


def test_asunto():
	assert (
		rd.asunto(rd.ARCHIVOS_DEL_MES, "Enero de 2027", rd.COMPLETA) == "La descarga de enero de 2027 terminó"
	)
	assert (
		rd.asunto(rd.PRUEBA_DEL_RESPALDO, "Enero de 2027", rd.CON_DIFERENCIAS)
		== "La prueba del respaldo de enero de 2027 terminó con diferencias"
	)
	assert (
		rd.asunto(rd.ARCHIVOS_DEL_MES, "Enero de 2027", rd.INTERRUMPIDA)
		== "La descarga de enero de 2027 se interrumpió"
	)


def test_dte_panel_03():
	se_borra = datetime.datetime(2027, 2, 3, 10, 15)
	assert rd.msg_lista("Enero de 2027", 387, 1, se_borra) == (
		"DTE-PANEL-03: La descarga de enero de 2027 está lista: 387 documentos en 1 ZIP. Se borra el 03/02/2027 a las 10:15."
	)
	assert "1 documento en 1 ZIP" in rd.msg_lista("Enero de 2027", 1, 1, se_borra)
	assert "1,200 documentos en 2 ZIP" in rd.msg_lista("Enero de 2027", 1200, 2, se_borra)


@pytest.mark.parametrize(
	("clase", "motivos", "esperado"),
	[
		(
			rd.PRUEBA_DEL_RESPALDO,
			[rd.FALTA, rd.NO_COINCIDE],
			"DTE-PANEL-04: La prueba del respaldo de enero de 2027 terminó con 2 diferencias: 1 archivo no está en la copia externa "
			"y 1 no coincide con la bitácora.",
		),
		(
			rd.ARCHIVOS_DEL_MES,
			[rd.FALTA] * 1200,
			"DTE-PANEL-04: La descarga de enero de 2027 terminó con 1,200 diferencias: 1,200 archivos no están en el servidor.",
		),
		(
			rd.ARCHIVOS_DEL_MES,
			[rd.NO_COINCIDE],
			"DTE-PANEL-04: La descarga de enero de 2027 terminó con 1 diferencia: 1 archivo no coincide con la bitácora.",
		),
		(
			rd.PRUEBA_DEL_RESPALDO,
			[rd.FALTA, rd.NO_COINCIDE, rd.NO_COINCIDE],
			"DTE-PANEL-04: La prueba del respaldo de enero de 2027 terminó con 3 diferencias: 1 archivo no está en la copia externa "
			"y 2 no coinciden con la bitácora.",
		),
		(
			rd.PRUEBA_DEL_RESPALDO,
			[],
			"DTE-PANEL-04: La prueba del respaldo de enero de 2027 terminó sin diferencias.",
		),
	],
)
def test_dte_panel_04(clase, motivos, esperado):
	assert rd.msg_diferencias(clase, "Enero de 2027", motivos) == esperado


def test_dte_panel_05():
	mega = 1024 * 1024
	assert rd.error_de_espacio(10, 11) is None
	assert rd.error_de_espacio(420 * mega, 420 * mega) == (
		"DTE-PANEL-05: No hay espacio en el servidor para preparar la descarga: hacen falta unos 420 MB. Elige un período más "
		"corto o pide al técnico que libere espacio."
	)
	assert "unos 2 MB" in rd.error_de_espacio(mega + 1, 0)


def test_interrumpida_y_archivo_alterado():
	assert rd.msg_interrumpida(rd.ARCHIVOS_DEL_MES, "Enero de 2027", rd.CORTADA) == (
		"La descarga de enero de 2027 se interrumpió. El trabajo se cortó antes de terminar."
	)
	assert rd.msg_alterado("indice.csv", "Enero de 2027") == (
		"DTE-ARCH-03: El archivo indice.csv de la descarga de enero de 2027 cambió después de guardarse y no se entrega. "
		"Prepara la descarga otra vez."
	)
