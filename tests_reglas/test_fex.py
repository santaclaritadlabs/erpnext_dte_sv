"""Factura de exportación (ESP-011): el ejemplo del café, sus revisiones y su representación gráfica. Los clientes son
ficticios."""

import copy
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import asociados, fex, respuesta, validacion
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_fe import EMISOR, IDENT, l

CATALOGOS = {
	"unidades": {59, 99},
	"formas_pago": {"01"},
	"actividades": {"62010"},
	"documentos": {"03", "13", "36", "37"},
	"distritos": {("06", "20", "01")},
	"recintos": {"02"},
	"regimenes": {"1000.000", "3050.000"},
	"paises": {"US", "SV"},
}
CLIENTE = {
	"nombre": "Green Coffee Imports LLC",
	"tipo_documento": "37",
	"numero": "84-1234567",
	"nrc": None,
	"cod_actividad": None,
	"desc_actividad": None,
	"actividad_texto": "Importación y tostado de café",
	"direccion": None,
	"cod_pais": "US",
	"nombre_pais": "Estados Unidos",
	"en_el_salvador": False,
	"complemento": "500 Market St, Suite 12, Oakland, CA, 94607",
	"tipo_de_persona": "Company",
	"telefono": "+1 510 555 0100",
	"correo": "compras@example.com",
}
CERTIFICADO = {
	"de_quien": asociados.EMISOR,
	"identificacion": " Certificado de origen ",
	"descripcion": "N.º CEX-2027-00145",
}
CAMION = {
	"modo": "1",
	"identificacion": "Placa C 123BCD",
	"conductor_documento": "02345678-9",
	"conductor_nombre": "José Antonio Martínez",
}
CAFE = {
	"seguro": D(80),
	"flete": D(350),
	"recinto": "02",
	"regimen": "1000.000",
	"incoterm": "FOB",
	"asociados": [CERTIFICADO],
	"transportes": [CAMION],
}


def cafe(**kw):
	return l(50000, cantidad=200, precio=250, nombre="Café oro", **kw)


def servicio(importe=2000, **kw):
	return l(importe, tipo=2, nombre="Instalación", **kw)


def documento_fex(lineas=None, **kw):
	return fex.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-11-M001P001-000000000000001"},
			"emisor": copy.deepcopy(EMISOR),
			"receptor": fex.receptor(CLIENTE)[0],
			"lineas": lineas or [cafe()],
			"iva_incluido": False,
			"condicion": "2",
			"saldo": D(50430),
			"dias": 30,
			**CAFE,
			**kw,
		}
	)


def problemas(d):
	return validacion.revisar(rd.compacto(d), CATALOGOS)


def test_doscientos_quintales_de_cafe():
	d = documento_fex()
	assert problemas(d) == []
	(c,), r = d["cuerpoDocumento"], d["resumen"]
	assert (c["ventaGravada"], c["precioUni"], c["tributos"], c["noGravado"]) == (50000, 250, ["C3"], 0)
	assert not {"ventaNoSuj", "ventaExenta", "psv", "ivaItem"} & set(c)
	assert (r["totalGravada"], r["seguro"], r["flete"]) == (50000, 80, 350)
	assert r["montoTotalOperacion"] == r["totalPagar"] == D("50430.00")
	assert r["tributos"] == [
		{"codigo": "C3", "descripcion": "Impuesto al Valor Agregado (exportaciones) 0%", "valor": 0}
	]
	assert (r["codIncoterms"], r["descIncoterms"]) == ("09", "FOB-Libre a bordo")
	assert (r["totalLetras"], r["totalNoGravado"], r["totalNoOnerosas"], r["saldoFavor"]) == (
		"CINCUENTA MIL CUATROCIENTOS TREINTA 00/100 USD",
		0,
		0,
		0,
	)
	assert (r["numPagoElectronico"], r["observaciones"]) == (None, None)
	em = d["emisor"]
	assert (em["tipoItemExpor"], em["recintoFiscal"], em["tipoRegimen"], em["regimen"]) == (
		1,
		"02",
		"EX-1",
		"1000.000",
	)
	assert (d["ventaTercero"], d["compraTercero"], d["documentoRelacionado"], d["apendice"]) == (
		None,
		None,
		None,
		None,
	)
	assert (d["identificacion"]["tipoDte"], d["identificacion"]["version"]) == ("11", 3)


