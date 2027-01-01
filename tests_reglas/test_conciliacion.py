import datetime

import pytest

from erpnext_dte_sv.reglas import conciliacion as rc
from erpnext_dte_sv.reglas import estados, panel
from erpnext_dte_sv.reglas.configuracion import ENTREGA, PRODUCCION, PRUEBAS, TRANSFERENCIA


def el(dia, hora=0):
	return datetime.datetime(2027, 1, dia, hora)


def dte(estado, ambiente=PRODUCCION, motivo=None):
	return {"estado": estado, "ambiente": ambiente, "descripcion_msg": motivo}


LINEAS = [
	(el(1), {"activo": [None, 0], "ambiente": [None, PRUEBAS]}),
	(el(2), {"espera_mh": [10, 20]}),
	(el(3), {"activo": [0, 1]}),
	(el(10), {"ambiente": [PRUEBAS, PRODUCCION]}),
	(el(20), {"activo": [1, 0]}),
]
HOY = rc.Cambio(None, True, PRODUCCION)


def test_la_historia_del_emisor():
	assert rc.primera_activacion(rc.historia(LINEAS)) == el(3)
	assert rc.primera_activacion(rc.historia(LINEAS[:1])) is None
	assert [c.desde for c in rc.historia(LINEAS)] == [el(1), el(3), el(10), el(20)]
	assert rc.historia([(el(1), {"ambiente": [PRUEBAS, PRODUCCION]})]) == [
		rc.Cambio(el(1), False, PRODUCCION)
	]
	assert rc.historia([(el(1), {"activo": [0, 1]})]) == [rc.Cambio(el(1), True, PRUEBAS)]
	assert [(c.activo, c.ambiente) for c in rc.historia(LINEAS)] == [
		(False, PRUEBAS),
		(True, PRUEBAS),
		(True, PRODUCCION),
		(False, PRODUCCION),
	]


@pytest.mark.parametrize(
	"momento, activo, ambiente",
	[(el(3), True, PRUEBAS), (el(10), True, PRODUCCION), (el(20, 1), False, PRODUCCION)],
)
def test_como_estaba_el_emisor(momento, activo, ambiente):
	assert rc.en_ese_momento(rc.historia(LINEAS), momento, HOY)[1:] == (activo, ambiente)


def test_antes_de_la_primera_linea_vale_el_de_hoy():
	assert rc.en_ese_momento(rc.historia(LINEAS), datetime.datetime(2026, 1, 1), HOY) == HOY
	assert rc.en_ese_momento([], el(1), HOY) == HOY


@pytest.mark.parametrize(
	"estado, situacion, motivo",
	[
		(estados.PROCESADO, rc.SELLADO, None),
		(estados.PENDIENTE, rc.CAMINO, "En cola"),
		(estados.TRANSMITIENDO, rc.CAMINO, "Enviando al MH"),
		(estados.CONTINGENCIA, rc.CAMINO, "En contingencia"),
		(estados.RECHAZADO, rc.RECHAZO, "DATO INVALIDO"),
		(estados.DESCARTADO, rc.RECHAZO, "DATO INVALIDO"),
		(estados.INVALIDADO, rc.DTE_INVALIDADO, "DTE invalidado"),
	],
)
def test_cada_estado_tiene_su_situacion(estado, situacion, motivo):
	d = dte(estado, motivo="DATO INVALIDO")
	assert rc.del_tipo([d], PRODUCCION) == (situacion, motivo, d)


def test_todo_estado_esta_en_la_tabla():
	assert set(rc.PREFERIDOS) == set(estados.ESTADOS)


def test_de_varios_vale_el_vigente():
	"""Una entrega corregida: la nota invalidada por la corrección no se lista."""
	vigente = dte(estados.PROCESADO)
	assert rc.del_tipo([dte(estados.INVALIDADO), vigente], PRODUCCION)[::2] == (rc.SELLADO, vigente)


def test_un_dte_de_pruebas_no_vale_en_produccion():
	d = dte(estados.PROCESADO, PRUEBAS)
	assert rc.del_tipo([d], PRODUCCION) == (rc.FALTA, "Emitido solo en Pruebas", d)
	assert rc.del_tipo([dte(estados.PROCESADO)], PRUEBAS)[1] == "Nunca se intentó emitir"


