"""Reglas de la invalidación (ESP-009): plazos, condiciones, reemplazo, evento, respuesta del MH y acciones."""

import copy
import datetime

import pytest

from erpnext_dte_sv.reglas import acciones, estados
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import respuesta as resp
from tests_reglas.test_fe import doc, l

dt, d = datetime.datetime, datetime.date
CODIGO = "0B3D2C1A-0000-4000-8000-0000000000AB"
FV = "Sales Invoice"
REEMPLAZO = "1B3D2C1A-0000-4000-8000-0000000000AB"
AHORA = dt(2026, 12, 20, 10, 0)


def dte_firmado(**receptor):
	documento = rd._a_json(doc([l(113)]))
	documento["identificacion"].update({"tipoDte": "01", "numeroControl": "DTE-01-M001P001-000000000000123"})
	documento["receptor"].update(receptor)
	return documento


def solicitud(motivo=ri.ERROR, reemplazo=REEMPLAZO):
	return {
		"tipo": motivo,
		"descripcion": "Precio equivocado",
		"reemplazo": reemplazo,
		"realiza": ("Ana Pérez", "13", "012345678"),
		"solicita": ("María López", "36", "06140101001234"),
	}


def evento(motivo=ri.ERROR, reemplazo=REEMPLAZO, **receptor):
	return rei.evento(CODIGO, AHORA, dte_firmado(**receptor), "SELLO" * 8, solicitud(motivo, reemplazo))


def archivo_del_evento(motivo=ri.ERROR, sello="SELLOEVENTO"):
	return rei.archivo(evento(motivo, REEMPLAZO if motivo != ri.RESCINDIR else None), "a.b.c", sello)


# --- Plazos ---


@pytest.mark.parametrize(
	"fecha,meses,esperado",
	[
		(d(2026, 1, 9), 3, d(2026, 4, 9)),  # MF VII
		(d(2025, 11, 30), 3, d(2026, 2, 28)),  # MF VII
		(d(2026, 8, 31), 3, d(2026, 11, 30)),
		(d(2026, 11, 15), 3, d(2027, 2, 15)),  # cambio de año
		(d(2028, 2, 29), 24, d(2030, 2, 28)),
		(d(2027, 1, 15), 24, d(2029, 1, 15)),
		(d(2026, 12, 31), 2, d(2027, 2, 28)),
	],
)
def test_mas_meses(fecha, meses, esperado):
	assert ri.mas_meses(fecha, meses) == esperado


def test_plazos_de_la_factura():
	# Emitida en contingencia el 10/10 y sellada el 12/10: «Invalidar hasta» es el plazo de la fecha del evento.
	evento_hasta, transmitir, invalidar = ri.plazos("01", d(2026, 10, 10), dt(2026, 10, 12, 9, 15), "62010")
	assert evento_hasta == d(2027, 1, 10)
	assert transmitir == dt(2027, 1, 12, 23, 59, 59)
	assert invalidar == dt(2027, 1, 10, 23, 59, 59)
	# Sello del 11/11/2025 a las 07:30: transmitir hasta el 11/02/2026 a las 23:59:59 (MF VII).
	assert ri.plazos("01", d(2025, 11, 11), dt(2025, 11, 11, 7, 30), "62010")[1] == dt(
		2026, 2, 11, 23, 59, 59
	)


def test_plazos_de_medicamentos():
	evento_hasta, transmitir, invalidar = ri.plazos("01", d(2027, 1, 15), dt(2027, 1, 15, 8), "47721")
	assert transmitir == dt(2029, 1, 15, 23, 59, 59)
	# Se puede pedir después de los tres meses de la fecha del evento: la fecha real va firmada y el MH decide.
	assert (evento_hasta, invalidar) == (d(2027, 4, 15), dt(2029, 1, 15, 23, 59, 59))
	assert set(ri.MEDICAMENTOS) == {"21001", "21008", "46482", "46484", "46491", "47721"}


def test_momento_del_evento():
	emision, despues = dt(2026, 12, 20, 9, 30), dt(2026, 12, 22, 8, 0)
	assert ri.momento_del_evento("01", emision, despues) == despues
	assert ri.momento_del_evento("03", emision, despues) == emision
	assert ri.momento_del_evento("03", emision, dt(2026, 12, 20, 11, 0)) == dt(2026, 12, 20, 11, 0)