def test_todos_los_fijos_estan_en_el_documento():
	d = documento_fex(tercero={"codDomiciliado": 1})
	partes = [d, d["identificacion"], d["receptor"], d["ventaTercero"], d["cuerpoDocumento"][0], d["resumen"]]
	for campo, (valor, _) in fex.FIJOS.items():
		en = [p[campo] for p in partes if campo in p]
		assert en, campo
		if campo != "tributos":
			assert set(map(str, en)) <= {str(valor), "0.00"}, campo


def test_descuentos():
	"""El de la línea va en montoDescu y el de la factura, entero, en descuGravada."""
	d = documento_fex(
		[l(90, precio=100, descuento=10, nombre="Café"), l(10, nombre="Miel")],
		descuento=D(5),
		porcentaje=D(5),
		descuento_con_iva=False,
	)
	assert problemas(d) == []
	r = d["resumen"]
	assert (r["totalGravada"], r["descuGravada"], r["totalDescu"], r["porcentajeDescuento"]) == (
		100,
		5,
		15,
		5,
	)
	assert r["montoTotalOperacion"] == 100 - 5 + 80 + 350


def test_una_exportacion_de_servicios_no_lleva_aduana():
	d = documento_fex([servicio(no_sujeta=True)], seguro=0, flete=0, saldo=D(2000))
	assert problemas(d) == []
	assert [d["emisor"][c] for c in ("tipoItemExpor", "recintoFiscal", "tipoRegimen", "regimen")] == [
		2,
		None,
		None,
		None,
	]
	r = d["resumen"]
	assert (r["codIncoterms"], r["descIncoterms"], r["seguro"], r["flete"]) == (None, None, 0, 0)
	assert [o["codDocAsociado"] for o in d["otrosDocumentos"]] == [1]  # sin el transporte


def test_sin_cargos_ni_documentos():
	d = documento_fex(seguro=None, flete=None, asociados=[], transportes=[])
	assert problemas(d) == []
	assert d["otrosDocumentos"] is None
	assert d["resumen"]["totalPagar"] == 50000


def test_otros_documentos():
	documento, transporte = documento_fex()["otrosDocumentos"]
	assert documento == {
		"codDocAsociado": 1,
		"descDocumento": "Certificado de origen",
		"detalleDocumento": "N.º CEX-2027-00145",
		"placaTrans": None,
		"modoTransp": None,
		"numConductor": None,
		"nombreConductor": None,
	}
	assert transporte == {
		"codDocAsociado": 4,
		"descDocumento": None,
		"detalleDocumento": None,
		"placaTrans": "Placa C 123BCD",
		"modoTransp": 1,
		"numConductor": "02345678-9",
		"nombreConductor": "José Antonio Martínez",
	}


def test_tipo_de_exportacion():
	bien, serv, ambos = ({"nombre": "x", "tipo": t} for t in (1, 2, 3))
	assert fex.tipo_de_exportacion([bien, bien]) == 1
	assert fex.tipo_de_exportacion([serv]) == 2
	for mezcla in ([bien, serv], [ambos], []):
		assert fex.tipo_de_exportacion(mezcla) is None
	assert fex.con_bienes([serv, bien]) and fex.con_bienes([ambos]) and not fex.con_bienes([serv])


def test_tipo_de_regimen():
	assert [fex.tipo_de_regimen(r) for r in ("1000.000", "2100.000", "3050.000", "0800.000")] == [
		"EX-1",
		"EX-2",
		"EX-3",
		"TA-1",
	]
	assert fex.tipo_de_regimen(None) is None


def test_incoterms():
	assert {t: codigo for t, (codigo, _) in fex.INCOTERMS.items()} == {
		"EXW": "01",
		"FCA": "02",
		"CPT": "03",
		"CIP": "04",
		"DAP": "05",
		"DPU": "06",
		"DDP": "07",
		"FAS": "08",
		"FOB": "09",
		"CFR": "10",
		"CIF": "11",
	}


# --- El cliente ---