def test_un_cancelado_solo_cuenta_si_el_mh_lo_tiene_vigente():
	vigente = dte(estados.PROCESADO)
	otros = [dte(estados.INVALIDADO), dte(estados.PROCESADO, PRUEBAS), dte(estados.RECHAZADO)]
	assert rc.del_cancelado([*otros, vigente], PRODUCCION) == [
		(rc.DTE_VIGENTE, "Documento cancelado", vigente)
	]
	assert rc.del_cancelado(otros, PRODUCCION) == []


def test_sin_ninguno_dice_si_el_emisor_estaba_desactivado():
	assert rc.sin_ninguno(rc.Cambio(el(1), True, PRUEBAS)) == (rc.FALTA, "Nunca se intentó emitir", None)
	assert rc.sin_ninguno(rc.Cambio(el(1), False, PRUEBAS)) == (
		rc.FALTA,
		"Emisor desactivado al validar",
		None,
	)


@pytest.mark.parametrize(
	"cambio, motivo",
	[
		({"saldo_inicial": True}, "Saldo inicial"),
		({"is_consolidated": 1}, "Resumen del cierre de caja"),
		({"dte_correccion_no_aceptada": "X"}, "Devuelve una venta que el MH no aceptó"),
		({"dte_entrega_de_reemplazo_de": "X"}, "Entrega de un reemplazo"),
		({"liquidada": True}, "Venta en consignación ya liquidada"),
		({"con_tipos": False}, "La empresa no emite ese tipo"),
		({"doctype": ENTREGA, "interna": True}, "Entrega a la misma empresa"),
		({"doctype": TRANSFERENCIA}, "Transferencia sin nota de remisión"),
		({"doctype": "Purchase Invoice", "con_tipos": False}, "El documento es del proveedor"),
		({"es_devolucion": True}, "Lo que devuelve no tiene DTE"),
		({}, "La empresa no emite ese tipo"),
	],
)
def test_por_que_no_lleva(cambio, motivo):
	d = {
		"doctype": "Sales Invoice",
		"es_devolucion": False,
		"is_consolidated": 0,
		"dte_correccion_no_aceptada": None,
		"dte_entrega_de_reemplazo_de": None,
		"saldo_inicial": False,
		"liquidada": False,
		"interna": False,
		"con_tipos": True,
	}
	assert rc.por_que_no_lleva(d | cambio) == motivo


def test_reemplazada():
	assert rc.reemplazada_por("FV-2") == "Reemplazada por FV-2"


@pytest.mark.parametrize(
	"situacion, doctype, boton",
	[
		(rc.FALTA, "Sales Invoice", "Abrir factura"),
		(rc.RECHAZO, ENTREGA, "Abrir entrega"),
		(rc.DTE_INVALIDADO, "Sales Invoice", "Abrir factura"),
		(rc.DTE_VIGENTE, "Sales Invoice", "Abrir DTE"),
		(rc.CAMINO, "Sales Invoice", None),
		(rc.NO_LLEVA, "Sales Invoice", None),
		(rc.SIN_DOCUMENTO, "Purchase Invoice", "Subir documento"),
		(rc.SIN_CLE, "Sales Invoice", "Subir documento"),
		(rc.SIN_PDF, "Purchase Invoice", "Subir PDF"),
		(rc.SIN_PDF_DEL_DTE, "Purchase Invoice", "Agregar PDF"),
	],
)
def test_el_boton_de_cada_situacion(situacion, doctype, boton):
	assert rc.accion(situacion, doctype) == boton


def test_que_se_muestra():
	por_omision = [s for s in rc.ORDEN if rc.se_muestra(s, tambien_sin_dte=False)]
	recibidos = [rc.SIN_DOCUMENTO, rc.SIN_CLE, rc.SIN_PDF, rc.SIN_PDF_DEL_DTE]
	assert por_omision == [rc.FALTA, rc.RECHAZO, rc.DTE_VIGENTE, rc.DTE_INVALIDADO, *recibidos, rc.CAMINO]
	assert [s for s in rc.ORDEN if rc.se_muestra(s, tambien_sin_dte=True)] == [*por_omision, rc.NO_LLEVA]


