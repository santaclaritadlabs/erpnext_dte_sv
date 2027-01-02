"""Comprobante de Retención (ESP-012): cuándo se retiene, armado, revisiones, mensajes y representación gráfica."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import contingencia, cre, proveedores, validacion
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_ccf import CLIENTE
from tests_reglas.test_fe import EMISOR, IDENT
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

CREDITO, FACTURA = cre.CREDITO_DEL_PROVEEDOR, cre.FACTURA_DEL_PROVEEDOR
UUID = "B90DD6E1-1B1D-425C-A339-D40BAAE408F3"
EMISION, COMPRA = datetime.date(2026, 11, 28), datetime.date(2026, 12, 5)
IVA = [("IVA", D(13))]


def datos(**kw):
	return {
		"retencion": cre.Retencion("22", D("1000.00"), D("10.00")),
		"documento": CREDITO,
		"numero": UUID,
		"fecha": EMISION,
		"compra": "ACC-PINV-2026-00001",
		**kw,
	}


def documento_cre(**kw):
	return cre.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-07-M001P001-000000000000009"},
			"emisor": EMISOR,
			"receptor": rd.receptor(CLIENTE)[0],
			**datos(**kw),
		}
	)


@pytest.mark.parametrize(
	("documento", "lineas", "esperado"),
	[
		(CREDITO, [(1000, 13)], ("1000.00", "10.00")),
		(CREDITO, [(1000, 13), (500, 0)], ("1000.00", "10.00")),
		(CREDITO, [(100, 13)], ("100.00", "1.00")),
		(CREDITO, [("99.99", 13)], None),
		(CREDITO, [(1000, None)], None),  # un crédito fiscal sin IVA no tiene venta gravada
		(FACTURA, [(1130, None)], ("1000.00", "10.00")),
		(FACTURA, [(113, None)], ("100.00", "1.00")),
		(FACTURA, [("112.98", None)], None),
		(FACTURA, [(1000, 13)], ("1000.00", "10.00")),  # la registraron con el IVA aparte
		("", [(1000, 13)], ("1000.00", "10.00")),  # sin decir el documento: DTE-CRE-01 lo pide
		(None, [(1130, None)], ("1000.00", "10.00")),
		(cre.OTRO, [(1000, 13)], None),
		(CREDITO, [("150.50", 13)], ("150.50", "1.51")),
		(CREDITO, [(-1000, 13)], None),
		(CREDITO, [], None),
	],
)
def test_cuanto_se_retiene(documento, lineas, esperado):
	resultado = cre.retencion("22", documento, [(D(neto), tasa) for neto, tasa in lineas])
	assert resultado == (esperado and ("22", *map(D, esperado)))


@pytest.mark.parametrize(
	("lineas", "esperado"),
	[
		([(500, None)], ("500.00", "65.00")),
		([(100, None)], ("100.00", "13.00")),
		([(60, None), (40, 13)], ("100.00", "13.00")),
		([("99.99", None)], None),
		([], None),
	],
)
def test_cuanto_se_retiene_a_un_no_inscrito(lineas, esperado):
	resultado = cre.retencion("C4", None, [(D(neto), tasa) for neto, tasa in lineas])
	assert resultado == (esperado and ("C4", *map(D, esperado)))


GRANDE = {"gran_contribuyente": 1, "mediano_contribuyente": 0, "agente_retencion": 0, "emite_los_dos": True}
MEDIANA = {**GRANDE, "gran_contribuyente": 0, "mediano_contribuyente": 1}
CHICA = {**GRANDE, "gran_contribuyente": 0}
DESIGNADA = {**CHICA, "agente_retencion": 1}
NO_INSCRITO = {
	"dte_domiciliado": 1,
	"dte_sujeto_excluido": 1,
	"dte_gran_contribuyente": 0,
	"dte_nrc": None,
	"supplier_type": "Individual",
}
INSCRITO = {**NO_INSCRITO, "dte_sujeto_excluido": 0, "dte_nrc": "123"}


@pytest.mark.parametrize(
	("empresa", "proveedor", "con_marcados", "sin_marcados"),
	[
		(GRANDE, NO_INSCRITO, "C4", None),
		(MEDIANA, NO_INSCRITO, "C4", None),
		(CHICA, NO_INSCRITO, None, None),
		(DESIGNADA, NO_INSCRITO, None, None),
		({**GRANDE, "emite_los_dos": False}, NO_INSCRITO, None, None),
		(GRANDE, {**NO_INSCRITO, "dte_nrc": "1"}, None, None),
		(GRANDE, {**NO_INSCRITO, "supplier_type": "Company"}, None, None),
		(GRANDE, {**NO_INSCRITO, "dte_domiciliado": 0}, None, None),
		(GRANDE, INSCRITO, "22", "22"),
		(DESIGNADA, INSCRITO, "22", "22"),
		(GRANDE, {**INSCRITO, "dte_gran_contribuyente": 1}, None, None),
		(DESIGNADA, {**INSCRITO, "dte_gran_contribuyente": 1}, "22", "22"),
		(MEDIANA, INSCRITO, "22", None),
		(MEDIANA, {**INSCRITO, "supplier_type": "Company"}, None, None),
		(MEDIANA, {**INSCRITO, "dte_nrc": ""}, None, None),
		(CHICA, INSCRITO, None, None),
	],
)
def test_codigo_de_retencion(empresa, proveedor, con_marcados, sin_marcados):
	assert cre.codigo_de_retencion(empresa, proveedor, con_marcados=True) == con_marcados
	assert cre.codigo_de_retencion(empresa, proveedor, con_marcados=False) == sin_marcados


def test_solo_lo_marcado():
	assert cre.solo_lo_marcado("C4", GRANDE, NO_INSCRITO)
	assert cre.solo_lo_marcado("22", MEDIANA, INSCRITO)
	assert not cre.solo_lo_marcado("22", GRANDE, INSCRITO)
	assert not cre.solo_lo_marcado("22", {**MEDIANA, "agente_retencion": 1}, INSCRITO)
	assert not cre.solo_lo_marcado("22", {**MEDIANA, "gran_contribuyente": 1}, INSCRITO)


@pytest.mark.parametrize(
	("filas", "del_articulo", "tasa"),
	[
		(IVA, {}, 13),
		(IVA, {"IVA": 0}, 0),
		(IVA, {"IVA": "N/A"}, 0),
		(IVA, {"Otro impuesto": 5}, 13),
		([("IVA", D(13)), ("IVA importación", D(0))], {}, 13),
		([], {}, None),
		([], {"IVA": 13}, None),
		([], {"IVA": 0}, 0),
		([], {"IVA": "N/A"}, 0),
	],
)
def test_tasa_de_linea(filas, del_articulo, tasa):
	assert cre.tasa_de_linea(filas, del_articulo) == tasa


def test_numero_y_tipo_de_generacion():
	assert cre.numero(f" {UUID.lower()} ") == UUID
	assert cre.numero(" 15ds000c-a ") == "15ds000c-a"  # un correlativo de papel queda como se escribió
	assert cre.numero(None) == ""
	assert cre.tipo_de_generacion(UUID) == 2
	assert cre.tipo_de_generacion("15DS000C-1") == cre.tipo_de_generacion(UUID + "0") == 1


def test_fecha_de_emision():
	assert cre.fecha_de_emision(EMISION, COMPRA) == EMISION
	assert cre.fecha_de_emision(datetime.date(2026, 12, 1), COMPRA) == COMPRA
	assert cre.fecha_de_emision(datetime.date(2026, 11, 30), datetime.date(2026, 12, 1)) == datetime.date(
		2026, 11, 30
	)
	assert cre.fecha_de_emision(None, COMPRA) == COMPRA
	assert cre.es_de_otro_mes(None, COMPRA) is False
	assert contingencia.admite("07")
	assert not contingencia.admite("07", de_otro_mes=True) and not contingencia.admite("15")


def test_armado():
	d = documento_cre()
	assert d["cuerpoDocumento"] == [
		{
			"numItem": 1,
			"tipoDte": "03",
			"tipoGeneracion": 2,
			"numeroDocumento": UUID,
			"fechaEmision": "2026-11-28",
			"montoSujetoGrav": 1000,
			"codigoRetencionMH": "22",
			"ivaRetenido": 10,
			"descripcion": "Compra ACC-PINV-2026-00001",
		}
	]
	assert d["resumen"] == {
		"totalSujetoRetencion": 1000,
		"totalIva": 0,
		"totalIvaRetenido": 10,
		"totalLetras": "DIEZ 00/100 USD",
		"observaciones": None,
	}
	assert (d["identificacion"]["fusion"], d["receptor"]["nombreComercial"]) == (None, None)
	assert (rd.total(d["resumen"]), rd.total({"totalPagar": 3})) == (10, 3)
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	papel = documento_cre(documento=FACTURA, numero="123")["cuerpoDocumento"][0]
	assert (papel["tipoDte"], papel["tipoGeneracion"], papel["numeroDocumento"]) == ("01", 1, "123")


def cre_del_trece():
	return documento_cre(retencion=cre.retencion("C4", None, [(D(500), None)]))


def test_armado_del_trece():
	"""PMH-92: sin documento relacionado y con el IVA retenido como IVA del resumen."""
	d = cre_del_trece()
	assert d["cuerpoDocumento"] == [
		{
			"numItem": 1,
			"tipoDte": None,
			"tipoGeneracion": None,
			"numeroDocumento": None,
			"fechaEmision": None,
			"montoSujetoGrav": 500,
			"codigoRetencionMH": "C4",
			"ivaRetenido": 65,
			"descripcion": "Compra ACC-PINV-2026-00001",
		}
	]
	assert (d["resumen"]["totalIva"], d["resumen"]["totalIvaRetenido"]) == (65, 65)
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	for campo, (valor, _) in cre.FIJOS_DEL_TRECE.items():
		assert d["cuerpoDocumento"][0][campo] == valor, campo
	d["cuerpoDocumento"][0]["ivaRetenido"] = D(5)
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)[0] == (
		"cuerpoDocumento.0.ivaRetenido",
		"no es el 13 % del monto sujeto a retención",
	)
	celdas = rg.modelo({**rd.leer(rd.compacto(cre_del_trece())), "selloRecibido": "S"}, nombres)["items"][0]
	assert celdas["celdas"][1:5] == ["—", "—", "—", "Compra ACC-PINV-2026-00001"]


def test_fijos_coinciden_con_el_armado():
	d = documento_cre()
	partes = {**d["cuerpoDocumento"][0], **d["receptor"], **d["resumen"], **d, **d["identificacion"]}
	partes["tipoDte"] = d["identificacion"]["tipoDte"]
	for campo, (valor, _) in cre.FIJOS.items():
		assert partes[campo] == valor, campo


def test_revision_de_los_montos():
	def problemas(parte, campo):
		d = documento_cre()
		(d["resumen"] if parte == "resumen" else d["cuerpoDocumento"][0])[campo] += D("0.01")
		return validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)

	suma = "no es la suma de las líneas"
	assert problemas("linea", "ivaRetenido") == [
		("cuerpoDocumento.0.ivaRetenido", "no es el 1 % del monto sujeto a retención"),
		("resumen.totalIvaRetenido", suma),
	]
	assert problemas("resumen", "totalSujetoRetencion") == [("resumen.totalSujetoRetencion", suma)]
	assert problemas("resumen", "totalIvaRetenido") == [("resumen.totalIvaRetenido", suma)]


def test_errores():
	assert cre.error_documento(datos()) is None
	assert cre.error_documento(datos(documento=None, numero="", fecha=None)) == (
		"DTE-CRE-01: La empresa le retiene a este proveedor el 1 % de IVA, y para el comprobante de retención faltan el "
		"«Documento del proveedor», su número («Factura de proveedor No.») y su fecha («Fecha de factura de proveedor»). Llénalos en la "
		"compra. Si el proveedor no dio un crédito fiscal ni una factura, elige «Otro» en «Documento del proveedor»."
	)
	assert cre.error_proveedor(rd.receptor(CLIENTE)[0], "La Pluma") is None
	sin_datos = {"tipo_documento": "", "numero": "", "cod_actividad": "", "direccion": None}
	assert cre.error_proveedor(rd.receptor({**CLIENTE, **sin_datos})[0], "La Pluma") == (
		"DTE-CRE-02: Para emitir el comprobante de retención a La Pluma faltan su tipo de documento de identificación, su NIT "
		"(«ID Fiscal»), su actividad económica y el distrito de su dirección. Llénalos en el proveedor y en la dirección del "
		"proveedor."
	)
	assert cre.SIN_CUENTA == (
		"DTE-CRE-03: La empresa le retiene a este proveedor el 1 % de IVA y falta la «Cuenta de IVA retenido a proveedores» del "
		"Emisor DTE. Pide al técnico que la configure."
	)
	assert cre.error_fila(D(10), D("10.00")) is None
	assert cre.error_fila(D(1200), D(10)) == (
		"DTE-CRE-05: La fila de retención de IVA de la compra deduce $1,200.00 y el conector calcula $10.00. Guarda la compra "
		"de nuevo y deja el monto del conector: el comprobante de retención debe coincidir con la compra."
	)
	assert cre.error_repetido("La Pluma", "123", None) is None
	assert cre.error_repetido("La Pluma", "123", "PINV-1") == (
		"DTE-CRE-08: La compra PINV-1 ya tiene un comprobante de retención por el documento 123 de La Pluma. Revisa si esta "
		"compra ya se registró."
	)


def test_avisos():
	assert cre.FILA_REPETIDA == "La retención de IVA ya la agrega el conector; se quitó la fila repetida."
	assert cre.AVISO_POR_OPCION == (
		"La ley pide esta retención solo si el proveedor se dedica exclusivamente a estas operaciones (art. 162, inciso 7). Si no "
		"es así, elige «Otro» en «Documento del proveedor» para quitarla."
	)
	assert cre.SIN_CUENTA_DEL_TRECE == (
		"DTE-CRE-07: Esta compra lleva la retención del 13 % de IVA a una persona no inscrita y falta la «Cuenta de IVA retenido "
		"13 % a no inscritos» del Emisor DTE. Pide al técnico que la configure."
	)
	assert cre.ROTULOS == {
		"22": "Retención IVA 1 % al proveedor (art. 162 CT)",
		"C4": "Retención IVA 13 % a no inscritos (art. 162 CT)",
	}
	assert cre.aviso_otro_mes(datos()) == (
		"DTE-CRE-04: El crédito fiscal del proveedor es del 28/11/2026. El comprobante de retención saldrá con esa fecha, "
		"porque el MH lo exige en el mismo mes. La retención de $10.00 va en el F07 de noviembre de 2026; si ya se presentó, "
		"hay que presentar una modificatoria."
	)
	assert cre.aviso_otro_mes(datos(documento=FACTURA)).startswith("DTE-CRE-04: La factura del proveedor es")
	assert cre.aviso_del_total(None, D(1120)) == (
		"Total a pagar al proveedor: $1,120.00. Debe coincidir con el total a pagar de su comprobante de crédito fiscal."
	)
	assert cre.aviso_del_total(FACTURA, D(1)).endswith("de su factura.")


def test_falta_el_numero_del_documento_del_proveedor():
	for escrito in ("15", "S/N", UUID.lower()):
		assert cre.error_sin_numero(escrito, "Factura de proveedor No.") is None
	for vacio in (None, "", "  "):
		assert cre.error_sin_numero(vacio, "Factura de proveedor No.") == (
			"DTE-COMPRA-01: Falta el número de la factura o del crédito fiscal que dio el proveedor. Escríbelo en «Factura de proveedor "
			"No.». Si su documento no trae número, escribe S/N."
		)


def test_tipos_de_la_compra():
	def tipos(domiciliado, sujeto_excluido, con_retencion):
		return proveedores.tipos_de_la_compra(
			domiciliado=domiciliado, sujeto_excluido=sujeto_excluido, con_retencion=con_retencion
		)

	assert tipos(1, 1, None) == tipos(1, 1, (1, 1)) == ("14",)
	assert tipos(1, 0, (1, 1)) == ("07",)
	assert tipos(0, 1, None) == tipos(1, 0, None) == tipos(None, None, None) == ()


def test_representacion_grafica():
	c = rg.modelo({**rd.leer(rd.compacto(documento_cre())), "selloRecibido": "S"}, nombres)
	assert (c["tipo"], c["titulo_emisor"], c["titulo_receptor"]) == (
		"Comprobante de retención",
		"Emisor (agente de retención)",
		"Receptor (sujeto de retención)",
	)
	assert dict(zip(c["columnas"], c["items"][0]["celdas"], strict=True)) == {
		"N.º de ítem": 1,
		"Tipo de documento relacionado": "Comprobante de crédito fiscal",
		"Número de documento relacionado": UUID,
		"Fecha de generación del documento relacionado": "28/11/2026",
		"Descripción": "Compra ACC-PINV-2026-00001",
		"Monto sujeto a retención": "1,000.00",
		"IVA retenido": "10.00",
	}
	assert c["items"][0]["n"] == 1
	assert c["resumen"] == [("Total monto sujeto a retención", "1,000.00"), ("IVA generado 13 %", "0.00")]
	assert (c["titulo_total"], c["total"]) == ("Total IVA retenido", "10.00")
	assert "pagos" not in c and c["sin_relacionados"]


def test_un_documento_sin_numero():
	assert [cre.no_trae_numero(n) for n in ("S/N", " s/n ", "15", "", None)] == [
		True,
		True,
		False,
		False,
		False,
	]
