import datetime
import time

from erpnext_dte_sv.reglas import correlativo as co
from erpnext_dte_sv.reglas import factura as fa
from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO, POR_ESTABLECIMIENTO

UTC = datetime.UTC


def test_ejercicio_en_hora_de_el_salvador(monkeypatch):
	# el servidor puede estar en otra zona: el resultado no debe depender de ella
	monkeypatch.setenv("TZ", "Asia/Tokyo")
	time.tzset()
	assert co.ejercicio(datetime.date(2026, 12, 31)) == 2026
	# 1 ene 2027 05:59 UTC es todavía 31 dic 2026 en El Salvador (UTC-6)
	assert co.ejercicio(datetime.datetime(2027, 1, 1, 5, 59, tzinfo=UTC)) == 2026
	assert co.ejercicio(datetime.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)) == 2027
	# sin zona se toma como hora local de El Salvador
	assert co.ejercicio(datetime.datetime(2027, 1, 1, 0, 0)) == 2027


def test_alcance():
	assert co.establecimiento_de_la_serie(CENTRALIZADO, "SC-M001") == ""
	assert co.establecimiento_de_la_serie(POR_ESTABLECIMIENTO, "SC-M001") == "SC-M001"
	assert co.error_alcance(CENTRALIZADO, "") is None
	assert co.error_alcance(CENTRALIZADO, "SC-M001").startswith(
		"La empresa numera sus DTE con una sola serie"
	)
	assert co.error_alcance(POR_ESTABLECIMIENTO, "SC-M001") is None
	assert co.error_alcance(POR_ESTABLECIMIENTO, "").startswith(
		"La empresa numera sus DTE por establecimiento"
	)


def test_limite_y_punto_de_partida():
	assert co.dentro_del_limite(1)
	assert co.dentro_del_limite(co.LIMITE)
	assert not co.dentro_del_limite(co.LIMITE + 1)
	assert co.LIMITE == 999_999_999_999_999
	assert co.error_punto_de_partida(0) is None
	assert co.error_punto_de_partida(co.LIMITE - 1) is None
	assert (
		co.error_punto_de_partida(co.LIMITE)
		== "El último número usado debe estar entre 0 y 999 999 999 999 998."
	)
	assert co.error_punto_de_partida(-1) is not None


def test_correlativo_existente():
	assert co.error_correlativo_existente("SC-2026", None) is None
	assert co.error_correlativo_existente("SC-2026", True) == (
		"El correlativo SC-2026 ya existe. El punto de partida solo se fija antes de que el conector lo use."
	)


def test_numero_de_control():
	assert co.numero_de_control("01", "M001", "P001", 1) == "DTE-01-M001P001-000000000000001"
	assert co.numero_de_control("03", "S002", "P010", co.LIMITE) == "DTE-03-S002P010-999999999999999"