def test_las_cuatro_cifras_suman_los_esperados():
	situaciones = [rc.SELLADO] * 372 + [rc.CAMINO] * 2 + [rc.RECHAZO, rc.FALTA, rc.NO_LLEVA]
	esperado = [
		("DTE esperados", 376, None),
		("Con sello", 372, "green"),
		("En camino", 2, "blue"),
		("Rechazados", 1, "red"),
		("No existen", 1, "red"),
	]
	assert rc.cifras(situaciones, 0) == esperado
	# Lo que no coincide, lo que falta recibir y los saldos iniciales van fuera de la suma.
	aparte = [rc.DTE_VIGENTE, rc.DTE_INVALIDADO, rc.SIN_DOCUMENTO, rc.SIN_CLE, rc.SIN_PDF]
	assert rc.cifras([*situaciones, *aparte], 2) == [
		*esperado,
		("No coinciden", 2, "orange"),
		("Falta el documento recibido", 3, "orange"),
		("Saldos iniciales, sin DTE", 2, None),
	]
	assert {color for _, _, color in rc.cifras([], 0)} == {None}


@pytest.mark.parametrize(
	"situaciones, texto, color",
	[
		([rc.FALTA, rc.RECHAZO, rc.CAMINO, rc.DTE_VIGENTE], "Faltan 2 DTE", "red"),
		([rc.FALTA], "Falta 1 DTE", "red"),
		([rc.DTE_VIGENTE, rc.CAMINO], "1 no coincide", "orange"),
		([rc.DTE_VIGENTE, rc.DTE_INVALIDADO], "2 no coinciden", "orange"),
		([rc.CAMINO, rc.SELLADO], "1 en camino", "blue"),
		([rc.SELLADO, rc.NO_LLEVA], "Completa", "green"),
	],
)
def test_como_va_en_inicio(situaciones, texto, color):
	assert rc.como_va(situaciones) == (texto, color)
	assert rc.como_va([*situaciones, rc.SIN_PDF]) == (texto, color)  # tienen su propio paso


@pytest.mark.parametrize(
	"situaciones, texto, color",
	[
		([rc.SIN_DOCUMENTO, rc.SIN_PDF, rc.FALTA], "Faltan 2", "orange"),
		([rc.SIN_CLE], "Falta 1", "orange"),
		([rc.FALTA], "Completos", "green"),
	],
)
def test_como_van_los_recibidos(situaciones, texto, color):
	assert rc.como_van_los_recibidos(situaciones) == (texto, color)


def test_que_recibido_falta():
	situaciones = [
		rc.que_recibido_falta(domiciliado=1, tiene=False, con_pdf=False),
		rc.que_recibido_falta(domiciliado=0, tiene=False, con_pdf=False),
		rc.que_recibido_falta(domiciliado=1, tiene=True, con_pdf=False),
	]
	assert situaciones == [rc.SIN_DOCUMENTO, rc.SIN_PDF, rc.SIN_PDF_DEL_DTE]
	assert rc.que_recibido_falta(domiciliado=1, tiene=True, con_pdf=True) is None
	assert [(s.texto, rc.MOTIVO_DEL_RECIBIDO[s]) for s in situaciones] == [
		("Sin documento", "El proveedor no lo ha entregado"),
		("Falta el PDF", "Factura del exterior sin su archivo"),
		("Falta el PDF", "Solo está el JSON del proveedor"),
	]


# --- Los límites y las columnas de un reporte ---


def test_un_reporte_que_no_cabe_lo_dice():
	assert panel.msg_filas(10_000) is None
	assert panel.msg_filas(14_320) == (
		"DTE-PANEL-01: Hay 14,320 filas y se muestran las primeras 10,000. Elige un período más corto. Los totales sí cuentan las "
		"14,320."
	)


def test_las_columnas_van_en_el_orden_elegido():
	columnas = [{"fieldname": "a"}, {"fieldname": "b"}, {"fieldname": "c", "hidden": 1}]

	def ver(*elegidas):
		return [(c["fieldname"], c.get("hidden", 0)) for c in panel.elegir(columnas, elegidas)]

	assert ver() == ver("ya_no_existe") == [("a", 0), ("b", 0), ("c", 1)]
	assert ver("c", "ya_no_existe", "a", "c") == [("c", 0), ("a", 0), ("b", 1)]
	assert columnas[2] == {"fieldname": "c", "hidden": 1}
