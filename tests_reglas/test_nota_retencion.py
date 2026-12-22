"""Nota de crédito sobre un comprobante de retención (ESP-012): cuándo se emite, armado, revisión, mensajes y representación
gráfica."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import estados, factura, invalidacion, nota_retencion, tipos, validacion
from erpnext_dte_sv.reglas import representacion as rg
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_cre import cre_del_trece, documento_cre
from tests_reglas.test_fe import EMISOR, IDENT
from tests_reglas.test_validacion_y_respuesta import CATALOGOS

EMISION = datetime.date(2026, 11, 15)
COMPRA = "ACC-PINV-2026-00001"
ORIGINAL = {
	"factura": "PINV-1",
	"tipo": "07",
	"estado": estados.PROCESADO,
	"mismo_cliente": True,
	"mismo_ambiente": True,
}


def nota(base="200.00", quedan="10.00", original=None):
	return nota_retencion.armar(
		{
			"identificacion": {**IDENT, "numeroControl": "DTE-05-M001P001-000000000000009"},
			"emisor": EMISOR,
			"original": rd.leer(rd.compacto(original or documento_cre())),
			"base": D(base),
			"quedan": (D(quedan),),
			"compra": COMPRA,
		}
	)


def test_devolucion_de_doscientos():
	"""El ejemplo de ESP-012: se devuelven USD 200.00 de una compra de USD 1,000.00 con retención."""
	d, original = nota(), documento_cre()
	assert d["cuerpoDocumento"] == [
		{
			"numItem": 1,
			"tipoItem": 1,
			"numeroDocumento": original["identificacion"]["codigoGeneracion"],
			"cantidad": 1,
			"codigo": None,
			"codTributo": None,
			"uniMedida": 59,
			"descripcion": f"Devolución de la compra {COMPRA}: retención de IVA que se revierte",
			"precioUni": 200,
			"montoDescu": 0,
			"ventaNoSuj": 0,
			"ventaExenta": 0,
			"ventaGravada": 200,
			"tributos": None,
			"noGravado": 0,
			"ivaPerci": 0,
			"totalIva": 0,
			"ivaRete": 2,
		}
	]
	assert d["resumen"] == {
		"totalNoSuj": 0,
		"totalExenta": 0,
		"totalGravada": 200,
		"subTotalVentas": 200,
		"totalDescu": 0,
		"tributos": None,
		"montoTotalOperacion": 2,
		"ivaPerci": 0,
		"totalIva": 0,
		"ivaRete": 2,
		"totalNoGravado": 0,
		"totalPagar": 2,
		"totalLetras": "DOS 00/100 USD",
		"condicionOperacion": 1,
		"observaciones": None,
		"codigoRetencionMH": "22",
	}
	assert d["receptor"] == original["receptor"]
	assert d["documentoRelacionado"] == [
		{
			"tipoDocumento": "07",
			"tipoGeneracion": 2,
			"numeroDocumento": original["identificacion"]["codigoGeneracion"],
			"fechaEmision": original["identificacion"]["fecEmi"],
		}
	]
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []


def test_devolucion_a_un_no_inscrito():
	"""PMH-93: USD 100.00 de una compra con la retención del 13 %."""
	d = nota("100.00", "65.00", cre_del_trece())
	assert d["cuerpoDocumento"][0]["ivaRete"] == 13
	resumen = d["resumen"]
	assert (resumen["ivaRete"], resumen["totalPagar"], resumen["totalIva"]) == (13, 13, 0)
	assert resumen["codigoRetencionMH"] == "C4"
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	d["cuerpoDocumento"][0]["ivaRete"] = D("13.01")
	assert validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)[0] == (
		"cuerpoDocumento.0.ivaRete",
		"pasa del 13 % de la venta gravada de la línea",
	)


def test_fijos_coinciden_con_el_armado():
	d = nota()
	partes = {
		**d["documentoRelacionado"][0],
		**d["resumen"],
		**d["cuerpoDocumento"][0],
		**d,
		**d["identificacion"],
	}
	for campo, (valor, _) in nota_retencion.FIJOS.items():
		if campo in partes:
			assert str(partes[campo]) == str(valor), campo
	assert d["resumen"]["codigoRetencionMH"] == nota_retencion.FIJOS["codigoRetencionMH"][0]


@pytest.mark.parametrize(
	("codigo", "base", "queda", "retenido"),
	[
		("22", "200", "10", "2.00"),
		("22", "150.50", "10", "1.51"),
		("22", "150.50", "1.50", "1.50"),
		("22", "0.49", "1", "0.00"),
		("C4", "100", "65", "13.00"),
		("C4", "100", "12", "12.00"),
	],
)
def test_lo_que_revierte(codigo, base, queda, retenido):
	assert nota_retencion.ajuste(codigo, D(base), D(queda)) == D(retenido)


def test_cuando_no_lleva_nota():
	ultimo = datetime.date(2027, 2, 15)
	assert not nota_retencion.sin_nota(EMISION, ultimo, "22", D(200))
	assert nota_retencion.sin_nota(EMISION, ultimo + datetime.timedelta(1), "22", D(200))
	assert nota_retencion.sin_nota(EMISION, EMISION, "22", D(0))
	assert nota_retencion.sin_nota(EMISION, EMISION, "22", D("0.49"))
	assert not nota_retencion.sin_nota(EMISION, EMISION, "22", D("0.50"))
	assert not nota_retencion.sin_nota(EMISION, EMISION, "C4", D("0.49"))
	assert not nota_retencion.queda_la_devolucion_de_erpnext(ultimo, ultimo, (D("0.01"),))
	assert nota_retencion.queda_la_devolucion_de_erpnext(ultimo, ultimo, (D(0),))
	assert nota_retencion.queda_la_devolucion_de_erpnext(ultimo + datetime.timedelta(1), ultimo, (D(1),))
	assert factura.AJUSTE["07", "devolución"] == "05"


def test_por_acreditar():
	resumen = nota()["resumen"]
	notas = [("05", estados.PROCESADO, resumen), ("05", estados.RECHAZADO, resumen)]
	assert nota_retencion.por_acreditar(documento_cre()["resumen"], notas) == (8,)


def test_revision_de_los_montos():
	def problemas(parte, campo, monto):
		d = nota()
		(d["resumen"] if parte == "resumen" else d["cuerpoDocumento"][0])[campo] += D(monto)
		return validacion.reglas(rd.leer(rd.compacto(d)), CATALOGOS)

	no_es = "no es el IVA retenido de las líneas"
	assert problemas("linea", "ivaRete", "0.01") == [
		("cuerpoDocumento.0.ivaRete", "pasa del 1 % de la venta gravada de la línea"),
		("resumen.ivaRete", no_es),
		("resumen.montoTotalOperacion", no_es),
		("resumen.totalPagar", no_es),
	]
	assert len(problemas("linea", "ivaRete", "-0.01")) == 3
	for campo in ("ivaRete", "montoTotalOperacion", "totalPagar"):
		assert problemas("resumen", campo, "0.01") == [(f"resumen.{campo}", no_es)]


@pytest.mark.parametrize(
	("cambio", "texto"),
	[
		(
			{"mismo_cliente": False},
			"es de otro proveedor o de otra empresa. Usa el proveedor y la empresa de la compra original.",
		),
		(
			{"mismo_ambiente": False},
			"tiene su comprobante de retención en otro ambiente del MH: una nota se emite en el mismo ambiente.",
		),
		(
			{"estado": estados.RECHAZADO},
			"tiene un comprobante de retención que el MH rechazó. Corrige primero la compra.",
		),
		*(
			(
				{"estado": estado},
				"ya no tiene un comprobante de retención vigente. Consulta con tu contador cómo documentar la devolución.",
			)
			for estado in (estados.INVALIDADO, estados.DESCARTADO)
		),
	],
)
def test_error_original(cambio, texto):
	assert nota_retencion.error_original({**ORIGINAL, **cambio}) == f"DTE-NOTA-02: La compra PINV-1 {texto}"


def test_mensajes():
	assert nota_retencion.error_original(ORIGINAL) is None
	assert nota_retencion.error_plazo("PINV-1", EMISION, EMISION, EMISION) is None
	assert nota_retencion.error_tope("PINV-1", {"ivaRete": D("0.01")}, (D(1),)) is None
	assert nota_retencion.error_tope("PINV-1", {"ivaRete": D(0)}, (D(0),)) == (
		"DTE-NOTA-04: Las notas de crédito de la compra PINV-1 ya revirtieron todo el IVA que se le retuvo al proveedor, y esta "
		"devolución revertiría más. Revisa las cantidades y los precios de las devoluciones."
	)
	assert nota_retencion.aviso_sin_nota(
		{"devolucion": "PINV-2", "compra": "PINV-1", "emision": EMISION, "retenido": D(2)}
	) == (
		"DTE-CRE-06: La devolución PINV-2 no lleva nota de crédito: el comprobante de retención de la compra PINV-1 es del "
		"15/11/2026 y admitía notas hasta el 15/02/2027. La retención de $2.00 que se revierte se declara fuera del conector: "
		"consulta con tu contador."
	)
	assert nota_retencion.CRE_06 == "DTE-CRE-06"
	espera = "DTE-NOTA-05: La nota PINV-2 esperaba el sello del comprobante de retención de la compra PINV-1, y ese comprobante"
	assert nota_retencion.msg_original_rechazado("PINV-2", "PINV-1", estados.RECHAZADO) == (
		f"{espera} quedó Rechazado. Cancela la devolución, corrige la compra y crea la devolución de nuevo desde ella."
	)
	assert nota_retencion.msg_original_rechazado("PINV-2", "PINV-1", estados.INVALIDADO) == (
		f"{espera} quedó Invalidado. Cancela la devolución: ese comprobante ya no se ajusta."
	)
	assert nota_retencion.SECCION == {
		"titulo": "Notas sobre este comprobante de retención",
		"vacia": "Este comprobante de retención no tiene notas.",
		"referencia": "Número de control",
		"documento": "Devolución",
	}
	assert tipos.DE_AJUSTE["07"] is nota_retencion


def test_no_se_invalida_un_comprobante_con_nota():
	caso = {
		"es_admin": True,
		"puede_cancelar": True,
		"tipo": "07",
		"estado": estados.PROCESADO,
		"en_curso": False,
		"invalidar_hasta": None,
		"devolucion": "PINV-2",
		"otra_liquidacion": None,
	}
	assert invalidacion.por_que_no(caso) == (
		"DTE-INV-01: Este comprobante de retención tiene la nota PINV-2: primero invalida esa nota, o cancélala si no tiene "
		"sello del MH."
	)


def test_representacion_grafica():
	m = rg.modelo({**rd.leer(rd.compacto(nota())), "selloRecibido": "S"}, nombres)
	assert (m["titulo_emisor"], m["titulo_receptor"]) == (rg.AGENTE, rg.RETENIDO)
	assert m["total"] == "2.00"
	assert m["resumen"][-2:] == [("Monto total de la operación", "2.00"), ("Total IVA retenido", "2.00")]
	assert len(m["resumen"]) == 7