def test_motivos_y_ayuda_de_cada_tipo():
	assert ri.REGLAS["01"]["motivos"] == (ri.ERROR, ri.RESCINDIR, ri.OTRO)
	assert ri.REGLAS["03"]["motivos"] == (ri.ERROR, ri.RESCINDIR)
	assert (
		set(ri.AYUDA_DE_MOTIVOS)
		== set(ri.TIPOS)
		== {"01", "03", "04", "05", "06", "07", "08", "11", "14", "15", "18"}
	)
	assert ri.REGLAS["15"] == {"motivos": (ri.ERROR, ri.RESCINDIR), "con_reemplazo": (ri.ERROR,)}
	assert ri.REGLAS["04"] == {
		"motivos": (ri.ERROR, ri.RESCINDIR),
		"con_reemplazo": (ri.ERROR,),
		"en_el_cuadro": (ri.RESCINDIR,),
	}
	assert (ri.motivos_del_cuadro("04"), ri.con_reemplazo_en_el_cuadro("04")) == ((ri.RESCINDIR,), [])
	assert (ri.motivos_del_cuadro("03"), ri.con_reemplazo_en_el_cuadro("03")) == (
		(ri.ERROR, ri.RESCINDIR),
		[ri.ERROR],
	)
	assert ri.REGLAS["11"] == ri.REGLAS["01"] and ri.AYUDA_DE_MOTIVOS["11"] == ri.AYUDA_DE_MOTIVOS["01"]
	assert ri.REGLAS["05"]["motivos"] == (ri.ERROR, ri.RESCINDIR)
	assert ri.REGLAS["06"]["motivos"] == (ri.ERROR, ri.RESCINDIR)
	assert ri.REGLAS["07"]["motivos"] == (ri.ERROR, ri.RESCINDIR)
	assert ri.REGLAS["14"]["motivos"] == (ri.ERROR, ri.RESCINDIR, ri.OTRO)
	assert ri.REGLAS["18"]["motivos"] == (ri.ERROR,)
	tipos = ("01", "03", "05", "06", "07", "14", "18")
	assert [ri.lleva_reemplazo(t, ri.ERROR) for t in tipos] == [True, True, False, True, True, True, False]
	assert ri.lleva_reemplazo("01", ri.OTRO) and not ri.lleva_reemplazo("01", ri.RESCINDIR)
	assert ri.error_solicitud("03", ri.OTRO, "x", []) == "Elige el motivo de la invalidación."


def test_evento_de_un_credito_fiscal_lleva_el_nit_como_documento():
	from tests_reglas.test_ccf import documento_ccf

	evento = rei.evento(CODIGO, AHORA, rd._a_json(documento_ccf()), "SELLO" * 8, solicitud())
	assert (evento["documento"]["tipoDocumento"], evento["documento"]["numDocumento"]) == (
		"36",
		"06140101901013",
	)
	assert ri.solicitante_propuesto({"nombre": "Sol", "nit": "06140101901013"}) == (
		"Sol",
		"36",
		"06140101901013",
	)


# --- Cuándo se puede invalidar ---


def condiciones(**kw):
	return {
		"es_admin": True,
		"puede_cancelar": True,
		"tipo": "01",
		"estado": estados.PROCESADO,
		"en_curso": None,
		"invalidar_hasta": AHORA,
		"ahora": AHORA,
		"devolucion": None,
		"otra_liquidacion": None,
		"sitio_ok": True,
		**kw,
	}


@pytest.mark.parametrize(
	"cambio,contiene",
	[
		({}, None),
		({"estado": estados.CONTINGENCIA, "invalidar_hasta": None}, None),
		({"es_admin": False}, "Administrador DTE"),
		({"puede_cancelar": False}, "Accounts Manager"),
		({"tipo": "09"}, "todavía no invalida"),
		(
			{"tipo": "04", "puede_cancelar": False},
			"notas de entrega y transferencias de material (rol Stock Manager)",
		),
		({"tipo": "04", "devolucion": "DN-2"}, "Esta entrega tiene la devolución DN-2: primero cancélala."),
		(
			{"tipo": "04", "devolucion": "DN-2", "de_correccion": True},
			"Esta entrega ya se corrigió con «Corregir NRE», que creó la devolución DN-2. Cancela esa devolución solo si vas a "
			"invalidar la nota de remisión.",
		),
		({"estado": estados.RECHAZADO}, "no tiene sello"),
		({"estado": estados.INVALIDADO}, "ya está invalidado"),
		({"en_curso": "X"}, "en curso"),
		({"ahora": AHORA + datetime.timedelta(seconds=1)}, "DTE-INV-03"),
		({"devolucion": "SINV-RET-1"}, "SINV-RET-1"),
		({"sitio_ok": False}, "no está autorizado"),
	],
)
def test_por_que_no(cambio, contiene):
	error = ri.por_que_no(condiciones(**cambio))
	assert error is None if contiene is None else contiene in error