def test_sujeta_y_aplica():
	nada = {"es_devolucion": 0, "es_nota_de_debito": 0, "es_compra": False, "sin_dte": False}
	assert fa.condicion(**nada) == fa.VENTA
	assert fa.condicion(**{**nada, "es_devolucion": 1}) == fa.DEVOLUCION
	assert fa.condicion(**{**nada, "es_nota_de_debito": 1}) == fa.DEBITO
	assert fa.condicion(**{**nada, "es_compra": True}) == fa.COMPRA
	assert fa.condicion(**{**nada, "es_compra": True, "es_devolucion": 1}) == fa.DEVOLUCION
	for campo in ("es_devolucion", "es_nota_de_debito"):
		assert fa.condicion(**{**nada, campo: 1, "sin_dte": True}) is None
	assert fa.corresponde("03", fa.VENTA, None)
	assert fa.corresponde("14", fa.COMPRA, None, ("14",)) and not fa.corresponde("14", fa.COMPRA, None)
	assert fa.corresponde("05", fa.DEVOLUCION, "03")
	assert fa.corresponde("06", fa.DEBITO, "03")
	assert not fa.corresponde("05", fa.DEBITO, "03") and not fa.corresponde("06", fa.DEBITO, "01")
	assert fa.ajustes("03", "Sales Invoice") == ["05", "06"]
	assert fa.ajustes("03", "POS Invoice") == ["05"]  # ERPNext no tiene nota de débito de caja
	assert fa.ajustes("01", "Sales Invoice") == fa.ajustes("01", "POS Invoice") == ["18"]
	assert fa.ajustes("06", "Sales Invoice") == fa.ajustes("18", "Sales Invoice") == []
	assert fa.corresponde("18", fa.DEVOLUCION, "01") and not fa.corresponde("18", fa.DEVOLUCION, "03")
	assert not fa.corresponde("05", fa.DEVOLUCION, "01") and not fa.corresponde("05", fa.DEVOLUCION, None)
	assert fa.SIN_DTE == ("is_consolidated", "dte_correccion_no_aceptada", "dte_entrega_de_reemplazo_de")
	assert fa.sujeta(1, "Sales Invoice", fa.VENTA) is True
	assert not fa.sujeta(0, "Sales Invoice", fa.VENTA)
	assert not fa.sujeta(1, "Sales Invoice", None)
	assert fa.sujeta(1, "Delivery Note", fa.VENTA) and not fa.sujeta(1, "Delivery Note", fa.DEVOLUCION)
	assert not fa.sujeta(1, "Sales Order", fa.VENTA)
	assert fa.aplica(True, ["01"]) is True
	# un emisor que solo emite desde la factura de punto de venta no toca la factura de venta
	assert fa.aplica(True, []) is False
	assert fa.aplica(False, ["01"]) is False


def test_saldo_inicial():
	assert fa.es_saldo_inicial("Yes", en_caja=False, ajusta_otra=0) is True
	for apertura in ("No", None):
		assert not fa.es_saldo_inicial(apertura, en_caja=False, ajusta_otra=0)
	assert not fa.es_saldo_inicial("Yes", en_caja=True, ajusta_otra=0)
	assert not fa.es_saldo_inicial("Yes", en_caja=False, ajusta_otra=1)
	assert fa.SALDO_INICIAL == "Sin DTE: saldo inicial"


def test_un_saldo_inicial_solo_usa_la_cuenta_temporal():
	assert fa.error_saldo_inicial(["Temporary", "Temporary"], mueve_inventario=0, con_impuestos=False) is None
	for tipos, linea in ((["Temporary", "Income Account"], 2), ([None], 1)):
		assert fa.error_saldo_inicial(tipos, mueve_inventario=0, con_impuestos=False) == (
			"DTE-SALDO-01: Una factura de saldo inicial no emite DTE: solo carga lo que quedó por cobrar o por pagar de un documento "
			f"que ya se entregó. La línea {linea} no usa la cuenta temporal de apertura. Elige una cuenta de tipo «Temporal», por "
			"ejemplo «Apertura temporal». Si es una operación nueva, regístrala en una factura que no sea de apertura."
		)
	assert fa.error_saldo_inicial(["Temporary"], mueve_inventario=1, con_impuestos=False) == (
		"DTE-SALDO-01: Una factura de saldo inicial no emite DTE y no puede mover inventario. Quita «Actualizar el Inventario»; las "
		"existencias iniciales se cargan con una reconciliación de inventarios."
	)
	assert fa.error_saldo_inicial(["Temporary"], mueve_inventario=0, con_impuestos=True) == (
		"DTE-SALDO-01: Una factura de saldo inicial no lleva impuestos ni cargos: el saldo ya los incluye, y el IVA se declaró con el "
		"documento original. Borra las filas de la tabla de impuestos y pon en la línea el total que quedó por cobrar o por pagar."
	)
	assert fa.SALDO_SIN_ROL == (
		"DTE-SALDO-01: Una factura de saldo inicial no emite DTE, y por eso solo la valida quien lleva la contabilidad o la "
		"facturación electrónica. Pide que la valide un usuario con el rol Accounts Manager, Administrador DTE o System Manager."
	)
	assert fa.SALDO_YA_VALIDADO == (
		"DTE-SALDO-01: «Es una entrada de apertura» decide si la factura emite DTE y no se cambia después de validarla. Si está mal, "
		"cancela la factura y crea otra."
	)


