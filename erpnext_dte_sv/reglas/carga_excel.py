"""Las filas de cada Excel de la carga (ESP-026), con los nombres de los campos de ERPNext. Reglas puras: un DTE llega ya leído."""

from decimal import Decimal
from itertools import zip_longest
from typing import NamedTuple

from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.reglas.carga import COMPRAS, PAGOS
from erpnext_dte_sv.reglas.carga_compra import monto
from erpnext_dte_sv.reglas.configuracion import NOTA_CREDITO
from erpnext_dte_sv.reglas.documento import TASA_IVA, TRIBUTO_IVA

CAMBIA_EL_IVA = "ventaExenta", "ventaNoSuj", "noGravado"
FALTA = object()  # la celda que completa la persona: va vacía y con color
DUI = 9  # los números de un DUI; un NIT lleva 14


class Igual(NamedTuple):
	"""Una celda que copia, con una fórmula, lo que la persona escribe en otra columna de su fila."""

	columna: str


def _filas(cabecera, *tablas):
	"""La cabecera va en la primera fila, y cada tabla, una línea por fila, al lado. tablas: [(nombre, [líneas])]."""
	por_fila = zip_longest(
		*(
			[{f"{nombre}.{campo}": v for campo, v in linea.items()} for linea in lineas]
			for nombre, lineas in tablas
		)
	)
	filas = [{campo: v for parte in partes if parte for campo, v in parte.items()} for partes in por_fila]
	return [cabecera | (filas[0] if filas else {}), *filas[1:]]


def _linea(l, articulo, plantilla):
	"""articulo: el que ya se conoce por el código del proveedor, o None. plantilla: la que le quita el IVA a una línea, o FALTA."""
	cantidad = monto(l, "cantidad") or Decimal(1)
	gravada, sin_iva = monto(l, "ventaGravada"), monto(l, *CAMBIA_EL_IVA)
	return {
		"item_code": articulo or FALTA,
		"description": l.get("descripcion"),
		"qty": cantidad,
		"rate": (gravada + sin_iva) / cantidad,
		**({"item_tax_template": plantilla} if sin_iva and not gravada else {}),
	}


def _impuestos(resumen, cuenta_de_iva):
	"""Las filas de impuestos: el IVA por su tasa, para que ERPNext lo reparta por línea; lo demás, por su monto. Una
	factura no trae la del IVA, que va dentro del precio."""
	filas = []
	fija = {"category": "Total", "add_deduct_tax": "Add"}
	for t in resumen.get("tributos") or []:
		if t.get("codigo") == TRIBUTO_IVA:
			filas.append(
				{
					**fija,
					"charge_type": "On Net Total",
					"account_head": cuenta_de_iva,
					"rate": TASA_IVA,
					"description": "IVA",
				}
			)
		else:
			filas.append(
				{
					**fija,
					"charge_type": "Actual",
					"account_head": FALTA,
					"tax_amount": monto(t, "valor"),
					"description": t.get("descripcion"),
				}
			)
	if percibido := monto(resumen, "ivaPerci1"):
		filas.append(
			{
				**fija,
				"charge_type": "Actual",
				"account_head": FALTA,
				"tax_amount": percibido,
				"description": "IVA percibido",
			}
		)
	return filas


def compra(json_, recibido, conocido):
	"""Las filas de la compra o de la devolución de un DTE de proveedor. recibido: su Documento Recibido. conocido: lo que ya está en ERPNext: empresa,
	proveedor, articulos {código del proveedor: artículo}, cuenta_de_iva, plantilla_sin_iva, y original, la compra que ajusta una nota de
	crédito; cada uno, None si no está."""
	tipo, resumen = recibido["tipo_dte"], json_.get("resumen") or {}
	es_nota = tipo == NOTA_CREDITO
	documento = next((nombre for nombre, t in cre.TIPOS.items() if t == tipo), cre.OTRO)
	cabecera = {
		"supplier": conocido["proveedor"] or FALTA,
		"company": conocido["empresa"],
		"set_posting_time": 1,
		"posting_date": recibido["fecha_emision"],
		"posting_time": recibido["hora"],
		"bill_no": recibido["codigo"],
		"bill_date": recibido["fecha_emision"],
		"dte_documento_proveedor": documento,
		"update_stock": 1,
	}
	if es_nota:
		cabecera |= {"is_return": 1, "return_against": conocido["original"] or FALTA}
	if descuento := monto(resumen, "descuGravada", "descuExenta", "descuNoSuj"):
		cabecera |= {
			"apply_discount_on": "Net Total",
			"discount_amount": -descuento if es_nota else descuento,
		}
	lineas = [
		_linea(l, conocido["articulos"].get(l.get("codigo")), conocido["plantilla_sin_iva"] or FALTA)
		for l in json_.get("cuerpoDocumento") or []
	]
	impuestos = _impuestos(resumen, conocido["cuenta_de_iva"] or FALTA)
	if es_nota:
		lineas = [l | {"qty": -l["qty"]} for l in lineas]
		impuestos = [t | {"tax_amount": -t["tax_amount"]} if "tax_amount" in t else t for t in impuestos]
	return _filas(cabecera, ("items", lineas), ("taxes", impuestos))


def proveedor(json_, nit):
	"""La fila de un proveedor que todavía no está en ERPNext."""
	emisor = json_.get("emisor") or {}
	return {
		"supplier_name": emisor.get("nombre"),
		"supplier_type": "Individual" if len(nit) == DUI else FALTA,
		"supplier_group": FALTA,
		"country": "El Salvador",
		"tax_id": nit,
		"dte_nrc": emisor.get("nrc"),
	}


def pago(factura):
	"""La fila con que se paga una compra a crédito. factura: doctype, name, company, supplier, credit_to y outstanding_amount."""
	return {
		"payment_type": "Pay",
		"company": factura["company"],
		"party_type": "Supplier",
		"party": factura["supplier"],
		"posting_date": FALTA,
		"paid_from": FALTA,
		"paid_to": factura["credit_to"],
		"paid_amount": FALTA,
		"received_amount": Igual("paid_amount"),
		"source_exchange_rate": 1,
		"target_exchange_rate": 1,
		"reference_no": FALTA,
		"reference_date": Igual("posting_date"),
		"references.reference_doctype": factura["doctype"],
		"references.reference_name": factura["name"],
		"references.outstanding_amount": factura["outstanding_amount"],
		"references.allocated_amount": Igual("paid_amount"),
	}


# Las columnas que el Excel lleva siempre: ahí se agrega a mano lo que nunca tuvo un DTE.
SIEMPRE = {
	COMPRAS: (
		"supplier",
		"company",
		"set_posting_time",
		"posting_date",
		"posting_time",
		"bill_no",
		"bill_date",
		"dte_documento_proveedor",
		"update_stock",
		"items.item_code",
		"items.description",
		"items.qty",
		"items.rate",
		"items.item_tax_template",
		"taxes.category",
		"taxes.add_deduct_tax",
		"taxes.charge_type",
		"taxes.account_head",
		"taxes.rate",
		"taxes.tax_amount",
		"taxes.description",
	),
	PAGOS: tuple(
		pago(dict.fromkeys(("doctype", "name", "company", "supplier", "credit_to", "outstanding_amount")))
	),
}


def columnas(hoja, filas):
	return list(dict.fromkeys((*SIEMPRE.get(hoja, ()), *(campo for fila in filas for campo in fila))))
