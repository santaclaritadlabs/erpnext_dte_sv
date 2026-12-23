"""Nota de Remisión Electrónica (ESP-013): armado, apéndice, revisiones, validación local y representación gráfica."""

from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import nre, plazos, validacion
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_ccf import CLIENTE
from tests_reglas.test_fe import EMISOR, IDENT, l
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

CEMENTO = dict(importe=360, cantidad=40, precio=9)
CAMION = {"transporter_name": "Transportes Izalco", "vehicle_no": "C 123-456", "driver_name": "José Ramos"}


def documento_nre(lineas=None, **kw):
	return nre.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-04-M001P001-000000000000018"},
			"emisor": EMISOR,
			"receptor": rd.receptor(CLIENTE)[0],
			"titulo": nre.PROPIEDAD,
			"transporte": {},
			"relacionados": [],
			"lineas": lineas or [l(**CEMENTO)],
			"iva_incluido": False,
			**kw,
		}
	)


def problemas(documento):
	return validacion.revisar(rd.compacto(documento), CATALOGOS)


def test_cuarenta_bolsas_de_cemento():
	d = documento_nre(transporte=CAMION)
	assert problemas(d) == []
	(item,) = d["cuerpoDocumento"]
	assert (item["precioUni"], item["ventaGravada"], item["tributos"]) == (9, 360, ["20"])
	r = d["resumen"]
	assert (r["subTotal"], r["tributos"][0]["valor"], r["montoTotalOperacion"]) == (
		360,
		D("46.80"),
		D("406.80"),
	)
	assert r["totalLetras"] == "CUATROCIENTOS SEIS 80/100 USD"
	assert rd.total(r) == D("406.80")
	assert (
		rd.total({"montoTotalOperacion": 113, "total": 111}) == 111
	)  # el de una liquidación no es el de la operación
	assert (d["documentoRelacionado"], d["ventaTercero"]) == (None, None)
	assert (d["receptor"]["bienTitulo"], d["receptor"]["nombreComercial"]) == ("02", None)
	assert d["apendice"] == [
		{"campo": "transportista", "etiqueta": "Transportista", "valor": "Transportes Izalco"},
		{"campo": "placa", "etiqueta": "Placa", "valor": "C 123-456"},
		{"campo": "conductor", "etiqueta": "Conductor", "valor": "José Ramos"},
	]
	for campo in ("version", "tipoDte", "tipoModelo", "tipoOperacion", "tipoMoneda"):
		assert d["identificacion"][campo] == nre.FIJOS[campo][0]


def test_en_cero_sin_tributos():
	"""Una entrega sin precios (PMH-67), con la fila de IVA o sin ella."""
	for tasa in (13, 0):
		d = documento_nre([l(importe=0, cantidad=100, precio=0, tasa=tasa)], titulo=nre.OTROS)
		assert problemas(d) == []
		assert (d["cuerpoDocumento"][0]["tributos"], d["resumen"]["tributos"]) == (None, None)
		assert d["resumen"]["montoTotalOperacion"] == 0 and d["resumen"]["totalLetras"] == "CERO 00/100 USD"


def test_cuando_no_pide_la_fila_de_iva():
	casos = [
		([], False, True),
		([], True, False),
		([0], True, False),
		([], True, True),
		([13], False, True),
		([13], True, False),
	]
	assert [nre.sin_iva(t, con_precio=p, en_el_salvador=e) for t, p, e in casos] == [
		True,
		True,
		True,
		False,
		False,
		False,
	]


def test_exenta_y_descuento_de_la_entrega():
	d = documento_nre(
		[l(**CEMENTO), l(importe=100, cantidad=1, precio=100, tasa=0)], descuento=46, descuento_con_iva=False
	)
	assert problemas(d) == []
	r = d["resumen"]
	assert (r["descuExenta"], r["descuGravada"], r["subTotal"]) == (10, 36, 414)
	assert r["montoTotalOperacion"] == D("456.12")


