from erpnext_dte_sv.reglas import configuracion as c

SI, PI = "Sales Invoice", "POS Invoice"


def test_ambiente_y_textos():
	assert c.codigo_ambiente("Pruebas") == "00"
	assert c.codigo_ambiente("Producción") == "01"
	assert c.plural("03") == "comprobantes de crédito fiscal"
	assert c.plural("99") == "documentos de tipo 99"
	assert c.documento(PI) == "factura de punto de venta"
	assert c.documento("Delivery Note") == "nota de entrega" and c.en_corto("Delivery Note") == "entrega"
	assert (
		c.documento("Stock Entry") == "transferencia de material"
		and c.en_corto("Stock Entry") == "transferencia"
	)
	assert c.documento("Quotation") == "Quotation"
	assert (
		c.error_empresa_con_emisor("X", True)
		== "La empresa X ya tiene configuración DTE. Ábrela en lugar de crear otra."
	)
	assert c.error_empresa_con_emisor("X", False) is None


def test_datos_de_empresa():
	assert c.aviso_datos_de_empresa("X", "1", "2", "3", "4") is None
	assert (
		c.aviso_datos_de_empresa("X", "", "2", None, "4")
		== "A la empresa X le falta: NIT, nombre. Complétalo en la empresa."
	)
	assert c.aviso_datos_de_empresa("X", "1", None, "3", "") == (
		"A la empresa X le falta: NRC, actividad económica. Complétalo en la empresa."
	)


def test_confirmaciones():
	e1 = c.error_confirmacion("X", "Pruebas", "Producción", 1, 1, 0)
	assert e1 == (
		"[DTE-EMISOR-01] Pasar a Producción hace que los DTE tengan validez tributaria. "
		"Confirma el cambio para guardarlo."
	)
	assert c.error_confirmacion("X", "Pruebas", "Producción", 1, 1, 1) is None
	assert c.error_confirmacion("X", None, "Producción", 1, 1, 0) == e1  # nuevo directo en Producción
	assert c.error_confirmacion("X", "Producción", "Producción", 1, 1, 0) is None
	assert c.error_confirmacion("X", "Producción", "Pruebas", 1, 1, 0) is None
	e2 = c.error_confirmacion("X", "Pruebas", "Pruebas", 1, 0, 0)
	assert e2 == (
		"[DTE-EMISOR-02] Si desactivas la facturación electrónica de X, sus ventas dejarán de "
		"generar DTE. Confirma el cambio para guardarlo."
	)
	assert c.error_confirmacion("X", "Pruebas", "Pruebas", 1, 0, 1) is None
	assert c.error_confirmacion("X", "Pruebas", "Pruebas", 0, 0, 0) is None
	assert c.error_confirmacion("X", "Pruebas", "Pruebas", 0, 1, 0) is None