def test_receptor_del_extranjero():
	r, avisos = fex.receptor({**CLIENTE, "telefono": "123"})
	assert r == {
		"nombre": "Green Coffee Imports LLC",
		"tipoDocumento": "37",
		"numDocumento": "84-1234567",
		"descActividad": "Importación y tostado de café",
		"nombreComercial": None,
		"codPais": "US",
		"nombrePais": "Estados Unidos",
		"complemento": "500 Market St, Suite 12, Oakland, CA, 94607",
		"tipoPersona": 2,
		"telefono": None,
		"correo": "compras@example.com",
	}
	assert avisos and "sin teléfono" in avisos[0]
	natural = fex.receptor({**CLIENTE, "tipo_de_persona": "Individual", "complemento": "x" * 201})[0]
	assert (natural["tipoPersona"], len(natural["complemento"])) == (1, 200)
	assert fex.NOMBRES_DE_PERSONA == {1: "Persona natural", 2: "Persona jurídica"}


def test_actividad_segun_el_pais():
	"""La del catálogo en un cliente de El Salvador y la escrita en los demás; si falta esa, la otra."""

	def actividad(**kw):
		return fex.receptor({**CLIENTE, **kw})[0]["descActividad"]

	las_dos = {"desc_actividad": "Venta de café", "actividad_texto": "Tostado"}
	assert actividad(**las_dos, en_el_salvador=True) == "Venta de café"
	assert actividad(**las_dos) == "Tostado"
	assert actividad(desc_actividad="Venta de café", actividad_texto=None) == "Venta de café"
	assert actividad(en_el_salvador=True) == "Importación y tostado de café"
	assert actividad(actividad_texto=" ") is None
	assert len(actividad(actividad_texto="x" * 151)) == 150


def error(**kw):
	return fex.error_cliente(
		{"receptor": fex.receptor({**CLIENTE, **kw})[0], "cliente": "Green Coffee Imports LLC"}
	)


FALTA = "DTE-FEX-01: Para emitir una factura de exportación a Green Coffee Imports LLC "


@pytest.mark.parametrize(
	"cambio,texto",
	[
		(
			{"actividad_texto": None},
			"falta la actividad del cliente. Llénala en el cliente, sección Facturación electrónica (MH).",
		),
		(
			{"tipo_documento": None},
			"faltan su tipo de documento de identificación y su número de documento («ID Fiscal»). Llénalos en el cliente, "
			"sección Facturación electrónica (MH) y en el cliente.",
		),
		({"complemento": ""}, "falta su dirección. Llénala en su dirección de facturación."),
		({"cod_pais": None}, "falta su país. Llénalo en su dirección de facturación."),
		({"tipo_de_persona": "Otra"}, "falta su tipo de persona (Customer Type). Llénalo en el cliente."),
		(
			{"cod_pais": None, "complemento": "", "actividad_texto": None},
			"faltan la actividad del cliente, su país y su dirección. Llénalos en el cliente, sección Facturación "
			"electrónica (MH) y en su dirección de facturación.",
		),
	],
)
def test_faltan_datos_del_cliente(cambio, texto):
	assert error(**cambio) == FALTA + texto


def test_documento_de_un_cliente_del_extranjero():
	assert error() is None and error(tipo_documento="03", numero="AB 123") is None
	assert error(tipo_documento="36", numero="0614-010190-101-3") == (
		"DTE-FEX-03: El cliente Green Coffee Imports LLC es de Estados Unidos y se identifica con NIT, que el MH solo acepta "
		"de un cliente de El Salvador. Cambia su tipo de documento a «Otro», con el número fiscal de su país, o a «Pasaporte»."
	)
	assert "se identifica con DUI" in error(tipo_documento="13", numero="01234567-8")
	assert error(tipo_documento="36", numero="0614-010190-101-3", cod_pais="SV") is None
	assert fex.receptor({**CLIENTE, "tipo_documento": "36", "numero": "0614-010190-101-3"})[0][
		"numDocumento"
	] == ("06140101901013")


def test_actividad_escrita_en_el_cliente():
	assert [fex.error_actividad_del_cliente(t) for t in (None, "", "x" * 5, "x" * 150)] == [None] * 4
	mensaje = "«Actividad del cliente (texto)» lleva de 5 a 150 caracteres."
	assert [fex.error_actividad_del_cliente(t) for t in ("  xxxx ", "x" * 151)] == [mensaje] * 2


# --- La factura ---


