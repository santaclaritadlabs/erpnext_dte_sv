"""ESP-016: tasas, grupos del proveedor, paraísos fiscales y convenios."""

import datetime
import json

import pytest

from erpnext_dte_sv.reglas import renta as t
from erpnext_dte_sv.reglas.catalogos import CARPETA

LISTA = json.loads((CARPETA / "regimenes_preferentes_2027.json").read_text(encoding="utf-8"))
HOY = datetime.date(2027, 3, 14)


@pytest.mark.parametrize(
	("tipo", "natural", "empresa", "no_domiciliado", "paraiso"),
	[
		(t.SERVICIOS, "10 art. 156", "0 ", "20 art. 158", "25 art. 158-A"),
		(t.INMUEBLES, "10 art. 156", "0 ", "20 art. 158", "25 art. 158-A"),
		(t.INTERESES, "10 art. 156", "0 ", "20 art. 158", "25 art. 158-A"),
		(t.INTANGIBLES, "10 art. 156-A a)", "5 art. 156-A b)", "20 art. 158", "25 art. 158-A"),
		(t.EQUIPO, "10 art. 156-A a)", "5 art. 156-A b)", "20 art. 158", "25 art. 158-A"),
		(t.PELICULAS, "10 art. 156-A a)", "5 art. 156-A b)", "5 art. 158 d)", "5 art. 158-A d)"),
		(t.TRANSPORTE, "10 art. 156", "0 ", "5 art. 158 a)", "5 art. 158-A d)"),
		(t.SEGUROS, "0 ", "0 ", "5 art. 158 b)", "5 art. 158-A d)"),
		(t.FINANCIAMIENTO, "0 ", "0 ", "10 art. 158 c)", "10 art. 158-A d)"),
		(t.DESDE_EL_EXTERIOR, "0 ", "0 ", "20 art. 158", "25 art. 158-A"),
		(t.BIEN_EN_EL_PAIS, "0 ", "0 ", "20 art. 158", "20 art. 158"),
	],
)
def test_cada_celda_de_la_tabla(tipo, natural, empresa, no_domiciliado, paraiso):
	celdas = dict(zip(t.GRUPOS, (natural, empresa, no_domiciliado, paraiso), strict=True))
	assert {g: "{} {}".format(*t.tasa(tipo, g)) for g in t.GRUPOS} == celdas


def test_los_tipos_que_se_ofrecen():
	assert t.TIPOS_DEL_ARTICULO == (
		"Servicios",
		"Alquiler de inmuebles",
		"Intereses",
		"Licencias, marcas y otros intangibles",
		"Alquiler de equipo industrial, comercial o científico",
		"Derechos de películas, música y televisión",
		"Transporte internacional",
		"Seguros y fianzas del exterior autorizados por la Superintendencia del Sistema Financiero",
		"Financiamiento de una institución calificada por el Banco Central de Reserva",
		"Ninguno: es un bien",
	)
	assert set(t.TIPOS_DE_UN_CONVENIO) == {*t.TIPOS_DEL_ARTICULO, t.DESDE_EL_EXTERIOR} - {t.NINGUNO}
	assert t.nombre_de_la_categoria(t.SERVICIOS) == "Renta: Servicios"
	assert t.nombre_del_grupo("España") == "Convenio con España"
	assert t.VIGENCIA_DE_LAS_TASAS == ("2000-01-01", "2099-12-31")


@pytest.mark.parametrize(
	("tipo_de_persona", "domiciliado", "paraiso", "grupo"),
	[
		("Individual", 1, 0, "Persona natural del país"),
		("Company", 1, 0, "Empresa del país"),
		("Company", 1, 1, "Empresa del país"),  # D6
		("Individual", 0, 0, "No domiciliado"),
		("Company", 0, 1, "Paraíso fiscal"),
	],
)
def test_grupo_del_proveedor(tipo_de_persona, domiciliado, paraiso, grupo):
	assert t.grupo(tipo_de_persona, domiciliado=domiciliado, paraiso=paraiso) == grupo