def test_tipos_del_emisor_y_del_punto_de_venta():
	assert c.error_tipo_no_soportado("01") is None and c.error_tipo_no_soportado("03") is None
	assert (
		c.error_tipo_no_soportado("99") == "Esta versión del conector todavía no emite documentos de tipo 99."
	)
	assert c.error_tipo_repetido(["01", "03"]) is None
	assert c.error_tipo_repetido(["01", "03", "01"]) == "El tipo de DTE 01 está repetido en Tipos de DTE."
	assert c.error_sin_tipos("X", 1, ["01"]) is None
	assert c.error_sin_tipos("X", 0, []) is None
	assert c.error_sin_tipos("X", 1, []) == (
		"Agrega al menos un tipo de DTE para activar la facturación electrónica de X."
	)
	assert c.error_tipo_en_punto_de_venta("03", None) is None
	assert c.error_tipo_en_punto_de_venta("03", "P001 · Caja 1") == (
		"El punto de venta P001 · Caja 1 emite comprobantes de crédito fiscal. Quítalo primero de sus Tipos de DTE."
	)
	assert (
		c.error_empresa_no_emite("X", "03", ["01"]) == "La empresa X no emite comprobantes de crédito fiscal."
	)
	assert c.error_empresa_no_emite("X", "01", ["01"]) is None
	assert c.error_empresa_no_emite("X", "", ["01"]) is None
	assert c.sale_de("01", SI, c.VENTA) and c.sale_de("01", PI, c.VENTA)
	assert not c.sale_de("01", SI, None)  # una devolución o la factura consolidada
	assert not c.sale_de("01", "Delivery Note", c.VENTA) and c.sale_de("04", "Delivery Note", c.VENTA)
	assert c.sale_de("03", SI, c.VENTA) and c.sale_de("03", PI, c.VENTA)
	assert not c.sale_de("99", SI, c.VENTA)  # tipo que esta versión no emite
	assert c.sale_de("11", SI, c.VENTA) and not c.sale_de("11", PI, c.VENTA)
	assert not c.sale_de("11", SI, c.VENTA, en_caja=True) and c.sale_de("01", SI, c.VENTA, en_caja=True)
	ventas = ["factura de venta", "factura de punto de venta"]
	assert c.documentos_por_tipo() == {
		"01": ventas,
		"03": ventas,
		"04": ["nota de entrega", "transferencia de material"],
		"05": [f"devolución de una {documento}" for documento in (*ventas, "factura de compra")],
		"06": ["nota de débito de una factura de venta"],
		"07": ["factura de compra"],
		"08": ["liquidación a mandante"],
		"11": ["factura de venta, nunca una venta de caja"],
		"14": ["factura de compra"],
		"15": ["Donación recibida DTE"],
		"18": [f"devolución de una {documento}" for documento in (*ventas, "factura de compra")],
	}
	assert c.sale_de("05", SI, c.DEVOLUCION) and not c.sale_de("05", SI, c.VENTA)
	assert not c.sale_de("03", PI, c.DEVOLUCION)
	assert c.tipos_del_punto_de_venta(["01", "03"], []) == ["01", "03"]
	assert c.tipos_del_punto_de_venta(["01", "03"], ["03"]) == ["03"]
	assert c.tipos_del_punto_de_venta(["01"], ["03"]) == []  # el emisor ya no lo tiene


def test_cambio_de_numeracion():
	msg = c.error_cambio_numeracion(c.CENTRALIZADO, c.POR_ESTABLECIMIENTO, True)
	assert msg == (
		"La numeración de Producción de este año ya tiene números. Solo se puede cambiar entre el 1 de enero y el primer "
		"DTE del año siguiente. Un punto de partida que no se ha usado se puede volver a 0 para hacer el cambio."
	)
	assert c.error_cambio_numeracion(c.CENTRALIZADO, c.POR_ESTABLECIMIENTO, False) is None
	assert c.error_cambio_numeracion(c.CENTRALIZADO, c.CENTRALIZADO, True) is None
	assert c.error_cambio_numeracion(None, c.POR_ESTABLECIMIENTO, True) is None


def test_emisor_03_04_05():
	assert c.error_ambiente_sin_credenciales("Producción") == (
		"[DTE-EMISOR-03] Para pasar a Producción carga antes, en «Credenciales de producción», la contraseña de la "
		"API, el certificado y la contraseña de la llave de ese ambiente. Son distintos en cada ambiente del MH."
	)
	assert c.error_nit_fijo("E", True, True) == (
		"[DTE-EMISOR-04] El NIT de E no se puede cambiar: es el NIT con que el MH identifica a la empresa y el de "
		"su certificado. Si la empresa cambió de razón social, cambia solo el nombre de la compañía."
	)
	assert c.error_nit_fijo("E", True, False) is None
	assert c.error_nit_fijo("E", False, True) is None
	assert c.error_solo_tecnico("«Ambiente»", ["sm@x.com"]) == (
		"[DTE-EMISOR-05] Solo el técnico (System Manager) puede cambiar «Ambiente». Pídeselo a sm@x.com."
	)