def test_impuestos_de_una_exportacion():
	iva = {"iva": True, "concepto": None, "fija": False}
	flete = {"iva": False, "concepto": "Flete", "fija": True}
	assert fex.error_impuestos([], []) is None
	assert fex.error_impuestos([iva, flete, {**flete, "concepto": "Seguro"}], [D(0), D(0)]) is None
	mensaje = (
		"DTE-FEX-02: Una factura de exportación no lleva IVA. Usa la plantilla de impuestos de exportación (IVA al 0 %) o "
		"cambia el tipo de DTE."
	)
	for filas, tasas in (
		([iva], [D(0), D(13)]),
		([iva], ["N/A"]),
		([{**iva, "fija": True}], [D(0)]),
		([iva, {**flete, "concepto": None}], [D(0)]),
		([{**flete, "fija": False}], []),
	):
		assert fex.error_impuestos(filas, tasas) == mensaje


def exportacion(**kw):
	return fex.error_exportacion({"lineas": [cafe()], **CAFE, **kw})


def test_no_se_mezclan_bienes_y_servicios():
	maquina = l(10000, nombre="Máquina empacadora")
	assert exportacion(lineas=[maquina, servicio(), maquina], recinto=None) == (
		"DTE-FEX-09: Esta factura de exportación mezcla bienes (Máquina empacadora) y servicios (Instalación). El MH no acepta "
		"las dos cosas en una FEXE. Haz una factura con los bienes y otra con los servicios."
	)
	dos = [maquina, l(1, nombre="Banda"), servicio(), l(1, tipo=2, nombre="Prueba")]
	assert "bienes (Máquina empacadora, Banda) y servicios (Instalación, Prueba)" in exportacion(lineas=dos)
	# Un artículo de tipo 3, «ambos», es las dos cosas por sí solo.
	assert "bienes (Kit) y servicios (Kit)" in exportacion(lineas=[l(1, nombre="Kit", tipo=3)])


def test_datos_aduaneros():
	assert exportacion() is None
	assert exportacion(recinto=None, regimen=None, incoterm=None) == (
		"DTE-FEX-04: A esta factura de exportación de bienes le faltan el recinto fiscal, el régimen de exportación y "
		"el Incoterm. El recinto y el régimen están en la declaración de mercancías; el Incoterm es el término de entrega que "
		"acordaste con el cliente."
	)
	assert "le faltan el recinto fiscal y el Incoterm. El" in exportacion(recinto=None, incoterm=None)
	assert "le falta el régimen de exportación. El" in exportacion(regimen=None)
	assert "le falta el Incoterm. El" in exportacion(incoterm=None)
	assert exportacion(incoterm="DAT") == (
		"DTE-JSON-01: El Incoterm DAT no está en el catálogo del MH. Usa uno de estos: EXW, FCA, CPT, CIP, DAP, DPU, DDP, "
		"FAS, FOB, CFR, CIF."
	)


def test_servicios_sin_seguro_ni_flete():
	servicios = {"lineas": [servicio()], "recinto": None, "regimen": None, "transportes": []}
	assert exportacion(**servicios, seguro=0, flete=0) is None
	for cargos in ({"seguro": 0}, {"flete": 0}):
		assert exportacion(**{**servicios, **cargos}) == (
			"DTE-FEX-05: Esta factura de exportación solo lleva servicios, y el MH no acepta en ella seguro ni flete. Quita "
			"esas filas de los impuestos y cargos, o revisa el «Tipo de ítem» de los artículos."
		)


def test_hasta_veinte_entre_documentos_y_transportes():
	assert exportacion(asociados=[CERTIFICADO] * 12, transportes=[CAMION] * 8) is None
	assert exportacion(asociados=[CERTIFICADO] * 12, transportes=[CAMION] * 9) == (
		"DTE-FEX-06: Esta factura tiene 21 filas entre «Documentos asociados» y «Transportes para el MH». El MH acepta 20 como "
		"máximo entre las dos tablas."
	)


