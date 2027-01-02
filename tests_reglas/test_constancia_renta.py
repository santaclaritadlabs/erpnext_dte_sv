"""ESP-016: qué dice la constancia de retención de renta, sus estados y lo que sigue retenido después de una devolución."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import archivo, renta
from erpnext_dte_sv.reglas import constancia_renta as t

ESPANA = {renta.INTANGIBLES: (10, "convenio con España, art. 12")}
LINEA = {
	"concepto": "Pintura",
	"tipo_de_renta": "Servicios",
	"base": "1300.00",
	"tasa": "10.0",
	"renta": "130.00",
	"base_legal": "CT, art. 156",
}


def test_a_quien_se_retiene():
	assert t.persona("Company", domiciliado=1) == "Persona jurídica domiciliada"
	assert t.persona("Individual", domiciliado=1) == "Persona natural domiciliada"
	assert t.persona("Company", domiciliado=0) == "Persona jurídica no domiciliada"


@pytest.mark.parametrize(
	("tipo", "grupo", "tasas", "anticipo", "texto"),
	[
		(renta.SERVICIOS, renta.NATURAL, None, False, "CT, art. 156"),
		(renta.SERVICIOS, renta.NATURAL, None, True, "CT, art. 156, inciso 2"),
		(renta.INTANGIBLES, renta.EMPRESA, None, True, "CT, art. 156-A b)"),
		(renta.SERVICIOS, renta.PARAISO, None, True, "CT, art. 158-A"),
		(
			renta.INTANGIBLES,
			renta.NO_DOMICILIADO,
			ESPANA,
			False,
			"CT, art. 158; convenio con España, art. 12",
		),
		(renta.SERVICIOS, renta.NO_DOMICILIADO, ESPANA, False, "CT, art. 158"),
		(renta.SERVICIOS, renta.EMPRESA, None, True, "Agregada por el agente de retención"),
	],
)
def test_base_legal(tipo, grupo, tasas, anticipo, texto):
	assert t.base_legal(tipo, {"grupo": grupo, "tasas": tasas}, anticipo=anticipo) == texto


def test_concepto():
	assert t.concepto(["Pintura", "Limpieza", "Pintura"], "Servicios", anticipo=False) == "Pintura, Limpieza"
	assert (
		t.concepto(["Reparación de techo"], "Servicios", anticipo=True) == "Anticipo por reparación de techo"
	)
	assert t.concepto([], "Servicios", anticipo=True) == "Anticipo por servicios"
	assert (
		t.concepto(["a" * 80, "b" * 78, "c"], "Servicios", anticipo=False)
		== f"{'a' * 80}, {'b' * 78} y 1 más"
	)
	assert t.concepto(["a" * 200, "b", "c"], "Servicios", anticipo=False) == f"{'a' * 200} y 2 más"


def test_lo_que_dice():
	copia = {
		"numero": "RENTA-2027-00001",
		"domiciliado": True,
		"asume": False,
		"lineas": [LINEA, LINEA | {"tasa": 5, "renta": 65}],
	}
	m = t.modelo(copia)
	assert m["filas"] == [
		("Pintura", "Servicios", "$1,300.00", "10 %", "$130.00", "CT, art. 156"),
		("Pintura", "Servicios", "$1,300.00", "5 %", "$65.00", "CT, art. 156"),
	]
	assert (m["base"], m["renta"], m["numero"]) == ("$2,600.00", "$195.00", "RENTA-2027-00001")
	assert m["letras"] == "Ciento noventa y cinco 00/100 dólares de los Estados Unidos de América."
	assert m["caracter"] == "Anticipo del Impuesto sobre la Renta del sujeto de retención."
	assert m["asumida"] is None and m["plantilla"] == "constancia_renta.html"
	assert m["declaracion"] == (
		"El agente de retención hace constar que retuvo la cantidad indicada, y entrega esta constancia al sujeto de retención en "
		"cumplimiento del artículo 145 del Código Tributario."
	)
	m = t.modelo(copia | {"domiciliado": False, "asume": True})
	assert m["caracter"] == "Pago definitivo del Impuesto sobre la Renta."
	assert m["asumida"] == "La renta no se descontó del pago: la asumió el agente de retención."


def test_a_cual_reemplaza():
	texto = "Reemplaza a la constancia RENTA-2027-00002, del 08/01/2027, por "
	fecha = datetime.date(2027, 1, 8)
	assert t.sustituye("RENTA-2027-00002", fecha, t.DEVOLUCION) == texto + "devolución parcial de la compra."
	assert (
		t.sustituye("RENTA-2027-00002", fecha, t.DEVOLUCION_CANCELADA)
		== texto + "la cancelación de una devolución."
	)


def test_restar():
	montos = {"S": (D(300), D(30)), "L": (D(200), D(20))}
	assert t.restar(montos, {}) == montos
	assert t.restar(montos, {"S": (D(100), D(10)), "L": (D(200), D(20))}) == {"S": (D(200), D(20))}


def test_repartir_lo_revertido():
	propia, anticipos = {"S": (D(200), D(20))}, {"P1": {"S": (D(60), D(6))}, "P2": {"S": (D(40), D(4))}}
	assert t.repartir(propia, anticipos, {}) == {None: {}, "P1": {}, "P2": {}}
	# La mitad de la compra sale solo de su constancia
	mitad = t.repartir(propia, anticipos, {"S": (D(150), D(15))})
	assert mitad == {None: {"S": (D(150), D(15))}, "P1": {}, "P2": {}}
	# Casi toda: primero la de la compra y después los anticipos, en orden
	casi = t.repartir(propia, anticipos, {"S": (D(280), D(28))})
	assert casi == {None: {"S": (D(200), D(20))}, "P1": {"S": (D(60), D(6))}, "P2": {"S": (D(20), D(2))}}
	assert t.repartir({}, {}, {"S": (D(1), D(1))}) == {None: {}}


def test_cuando_se_detiene():
	assert t.por_entregar(con_firma=False, correo="a@b.c") == t.FALTA_FIRMA
	assert t.por_entregar(con_firma=True, correo=None) == t.POR_ENTREGAR
	assert t.por_entregar(con_firma=True, correo="a@b.c") is None


def test_acciones():
	for estado in (t.ESPERA_SELLO, t.POR_GENERAR, t.ANULADA):
		assert t.acciones(estado, puede_firmar=True) == []
	assert t.acciones(t.FALTA_FIRMA, puede_firmar=True) == ["imprimir", "adjuntar_firmada"]
	assert t.acciones(t.FALTA_FIRMA, puede_firmar=False) == ["imprimir"]
	assert t.acciones(t.REEMPLAZADA, puede_firmar=True) == ["imprimir"]
	for estado in (t.ENVIANDO, t.ENVIADA, t.ENTREGADA):
		assert t.acciones(estado, puede_firmar=True) == ["imprimir", "reenviar"]
	for estado in (t.POR_ENTREGAR, t.ERROR_AL_ENVIAR, t.IMPRESA):
		assert t.acciones(estado, puede_firmar=False) == ["imprimir", "reenviar"]
		assert t.acciones(estado, puede_firmar=True) == ["imprimir", "reenviar", "marcar_entregada"]
	assert t.acciones(t.POR_GENERAR, puede_firmar=False, fallo=True) == ["generar"]


def test_linea_de_estado():
	assert {e: t.linea_de_estado("R-1", e) for e in t.LINEAS} == {
		e: (f"Constancia R-1: {texto}", color)
		for e, texto, color in (
			(t.ESPERA_SELLO, "espera el sello de la factura de sujeto excluido", "blue"),
			(t.POR_GENERAR, "generando el PDF…", "blue"),
			(t.FALTA_FIRMA, "falta firmarla", "orange"),
			(t.POR_ENTREGAR, "falta entregarla, porque el proveedor no tiene correo", "orange"),
			(t.ENVIANDO, "enviando el correo…", "blue"),
			(t.ENVIADA, "enviada", "green"),
			(t.ENTREGADA, "entregada", "green"),
			(t.IMPRESA, "impresa, sin marcar como entregada", "orange"),
			(t.REEMPLAZADA, "reemplazada", "orange"),
			(t.ANULADA, "anulada", "gray"),
		)
	}


@pytest.mark.parametrize(
	("estado", "opciones", "texto"),
	[
		(t.POR_GENERAR, {"motivo": "Sin Chrome."}, "no se pudo generar el PDF. Sin Chrome."),
		(t.ERROR_AL_ENVIAR, {"motivo": "Rechazado."}, "no se envió. Rechazado."),
		(t.ERROR_AL_ENVIAR, {}, "no se envió."),
		(
			t.ERROR_AL_ENVIAR,
			{"motivo": "x", "tiene_cuenta": False},
			"no se envió, porque ERPNext no tiene una cuenta de correo de salida. Pídala al técnico.",
		),
		(
			t.ERROR_AL_ENVIAR,
			{"tiene_cuenta": False, "puede_crearla": True},
			'no se envió, porque ERPNext no tiene una cuenta de correo de salida. <a href="/app/email-account/new"><u>Agregar la cuenta</u></a>',
		),
	],
)
def test_linea_de_lo_que_fallo(estado, opciones, texto):
	assert t.linea_de_estado("R-1", estado, **opciones) == (f"Constancia R-1: {texto}", "red")


def test_archivo_firmado():
	assert t.extension_de_la_firmada(b"%PDF-1.7") == "pdf"
	assert t.extension_de_la_firmada(b"\xff\xd8\xff\xe0") == "jpg"
	assert t.extension_de_la_firmada(b"\x89PNG\r\n") == "png"
	assert t.extension_de_la_firmada(b"<html>%PDF") is None
	assert t.ERROR_ARCHIVO_FIRMADO == "Adjunte la constancia firmada y escaneada en PDF, JPG o PNG."


FIN = " El Código Tributario pide entregarla al retener (art. 145), y no hacerlo tiene multa (art. 244, literal j)."


@pytest.mark.parametrize(
	("estado", "motivo", "texto"),
	[
		(
			t.FALTA_FIRMA,
			None,
			"no tiene firma. Imprímala, fírmela y adjúntela escaneada con «Adjuntar firmada». Para que las siguientes salgan solas, cargue la "
			"imagen de la firma en el Emisor DTE.",
		),
		(
			t.POR_ENTREGAR,
			None,
			"no se puede enviar: el proveedor no tiene correo. Escriba uno con «Enviar por correo», o imprímala, entréguela y elija "
			"«Marcar como entregada».",
		),
		(
			t.ERROR_AL_ENVIAR,
			"x" * 400,
			f"no se pudo enviar: {'x' * 300}. Revise el correo y envíela de nuevo.",
		),
		(
			t.POR_GENERAR,
			"y" * 400,
			f"no se pudo generar: {'y' * 300}. El conector lo reintenta cada 5 minutos. Si no se resuelve, pida al técnico que revise el "
			"Chrome que genera los PDF.",
		),
	],
)
def test_aviso_sin_entregar(estado, motivo, texto):
	aviso = t.aviso_sin_entregar("RENTA-2027-00001", "Juan Pérez", estado, motivo)
	assert aviso == f"DTE-RENTA-09: La constancia RENTA-2027-00001 de Juan Pérez {texto}{FIN}"


def test_aviso_sin_motivo():
	assert "no se pudo enviar: . Revise" in t.aviso_sin_entregar("R", "J", t.ERROR_AL_ENVIAR)
	assert "no se pudo generar: . El" in t.aviso_sin_entregar("R", "J", t.POR_GENERAR)


def test_correos():
	assert t.correo("Aurora", "RENTA-2027-00001", D(1030)) == (
		"Constancia de retención de renta RENTA-2027-00001 de Aurora",
		"Aurora le envía la constancia de los $1,030.00 que le retuvo de Impuesto sobre la Renta. Guárdela: es el comprobante de esa retención.",
	)
	assert t.correo_de_anulacion("Aurora", "RENTA-2027-00001", "ACC-PINV-2027-00001") == (
		"Constancia de retención de renta RENTA-2027-00001 anulada",
		"Aurora le informa que la constancia de retención de renta RENTA-2027-00001 ya no vale, porque la operación que la originó "
		"(ACC-PINV-2027-00001) se anuló o se devolvió por completo. No la use en su declaración.",
	)


def test_aviso_de_recuperar_la_anulada():
	assert t.msg_recuperar("Juan Pérez", "RENTA-2027-00001") == (
		"DTE-RENTA-20: La constancia RENTA-2027-00001 quedó anulada. Juan Pérez puede tenerla en papel y no tiene correo registrado: "
		"avísale que ya no vale."
	)


def test_la_imagen_de_la_firma_es_privada():
	assert t.error_firma_publica(None) is None
	assert t.error_firma_publica("/private/files/firma.png") is None
	assert t.error_firma_publica("/files/firma.png") == (
		"La imagen de la firma es un archivo público: cualquiera que conozca su dirección la puede descargar. Quítela y súbala otra vez "
		"como archivo privado."
	)


def test_los_mensajes_del_archivo_dicen_de_que_es():
	assert archivo.de_quien("RENTA-2027-00001") == "La constancia RENTA-2027-00001"
	assert archivo.de_quien("7B1C2F0A") == "El DTE 7B1C2F0A"
	assert archivo.msg_arch_02("a.pdf", "RENTA-2027-00001").startswith(
		"DTE-ARCH-02: El archivo a.pdf de la constancia RENTA-2027-00001 no coincide"
	)
	assert archivo.msg_arch_03("a.pdf", "RENTA-2027-00001").startswith(
		"DTE-ARCH-03: El archivo a.pdf de la constancia RENTA-2027-00001 cambió"
	)


@pytest.mark.parametrize(
	("texto", "leido"),
	[
		("RENTA-2027-00012", ("RENTA-2027-00012", 2027, 12)),
		(" renta-2027-123456 ", ("RENTA-2027-123456", 2027, 123456)),
		("RENTA-2027-0012", None),
		("XRENTA-2027-00012", None),
		("RENTA-2027-00012-1", None),
		("", None),
		(None, None),
	],
)
def test_leer_el_numero(texto, leido):
	assert t.leer_numero(texto) == leido


def test_error_del_numero():
	assert t.error_del_numero(t.leer_numero("RENTA-2027-00001"), 2027) is None
	error = "DTE-RENTA-21: Escribe el número como está en la constancia que tiene el proveedor, por ejemplo RENTA-2027-00012."
	for texto in ("12", "RENTA-2026-00012", "RENTA-2027-00000"):
		assert t.error_del_numero(t.leer_numero(texto), 2027) == error


def test_error_de_la_ultima_constancia():
	error = "La última constancia de renta debe ser RENTA-2027-00012 o una posterior del mismo año."
	for texto, esperado in (
		("RENTA-2027-00012", None),
		("RENTA-2027-00013", None),
		("RENTA-2027-00011", error),
		("RENTA-2026-00013", error),
		("13", error),
	):
		assert t.error_ultima_constancia(t.leer_numero(texto), 2027, 12) == esperado


def test_mensajes_de_la_que_ya_tenia():
	assert t.msg_ya_registrada("RENTA-2027-00012", "PINV-1") == (
		"DTE-RENTA-21: La constancia RENTA-2027-00012 ya está registrada en PINV-1."
	)
	assert t.msg_de_otro_proveedor("RENTA-2027-00012", "Juan") == (
		"DTE-RENTA-21: La constancia RENTA-2027-00012 es de Juan."
	)
	assert t.msg_constancia_detenida() == (
		"DTE-RENTA-22: La numeración está detenida y el número de una constancia nueva se puede repetir. Deja el documento en borrador "
		"hasta que un técnico la reanude. Si el proveedor ya tiene su constancia, escribe su número."
	)
	assert t.msg_anulada_ya_entregada("RENTA-2027-00012", "Juan") == (
		"DTE-RENTA-20: La constancia RENTA-2027-00012 quedó anulada. Si vas a registrar otra vez la operación, escribe ese mismo número. "
		"Si la operación ya no vale, avísale a Juan, que la tiene."
	)


def test_sin_pdf_no_hay_nada_que_entregar():
	assert t.acciones(t.ENTREGADA, puede_firmar=True, con_pdf=False) == []


@pytest.mark.parametrize(
	("numero", "tras_restaurar", "administra", "error"),
	[
		(12, True, False, None),
		(13, True, True, None),
		(
			13,
			True,
			False,
			"DTE-RENTA-21: La constancia RENTA-2027-00013 es posterior a la última que conoce ERPNext. La registra un administrador DTE.",
		),
		(
			12,
			False,
			True,
			"DTE-RENTA-21: El número de una constancia anterior se escribe solo al registrar otra vez una operación que se perdió al "
			"restaurar un respaldo. Borra el número: el conector emite la constancia.",
		),
	],
)
def test_cuando_se_acepta_el_numero(numero, tras_restaurar, administra, error):
	leido = t.leer_numero(t.numero_de(2027, numero))
	assert t.error_de_la_entregada(leido, 12, tras_restaurar=tras_restaurar, administra=administra) == error