def test_con_convenio_queda_la_menor():
	convenio = {t.SERVICIOS: (10.0, "art. 13"), t.PELICULAS: (10.0, "art. 12"), t.TRANSPORTE: (0.0, "art. 8")}
	assert t.tasa(t.SERVICIOS, t.NO_DOMICILIADO, convenio) == (10.0, "art. 13")
	assert t.tasa(t.PELICULAS, t.NO_DOMICILIADO, convenio) == (5, "art. 158 d)")
	assert t.tasa(t.TRANSPORTE, t.NO_DOMICILIADO, convenio) == (0.0, "art. 8")
	assert t.tasa(t.INMUEBLES, t.NO_DOMICILIADO, convenio) == (20, "art. 158")  # sin fila
	assert t.tasa(t.SERVICIOS, t.NO_DOMICILIADO, {t.SERVICIOS: (20.0, "art. 13")}) == (20, "art. 158")


# --- Paraísos fiscales ---


def test_la_lista_de_2027_tiene_88_nombres():
	assert t.listas() == {2027: LISTA}
	partes = {p for x in LISTA["partes"].values() for p in x}
	assert len(LISTA["completos"]) == 77
	assert len({*LISTA["completos"].values(), *partes}) == 88
	assert LISTA["guia"] == "MH.UVI.DGII/006.002/2026"
	assert not set(LISTA["completos"]) & {*t.ASISTENCIA, "ES", "US", "SV"}


@pytest.mark.parametrize(
	("codigo", "pais", "estado", "razon"),
	[
		("SG", "Singapur", None, "Singapur está en la lista del MH para 2027"),
		("IE", "Irlanda", "Dublin", "Irlanda está en la lista del MH para 2027"),
		("BZ", "Belice", "", "Belice está en la lista del MH para 2027"),
		*(
			("US", "Estados Unidos", e, "Delaware está en la lista del MH para 2027")
			for e in ("Delaware", "DE", "delaware", " de ", "D.E.")
		),
		("US", "Estados Unidos", "South  Dakota", "Dakota del Sur está en la lista del MH para 2027"),
		("US", "Estados Unidos", "PR", "Puerto Rico está en la lista del MH para 2027"),
		("US", "Estados Unidos", "Washington", "Washington está en la lista del MH para 2027"),
		("MY", "Malasia", "Labuan", "Labuán está en la lista del MH para 2027"),
		("PT", "Portugal", "AÇORES", "Azores está en la lista del MH para 2027"),
	],
)
def test_en_un_paraiso_fiscal(codigo, pais, estado, razon):
	assert t.paraiso_propuesto(LISTA, codigo, pais, estado) == (True, razon)


@pytest.mark.parametrize(
	("codigo", "pais", "estado", "razon"),
	[
		("US", "Estados Unidos", " California ", "California no está en la lista del MH para 2027"),
		("US", "Estados Unidos", "Washington, D.C.", "Washington, D.C. no está en la lista del MH para 2027"),
		("CA", "Canadá", "Ontario", "Canadá no está en la lista del MH para 2027"),
		("CA", "Canadá", "DE", "Canadá no está en la lista del MH para 2027"),
		("PA", "Panamá", None, "Panamá no está en la lista del MH para 2027"),
		(
			"US",
			"Estados Unidos",
			"  ",
			"La dirección no dice el estado, y la lista del MH para 2027 nombra una parte de Estados Unidos",
		),
	],
)
def test_fuera_de_la_lista(codigo, pais, estado, razon):
	assert t.paraiso_propuesto(LISTA, codigo, pais, estado) == (False, razon)


@pytest.mark.parametrize(
	("codigo", "domiciliado", "con_convenio", "ofrece"),
	[
		("BZ", 0, None, True),
		("PA", 0, None, True),
		("CR", 0, None, False),
		("NI", 0, None, False),
		("ES", 0, "España", False),
		("SV", 0, None, False),
		("", 0, None, False),
		("US", 1, None, False),
	],
)
def test_donde_se_ofrece_la_casilla(codigo, domiciliado, con_convenio, ofrece):
	assert t.ofrece_paraiso(codigo, domiciliado=domiciliado, con_convenio=con_convenio) is ofrece


def test_la_lista_de_cada_ano():
	por_ano = {2027: "a", 2029: "b"}
	assert [t.lista_del_ano(por_ano, n) for n in (2026, 2027, 2028, 2029, 2030)] == ["a", "a", "a", "b", "b"]


# --- Convenios ---


@pytest.mark.parametrize(
	("archivo", "fecha", "vigente"),
	[
		("/private/files/c.pdf", datetime.date(2027, 3, 14), True),
		("/private/files/c.pdf", datetime.date(2028, 3, 14), True),
		("/private/files/c.pdf", datetime.date(2028, 3, 15), False),
		("/private/files/c.pdf", datetime.date(2027, 3, 13), False),
		(None, datetime.date(2027, 3, 14), False),
	],
)
def test_vigencia_del_certificado(archivo, fecha, vigente):
	assert t.certificado_vigente(archivo, HOY, datetime.date(2028, 3, 14), fecha) is vigente
	assert not t.certificado_vigente(archivo, None, datetime.date(2028, 3, 14), fecha)
	assert not t.certificado_vigente(archivo, HOY, None, fecha)