def test_error_solicitud():
	bien = [("Quién la solicita", "María", "13", "012345678")]
	assert ri.error_solicitud("01", ri.OTRO, " Cambio de precio ", bien) is None
	assert ri.error_solicitud("01", 9, "x", bien) == "Elige el motivo de la invalidación."
	assert "descripción" in ri.error_solicitud("01", ri.ERROR, "  ", bien)
	assert "200" in ri.error_solicitud("01", ri.ERROR, "x" * 201, bien)
	assert ri.error_solicitud("01", ri.ERROR, "x" * 200, bien) is None
	assert ri.error_solicitud("01", ri.ERROR, "x", [("Quién", "", "13", "1")]).startswith("Quién:")
	assert "100" in ri.error_solicitud("01", ri.ERROR, "x", [("Quién", "n" * 101, "13", "012345678")])
	assert ri.error_solicitud("01", ri.ERROR, "x", [("Quién", "Ana", "13", "01234567-8")]).startswith(
		"Quién: "
	)
	assert "descripción" in ri.error_solicitud("01", ri.ERROR, None, bien)
	assert ri.error_solicitud("01", ri.ERROR, "x", [("Quién", "n" * 100, "13", "012345678")]) is None
	for nombre, tipo in (("", "13"), (None, "13"), ("Ana", None)):
		assert (
			ri.error_persona("Quién", nombre, tipo, "012345678")
			== "Quién: escribe el nombre y el tipo de documento."
		)


def test_error_responsables():
	fila = ("ana@x.com", "Ana", "13", "012345678")
	assert ri.error_responsables([fila, ("b@x.com", "B", "13", "012345678")]) is None
	assert "dos veces" in ri.error_responsables([fila, fila])
	assert (
		ri.error_responsables([fila, ("otra@x.com", "Ana", "13", "012345678")]) is None
	)  # mismo nombre, otro usuario
	assert ri.error_responsables([("c@x.com", "C", "13", "1-2")]).startswith("Responsable c@x.com:")


def test_solicitante_propuesto():
	assert ri.solicitante_propuesto(
		{"nombre": "Distribuidora", "tipoDocumento": "36", "numDocumento": "0614"}
	) == (
		"Distribuidora",
		"36",
		"0614",
	)
	assert ri.solicitante_propuesto({"nombre": "Cliente", "numDocumento": None}) == ("", "13", "")
	assert ri.solicitante_propuesto(None) == ("", "13", "")
	assert ri.solicitante_propuesto({"tipoDocumento": "36", "numDocumento": "0614"}) == ("", "36", "0614")


# --- La factura de reemplazo ---


def reemplazo(**kw):
	return {
		"nombre": "SINV-2",
		"misma_empresa": True,
		"docstatus": 1,
		"mismo_ambiente": True,
		"estado": estados.PROCESADO,
		"es_la_misma": False,
		"reemplaza_a": None,
		"invalidacion_propia": False,
		"devolucion": False,
		"mismo_tipo": True,
		"corregible": False,
		**kw,
	}


@pytest.mark.parametrize(
	"cambio,razon",
	[
		({}, None),
		({"estado": estados.TRANSMITIENDO}, None),
		({"estado": estados.CONTINGENCIA}, None),
		({"estado": estados.RECHAZADO, "corregible": True}, None),
		({"estado": estados.RECHAZADO}, "no se puede usar"),
		({"estado": estados.PENDIENTE}, "todavía no tiene DTE"),
		({"estado": None}, "todavía no tiene DTE"),
		({"misma_empresa": False}, "otra empresa"),
		({"docstatus": 2}, "no está validada"),
		({"es_la_misma": True}, "misma factura"),
		({"devolucion": True}, "devolución"),
		({"mismo_tipo": False}, "otro tipo"),
		({"mismo_ambiente": False}, "otro ambiente"),
		({"reemplaza_a": "SINV-0"}, "ya reemplaza a la factura SINV-0"),
		({"invalidacion_propia": True}, "su propia invalidación"),
		({"estado": estados.INVALIDADO}, "no se puede usar"),
	],
)
def test_error_reemplazo_elegido(cambio, razon):
	error = ri.error_reemplazo_elegido(reemplazo(**cambio))
	assert error is None if razon is None else (error.startswith("DTE-INV-02: ") and razon in error)


def test_un_credito_fiscal_con_nota_o_fuera_de_plazo():
	c = condiciones(tipo="03", devolucion="SINV-2")
	assert ri.por_que_no(c) == (
		"DTE-INV-01: Este crédito fiscal tiene la nota SINV-2: primero invalida esa nota, o cancélala si no tiene sello del MH."
	)
	vencido = condiciones(invalidar_hasta=dt(2026, 12, 10, 9, 0), ahora=dt(2026, 12, 20, 9, 0))
	assert ri.por_que_no(vencido) == "DTE-INV-03: El plazo para invalidar este DTE venció el 10/12/2026."
	assert ri.por_que_no({**vencido, "ajuste": (["05", "06"], d(2027, 3, 10))}) == (
		"DTE-INV-03: El plazo para invalidar este DTE venció el 10/12/2026. Todavía puedes ajustarlo con una nota de "
		"crédito electrónica o una nota de débito electrónica, hasta el 10/03/2027."
	)
	assert ri.por_que_no({**vencido, "ajuste": (["18"], d(2027, 3, 10))}).endswith(
		"Todavía puedes ajustarlo con un evento de retorno, hasta el 10/03/2027."
	)