def test_avisos_y_mensajes():
	assert c.aviso_establecimiento_sin_puntos_de_venta("M001", True) is None
	assert c.aviso_establecimiento_sin_puntos_de_venta("M001", False) == (
		"El establecimiento M001 no tiene puntos de venta. Agrega al menos uno para poder emitir desde él."
	)
	assert (
		c.error_codigo_repetido("M001", "la empresa X", True)
		== "El código M001 ya está en uso en la empresa X."
	)
	assert c.error_codigo_repetido("M001", "la empresa X", None) is None
	assert (
		c.error_perfil_en_otro_punto_de_venta("Caja", "P001")
		== "El perfil Caja ya está ligado al punto de venta P001."
	)
	assert c.error_perfil_en_otro_punto_de_venta("Caja", None) is None
	assert c.error_perfil_de_otra_empresa("Caja", "Y", "X") == "El perfil Caja no es de la empresa X."
	assert c.error_perfil_de_otra_empresa("Caja", "X", "X") is None
	assert c.error_perfil_de_otra_empresa(None, None, "X") is None
	assert c.error_usuario_en_otro_punto_de_venta("Ana", "P001 · Caja 1") == (
		"Ana ya factura por defecto en P001 · Caja 1 de esta empresa."
	)
	assert c.error_usuario_en_otro_punto_de_venta("Ana", None) is None
	assert c.error_usuario_repetido(["a", "b"]) is None
	assert c.error_usuario_repetido(["a", "b", "a"]) == "a está repetido en la tabla de usuarios."


def test_caja_01():
	assert c.error_caja_01(1, 1, ["03"]) == (
		"[DTE-CAJA-01] Esta empresa tiene cajas y sus ventas de caja necesitan la factura. "
		"Agrega «01 · Factura» en Tipos de DTE."
	)
	assert c.error_caja_01(1, 1, ["03", "01"]) is None
	assert c.error_caja_01(0, 1, []) is None
	assert c.error_caja_01(1, 0, []) is None


def test_caja_02():
	assert c.error_caja_02("X", 1, ["03"], ["ana@x.com"]) == (
		"[DTE-CAJA-02] La empresa X emite DTE pero no tiene habilitada la factura (01), que necesitan las ventas "
		"de caja. Pide al técnico (System Manager: ana@x.com) que la agregue en el Emisor DTE de X antes de "
		"crear cajas."
	)
	assert c.error_caja_02("X", 1, ["01"], []) is None
	assert c.error_caja_02("X", 0, [], []) is None
	assert "(System Manager: ninguno asignado)" in c.error_caja_02("X", 1, [], [])
	assert "(System Manager: ana, beto)" in c.error_caja_02("X", 1, [], ["ana", "beto"])


def test_caja_04():
	assert c.es_venta_de_caja(PI, None)
	assert c.es_venta_de_caja(SI, "Caja 1")
	assert not c.es_venta_de_caja(SI, None)
	assert c.error_caja_04("X", PI, None, ["01"], "P001 · Caja 1") is None
	assert (
		c.error_caja_04("X", SI, None, [], "P001 · Oficina") is None
	)  # factura de oficina: no es venta de caja
	assert c.error_caja_04("X", SI, "Caja 1", ["03"], "P001 · Caja 1")[0].startswith("[DTE-CAJA-04]")
	cajero, detalle = c.error_caja_04("X", PI, None, [], "P001 · Caja 1")
	assert cajero == (
		"[DTE-CAJA-04] No se puede completar esta venta porque la factura electrónica de esta caja "
		"no está configurada. Llama a tu encargado."
	)
	assert detalle == (
		"Detalle: en la empresa X, el punto de venta P001 · Caja 1 no puede emitir la factura (01). "
		"El técnico (System Manager) debe revisar el Emisor DTE y el punto de venta."
	)