def test_vence_un_ano_despues():
	assert t.vence_propuesto(HOY) == datetime.date(2028, 3, 14)
	assert t.vence_propuesto(datetime.date(2028, 2, 29)) == datetime.date(2029, 2, 28)


def test_lo_que_falta_del_certificado():
	falta = (
		"Para aplicar el convenio con España, adjunte el certificado de residencia fiscal del proveedor y escriba su fecha "
		"de emisión. Mientras no llega, deje la casilla sin marcar: se retiene la tasa normal."
	)
	assert t.error_certificado("España", None, HOY, None) == falta
	assert t.error_certificado("España", "/private/files/c.pdf", None, None) == falta
	assert t.error_certificado("España", "/files/c.pdf", HOY, None) == (
		"Suba el certificado de residencia fiscal como archivo privado."
	)
	assert t.error_certificado("España", "/private/files/c.pdf", HOY, datetime.date(2027, 3, 13)) == (
		"El certificado de residencia fiscal no puede vencer antes de su fecha de emisión."
	)
	assert t.error_certificado("España", "/private/files/c.pdf", HOY, HOY) is None
	assert t.error_certificado("España", "/private/files/c.pdf", HOY, None) is None


def test_registrar_un_convenio():
	assert t.error_convenio("ES", [(t.SERVICIOS, 0), (t.INTERESES, 100)]) is None
	assert t.error_convenio("SV", []) == "El convenio se registra con el otro país, no con El Salvador."
	assert t.error_convenio("HN", []) == (
		"Costa Rica, Guatemala, Honduras y Nicaragua no se registran aquí: su convenio es de asistencia entre "
		"administraciones y no baja la tasa del 20 % (Código Tributario, art. 158-A b)."
	)
	assert t.error_convenio("ES", [(t.INTERESES, 5), (t.SERVICIOS, 10), (t.SERVICIOS, 5)]) == (
		"El tipo de renta «Servicios» está dos veces en el convenio."
	)
	for mala in (-1, 101):
		assert t.error_convenio("ES", [(t.INTERESES, 5), (t.SERVICIOS, mala)]) == (
			"La tasa de «Servicios» debe estar entre 0 y 100."
		)


# --- Mensajes ---


def test_mensajes_del_paraiso_fiscal():
	assert t.error_sin_motivo("California no está en la lista del MH para 2027") == (
		"Escriba por qué cambia «Es de un paraíso fiscal». El conector propuso otra respuesta: California no está en la "
		"lista del MH para 2027. Por ejemplo: «Constituida en Delaware»."
	)
	assert t.aviso_contradice("Acme", "Canadá no está en la lista del MH para 2027", "Es un trust") == (
		"Revise «Es de un paraíso fiscal» de Acme: Canadá no está en la lista del MH para 2027, pero la casilla sigue como la "
		"dejó una persona, con el motivo «Es un trust»."
	)
	resto = (
		", y el MH solo nombra una parte de Estados Unidos en su lista de paraísos fiscales. ¿Se constituyó en otro estado, o "
		"tiene un régimen especial, como un holding, un trust o una IBC? Muchas empresas de Estados Unidos se constituyen en "
		"Delaware. Si es así, marque «Es de un paraíso fiscal» y escriba el motivo."
	)
	assert t.aviso_constitucion("California ", "Estados Unidos") == (
		f"DTE-RENTA-16: Su dirección está en California{resto}"
	)
	assert (
		t.aviso_constitucion("", "Estados Unidos") == f"DTE-RENTA-16: Su dirección no dice el estado{resto}"
	)


def test_una_persona_registrada_como_empresa():
	def aviso(persona="Company", domiciliado=1, documento="36", nrc="1-2"):
		return t.aviso_persona_como_empresa(
			"Juan Pérez", persona, domiciliado=domiciliado, documento=documento, nrc=nrc
		)

	que_hacer = "Si es una persona, cambie «Tipo de proveedor» a «Persona natural»: sus servicios llevan 10 % de renta."
	con_dui = f"DTE-RENTA-17: Juan Pérez figura como empresa y se identifica con DUI. {que_hacer}"
	assert aviso() is None
	assert aviso(documento="13") == aviso(documento="13", nrc=None) == con_dui
	assert aviso(nrc=None) == f"DTE-RENTA-17: Juan Pérez figura como empresa y no tiene NRC. {que_hacer}"
	assert aviso(persona="Individual", nrc=None) is None
	assert aviso(domiciliado=0, nrc=None) is None