@pytest.mark.parametrize("campo", CAMION)
def test_apendice_con_un_solo_dato(campo):
	(fila,) = nre.apendice({**dict.fromkeys(CAMION, " "), campo: "X" * 200})
	assert (fila["etiqueta"], fila["valor"]) == (nre.TRANSPORTE[campo][1], "X" * nre.MAX_VALOR)
	assert nre.apendice({}) is None


def test_error_cliente():
	def error(**kw):
		return nre.error_cliente({"receptor": rd.receptor({**CLIENTE, **kw})[0], "cliente": "Los Pinos"})

	assert error() is None and error(nrc=None, direccion=None) is None
	assert error(numero=None) == (
		"DTE-NRE-01: Para emitir la nota de remisión de una entrega a Los Pinos faltan su tipo de documento de identificación y su "
		"número de documento (NIT o DUI). Llénalos en el cliente, sección Facturación electrónica (MH)."
	)
	assert error(cod_actividad=None) == (
		"DTE-NRE-01: Para emitir la nota de remisión de una entrega a Los Pinos falta su actividad económica. Llénalo en el cliente, "
		"sección Facturación electrónica (MH). Si no tiene una actividad económica, elige la que le corresponda: «Empleados», "
		"«Estudiante» u «Otros»."
	)
	assert error(nombre="").startswith(
		"DTE-NRE-01: Para emitir la nota de remisión de una entrega a Los Pinos falta su nombre."
	)


def test_validacion_local():
	d = documento_nre()
	d["receptor"]["bienTitulo"] = "020"
	((ruta, _),) = problemas(d)
	assert validacion.etiqueta(ruta) == "Bienes remitidos a título de"
	d = documento_nre()
	d["cuerpoDocumento"][0]["tributos"] = None
	d["resumen"]["montoTotalOperacion"] = D(360)
	d["resumen"]["totalGravada"] = D(359)
	assert [ruta for ruta, _ in problemas(d)] == [
		"resumen.totalGravada",
		"resumen.subTotalVentas",
		"cuerpoDocumento.0.tributos",
		"resumen.tributos",
		"resumen.montoTotalOperacion",
	]


def test_de_donde_sale_y_plazos():
	assert conf.documentos_por_tipo()["04"] == ["nota de entrega", "transferencia de material"]
	assert not conf.sale_de("04", "Delivery Note", conf.DEVOLUCION)
	assert "04" in plazos.EN_DIAS_HABILES and "04" in conf.SIN_RETENCION
	assert ri.confirmacion("04", "N", "DN-1", "Delivery Note").count("la entrega DN-1 se cancela") == 1
	for mensaje in ("Sales Invoice X has already been submitted", "La factura X ya ha sido validada"):
		assert ri.pasos(mensaje, "Delivery Note").startswith(
			"cancela el documento que usa esta entrega; si es"
		)
		assert ri.pasos(mensaje, "Delivery Note", despues_del_sello=True).endswith("y después la entrega")


def test_representacion_grafica():
	archivo = {**documento_nre(transporte=CAMION), "selloRecibido": "S" * 40, "firmaElectronica": "x"}
	m = rg.modelo(archivo, lambda catalogo, codigo: f"{catalogo} {codigo}")
	assert (m["tipo"], m["titulo_total"], m["total"]) == (
		"Nota de remisión",
		"Monto total de la operación",
		"406.80",
	)
	assert m["receptor"][-1] == ("Bienes remitidos a título de", "titulo_de_bienes 02", False)
	assert ("Actividad económica", "Programación informática", True) in m["receptor"]
	assert m["apendice"] == [
		("Transportista", "Transportes Izalco"),
		("Placa", "C 123-456"),
		("Conductor", "José Ramos"),
	]
	assert (
		"Monto total de la operación" not in dict(m["resumen"])
		and dict(m["resumen"])["Sub total"] == "360.00"
	)
	assert not {"pagos", "condicion", "credito"} & m.keys()
	sin_transporte = {**documento_nre(), "selloRecibido": None}
	m = rg.modelo(sin_transporte, lambda *_: None)
	assert m["apendice"] == [] and m["receptor"][-1][1] == "02"  # sin nombre en el catálogo, el código