def test_caja_06():
	assert c.error_caja_06("Caja 1", ["03"]) == (
		"[DTE-CAJA-06] Este punto de venta es de la caja «Caja 1», y las ventas de caja necesitan la factura. "
		"Agrega «01 · Factura» a sus Tipos de DTE o deja la lista vacía."
	)
	assert c.error_caja_06("Caja 1", []) is None  # lista vacía: emite todos los del emisor
	assert c.error_caja_06("Caja 1", ["03", "01"]) is None
	assert c.error_caja_06(None, ["03"]) is None  # sin caja: oficina


def test_tipo_de_item_propuesto():
	assert c.tipo_de_item_propuesto(None, 1) == "1"
	assert c.tipo_de_item_propuesto("", 0) == "2"
	assert c.tipo_de_item_propuesto("3", 1) == "3"


def test_direccion():
	assert c.error_direccion_incompleta("Casa", "01", "01-14", "01-14-02") is None
	assert c.error_direccion_incompleta("Casa", "01", "01-14", "") == (
		"A la dirección Casa le falta el distrito. Complétala para usarla en un establecimiento."
	)
	assert "le falta el municipio" in c.error_direccion_incompleta("Casa", "01", None, None)
	assert "le falta el departamento" in c.error_direccion_incompleta("Casa", None, None, None)
	assert c.error_jerarquia("APANECA", "01-14", "AHUACHAPAN CENTRO", "01-13") == (
		"El distrito APANECA pertenece al municipio AHUACHAPAN CENTRO. Cambia el municipio o el distrito."
	)
	assert c.error_jerarquia("APANECA", "01-14", "AHUACHAPAN CENTRO", "01-14") is None
	assert c.error_jerarquia("APANECA", "01-14", "AHUACHAPAN CENTRO", None) is None
	assert c.error_municipio_de_otro_departamento("AHUACHAPAN CENTRO", "01", "02") == (
		"El municipio AHUACHAPAN CENTRO no pertenece al departamento elegido. Cambia el departamento o el municipio."
	)
	assert c.error_municipio_de_otro_departamento("M", "01", "01") is None
	assert c.error_municipio_de_otro_departamento("M", "01", None) is None


def test_certificado_publico_y_zona_horaria():
	assert c.error_certificado_publico("/files/cert.crt") == "Sube el certificado como archivo privado."
	assert c.error_certificado_publico("/private/files/cert.crt") is None
	assert c.error_certificado_publico(None) is None
	assert c.aviso_zona_horaria("America/El_Salvador", ["sm"]) is None
	assert c.aviso_zona_horaria("UTC", ["sm@x.com"]) == (
		"La zona horaria del sitio es UTC, no la de El Salvador: la numeración cambiaría de año "
		"a otra hora que la del MH. Pide al técnico (System Manager: sm@x.com) que la cambie a America/El_Salvador "
		"en la configuración del sistema."
	)
	assert c.aviso_zona_horaria(None, []).startswith("La zona horaria del sitio es otra,")


def test_renombrar_y_borrar():
	assert c.error_fusionar_empresas(False, "A", "B", True) is None
	assert c.error_fusionar_empresas(True, "A", "B", False) is None
	assert c.error_fusionar_empresas(True, "A", "B", True) == (
		"No se puede fusionar A con B: una de las dos tiene configuración DTE."
	)
	assert c.error_borrar("El establecimiento", "M001", {"facturas": 0, "puntos de venta": 0}) is None
	assert c.error_borrar("El establecimiento", "M001", {"DTE": 1250}) == (
		"El establecimiento M001 lo usan 1,250 DTE. Desactívalo en lugar de borrarlo."
	)
	assert c.error_borrar(
		"El establecimiento", "M001", {"facturas": 2, "puntos de venta": 0, "correlativos": 1}
	) == ("El establecimiento M001 lo usan 2 facturas, 1 correlativos. Desactívalo en lugar de borrarlo.")
	assert c.MSG_BORRAR_EMISOR == "Un Emisor DTE no se borra. Para dejar de emitir, desmarca «Activo»."