def test_inactivo():
	assert (
		fa.error_inactivo("El punto de venta", "P001", 0)
		== "El punto de venta P001 está inactivo. Elige otro."
	)
	assert fa.error_inactivo("El establecimiento", "M001", 1) is None
	assert fa.error_inactivo("El establecimiento", None, 0) is None


def test_nombre_tras_renombrar():
	assert co.nombre_tras_renombrar("ACME-2026", "ACME", "ACME Nueva") == "ACME Nueva-2026"
	assert co.nombre_tras_renombrar("AC-M001-2026", "ACME", "ACME Nueva") == "AC-M001-2026"


def test_nombre_de_la_serie():
	assert co.nombre_de_la_serie("ACME", 2026, "Producción") == "ACME-2026"
	assert co.nombre_de_la_serie("AC-M001", 2026, "Pruebas") == "AC-M001-2026-Pruebas"
	assert co.nombre_tras_renombrar("ACME-2026-Pruebas", "ACME", "ACME Nueva") == "ACME Nueva-2026-Pruebas"


def test_series_al_actualizar():
	pruebas, produccion = "Pruebas", "Producción"
	assert co.series_al_actualizar({pruebas: 111}, 1, produccion) == (pruebas, None)
	assert co.series_al_actualizar({produccion: 7}, 1, pruebas) == (produccion, None)
	assert co.series_al_actualizar({pruebas: 5, produccion: 6}, 1, pruebas) == (produccion, 5)
	assert co.series_al_actualizar({}, 0, pruebas) == (produccion, None)
	assert co.series_al_actualizar({}, 1, pruebas) == (pruebas, None)
	assert co.series_al_actualizar({}, 1, produccion) == (produccion, None)


def test_texto_primer_numero():
	assert co.texto_primer_numero("", 180) == "Primer número de control en Producción: 181"
	assert co.texto_primer_numero("M001", 0) == "Primer número de control en Producción, M001: 1"


def test_establecimiento_de_otra_empresa():
	assert co.error_establecimiento_ajeno("SC-M001", "SC", "SC") is None
	assert (
		co.error_establecimiento_ajeno("SC-M001", "SC", "Otra") == "El establecimiento SC-M001 no es de Otra."
	)


def test_serie_a_la_vista():
	assert co.serie_a_la_vista(180, 0, 0) == (180, True)
	assert co.serie_a_la_vista(180, 1, 0) == (180, False)
	assert co.serie_a_la_vista(0, 0, 50) == (50, False)


def test_extremos_por_el_consecutivo():
	ccf, fe_1, fe_2 = (
		co.numero_de_control(t, "M001", "P001", n) for t, n in (("03", 198), ("01", 199), ("01", 200))
	)
	assert co.extremos([(("Producción", ""), n) for n in (fe_2, ccf, fe_1)]) == [
		(("Producción", ""), ccf, fe_2)
	]
	assert co.extremos([("b", fe_1), ("a", fe_2), ("b", ccf)]) == [("a", fe_2, fe_2), ("b", ccf, fe_1)]
	assert co.extremos([]) == []


def test_correccion_del_punto_de_partida():
	assert co.error_correccion(0) is None
	assert (
		co.error_correccion(1) == "Este correlativo ya asignó números: su punto de partida ya no se corrige."
	)