def test_aviso_de_la_lista_nueva():
	assert t.ASUNTO_LISTA_NUEVA == (
		"[DTE-RENTA-12] Proveedores que revisar con la lista nueva de paraísos fiscales"
	)
	assert t.aviso_lista_nueva(LISTA, [], []) is None
	usa = (
		"DTE-RENTA-12: El conector ya usa la lista de regímenes fiscales preferentes del MH para 2027 "
		"(MH.UVI.DGII/006.002/2026)."
	)
	cambian = "Con ella cambia la propuesta de «Es de un paraíso fiscal» de: A, B. Abra y guarde cada uno para aplicarla."
	a_mano = "Una persona cambió la casilla de: C, D. Revise si su motivo sigue vigente."
	assert t.aviso_lista_nueva(LISTA, ["A", "B"], []) == f"{usa} {cambian}"
	assert t.aviso_lista_nueva(LISTA, [], ["C", "D"]) == f"{usa} {a_mano}"
	assert t.aviso_lista_nueva(LISTA, ["A", "B"], ["C", "D"]) == f"{usa} {cambian} {a_mano}"


def test_aviso_del_certificado_que_vence():
	def aviso(dias):
		return t.aviso_certificado("Códice, S.L.", "España", HOY + datetime.timedelta(days=dias), HOY)

	assert aviso(31) is None
	assert aviso(30) == (
		"[DTE-RENTA-15] Un certificado de residencia fiscal vence el 13/04/2027",
		"DTE-RENTA-15: El certificado de residencia fiscal vence el 13/04/2027. Pida uno nuevo a Códice, S.L.: sin "
		"él, las compras llevan la tasa normal y no la del convenio con España.",
	)
	assert aviso(0)[0] == "[DTE-RENTA-15] Un certificado de residencia fiscal vence el 14/03/2027"
	assert aviso(-1)[0] == "[DTE-RENTA-15] Un certificado de residencia fiscal venció el 13/03/2027"


def test_falta_la_cuenta():
	assert t.error_sin_cuenta(
		"Empresa X", "Cuenta de renta retenida por pagar", "calcular la retención de renta"
	) == (
		"DTE-RENTA-05: Falta «Cuenta de renta retenida por pagar» en el Emisor DTE de Empresa X: hace falta para calcular la "
		"retención de renta. La elige el contador."
	)


# --- F14 ---

F14 = [
	(31, t.NATURAL, t.SERVICIOS),
	(31, t.NATURAL, t.TRANSPORTE),
	(35, t.NATURAL, t.INMUEBLES),
	(44, t.NATURAL, t.INTERESES),
	(42, t.NATURAL, t.INTANGIBLES),
	(42, t.NATURAL, t.EQUIPO),
	(42, t.NATURAL, t.PELICULAS),
	(43, t.EMPRESA, t.INTANGIBLES),
	(43, t.EMPRESA, t.EQUIPO),
	(43, t.EMPRESA, t.PELICULAS),
	(44, t.EMPRESA, t.INTERESES),
	(None, t.EMPRESA, t.SERVICIOS),
	(None, t.NATURAL, t.SEGUROS),
	(70, t.NO_DOMICILIADO, t.SERVICIOS),
	(70, t.NO_DOMICILIADO, t.DESDE_EL_EXTERIOR),
	(69, t.NO_DOMICILIADO, t.INMUEBLES),
	(69, t.NO_DOMICILIADO, t.BIEN_EN_EL_PAIS),
	(69, t.PARAISO, t.BIEN_EN_EL_PAIS),
	(66, t.NO_DOMICILIADO, t.INTERESES),
	(67, t.NO_DOMICILIADO, t.INTANGIBLES),
	(67, t.NO_DOMICILIADO, t.EQUIPO),
	(72, t.NO_DOMICILIADO, t.TRANSPORTE),
	(72, t.PARAISO, t.TRANSPORTE),
	(73, t.NO_DOMICILIADO, t.SEGUROS),
	(73, t.PARAISO, t.SEGUROS),
	(74, t.NO_DOMICILIADO, t.FINANCIAMIENTO),
	(74, t.PARAISO, t.FINANCIAMIENTO),
	(75, t.NO_DOMICILIADO, t.PELICULAS),
	(75, t.PARAISO, t.PELICULAS),
	(76, t.PARAISO, t.SERVICIOS),
	(76, t.PARAISO, t.DESDE_EL_EXTERIOR),
	(76, t.PARAISO, t.INMUEBLES),
	(76, t.PARAISO, t.INTERESES),
	(76, t.PARAISO, t.INTANGIBLES),
	(76, t.PARAISO, t.EQUIPO),
	(67, "Convenio con España", t.INTANGIBLES),
	(None, None, t.SERVICIOS),
	(None, "Grupo de la empresa", t.SERVICIOS),
]