def test_direccion_y_usuarios():
	assert c.error_direccion_de_otra_empresa("Casa", ["A", "B"], "B") is None
	assert c.error_direccion_de_otra_empresa("Casa", ["A"], "B") == (
		"La dirección Casa no es de la empresa B. Elige una dirección de la empresa."
	)
	assert c.usuarios_a_revisar(1, ["a"]) == ["a"]
	assert c.usuarios_a_revisar(0, ["a"]) == []


def test_campo_antes_de_la_seccion():
	sin_pestanas = [("a", "Data"), ("s1", "Section Break"), ("b", "Data")]
	assert c.campo_antes_de_la_seccion(sin_pestanas) == "b"
	# la pestaña de resumen (sin datos) se salta; la sección se ancla antes de la última sección de la pestaña
	con_pestanas = [
		("resumen", "Tab Break"),
		("html", "HTML"),
		("detalles", "Tab Break"),
		("a", "Data"),
		("s1", "Section Break"),
		("b", "Data"),
		("s2", "Section Break"),
		("c", "Data"),
		("pagos", "Tab Break"),
		("d", "Data"),
	]
	assert c.campo_antes_de_la_seccion(con_pestanas) == "b"
	# primera pestaña con datos sin secciones propias: al final de ella
	assert c.campo_antes_de_la_seccion([("a", "Data"), ("pagos", "Tab Break"), ("d", "Data")]) == "a"
	# una sección al inicio de la pestaña no cuenta
	inicio = [("s0", "Section Break"), ("a", "Data"), ("b", "Data"), ("pagos", "Tab Break"), ("d", "Data")]
	assert c.campo_antes_de_la_seccion(inicio) == "b"
	tras_la_pestana = [
		("t", "Tab Break"),
		("s0", "Section Break"),
		("a", "Data"),
		("pagos", "Tab Break"),
		("d", "Data"),
	]
	assert c.campo_antes_de_la_seccion(tras_la_pestana) == "a"
	segunda = [
		("t", "Tab Break"),
		("a", "Data"),
		("s1", "Section Break"),
		("b", "Data"),
		("pagos", "Tab Break"),
	]
	assert c.campo_antes_de_la_seccion(segunda) == "a"
	tres = [
		("a", "Data"),
		("x", "Data"),
		("s1", "Section Break"),
		("b", "Data"),
		("s2", "Section Break"),
		("c", "Data"),
		("s3", "Section Break"),
		("d", "Data"),
		("pagos", "Tab Break"),
	]
	assert c.campo_antes_de_la_seccion(tres) == "c"


def test_nit_de_empresa_que_emitio():
	from erpnext_dte_sv.reglas.configuracion import error_nit_de_empresa_que_emitio as e

	assert e("E", "0614", False, True) is None
	assert e("E", "0614", True, False) is None
	assert e("Empresa X", "0614-010190-101-1", True, True) == (
		"DTE-EMISOR-06: La empresa Empresa X ya emitió DTE con "
		"el NIT 0614-010190-101-1. El NIT de una empresa no cambia; si es otra empresa, créala aparte."
	)


def test_titulo_del_dte():
	assert c.titulo("03", "DTE-03-M001P001-000000000000001", "Distribuidora El Sol") == (
		"CCFE · DTE-03-M001P001-000000000000001 · Distribuidora El Sol"
	)
	assert len(c.titulo("03", "N", "x" * 200)) == 140


def test_todo_tipo_soportado_tiene_su_version_y_sus_nombres():
	for tipo in c.TIPOS_SOPORTADOS:
		assert tipo in c.VERSIONES and tipo in c.NOMBRES and tipo in c.SIGLAS
		assert not c.plural(tipo).startswith("documentos de tipo")
		assert any(tipo in de for de, _, _ in c.NO_SE_HACE)


def test_como_lo_llaman_los_mensajes():
	assert c.en_corto(c.LIQUIDACION_A_MANDANTE) == "liquidación"
	assert c.en_corto("Sales Invoice") == c.en_corto("POS Invoice") == "factura"
	assert c.documento(c.LIQUIDACION_A_MANDANTE) == "liquidación a mandante"
