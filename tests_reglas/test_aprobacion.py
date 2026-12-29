from datetime import date
from decimal import Decimal
from math import inf

import pytest

from erpnext_dte_sv.reglas import agentes, documento
from erpnext_dte_sv.reglas import aprobacion as r


@pytest.mark.parametrize(
	("que", "doctype", "tipo", "clase"),
	[
		(r.VALIDAR, "Sales Invoice", "03", "Comprobante de crédito fiscal"),
		(r.VALIDAR, "Sales Invoice", "01", "Factura"),
		(r.VALIDAR, "Sales Invoice", None, r.TODO),
		(r.VALIDAR, "Purchase Invoice", None, r.COMPRAS),
		(r.VALIDAR, "Purchase Invoice", "07", "Comprobante de retención"),
		(r.VALIDAR, "Journal Entry", None, r.PAGOS),
		(r.VALIDAR, "Stock Entry", None, r.INVENTARIO),
		(r.VALIDAR, "Stock Entry", "04", "Nota de remisión"),
		(r.ACTIVAR, "Bank Account", None, r.CUENTAS),
		(r.GUARDAR, "Item Price", None, r.DE_PRECIOS),
		(r.GUARDAR, "Contact", None, r.DE_FICHAS),
		(r.INVALIDAR, "DTE", "01", r.INVALIDACIONES),
		(r.CORREGIR_NOTA, "DTE", "04", r.INVALIDACIONES),
	],
)
def test_la_fila_que_le_toca(que, doctype, tipo, clase):
	assert r.clase(que, doctype, tipo) == clase
	assert clase in r.FILAS


def test_la_fila_mas_especifica_gana():
	todo, ventas, suplente = (
		{"que": q, "quien": p} for q, p in ((r.TODO, "a"), ("Factura", "b"), ("Factura", "c"))
	)
	assert r.filas_que_aplican([todo, ventas, suplente], "Factura") == [ventas, suplente]
	assert r.filas_que_aplican([todo, ventas], r.PAGOS) == [todo]
	assert r.filas_que_aplican([ventas], r.PAGOS) == []


def test_se_ofrecen_los_tipos_que_el_emisor_emite():
	assert r.opciones(["01"])[:3] == [r.TODO, "Factura", r.INVALIDACIONES]
	assert r.opciones(r.DE_UN_DTE) == list(r.FILAS)


def test_el_permiso_que_pide_cada_fila():
	assert r.permisos(r.TODO) == []
	assert r.permisos("Nota de remisión") == [("Delivery Note", "submit"), ("Stock Entry", "submit")]
	assert r.permisos(r.CUENTAS) == [("Bank Account", "write")]
	assert r.permisos(r.COMPRAS) == [("Purchase Invoice", "submit")]
	assert ("Item Price", "write") in r.permisos(r.DE_PRECIOS)
	assert r.permisos(r.DE_FICHAS) == [("Customer", "write"), ("Item", "write"), ("Supplier", "write")]
	assert ("Sales Invoice", "cancel") in r.permisos(r.INVALIDACIONES)
	assert all(r.permisos(fila) for fila in r.FILAS if fila != r.TODO)


def test_el_asunto():
	ccf = "Comprobante de crédito fiscal electrónico"
	assert (
		r.asunto(r.VALIDAR, ccf, "Comercial Ejemplo", 113) == f"Aprobar {ccf} · Comercial Ejemplo · $113.00"
	)
	assert r.asunto(r.INVALIDAR, ccf, "Comercial Ejemplo", None) == f"Invalidar {ccf} · Comercial Ejemplo"
	assert r.asunto(r.ACTIVAR, "Bank Account", "Proveedor", 0) == "Activar la cuenta bancaria · Proveedor"
	assert len(r.asunto(r.VALIDAR, "x" * 200, None, None)) == 140


