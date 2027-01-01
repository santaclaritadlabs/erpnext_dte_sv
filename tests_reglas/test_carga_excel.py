"""Las filas de cada Excel de la carga (ESP-026)."""

from decimal import Decimal

from erpnext_dte_sv.reglas import carga_excel as reglas
from erpnext_dte_sv.reglas.carga_excel import FALTA, Igual, PorRevisar

RECIBIDO = {"tipo_dte": "03", "codigo": "COD", "fecha_emision": "2026-12-30", "hora": "10:00:00"}
CONOCIDO = {
	"empresa": "E",
	"proveedor": "P",
	"articulos": {"X-1": "A-1"},
	"cuenta_de_iva": "IVA - E",
	"plantilla_sin_iva": "Exento - E",
	"original": "FC-1",
	"mueve_existencias": 1,
	"dia_del_dano": None,
	"retencion": None,
}
JSON = {
	"cuerpoDocumento": [
		{"codigo": "X-1", "descripcion": "Uno", "cantidad": 3, "ventaGravada": 10},
		{
			"codigo": "X-2",
			"descripcion": "Dos",
			"cantidad": 2,
			"ventaExenta": 1,
			"ventaNoSuj": 2,
			"noGravado": 4,
		},
		{"descripcion": "Sin cantidad", "ventaGravada": 5},
	],
	"resumen": {
		"tributos": [
			{"codigo": "20", "valor": 1.95},
			{"codigo": "59", "descripcion": "Turismo", "valor": 0.5},
		],
		"ivaPerci1": 0.15,
	},
}
CABECERA = {
	"supplier": "P",
	"company": "E",
	"set_posting_time": 1,
	"posting_date": PorRevisar("2026-12-30"),
	"posting_time": "10:00:00",
	"bill_no": "COD",
	"bill_date": "2026-12-30",
	"dte_documento_proveedor": "Comprobante de crédito fiscal",
	"update_stock": 1,
	"Recuperada": None,
}


def test_una_compra_con_todo():
	fija = {"taxes.category": "Total", "taxes.add_deduct_tax": "Add"}
	assert reglas.compra(JSON, RECIBIDO, CONOCIDO) == [
		{
			**CABECERA,
			"items.item_code": "A-1",
			"items.description": "Uno",
			"items.qty": Decimal(3),
			"items.rate": Decimal(10) / 3,
			**fija,
			"taxes.charge_type": "On Net Total",
			"taxes.account_head": "IVA - E",
			"taxes.rate": Decimal(13),
			"taxes.description": "IVA",
		},
		{
			"items.item_code": FALTA,
			"items.description": "Dos",
			"items.qty": Decimal(2),
			"items.rate": Decimal("3.5"),
			"items.item_tax_template": "Exento - E",
			**fija,
			"taxes.charge_type": "Actual",
			"taxes.account_head": FALTA,
			"taxes.tax_amount": Decimal("0.5"),
			"taxes.description": "Turismo",
		},
		{
			"items.item_code": FALTA,
			"items.description": "Sin cantidad",
			"items.qty": Decimal(1),
			"items.rate": Decimal(5),
			**fija,
			"taxes.charge_type": "Actual",
			"taxes.account_head": FALTA,
			"taxes.tax_amount": Decimal("0.15"),
			"taxes.description": "IVA percibido",
		},
	]


def test_lo_que_erpnext_no_conoce_queda_por_completar():
	nada = dict.fromkeys(CONOCIDO) | {"empresa": "E", "articulos": {}}
	una, otra, _ = reglas.compra(JSON, RECIBIDO, nada)
	assert una["supplier"] is una["items.item_code"] is una["taxes.account_head"] is FALTA
	assert otra["items.item_tax_template"] is FALTA
	assert reglas.compra({}, RECIBIDO | {"tipo_dte": "11"}, CONOCIDO) == [
		CABECERA | {"dte_documento_proveedor": "Otro"}
	]