def test_documento_con_dos_dte():
	hasta = datetime.datetime(2027, 2, 12, 23, 59)
	assert ri.por_que_no(condiciones(otro_vencido=("07", "DTE-07-1", hasta))) == (
		"DTE-INV-03: El plazo para invalidar el CRE DTE-07-1 venció el 12/02/2027. Para devolver la compra, usa la devolución: "
		"Evento de Retorno sobre la FSEE y nota de crédito sobre el CRE."
	)
	assert ri.error_otro_vencido("05", "DTE-05-1", hasta) == (
		"DTE-INV-03: El plazo para invalidar la NCE DTE-05-1 venció el 12/02/2027. Sin invalidar ese DTE, la devolución no se "
		"puede cancelar: consulta con tu contador."
	)
	assert ri.aviso_otro_vigente("14", "07", "DTE-07-1", hasta) == (
		"Esta compra tiene otro DTE vigente: CRE DTE-07-1. Para cancelar la compra, invalida también ese DTE a más tardar el "
		"12/02/2027."
	)
	assert ri.aviso_otro_vigente("05", "18", "ABC", None) == (
		"Esta devolución tiene otro DTE vigente: ER ABC. Para cancelar la devolución, invalida también ese DTE."
	)
	solo_uno = condiciones(primero_invalidado=True, invalidar_hasta=hasta, ahora=dt(2027, 2, 13, 9, 0))
	assert ri.por_que_no({**solo_uno, "tipo": "07"}) == (
		"DTE-INV-03: El plazo para invalidar este DTE venció el 12/02/2027 y la factura de sujeto excluido de esta compra ya está "
		"invalidada: la compra no se puede cancelar ni devolver. Consulta con tu contador."
	)
	assert ri.por_que_no({**solo_uno, "tipo": "05"}) == (
		"DTE-INV-03: El plazo para invalidar este DTE venció el 12/02/2027 y el Evento de Retorno de esta devolución ya está "
		"invalidado: la devolución no se puede cancelar. Consulta con tu contador."
	)
	assert ri.confirmacion("14", "NUM", "PINV-1", "Purchase Invoice", con_otro=True) == (
		"Se enviará al MH la invalidación del DTE NUM. Con el sello del MH, este DTE pierde su validez y la factura PINV-1 se "
		"cancela en ERPNext cuando se invalide también su otro DTE. Una invalidación sellada no se puede deshacer."
	)
	assert ri.REEMPLAZO_SIN_ESE_DTE == "la factura de reemplazo no dio un DTE del mismo tipo"


def test_la_confirmacion_nombra_la_nota():
	assert "la nota SINV-2 se cancela en ERPNext" in ri.confirmacion("05", "NUM", "SINV-2", FV)
	assert "la devolución SINV-2 se cancela en ERPNext" in ri.confirmacion("18", "COD", "SINV-2", FV)
	assert "la factura SINV-1 se cancela en ERPNext" in ri.confirmacion("03", "NUM", "SINV-1", FV)


def test_una_liquidacion_se_invalida_antes_de_emitir_la_correcta():
	assert ri.REGLAS["08"] == {"motivos": (ri.ERROR, ri.RESCINDIR), "con_reemplazo": ()}
	assert ri.AYUDA_DE_MOTIVOS["08"] == (
		"1: un dato del comprobante está mal, por ejemplo la dirección del mandante; invalídalo primero y después emite el correcto "
		"en la copia que abre el conector. 2: la liquidación no correspondía; no hay comprobante que la reemplace. En los dos casos "
		"sus documentos quedan libres para otra liquidación."
	)
	assert "la liquidación LIQ-1 se cancela en ERPNext" in ri.confirmacion(
		"08", "DTE-08-1", "LIQ-1", conf.LIQUIDACION_A_MANDANTE
	)
	assert ri.lleva_copia("08", ri.ERROR)
	assert not ri.lleva_copia("08", ri.RESCINDIR)
	assert not ri.lleva_copia("01", ri.ERROR)


def test_primero_la_liquidacion_que_resta():
	assert ri.por_que_no(condiciones(tipo="08", otra_liquidacion="LIQ-2")) == (
		"DTE-INV-01: La liquidación LIQ-2 ya informa como invalidado un documento de esta: primero invalida esa liquidación, o "
		"cancélala si no tiene sello del MH."
	)


def test_que_hacer_con_el_borrador():
	assert ri.msg_borrador("08", "LIQ-2") == (
		"Se creó el borrador LIQ-2. Cuando el MH selle la invalidación, ábrelo, pulsa «Traer documentos», corrige lo que estaba mal "
		"y valídalo."
	)
	assert ri.msg_borrador("01", "SINV-2") == (
		"Se creó el borrador SINV-2. Corrígelo y valídalo: la invalidación sale cuando el MH lo selle."
	)