def test_los_textos():
	assert (
		r.SIN_APROBADOR
		== "[DTE-APROBAR-01] Nadie puede aprobar esto. Agrega en Emisor DTE, «Quién aprueba», a alguien que en ERPNext pueda validarlo y leer sus artículos."
	)
	assert r.msg_otro_aprueba(["Ana", "Luis"]) == (
		"[DTE-APROBAR-02] Este documento lo hizo un agente. Lo aprueba Ana o Luis."
	)
	assert r.msg_otro_aprueba([]) == (
		"[DTE-APROBAR-02] Este documento lo hizo un agente. Lo aprueba quien figure en Emisor DTE, «Quién aprueba»."
	)
	assert r.CAMBIO == (
		"[DTE-APROBAR-03] El documento o sus datos cambiaron después de pedir la aprobación. Hay que pedirla de nuevo."
	)
	assert r.msg_no_puede_aprobar("ana@example.com", "Factura") == (
		"[DTE-APROBAR-05] ana@example.com no puede aprobar «Factura»: es un agente, está desactivado o le falta el permiso en ERPNext."
	)
	assert r.msg_sin_revisar("Comercial Ejemplo") == (
		"[DTE-APROBAR-04] Comercial Ejemplo lo creó un agente y nadie lo ha revisado. Ábrelo y márcalo como revisado."
	)
	assert r.msg_pago_de_otros("ACC-PAY-1") == (
		"[DTE-APROBAR-06] La factura y su pago ACC-PAY-1 los aprueban personas distintas. Pide primero la aprobación del pago y, cuando "
		"esté validado, la de la factura."
	)
	assert r.con_su_pago("Factura") == "Factura y su pago"
	assert r.msg_no_se_propone("Cuenta") == "«Cuenta» no se propone: lo cambia una persona."
	assert r.msg_ya_resuelta(r.ANULADA) == "Esta solicitud ya está anulada."


def test_una_solicitud_de_cambios_es_de_una_sola_clase():
	assert r.clase_de_los_cambios(["Item Price", "Pricing Rule"]) == (r.DE_PRECIOS, None)
	assert r.clase_de_los_cambios(["Customer", "Address"]) == (r.DE_FICHAS, None)
	assert r.clase_de_los_cambios(["Customer", "Item Price"]) == (None, r.MEZCLA)
	assert r.clase_de_los_cambios([]) == (None, r.SIN_CAMBIOS)
	for ajeno in ("Bank Account", "User", "Sales Invoice"):
		assert r.clase_de_los_cambios(["Customer", ajeno]) == (None, r.msg_no_se_propone(ajeno))


def test_cuanto_cambia_un_precio():
	assert r.variacion(100, 105) == r.variacion(-100, -95) == 0.05
	assert r.variacion(100.0, 0) == 1
	assert r.variacion(10, 30) == 2
	for anterior, nuevo in ((0, 5), (None, 5), ("a", "b"), (5, "b")):
		assert r.variacion(anterior, nuevo) == inf


def test_que_necesita_aprobacion():
	def necesita(doctype, proposito=None, tipo=None, es_devolucion=0):
		return agentes.necesita_aprobacion(doctype, proposito, con_dte=tipo, es_devolucion=es_devolucion)

	assert necesita("Sales Invoice") and necesita("Payment Entry")
	assert not necesita("Delivery Note") and necesita("Delivery Note", tipo="04")
	assert not necesita("Stock Entry", "Material Receipt") and necesita("Stock Entry", "Material Issue")
	assert necesita("Stock Entry", "Material Transfer", "04")
	assert not necesita("Purchase Receipt") and necesita("Purchase Receipt", es_devolucion=1)


def test_lo_que_dice_el_dte_sin_su_numero():
	copia = documento.compacto({"identificacion": {"numeroControl": "1"}, "resumen": {"totalPagar": 113}})
	assert documento.sin_identificacion(copia) == {"resumen": {"totalPagar": 113}}


def test_el_pago_que_se_registra_con_la_factura():
	sirve = {
		"nombre": "ACC-PAY-1",
		"de_agente": 1,
		"mismos": True,
		"sentido": True,
		"filas": 0,
		"montos": [100, 100],
	}
	assert r.error_pago(sirve) is None
	for malo in (
		{"de_agente": 0},
		{"mismos": False},
		{"sentido": False},
		{"filas": 1},
		{"montos": [100, 100.01]},
	):
		assert r.error_pago({**sirve, **malo}) == (
			"[DTE-APROBAR-07] El pago ACC-PAY-1 no se puede registrar con esta factura. Tiene que ser un borrador hecho por un agente, "
			"de la misma empresa y del mismo cliente o proveedor, por el monto exacto que la factura le aplica, y sin otras facturas, "
			"deducciones ni impuestos. Si necesita algo de eso, pide primero la aprobación del pago."
		)


def test_huella_del_mismo_monto():
	iguales = [{"monto": m, "hoy": date(2026, 12, 28)} for m in (0, 0.0, -0.0, Decimal("0"), Decimal("0.00"))]
	assert len({r.huella(v) for v in iguales}) == 1
	assert r.huella([{"a": 1, "b": 2}]) == r.huella([{"b": Decimal("2.0"), "a": 1.0}])
	distintos = [0, 0.01, "0", "0.0", None, True, [0], date(2026, 12, 28), date(2026, 12, 29), 1, 1.00000001]
	assert len({r.huella(v) for v in distintos}) == len(distintos)