def test_una_linea_sin_monto_no_lleva_plantilla():
	assert "items.item_tax_template" not in reglas.compra({"cuerpoDocumento": [{}]}, RECIBIDO, CONOCIDO)[0]


def test_una_nota_de_credito_va_en_negativo_y_con_su_compra():
	json_ = JSON | {"resumen": JSON["resumen"] | {"descuGravada": 1, "descuExenta": 2, "descuNoSuj": 3}}
	una, otra, _ = reglas.compra(json_, RECIBIDO | {"tipo_dte": "05"}, CONOCIDO)
	assert una["supplier"] == "P"
	assert (una["is_return"], una["return_against"], una["items.qty"], una["taxes.rate"]) == (
		1,
		"FC-1",
		-3,
		13,
	)
	assert (una["apply_discount_on"], una["discount_amount"], otra["taxes.tax_amount"]) == (
		"Net Total",
		-6,
		Decimal("-0.5"),
	)
	assert reglas.compra(json_, RECIBIDO, CONOCIDO)[0]["discount_amount"] == 6
	assert (
		reglas.compra(JSON, RECIBIDO | {"tipo_dte": "05"}, CONOCIDO | {"original": None})[0]["return_against"]
		is FALTA
	)


def test_el_proveedor():
	emisor = {"emisor": {"nombre": "Nuevo", "nrc": "123"}}
	assert reglas.proveedor(emisor, "06140101901012") == {
		"supplier_name": "Nuevo",
		"supplier_type": FALTA,
		"supplier_group": FALTA,
		"country": "El Salvador",
		"tax_id": "06140101901012",
		"dte_nrc": "123",
	}
	assert reglas.proveedor({}, "012345678")["supplier_type"] == "Individual"


def test_el_pago_de_una_compra():
	factura = {
		"doctype": "Purchase Invoice",
		"name": "N",
		"company": "E",
		"persona": "P",
		"cuenta": "C",
		"outstanding_amount": 5,
	}
	assert reglas.pago(factura) == {
		"payment_type": "Pay",
		"company": "E",
		"party_type": "Supplier",
		"party": "P",
		"posting_date": FALTA,
		"paid_from": FALTA,
		"paid_to": "C",
		"paid_amount": FALTA,
		"received_amount": Igual("paid_amount"),
		"source_exchange_rate": 1,
		"target_exchange_rate": 1,
		"reference_no": FALTA,
		"reference_date": Igual("posting_date"),
		"references.reference_doctype": "Purchase Invoice",
		"references.reference_name": "N",
		"references.outstanding_amount": 5,
		"references.allocated_amount": Igual("paid_amount"),
	}


def test_hacia_donde_va_el_dinero():
	"""Una venta se cobra y su devolución se paga; al revés en una compra. Lo que se aplica va en negativo en las devoluciones."""
	factura = {"name": "N", "company": "E", "persona": "P", "cuenta": "C"}
	for doctype, saldo, tipo, cuenta, signo in (
		("Sales Invoice", 0.5, "Receive", "paid_from", ""),
		("Sales Invoice", 0, "Receive", "paid_from", ""),
		("Sales Invoice", -5, "Pay", "paid_to", "-"),
		("Purchase Invoice", -5, "Receive", "paid_from", "-"),
	):
		pago = reglas.pago(factura | {"doctype": doctype, "outstanding_amount": saldo})
		assert (pago["payment_type"], pago[cuenta]) == (tipo, "C")
		assert pago["paid_to" if cuenta == "paid_from" else "paid_from"] is FALTA
		assert pago["references.allocated_amount"] == Igual("paid_amount", signo)
		assert pago["party_type"] == ("Customer" if doctype == "Sales Invoice" else "Supplier")


PROPIO = {"name": "COD", "fecha_emision": "2026-12-30"}
DEL_PROPIO = {
	"supplier": "P",
	"company": "E",
	"set_posting_time": 1,
	"posting_date": "2026-12-30",
	"posting_time": "10:00:00",
	"dte_recuperado": "COD",
	"Recuperada": "R",
	"update_stock": 1,
}