def test_error_reemplazo():
	assert ri.error_reemplazo("01", ri.ERROR, None).startswith("DTE-INV-02: ")
	assert ri.error_reemplazo("01", ri.OTRO, "SINV-2") is None
	assert ri.error_reemplazo("01", ri.RESCINDIR, None) is None
	assert (
		ri.error_reemplazo("05", ri.ERROR, None) is None
	)  # primero se invalida; la nota correcta va después


@pytest.mark.parametrize(
	"docstatus,estado,en_lote,corregir_hasta,esperado",
	[
		(0, None, False, None, ri.ESPERA_REEMPLAZO),
		(None, None, False, None, ri.DESCARTAR),  # el borrador se borró
		(2, None, False, None, ri.DESCARTAR),  # se canceló sin DTE
		(1, estados.PENDIENTE, False, None, ri.ESPERA_SELLO_REEMPLAZO),
		(1, estados.TRANSMITIENDO, False, None, ri.ESPERA_SELLO_REEMPLAZO),
		(1, estados.CONTINGENCIA, True, None, ri.ESPERA_SELLO_REEMPLAZO),
		(1, estados.PROCESADO, False, None, None),
		(2, estados.RECHAZADO, False, AHORA, ri.ESPERA_SELLO_REEMPLAZO),  # se está corrigiendo
		(2, estados.RECHAZADO, False, AHORA - datetime.timedelta(seconds=1), ri.DESCARTAR),
		(1, estados.RECHAZADO, True, None, ri.DESCARTAR),  # rechazado en su lote
		(1, estados.RECHAZADO, True, AHORA, ri.DESCARTAR),  # en su lote no se corrige con el mismo código
		(2, estados.DESCARTADO, False, None, ri.DESCARTAR),
	],
)
def test_espera_del_reemplazo(docstatus, estado, en_lote, corregir_hasta, esperado):
	r = {
		"docstatus": docstatus,
		"estado": estado,
		"en_lote": en_lote,
		"corregir_hasta": corregir_hasta,
		"ahora": AHORA,
	}
	assert ri.espera_del_reemplazo(r) == esperado


# --- El evento ---


def test_evento_con_reemplazo_pasa_el_esquema():
	e = evento(tipoDocumento="13", numDocumento="012345678")
	assert rei.problemas(e) == []
	assert e["identificacion"] == {
		"version": 3,
		"ambiente": "00",
		"codigoGeneracion": CODIGO,
		"fecEmi": "2026-12-20",
		"horEmi": "10:00:00",
		"fusion": None,
	}
	assert e["documento"]["codigoGeneracionR"] == REEMPLAZO
	assert e["documento"]["numeroControl"] == "DTE-01-M001P001-000000000000123"
	assert e["documento"]["numDocumento"] == "012345678"
	assert e["emisor"]["codEstableMH"] == "M001"
	assert e["motivo"] == {
		"tipoAnulacion": 1,
		"motivoAnulacion": "Precio equivocado",
		"nombreResponsable": "Ana Pérez",
		"tipDocResponsable": "13",
		"numDocResponsable": "012345678",
		"nombreSolicita": "María López",
		"tipDocSolicita": "36",
		"numDocSolicita": "06140101001234",
	}


def test_motivo_2_va_sin_reemplazo():
	e = evento(ri.RESCINDIR, REEMPLAZO)
	assert e["documento"]["codigoGeneracionR"] is None
	assert rei.problemas(e) == []


def test_motivo_1_o_3_sin_reemplazo_no_pasa():
	# El validador del MH lo rechaza con 096 (PMH-34) aunque el esquema publicado no lo exige.
	for motivo in (ri.ERROR, ri.OTRO):
		assert (
			"documento.codigoGeneracionR",
			"obligatorio con el motivo 1 o 3 (Anexo V, campo 48)",
		) in rei.problemas(evento(motivo, None))


def test_el_evento_no_cambia_el_dte():
	firmado = dte_firmado()
	copia = copy.deepcopy(firmado)
	rei.evento(CODIGO, AHORA, firmado, "S", solicitud())
	assert firmado == copia


def test_cuerpo_y_archivos():
	assert rei.cuerpo("00", 2, "a.b.c") == {
		"ambiente": "00",
		"idEnvio": 2,
		"version": 3,
		"documento": "a.b.c",
	}
	assert (rei.jws("C", 1), rei.jws("C", 2), rei.jws("C", 0)) == ("C.jws", "C-2.jws", "C.jws")
	a = rei.archivo({"x": 1}, "a.b.c", None)
	assert a == {"x": 1, "firmaElectronica": "a.b.c", "selloRecibido": None}


# --- Respuesta del MH ---


