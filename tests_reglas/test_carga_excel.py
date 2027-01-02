"""Las filas de cada Excel de la carga (ESP-026)."""

from decimal import Decimal

from erpnext_dte_sv.reglas import carga_excel as reglas
from erpnext_dte_sv.reglas.carga_excel import FALTA, Igual

RECIBIDO = {"tipo_dte": "03", "codigo": "COD", "fecha_emision": "2026-12-30", "hora": "10:00:00"}
CONOCIDO = {
	"empresa": "E",
	"proveedor": "P",
	"articulos": {"X-1": "A-1"},
	"cuenta_de_iva": "IVA - E",
	"plantilla_sin_iva": "Exento - E",
	"original": "FC-1",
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
	"posting_date": "2026-12-30",
	"posting_time": "10:00:00",
	"bill_no": "COD",
	"bill_date": "2026-12-30",
	"dte_documento_proveedor": "Comprobante de crédito fiscal",
	"update_stock": 1,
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
		"doctype": "D",
		"name": "N",
		"company": "E",
		"supplier": "P",
		"credit_to": "C",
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
		"references.reference_doctype": "D",
		"references.reference_name": "N",
		"references.outstanding_amount": 5,
		"references.allocated_amount": Igual("paid_amount"),
	}


def test_las_columnas_salen_aunque_no_haya_filas():
	assert reglas.columnas("Proveedores", []) == []
	assert reglas.columnas("Proveedores", [{"a": 1}, {"b": 1, "a": 2}]) == ["a", "b"]
	assert reglas.columnas("Compras", [{"is_return": 1}])[0] == "supplier"
	assert reglas.columnas("Compras", [{"is_return": 1}])[-1] == "is_return"
	assert "references.allocated_amount" in reglas.columnas("Pagos", [])