@pytest.mark.parametrize(("fila", "grupo", "tipo"), F14)
def test_fila_del_f14(fila, grupo, tipo):
	assert t.fila_del_f14(grupo, tipo) == fila


def test_toda_retencion_de_la_tabla_tiene_una_sola_fila():
	for tipo, por_grupo in t.TASAS.items():
		for grupo, (porcentaje, _) in por_grupo.items():
			filas = [f.numero for f in t.F14 if tipo in f.de.get(grupo, ())]
			assert len(filas) == 1 if porcentaje else len(filas) <= 1, (grupo, tipo)


def test_casillas_del_f14():
	assert {f.numero: f.casillas for f in t.F14} == {
		31: (60, 106, 152),
		35: (68, 114, 160),
		42: (80, 126, 174),
		43: (82, 128, 176),
		44: (84, 130, 178),
		66: (232, 268, 302),
		67: (234, 270, 304),
		69: (238, 274, 308),
		70: (240, 276, 310),
		72: (244, 280, 314),
		73: (246, 282, 316),
		74: (248, 284, 318),
		75: (250, 286, 320),
		76: (252, 288, 322),
	}
	assert [f.numero for f in t.F14 if f.interpretacion] == [31, 42, 43, 44, 66]


def test_resumen_del_f14():
	def x(fila, proveedor, base, monto, aparte=None):
		return {
			"fila": fila,
			"proveedor": proveedor,
			"base": base,
			"renta": monto,
			"aparte": aparte,
		}

	lineas = t.resumen_del_f14(
		[
			x(None, "Z", 100, 10),
			x(43, "C", 1000, 50),
			x(31, "Ana", 300, 30),
			x(31, "Luis", 200, 20),
			x(31, "Luis", 100, 10),
			x(31, "Eva", 50, 5),
			x(31, "Eva", -50, -5),
			x(31, "Ana", -80, -8, t.DE_OTRO_MES),
			x(31, "Ana", 40, 4, t.CANCELADAS),
			x(35, "Eva", 10, 1),
			x(35, "Eva", -10, -1),
		]
	)
	assert [(f["fila"], f["proveedores"], f["base"], f["renta"], f["casillas"]) for f in lineas] == [
		("31", 2, 600, 60, "60, 106, 152"),
		("43", 1, 1000, 50, "82, 128, 176"),
		("Sin fila asignada", 1, 100, 10, ""),
		("Devoluciones de un mes anterior", 1, -80, -8, ""),
		("Canceladas en un mes posterior", 1, 40, 4, ""),
	]
	assert lineas[0]["concepto"] == "Servicios sin dependencia laboral"
	assert lineas[2]["concepto"] == "El contador decide dónde va"
	assert lineas[3]["concepto"] == (
		"No se resta: se pide por escrito con la declaración modificatoria (art. 212)"
	)
	assert lineas[4]["concepto"] == (
		"No está en las filas de arriba: si este mes ya se declaró, lo declarado ya no coincide"
	)


def test_filas_a_la_vista():
	filas = dict(t.filas_a_la_vista())
	assert len(filas) == 14
	assert filas["Fila 31 del F14, versión 17"] == (
		"Servicios sin dependencia laboral; casillas 60, 106, 152; Persona natural del país: Servicios, Transporte internacional; "
		"interpretación, la confirma el contador"
	)
	assert filas["Fila 74 del F14, versión 17"] == (
		"Financiamiento por instituciones financieras; casillas 248, 284, 318; No domiciliado: Financiamiento de una institución "
		"calificada por el Banco Central de Reserva; Paraíso fiscal: Financiamiento de una institución calificada por el Banco Central de "
		"Reserva"
	)