@pytest.mark.parametrize(
	"http,r,token,sin_respuesta,salida",
	[
		(200, {"estado": "PROCESADO", "selloRecibido": "S", "codigoMsg": "001"}, False, False, rei.PROCESADO),
		(400, {"estado": "RECHAZADO", "codigoMsg": "004"}, False, True, rei.YA_LO_TENIA),
		(400, {"estado": "RECHAZADO", "codigoMsg": "004"}, False, False, rei.RECHAZADO),
		(400, {"estado": "RECHAZADO", "codigoMsg": "015"}, False, False, rei.YA_INVALIDADO),
		(400, {"estado": "RECHAZADO", "codigoMsg": "018"}, False, False, rei.RECHAZADO),
		(None, None, False, False, rei.SIN_RESPUESTA),
		(500, "<html>", False, True, rei.SIN_RESPUESTA),
		(200, {"estado": "PROCESADO"}, False, False, rei.SIN_RESPUESTA),  # sin sello no es sello
		(401, None, True, False, resp.TOKEN),
		(
			400,
			{"estado": "RECHAZADO", "codigoMsg": "004", "codigoGeneracion": "D-1"},
			False,
			True,
			rei.YA_LO_TENIA,
		),
		(
			400,
			{"estado": "RECHAZADO", "codigoMsg": "004", "codigoGeneracion": "X"},
			False,
			True,
			rei.SIN_RESPUESTA,
		),
	],
)
def test_clasificar(http, r, token, sin_respuesta, salida):
	assert rei.clasificar(["E-1", "D-1"], (http, r, token), hubo_sin_respuesta=sin_respuesta) == salida


# --- Cuando ERPNext no deja cancelar ---


def test_pasos_segun_el_mensaje_de_erpnext():
	assert "cierre de caja" in ri.pasos(
		"To cancel this Sales Invoice you need to cancel the POS Closing Entry X", FV
	)
	assert "pago" in ri.pasos("Cannot cancel because submitted Payment Entry PE-1 exists", FV)
	assert ri.pasos("algo raro", FV) is None
	assert "cancela la factura" not in ri.pasos("Payment Entry PE-1", FV)
	assert "cancela la factura" in ri.pasos("Payment Entry PE-1", FV, despues_del_sello=True)
	# El mismo caso con el mensaje traducido por ERPNext al español.
	assert "cierre de caja" in ri.pasos(
		"Para cancelar esta factura de venta debe cancelar el cierre de TPV X.", FV
	)
	assert "pedido" in ri.pasos("Orden de venta (OV) SO-1 el estado es Cerrado.", FV)
	assert "pedido" in ri.pasos("Sales Order SO-1 status is On Hold.", FV)
	assert ri.por_que_no_cancela("algo raro", FV).startswith(
		"Para invalidar este DTE, primero resuelve lo que dice ERPNext"
	)


# --- Acciones ---


@pytest.mark.parametrize(
	"estado,kw,esperado",
	[
		(estados.RECHAZADO, {}, [acciones.CORREGIR_INVALIDACION, acciones.DESCARTAR_INVALIDACION]),
		(estados.PENDIENTE, {}, [acciones.DESCARTAR_INVALIDACION]),
		(estados.TRANSMITIENDO, {}, []),
		(estados.DESCARTADO, {}, []),
		(estados.PROCESADO, {}, [acciones.IMPRIMIR_INVALIDACION, acciones.REENVIAR_INVALIDACION]),
		(estados.PROCESADO, {"en_la_factura": True}, []),
		(estados.PROCESADO, {"en_la_factura": True, "con_correo": False}, [acciones.IMPRIMIR_INVALIDACION]),
		(estados.RECHAZADO, {"en_la_factura": True}, []),
		(estados.PROCESADO, {"con_pdf": False}, []),
		(estados.PROCESADO, {"en_la_factura": True, "con_correo": False, "con_pdf": False}, []),
	],
)
def test_acciones_de_la_invalidacion(estado, kw, esperado):
	c = {"puede_cancelar": True, **kw}
	assert acciones.de_la_invalidacion(estado, {"es_administrador": True, **c}) == esperado
	assert acciones.de_la_invalidacion(estado, {"es_administrador": False, **c}) == []


def test_sin_rol_no_hay_acciones():
	assert acciones.de_la_invalidacion(estados.RECHAZADO, {}) == []


def test_sin_permiso_de_cancelar_no_corrige_ni_descarta():
	admin = {"es_administrador": True}
	assert acciones.de_la_invalidacion(estados.RECHAZADO, admin) == []
	assert acciones.de_la_invalidacion(estados.PENDIENTE, admin) == []
	assert acciones.de_la_invalidacion(estados.PROCESADO, admin) == [
		acciones.IMPRIMIR_INVALIDACION,
		acciones.REENVIAR_INVALIDACION,
	]


def test_con_el_plazo_vencido_no_se_corrige():
	c = {"es_administrador": True, "puede_cancelar": True, "en_plazo": False}
	assert acciones.de_la_invalidacion(estados.RECHAZADO, c) == [acciones.DESCARTAR_INVALIDACION]


# --- El trabajo de envío y la revisión ---