@pytest.mark.parametrize(
	"tabla,fila,texto",
	[
		(
			"asociados",
			{**CERTIFICADO, "descripcion": None},
			"«Documentos asociados», fila 2: falta la descripción.",
		),
		(
			"asociados",
			{**CERTIFICADO, "de_quien": "3"},
			"«Documentos asociados», fila 2: elige de quién es el documento.",
		),
		(
			"transportes",
			{**CAMION, "modo": None},
			"«Transportes para el MH», fila 2: falta el modo de transporte.",
		),
		(
			"transportes",
			{**CAMION, "identificacion": "C123"},
			"«Transportes para el MH», fila 2: la identificación del transporte lleva de 5 a 70 caracteres.",
		),
		(
			"transportes",
			{**CAMION, "conductor_documento": None},
			"«Transportes para el MH», fila 2: falta el documento del conductor.",
		),
		(
			"transportes",
			{**CAMION, "conductor_documento": "x" * 101},
			"«Transportes para el MH», fila 2: el documento del conductor lleva de 5 a 100 caracteres.",
		),
		(
			"transportes",
			{**CAMION, "conductor_nombre": "x" * 201},
			"«Transportes para el MH», fila 2: el nombre del conductor lleva de 5 a 200 caracteres.",
		),
	],
)
def test_filas_incompletas(tabla, fila, texto):
	assert exportacion(**{tabla: [*CAFE[tabla], fila]}) == f"DTE-FEX-10: En {texto}"


def test_nunca_en_la_caja():
	assert fex.error_en_caja("11", en_caja=False) is None and fex.error_en_caja("01", en_caja=True) is None
	assert fex.error_en_caja("11", en_caja=True) == (
		"DTE-FEX-08: Una venta de caja no puede ser una factura de exportación. Haz la exportación desde una factura de venta, "
		"sin «Incluir Pago (PdV)»."
	)


def test_nota_del_borrador():
	def nota(tipo="11", lineas=(), habilitados=("01", "11"), en_el_salvador=False):
		return fex.nota_del_borrador(
			{
				"tipo": tipo,
				"lineas": lineas,
				"habilitados": habilitados,
				"en_el_salvador": en_el_salvador,
			}
		)

	assert nota() is None and nota(lineas=[cafe()]) is None
	assert nota(lineas=[cafe(), servicio()]) == fex.error_mezcla([cafe(), servicio()])
	assert nota(lineas=[servicio()]) == (
		"Esta exportación solo lleva servicios: el recinto fiscal, el régimen, el Incoterm y los transportes no van en el DTE, y "
		"el conector vacía los que estén llenos en esta sección."
	)
	assert nota("01") == (
		"Este cliente no está en El Salvador. Si le vendes una exportación, elige «Factura de exportación» en «Tipo de DTE»."
	)
	assert nota("01", en_el_salvador=True) is None and nota("01", habilitados=["01"]) is None


# --- Validación local ---


def test_revision_de_la_exportacion():
	def cambiado(seccion, lineas=None, **kw):
		d = documento_fex(lineas)
		(d["cuerpoDocumento"][0] if seccion == "linea" else d[seccion]).update(kw)
		return validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)

	assert cambiado("emisor") == []
	assert cambiado("emisor", recintoFiscal="99") == [
		("emisor.recintoFiscal", "el código 99 no está en el catálogo")
	]
	assert cambiado("emisor", regimen="1999.000") == [
		("emisor.regimen", "el código 1999.000 no está en el catálogo")
	]
	assert cambiado("receptor", codPais="XX") == [("receptor.codPais", "el código XX no está en el catálogo")]
	assert cambiado("emisor", recintoFiscal=None) == [
		("emisor.recintoFiscal", "lo lleva una exportación de bienes, y nunca una de servicios")
	]
	assert cambiado("emisor", tipoRegimen="EX-2") == [
		("emisor.tipoRegimen", "no es el del régimen de exportación")
	]
	assert cambiado("linea", tributos=["20"]) == [
		("cuerpoDocumento.0.tributos", "cada línea lleva solo el tributo C3")
	]
	sin_c3 = [("resumen.tributos", "lleva solo el tributo C3, con valor 0.00")]
	assert cambiado("resumen", tributos=None) == sin_c3
	c3 = {"codigo": "C3", "descripcion": fex.NOMBRE_TRIBUTO, "valor": D(1)}
	assert cambiado("resumen", tributos=[c3]) == sin_c3
	assert cambiado("resumen", montoTotalOperacion=D(50000), totalPagar=D(50000)) == [
		(
			"resumen.montoTotalOperacion",
			"no es la venta gravada menos su descuento, más seguro y flete",
		)
	]
	cargo = [("resumen.flete", "una exportación de servicios no lleva seguro ni flete")]
	assert cambiado("emisor", [servicio()]) == cargo
	solo_seguro = documento_fex([servicio()], flete=0)
	assert problemas(solo_seguro) == cargo
	assert validacion.etiqueta("emisor.regimen") == "Régimen de exportación"