def test_tipo_propuesto():
	assert fa.tipo_propuesto(None, ["01"]) == "01"
	assert fa.tipo_propuesto("03", ["01", "03"]) == "03"
	assert fa.tipo_propuesto("03", ["01"]) == ""
	assert fa.tipo_propuesto(None, ["03"]) == ""
	assert fa.tipo_propuesto("11", ["01", "11"]) == "11"
	assert fa.tipo_propuesto("11", ["01"], en_caja=True) == "01"  # la caja no la ofrece
	assert fa.tipo_propuesto("03", ["01", "03"], en_caja=True) == "03"
	assert fa.tipo_propuesto(None, ["14"], es_venta=False) == "14"
	assert fa.tipo_propuesto(None, [], es_venta=False) == ""


def test_punto_de_venta_propuesto():
	assert fa.punto_de_venta_propuesto("A", "B", ["C"]) == "A"
	assert fa.punto_de_venta_propuesto(None, "B", ["C"]) == "B"
	assert fa.punto_de_venta_propuesto(None, None, ["C"]) == "C"
	assert fa.punto_de_venta_propuesto(None, None, ["C", "D"]) == ""
	assert fa.punto_de_venta_propuesto(None, None, []) == ""


def test_condicion_propuesta():
	hoy = datetime.date(2026, 12, 17)
	assert fa.condicion_propuesta(hoy, hoy + datetime.timedelta(days=1)) == "2"
	assert fa.condicion_propuesta(hoy, hoy) == "1"
	assert fa.condicion_propuesta(hoy, None) == "1"


def test_falta_campo():
	completos = {
		"dte_tipo_dte": "01",
		"dte_establecimiento": "E",
		"dte_punto_venta": "P",
		"dte_condicion_operacion": "1",
	}
	assert fa.error_falta_campo(completos) is None
	assert fa.error_falta_campo({**completos, "dte_punto_venta": ""}) == (
		"Falta el punto de venta. Elige uno en la sección Facturación electrónica (MH)."
	)
	assert fa.error_falta_campo({**completos, "dte_condicion_operacion": None}) == (
		"Falta la condición de la operación. Elige una en la sección Facturación electrónica (MH)."
	)
	assert fa.error_falta_campo({}).startswith("Falta el tipo de DTE.")
	entrega = {**completos, "doctype": "Delivery Note", "dte_condicion_operacion": None}
	assert fa.error_falta_campo(entrega) == (
		"Falta el título al que se remiten los bienes. Elige uno en la sección Facturación electrónica (MH)."
	)
	assert fa.error_falta_campo({**entrega, "dte_titulo_bienes": "02"}) is None


def test_coherencia():
	assert fa.error_tipo_del_punto_de_venta("P001 · Caja 1", "03", ["01"]) == (
		"El punto de venta P001 · Caja 1 no emite comprobantes de crédito fiscal."
	)
	assert fa.error_tipo_del_punto_de_venta("P001 · Caja 1", "01", ["01"]) is None
	assert fa.error_tipo_del_punto_de_venta(None, "", ["01"]) is None
	assert fa.error_establecimiento_de_otra_empresa("M001", "A", "A") is None
	assert (
		fa.error_establecimiento_de_otra_empresa("M001", "B", "A")
		== "El establecimiento M001 no es de la empresa A."
	)
	assert fa.error_establecimiento_de_otra_empresa(None, None, "A") is None
	assert fa.error_punto_de_venta_de_otro_establecimiento("p", "e2", "e1", "P002", "M001") == (
		"El punto de venta P002 no pertenece al establecimiento M001."
	)
	assert fa.error_punto_de_venta_de_otro_establecimiento("p", "e1", "e1", "P002", "M001") is None
	assert fa.error_punto_de_venta_de_otro_establecimiento("", "e2", "e1", "", "M001") is None
	assert fa.error_punto_de_venta_de_otro_establecimiento("p", "e2", None, "P002", None) is None
	assert fa.error_punto_de_venta_de_la_caja("p2", "p1", "Caja 1", "P001") == (
		"Este documento es de la caja «Caja 1», que emite con el punto de venta P001."
	)
	assert fa.error_punto_de_venta_de_la_caja("p1", "p1", "Caja 1", "P001") is None
	assert fa.error_punto_de_venta_de_la_caja("p2", None, "Caja 1", None) is None