@pytest.mark.parametrize(
	"estado,motivo,en_plazo,esperado",
	[
		(estados.PENDIENTE, None, True, ri.ENVIAR),
		(estados.PENDIENTE, ri.ESPERA_MH, True, ri.ESPERAR),
		(estados.PENDIENTE, ri.DESCARTAR, True, ri.DESCARTAR),
		(estados.PENDIENTE, ri.DESCARTAR, False, ri.DESCARTAR),
		(estados.TRANSMITIENDO, None, True, ri.REENVIAR),
		(estados.TRANSMITIENDO, ri.DESCARTAR, True, ri.REENVIAR),  # el MH puede tenerlo: no se descarta
		(estados.TRANSMITIENDO, ri.ESPERA_REEMPLAZO, True, ri.REENVIAR),
		(estados.TRANSMITIENDO, ri.ESPERA_MH, True, ri.ESPERAR),
		(estados.TRANSMITIENDO, ri.ESPERA_SELLO_DTE, True, ri.ESPERAR),
		(estados.TRANSMITIENDO, None, False, ri.ESPERAR),
	],
)
def test_que_hacer(estado, motivo, en_plazo, esperado):
	assert ri.que_hacer(estado, motivo, en_plazo=en_plazo) == esperado


def test_toca_revisar():
	minuto = datetime.timedelta(minutes=1)
	assert ri.toca_revisar(estados.PENDIENTE, None, en_plazo=False)
	assert ri.toca_revisar(estados.TRANSMITIENDO, 2 * minuto, en_plazo=True)
	assert not ri.toca_revisar(estados.TRANSMITIENDO, minuto, en_plazo=True)
	assert not ri.toca_revisar(estados.TRANSMITIENDO, None, en_plazo=True)
	assert not ri.toca_revisar(estados.TRANSMITIENDO, 10 * minuto, en_plazo=False)


def test_cobrado():
	assert ri.cobrado(113, 13, con_pago_propio=False) == 100
	assert ri.cobrado(113, 113, con_pago_propio=False) == 0
	assert ri.cobrado(113, 120, con_pago_propio=False) == 0
	assert ri.cobrado(113, 0, con_pago_propio=True) == 0


def test_rechazo_de_medicamentos():
	assert rei.rechazo_de_medicamentos("018", "47721", d(2028, 1, 15), d(2027, 4, 15))
	assert not rei.rechazo_de_medicamentos(18, "47721", d(2028, 1, 15), d(2027, 4, 15))
	assert not rei.rechazo_de_medicamentos("018", "62010", d(2028, 1, 15), d(2027, 4, 15))
	assert not rei.rechazo_de_medicamentos("018", "47721", d(2027, 4, 15), d(2027, 4, 15))
	assert not rei.rechazo_de_medicamentos("027", "47721", d(2028, 1, 15), d(2027, 4, 15))


def test_situacion_con_el_reemplazo_en_borrador():
	assert ri.situacion(estados.PENDIENTE, ri.ESPERA_REEMPLAZO, reemplazo="ACC-SINV-1") == (
		"Invalidación pendiente: falta validar la factura de reemplazo ACC-SINV-1."
	)
	assert ri.situacion(estados.PENDIENTE, ri.ESPERA_MH, reemplazo="ACC-SINV-1").startswith(
		"Invalidación en espera"
	)


def test_el_dte_invalidado_no_tiene_acciones():
	assert acciones.del_dte(estados.INVALIDADO, es_administrador=True) == []


def test_texto_de_plazos():
	assert ri.texto_de_plazos("01") == (
		"motivos 1, 2, 3; fecha del evento hasta 3 meses después de la emisión; transmisión hasta 3 meses después del sello, "
		"a las 23:59:59; 24 meses si la actividad del emisor en el DTE es 21001, 21008, 46482, 46484, 46491, 47721"
	)
	assert ri.texto_de_plazos("03") == (
		"motivos 1, 2; fecha del evento: la de emisión del DTE; transmisión hasta el día hábil número 10 del mes siguiente al "
		"del sello, a las 23:59:59"
	)


DESCARTADA = {
	"factura": "A",
	"estado": estados.PROCESADO,
	"reemplazo": "B",
	"reemplazo_validado": True,
	"estado_reemplazo": estados.PROCESADO,
	"en_cierre": True,
	"caja_abierta": False,
	"vencida": False,
}


def test_descartada_con_el_reemplazo_dentro_del_cierre():
	quedan = (
		"Quedan dos DTE por la misma venta: A, que ningún cierre de caja tomó, y B, que está en el cierre. "
	)
	assert ri.que_hacer_si_se_descarta(DESCARTADA) == quedan + (
		"Pide de nuevo la invalidación de A y elige B como reemplazo. Si no se puede, invalida B con el motivo 1 y A como "
		"reemplazo; el conector rehace el cierre con A."
	)
	assert ri.que_hacer_si_se_descarta({**DESCARTADA, "vencida": True}) == quedan + (
		"Como A ya no se puede invalidar, invalida B con el motivo 1 y A como reemplazo; el conector rehace el cierre con A."
	)


