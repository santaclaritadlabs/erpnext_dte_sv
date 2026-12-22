"""Evento de Retorno (ESP-010): armado sobre una factura, cuándo se emite, representación gráfica e invalidación."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, factura, notas, retorno, tipos, validacion
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_fe import EMISOR, IDENT, doc, l
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

FACTURA = "0B3D2C1A-0000-4000-8000-0000000000AB"
FECHA = datetime.date(2026, 12, 19)
SIN_NUMERO = {campo: valor for campo, valor in IDENT.items() if campo != "numeroControl"}


def original(lineas=None, **kw):
	d = doc(lineas or [l(113)], **kw)
	d["identificacion"]["codigoGeneracion"] = FACTURA
	return rd.leer(rd.compacto(d))


def er(lineas=None, **kw):
	return retorno.armar(
		{
			"identificacion": SIN_NUMERO,
			"emisor": {**EMISOR, "codEstableMH": "M001", "codPuntoVentaMH": "P002"},
			"original": kw.pop("original", None) or original(),
			"lineas": lineas or [l("-56.50", cantidad=-1)],
			"iva_incluido": True,
			**kw,
		}
	)


def problemas(d):
	return validacion.revisar(rd.compacto(d), CATALOGOS)


def test_una_licuadora_defectuosa():
	"""El ejemplo de la especificación: 56.50 con 6.50 de IVA incluido."""
	o = original()
	d = er(original=o)
	(c,), r = d["cuerpoDocumento"], d["resumen"]
	assert (c["ventaGravada"], c["ivaItem"], c["codigoGeneracion"]) == (D("56.50"), D("6.50"), FACTURA)
	assert (r["montoTotalOperacion"], r["totalIva"], r["totalPagar"]) == (D("56.50"), D("6.50"), D("56.50"))
	assert r["totalLetras"] == "CINCUENTA Y SEIS 50/100 USD"
	assert [c[campo] for campo in ("compra", "seguro", "flete", "reteRenta", "ivaRete")] == [0] * 5
	assert [r[campo] for campo in (*retorno.EN_CERO, *retorno.CARGOS.values())] == [0] * 5
	assert d["identificacion"] == {
		**SIN_NUMERO,
		"version": 1,
		"tipoEvento": "18",
		"tipoModelo": 1,
		"tipoOperacion": 1,
		"tipoContingencia": None,
		"motivoContin": None,
		"fusion": None,
		"tipoMoneda": "USD",
	}
	assert d["documentoRelacionado"] == [
		{
			"tipoDocumento": "01",
			"codigoGeneracion": FACTURA,
			"fechaEmision": o["identificacion"]["fecEmi"],
		}
	]
	assert d["emisor"] == {
		"nit": EMISOR["nit"],
		"nombre": EMISOR["nombre"],
		"codEstableMH": "M001",
		"codEstable": None,
		"codPuntoVentaMH": "P002",
		"codPuntoVenta": None,
		**dict.fromkeys(("recintoFiscal", "tipoRegimen", "regimen", "tipoItemExpor")),
	}
	assert d["documento"] == {
		"tipoDocumento": None,
		"numDocumento": None,
		"nombre": "Cliente",
		"codPais": None,
		"nombrePais": None,
		"telefono": None,
		"correo": "cliente@example.com",
	}
	assert (d["ventaTercero"], d["compraTercero"], d["apendice"]) == (None, None, None)
	assert problemas(d) == []


def test_una_factura_sin_receptor():
	o = original()
	o["receptor"] = None
	d = er(original=o)
	assert set(d["documento"].values()) == {None} and problemas(d) == []


def test_la_retencion_sigue_a_la_factura():
	"""1 % de cada línea sin IVA, sin el mínimo de USD 100; una línea exenta no lleva."""
	d = er(
		[l("-56.50", cantidad=-1), l("-11.30", cantidad=-1), l(-5, tasa=0, cantidad=-1)],
		agente_retencion=True,
	)
	assert [c["ivaRete"] for c in d["cuerpoDocumento"]] == [D("0.50"), D("0.10"), 0]
	assert (d["resumen"]["ivaRete"], d["resumen"]["totalPagar"]) == (D("0.60"), D("72.20"))
	assert problemas(d) == []


def test_la_retencion_del_retorno_total_es_la_de_la_factura():
	"""Redondeada línea por línea daría 35.22."""

	def lineas(signo):
		ventas = ((5, "480.03", 13), (1, "185.67", 13), (1, "935.58", 13), (6, "487.16", 0))
		return [l(signo * n * D(p), cantidad=signo * n, precio=p, tasa=tasa) for n, p, tasa in ventas]

	sin_iva = {"agente_retencion": True, "iva_incluido": False}
	d = er(lineas(-1), original=original(lineas(1), **sin_iva), **sin_iva)
	assert original(lineas(1), **sin_iva)["resumen"]["ivaRete"] == d["resumen"]["ivaRete"] == D("35.21")
	assert [c["ivaRete"] for c in d["cuerpoDocumento"]] == [D("24.00"), D("1.86"), D("9.35"), 0]
	assert problemas(d) == []


def test_retorno_de_lineas_exentas():
	d = er([l(-5, tasa=0, cantidad=-1)], agente_retencion=True)
	assert (d["cuerpoDocumento"][0]["ivaRete"], d["resumen"]["ivaRete"]) == (0, 0) and problemas(d) == []


def test_precios_sin_iva():
	(c,) = er([l(-50, cantidad=-1)], iva_incluido=False)["cuerpoDocumento"]
	assert (c["precioUni"], c["ventaGravada"], c["ivaItem"]) == (D("56.50"), D("56.50"), D("6.50"))


def test_la_devolucion_completa_no_pasa_por_un_centavo():
	lineas = [l("-22.60", cantidad=-2, precio="11.30"), l("-10.01", cantidad=-1)]
	d = er(lineas, quedan=(D("32.60"),))
	assert [(c["ventaGravada"], c["montoDescu"]) for c in d["cuerpoDocumento"]] == [
		(D("22.59"), D("0.01")),
		(D("10.01"), 0),
	]
	assert d["resumen"]["montoTotalOperacion"] == D("32.60") and problemas(d) == []
	(c,) = er([l(-50, cantidad=-1)], iva_incluido=False, quedan=(D("56.49"),))["cuerpoDocumento"]
	assert c["ventaGravada"] == D("56.49")
	for quedan in ("32.59", "32.61", "50"):
		assert er(lineas, quedan=(D(quedan),))["resumen"]["montoTotalOperacion"] == D("32.61")


def test_problemas_propios_del_retorno():
	d = er()
	d["cuerpoDocumento"][0]["codigoGeneracion"] = FACTURA.replace("0B", "FF")
	d["cuerpoDocumento"][0]["ivaItem"] = D(1)
	d["resumen"]["ivaRete"] = D(1)
	assert {ruta for ruta, _ in problemas(d)} == {
		"cuerpoDocumento.0.codigoGeneracion",
		"cuerpoDocumento.0.ivaItem",
		"resumen.totalIva",
		"resumen.totalPagar",
		"resumen.ivaRete",
	}
	assert validacion.etiqueta("documento.telefono") == "Datos del cliente en la factura original"
	sin_codigo = er(emisor={**EMISOR, "codEstableMH": None, "codPuntoVentaMH": "P001"})
	assert [ruta for ruta, _ in problemas(sin_codigo)] == ["emisor.codEstableMH"]


ORIGINAL = {
	"condicion": conf.DEVOLUCION,
	"factura": "SINV-1",
	"tipo": "01",
	"mismo_cliente": True,
	"mismo_ambiente": True,
	"estado": estados.PROCESADO,
}


@pytest.mark.parametrize(
	"cambio,texto",
	[
		(
			{"mismo_cliente": False},
			"es de otro cliente o de otra empresa. Usa el cliente y la empresa de la factura original.",
		),
		(
			{"mismo_ambiente": False},
			"tiene su DTE en otro ambiente del MH, y un retorno se emite en el mismo ambiente.",
		),
		({"estado": estados.RECHAZADO}, "tiene un DTE que el MH rechazó. Corrige primero la factura."),
		({"estado": estados.INVALIDADO}, "tiene el DTE invalidado: ya no admite un retorno."),
		(
			{"estado": estados.DESCARTADO},
			"no tiene un DTE emitido, y un retorno solo se hace sobre uno. Consulta con tu contador cómo documentar la "
			"devolución.",
		),
	],
)
def test_error_original(cambio, texto):
	assert retorno.error_original({**ORIGINAL, **cambio}) == f"DTE-RET-01: La factura SINV-1 {texto}"


def test_todo_original_tiene_su_ajuste_o_su_mensaje():
	"""Un tipo de DTE nuevo que no diga con qué se ajusta detiene esta prueba, no la devolución de una persona."""
	for tipo in tipos.REGLAS:
		documentos = {doctype for doctype, _, t in conf.ORIGENES if t == tipo}
		for condicion in (conf.DEVOLUCION, conf.DEBITO):
			if not any(factura.sujeta(1, doctype, condicion) for doctype in documentos):
				continue  # ERPNext no crea ese documento, o el conector no lo revisa
			mensaje = tipos.DE_AJUSTE.get(tipo, notas).error_original(
				{**ORIGINAL, "tipo": tipo, "condicion": condicion}
			)
			mensaje = mensaje or notas.error_sin_nota_de_debito(condicion, "SINV-1", tipo)
			assert bool(mensaje) != ((tipo, condicion) in factura.AJUSTE), (tipo, condicion)


def test_original_que_se_puede_retornar():
	for estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA, estados.PROCESADO):
		assert retorno.error_original({**ORIGINAL, "estado": estado}) is None


def test_retornar_hasta():
	"""El más próximo entre tres meses desde la emisión (24 con medicamentos) y tres meses desde el sello."""

	def limite(sello=None, actividad="62010"):
		return retorno.limite(FECHA, sello, actividad)

	fin = datetime.time(23, 59, 59)
	assert limite() == limite(FECHA) == datetime.datetime.combine(datetime.date(2027, 3, 19), fin)
	assert limite(datetime.date(2026, 12, 18)).date() == datetime.date(2027, 3, 18)
	assert limite(datetime.date(2026, 12, 20)).date() == datetime.date(2027, 3, 19)
	assert limite(actividad="46484").date() == datetime.date(2028, 12, 19)
	assert limite(datetime.date(2026, 12, 20), "46484").date() == datetime.date(2027, 3, 20)


def test_error_plazo():
	hasta = datetime.date(2027, 3, 19)
	assert retorno.error_plazo("SINV-1", FECHA, hasta, hasta) is None
	assert retorno.error_plazo("SINV-1", FECHA, datetime.date(2027, 3, 20), hasta) == (
		"DTE-RET-02: La factura SINV-1 es del 19/12/2026 y admitía retornos hasta el 19/03/2027. Consulta con tu contador "
		"cómo documentar esta devolución."
	)


def test_tope_de_los_retornos():
	factura, uno = original()["resumen"], er()["resumen"]
	otros = [("18", estados.PROCESADO, uno), ("18", estados.RECHAZADO, uno), ("18", estados.INVALIDADO, uno)]
	assert retorno.por_acreditar(factura, []) == (D("113.00"),)
	assert retorno.por_acreditar(factura, otros) == (D("56.50"),)
	assert retorno.error_tope("SINV-1", uno, (D("56.50"),)) is None
	assert retorno.error_tope("SINV-1", uno, (D("56.49"),)) == (
		"DTE-RET-03: Este retorno es por USD 56.50 y a la factura SINV-1 le quedan USD 56.49 por retornar. Reduce las "
		"cantidades o los precios del retorno."
	)


def test_la_factura_que_no_tuvo_sello():
	assert retorno.msg_original_rechazado("SINV-2", "SINV-1", estados.RECHAZADO) == (
		"DTE-RET-04: El retorno SINV-2 esperaba el sello de la factura SINV-1, y su DTE quedó Rechazado. Cancela la "
		"devolución, corrige la factura y crea la devolución de nuevo desde ella."
	)
	assert retorno.msg_original_rechazado("SINV-2", "SINV-1", estados.INVALIDADO) == (
		"DTE-RET-04: El retorno SINV-2 esperaba el sello de la factura SINV-1, y su DTE quedó Invalidado. Cancela la "
		"devolución: esa factura ya no admite un retorno."
	)


def test_titulo_y_seccion():
	assert conf.titulo("18", None, "Ana") == "ER · Ana"
	assert conf.titulo("18", "Pendiente", "Ana") == "ER · Pendiente · Ana"
	assert set(retorno.SECCION) == set(notas.SECCION)


def test_representacion_grafica():
	"""Los campos A y B del Anexo III, sin lo que un evento no lleva."""
	d = rd.leer(rd.compacto(er(agente_retencion=True)))
	m = rg.modelo({**d, "selloRecibido": "SELLO"}, nombres)
	assert (m["evento"], m["tipo"], m["numero_control"]) == (True, "Evento de Retorno", None)
	assert [a for a, _ in m["identificacion"]][:2] == ["Fecha del evento", "Hora del evento"]
	assert m["emisor"] == {
		"nombre": EMISOR["nombre"],
		"iniciales": "EP",
		"nit": EMISOR["nit"],
		"establecimiento": "M001 · punto de venta P002",
	}
	assert m["receptor"] == [
		("Nombre", "Cliente", False),
		("Tipo de documento de identificación", rg.GUION, False),
		("Número de documento de identificación", rg.GUION, False),
		("Correo electrónico", "cliente@example.com", True),
	]
	assert m["relacionados"] == [("Factura", FACTURA, "18/12/2026")]
	assert m["extras"] == ["Compras a sujetos excluidos", "IVA retenido"]
	(linea,) = m["items"]
	assert (linea["extras"], linea["codigo_dte"], linea["montos"][-1]) == (["0.00", "0.50"], FACTURA, "56.50")
	assert m["resumen"] == [
		("Total de operaciones no sujetas", "0.00"),
		("Total de operaciones exentas", "0.00"),
		("Total de operaciones gravadas", "56.50"),
		("Total compras a sujetos excluidos", "0.00"),
		("Suma de operaciones", "56.50"),
		("Total cargos/abonos que no afectan la base imponible", "0.00"),
		("Monto total de la operación", "56.50"),
		("IVA 13% (informativo, incluido en ventas gravadas)", "6.50"),
		("Total IVA retenido", "−0.50"),
	]
	assert (m["total"], m["letras"]) == ("56.00", "CINCUENTA Y SEIS 00/100 USD")
	d["documento"].update(nombre=None, correo=None, telefono="2222-0000")  # el teléfono es opcional
	sin_cliente = rg.modelo({**d, "selloRecibido": None}, nombres)
	assert sin_cliente["receptor"][0] == ("Nombre", rg.GUION, False) and len(sin_cliente["receptor"]) == 3
	d["documento"].update(tipoDocumento="13", numDocumento="012345678")
	assert ("Tipo de documento de identificación", "DUI", False) in rg.modelo(
		{**d, "selloRecibido": None}, nombres
	)["receptor"]
	assert rg.resumen_del_retorno(er()["resumen"])[-1][0].startswith("IVA 13%")


def test_invalidar_un_retorno():
	"""Sin número de control ni reemplazo, y con los códigos del MH del emisor del retorno."""
	d = er()
	d["emisor"] |= {"telefono": EMISOR["telefono"], "correo": EMISOR["correo"]}
	persona = ("Ana Pérez", "13", "012345678")
	solicitud = {
		"tipo": ri.ERROR,
		"descripcion": "Cantidad equivocada",
		"reemplazo": None,
		"realiza": persona,
		"solicita": persona,
	}
	e = rd.leer(rd.compacto(ri.evento(FACTURA, datetime.datetime(2026, 12, 19, 9), d, "S" * 40, solicitud)))
	assert ri.problemas(e) == []
	assert (e["emisor"]["codEstableMH"], e["emisor"]["codPuntoVentaMH"]) == ("M001", "P002")
	assert (e["documento"]["tipoDte"], e["documento"]["numeroControl"], e["documento"]["nombre"]) == (
		"18",
		None,
		"Cliente",
	)
	m = rg.modelo_evento({**e, "selloRecibido": "S"}, nombres)
	assert dict(m["aplicacion"])["Tipo de DTE"] == "18 · Evento de Retorno"
	assert dict(m["aplicacion"])["Número de control"] == rg.GUION