# --- Representación gráfica ---

NOMBRES = {
	("documento", "37"): "Otro",
	("recinto", "02"): "Marítima de Acajutla",
	("regimen", "1000.000"): "Exportación Definitiva, Régimen Común",
	("tipo_regimen", "EX-1"): "Exportación Definitiva",
	("transporte", "1"): "TERRESTRE",
	("documento_asociado", "1"): "Emisor",
	("condicion", "2"): "A crédito",
}


def modelo(*args, **kw):
	d = rd.leer(rd.compacto(documento_fex(*args, **kw)))
	return rg.modelo(respuesta.archivo_dte(d, "a.b.c", "SELLO"), lambda c, k: NOMBRES.get((c, k)))


def test_representacion_grafica_de_bienes():
	m = modelo()
	assert (m["tipo"], m["titulo_emisor"], m["titulo_receptor"]) == (
		"Factura de exportación",
		"Emisor (exportador)",
		"Receptor (cliente)",
	)
	assert m["receptor"] == [
		("Nombre", "Green Coffee Imports LLC", False),
		("Tipo de documento de identificación", "Otro", False),
		("Número de documento de identificación", "84-1234567", False),
		("Actividad económica", "Importación y tostado de café", True),
		("Teléfono", "+1 510 555 0100", False),
		("Correo electrónico", "compras@example.com", True),
		("Tipo de persona", "Persona jurídica", False),
		("País destino de la exportación", "Estados Unidos", False),
		("Dirección", "500 Market St, Suite 12, Oakland, CA, 94607", True),
		("Tipo de exportación", "Bienes", False),
		("Recinto fiscal", "Marítima de Acajutla", False),
		("Tipo de régimen", "Exportación Definitiva", False),
		("Régimen de exportación", "Exportación Definitiva, Régimen Común", False),
	]
	assert m["transportes"] == [
		("Terrestre", "Placa C 123BCD", "02345678-9", "José Antonio Martínez"),
	]
	assert m["columnas_de_transporte"] == rg.COLUMNAS_DE_TRANSPORTE
	assert [s["filas"] for s in m["asociados"]] == [
		[("Emisor", "Certificado de origen", "N.º CEX-2027-00145")]
	]
	assert (m["incoterm"], m["condicion"]) == ("FOB-Libre a bordo", "A crédito")
	assert m["montos"] == ["Otros montos no afectos", "Ventas gravadas"]
	assert (m["items"][0]["montos"], m["extras"]) == (["0.00", "50,000.00"], [])
	assert m["resumen"] == [
		("Total de operaciones gravadas", "50,000.00"),
		("Descuento global a ventas gravadas", "0.00"),
		("Seguro", "80.00"),
		("Flete", "350.00"),
		("Impuesto al Valor Agregado (exportaciones) 0%", "0.00"),
		("Monto total de la operación", "50,430.00"),
		("Total otros montos no afectos", "0.00"),
	]


def test_representacion_grafica_de_servicios():
	m = modelo([servicio()], seguro=0, flete=0, asociados=[], descuento=D(100), saldo=D(1900))
	rotulos = {a: b for a, b, _ in m["receptor"]}
	assert rotulos["Tipo de exportación"] == "Servicios"
	assert not {"Recinto fiscal", "Tipo de régimen", "Régimen de exportación"} & set(rotulos)
	assert (m["transportes"], m["asociados"], m["incoterm"], m["admite_asociados"]) == ([], [], "—", True)
	assert dict(m["resumen"])["Descuento global a ventas gravadas"] == "−100.00"


def test_un_codigo_fuera_del_catalogo_se_muestra_como_codigo():
	m = modelo(transportes=[{**CAMION, "modo": "7"}], recinto="99")
	assert m["transportes"][0][0] == "7" and ("Recinto fiscal", "99", False) in m["receptor"]


def test_lo_que_no_se_hace_a_la_vista():
	filas = [que for tipos, que, _ in conf.NO_SE_HACE if tipos == (conf.EXPORTACION,)]
	assert filas == [
		"Emitir desde una venta de caja.",
		"Compra por cuenta de terceros.",
		"Tributos especiales por ítem.",
		"Cargos o abonos que no afectan la base imponible.",
		"Fusiones.",
	]