def test_descartada_con_la_caja_abierta():
	abierta = {**DESCARTADA, "en_cierre": False, "caja_abierta": True}
	quedan = "Quedan dos DTE por la misma venta: A y B. El cierre de la caja contará las dos. "
	assert ri.que_hacer_si_se_descarta(abierta) == quedan + (
		"Pide de nuevo la invalidación de A antes de cerrar la caja y elige B como reemplazo. Si no se puede, invalida B con "
		"el motivo 1 y A como reemplazo."
	)
	assert ri.que_hacer_si_se_descarta({**abierta, "vencida": True}) == quedan + (
		"Como A ya no se puede invalidar, invalida B con el motivo 1 y A como reemplazo antes de cerrar la caja."
	)


@pytest.mark.parametrize(
	"cambio",
	[
		{"en_cierre": False},
		{"reemplazo_validado": False},
		{"estado_reemplazo": None},
		{"estado_reemplazo": estados.RECHAZADO},
		{"estado_reemplazo": estados.DESCARTADO},
		{"estado": estados.RECHAZADO},
		{"estado": estados.INVALIDADO},
	],
)
def test_descartada_sin_dos_dte_por_la_venta(cambio):
	assert ri.que_hacer_si_se_descarta({**DESCARTADA, **cambio}) == ri.PIDE_OTRA
	assert ri.msg_inv_10("NUM", "causa") == (
		"DTE-INV-10: Se descartó la invalidación del DTE NUM: causa. La factura sigue vigente. Si hace falta, pide otra "
		"invalidación."
	)


@pytest.mark.parametrize(
	"mensaje", ["POS Profile - P is currently open.", "El perfil de PdV P está abierto."]
)
def test_pasos_con_otro_turno_abierto(mensaje):
	assert ri.pasos(mensaje, FV) == (
		"cierra el turno abierto de esa caja; el conector rehace el cierre que tomó esta factura"
	)
	assert ri.pasos(mensaje, FV, despues_del_sello=True) == (
		"cierra el turno abierto de esa caja, cancela el cierre que tomó esta factura, cancela la factura y crea de nuevo el "
		"cierre con la fecha del anterior"
	)


def test_textos_al_borrar_el_borrador_de_reemplazo():
	assert (
		ri.confirmar_descarte([]) == "La invalidación queda Descartada y el DTE sigue válido. ¿Descartarla?"
	)
	assert ri.confirmar_descarte(["B"]) == (
		"La invalidación queda Descartada, el DTE sigue válido y se borra el borrador de reemplazo B. Si quieres seguir otro "
		"día, no la descartes: el borrador se conserva. ¿Descartarla?"
	)
	assert "se borra el borrador de reemplazo B y C. Si" in ri.confirmar_descarte(["B", "C"])
	assert ri.msg_borrador_borrado("B") == "Se borró el borrador de reemplazo B."
	assert ri.msg_borrador_sin_borrar("B", "está en uso") == (
		"ERPNext no dejó borrar el borrador de reemplazo B: «está en uso». Bórralo a mano: si lo validas, sale otro DTE por "
		"la misma operación."
	)


@pytest.mark.parametrize(
	("doctype", "corto", "en_erpnext"),
	[
		("Sales Invoice", "factura", "Factura de Venta"),
		("POS Invoice", "factura", "Factura PdV"),
		("Purchase Invoice", "factura", "Factura de Compra"),
		("Delivery Note", "entrega", "Nota de entrega"),
		("Stock Entry", "transferencia", "Entradas de inventario"),
		(conf.LIQUIDACION_A_MANDANTE, "liquidación", conf.LIQUIDACION_A_MANDANTE),
	],
)
def test_los_pasos_nombran_el_documento(doctype, corto, en_erpnext):
	assert ri.pasos("closed Accounting Period", doctype) == (
		f"el contador reabre el período contable o quita «{en_erpnext}» de sus «Documentos Cerrados»"
	)
	assert ri.pasos("Payment Entry PE-1", doctype, despues_del_sello=True).endswith(f"cancela la {corto}")
	assert f"no dejó cancelar la {corto}: «raro»" in ri.msg_inv_07(
		"X-1", "raro", doctype, despues_del_sello=True
	)
	assert f"ya no deja cancelar la {corto}: «raro»" in ri.msg_inv_07("X-1", "raro", doctype)
	for texto in (
		ri.por_que_no_cancela("closed Accounting Period", doctype),
		ri.msg_inv_07("X-1", "closed Accounting Period", doctype),
	):
		assert f"quita «{en_erpnext}»" in texto
	assert f"cancelar la {corto} X-1." in ri.msg_inv_07_por_vencer("X-1", AHORA, doctype)