def test_la_compra_a_un_sujeto_excluido_y_su_devolucion():
	linea = {"codigo": "A-1", "descripcion": "Uno", "cantidad": Decimal(2), "compra": 10}
	json_ = {
		"identificacion": {"horEmi": "10:00:00"},
		"cuerpoDocumento": [linea, linea | {"codigo": None}],
		"resumen": {"descu": 3},
	}
	esperado = {"items.description": "Uno", "items.qty": 2, "items.rate": 5}
	assert reglas.compra_propia(json_, PROPIO | {"tipo_dte": "14"}, CONOCIDO) == [
		{
			**DEL_PROPIO,
			"apply_discount_on": "Net Total",
			"discount_amount": 3,
			**esperado,
			"items.item_code": "A-1",
		},
		{**esperado, "items.item_code": FALTA},
	]
	json_["resumen"]["reteRenta"] = 1
	con_renta = reglas.compra_propia(json_, PROPIO | {"tipo_dte": "14"}, CONOCIDO)[0]
	assert con_renta["dte_constancia_entregada"] is FALTA
	sin_nada = CONOCIDO | {"original": None, "proveedor": None}
	primera = reglas.compra_propia(json_, PROPIO | {"tipo_dte": "18"}, sin_nada)[0]
	assert (primera["is_return"], primera["return_against"], primera["supplier"]) == (1, FALTA, FALTA)
	assert (primera["items.qty"], primera["discount_amount"]) == (-2, -3)


def test_la_compra_de_la_que_solo_quedo_el_comprobante_de_retencion():
	linea = {"numeroDocumento": "15", "fechaEmision": "2026-12-29", "tipoDte": "03", "montoSujetoGrav": 100}
	json_ = {"identificacion": {"horEmi": "10:00:00"}, "cuerpoDocumento": [linea], "resumen": {}}
	(fila,) = reglas.compra_propia(json_, PROPIO | {"tipo_dte": "07"}, CONOCIDO)
	assert fila == {
		**DEL_PROPIO,
		"bill_no": "15",
		"bill_date": "2026-12-29",
		"dte_documento_proveedor": "Comprobante de crédito fiscal",
		"items.item_code": FALTA,
		"items.description": FALTA,
		"items.qty": 1,
		"items.rate": 100,
		"taxes.category": "Total",
		"taxes.add_deduct_tax": "Add",
		"taxes.charge_type": "On Net Total",
		"taxes.account_head": "IVA - E",
		"taxes.rate": 13,
		"taxes.description": "IVA",
	}

	linea["tipoDte"] = "99"
	(fila,) = reglas.compra_propia(json_, PROPIO | {"tipo_dte": "07"}, CONOCIDO)
	assert fila["dte_documento_proveedor"] == "Otro"


def test_la_compra_con_su_comprobante_de_retencion():
	assert "dte_recuperado" not in reglas.compra(JSON, RECIBIDO, CONOCIDO)[0]
	con_ella = reglas.compra(JSON, RECIBIDO, CONOCIDO | {"retencion": "CRE"})[0]
	assert (con_ella["dte_recuperado"], con_ella["Recuperada"]) == ("CRE", "R")


def test_trae_la_r_si_no_es_posterior_al_dano():
	for dano, esperada in (("2026-12-29", None), ("2026-12-30", "R"), ("2026-12-31", "R")):
		fila = reglas.compra(JSON, RECIBIDO, CONOCIDO | {"dia_del_dano": dano})[0]
		assert fila["Recuperada"] == esperada


def test_las_columnas_salen_aunque_no_haya_filas():
	assert reglas.columnas("Proveedores", []) == []
	assert reglas.columnas("Proveedores", [{"a": 1}, {"b": 1, "a": 2}]) == ["a", "b"]
	assert reglas.columnas("Compras", [{"is_return": 1}])[:2] == ["Recuperada", "supplier"]
	assert reglas.columnas("Compras", [{"is_return": 1}])[-1] == "is_return"
	assert "references.allocated_amount" in reglas.columnas("Pagos", [])
