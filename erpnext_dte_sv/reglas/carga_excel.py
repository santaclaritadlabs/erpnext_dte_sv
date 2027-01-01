"""Las filas de cada Excel de la carga (ESP-026), con los nombres de los campos de ERPNext. Reglas puras: un DTE llega ya leído."""

from decimal import Decimal
from itertools import zip_longest
from typing import NamedTuple

from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.reglas.carga import COMPRAS, PAGOS, RECUPERADA, VENTA, R, r_de
from erpnext_dte_sv.reglas.carga_compra import monto
from erpnext_dte_sv.reglas.configuracion import NOTA_CREDITO, RETENCION, RETORNO
from erpnext_dte_sv.reglas.documento import TASA_IVA, TRIBUTO_IVA

CAMBIA_EL_IVA = "ventaExenta", "ventaNoSuj", "noGravado"
FALTA = object()  # la celda que completa la persona: va vacía y con color
DUI = 9  # los números de un DUI; un NIT lleva 14


class Igual(NamedTuple):
	"""Una celda que copia, con una fórmula, lo que la persona escribe en otra columna de su fila."""

	columna: str
	signo: str = ""


class PorRevisar(NamedTuple):
	"""Una celda que ya va llena, pero con color, porque la persona tiene que mirarla."""

	valor: object


def filas(cabecera, *tablas):
	"""La cabecera va en la primera fila, y cada tabla, una línea por fila, al lado. tablas: [(nombre, [líneas])]."""
	por_fila = zip_longest(
		*(
			[{f"{nombre}.{campo}": v for campo, v in linea.items()} for linea in lineas]
			for nombre, lineas in tablas
		)
	)
	juntas = [{campo: v for parte in partes if parte for campo, v in parte.items()} for partes in por_fila]
	return [cabecera | (juntas[0] if juntas else {}), *juntas[1:]]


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
	crédito; cada uno, None si no está; mueve_existencias, si esa compra las movió (1 sin ella); dia_del_dano, o None; y retencion, el código del comprobante de retención recuperado de esa compra, o None."""
	tipo, resumen = recibido["tipo_dte"], json_.get("resumen") or {}
	es_nota = tipo == NOTA_CREDITO
	documento = next((nombre for nombre, t in cre.TIPOS.items() if t == tipo), cre.OTRO)
	cabecera = {
		"supplier": conocido["proveedor"] or FALTA,
		"company": conocido["empresa"],
		"set_posting_time": 1,
		"posting_date": PorRevisar(recibido["fecha_emision"]),
		"posting_time": recibido["hora"],
		"bill_no": recibido["codigo"],
		"bill_date": recibido["fecha_emision"],
		"dte_documento_proveedor": documento,
		"update_stock": conocido["mueve_existencias"],  # una devolución, solo si su compra las movió
	}
	# El comprobante de retención lo emitió la empresa al registrarla.
	cabecera[RECUPERADA] = (
		R if conocido["retencion"] else r_de(recibido["fecha_emision"], conocido["dia_del_dano"])
	)
	if conocido["retencion"]:
		cabecera["dte_recuperado"] = conocido["retencion"]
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
	return filas(cabecera, ("items", lineas), ("taxes", impuestos))


def compra_propia(json_, dte, conocido):
	"""Las filas de una compra, o de su devolución, cuyo DTE emitió la empresa: la factura de sujeto excluido, su retorno o, si nadie subió
	el documento del proveedor, el comprobante de retención. dte y conocido: como en carga_venta.venta, con proveedor."""
	tipo, resumen = dte["tipo_dte"], json_["resumen"]
	signo = -1 if tipo == RETORNO else 1
	cabecera = {
		"supplier": conocido["proveedor"] or FALTA,
		"company": conocido["empresa"],
		"set_posting_time": 1,
		"posting_date": dte["fecha_emision"],
		"posting_time": json_["identificacion"]["horEmi"],
		"dte_recuperado": dte["name"],
		RECUPERADA: R,  # su DTE lo emitió la empresa al registrarla
		"update_stock": conocido["mueve_existencias"],  # una devolución, solo si su compra las movió
	}
	if tipo == RETENCION:
		return _compra_del_comprobante(json_["cuerpoDocumento"][0], cabecera, conocido)
	if tipo == RETORNO:
		cabecera |= {"is_return": 1, "return_against": conocido["original"] or FALTA}
	if monto(resumen, "reteRenta"):
		cabecera["dte_constancia_entregada"] = FALTA
	if descuento := monto(resumen, "descu"):
		cabecera |= {"apply_discount_on": "Net Total", "discount_amount": signo * descuento}
	lineas = [
		{
			"item_code": l.get("codigo") or FALTA,
			"description": l["descripcion"],
			"qty": signo * l["cantidad"],
			"rate": monto(l, "compra") / l["cantidad"],
		}
		for l in json_["cuerpoDocumento"]
	]
	return filas(cabecera, ("items", lineas))


def _compra_del_comprobante(linea, cabecera, conocido):
	"""El comprobante de retención no dice qué se compró, solo por cuánto."""
	cabecera |= {
		"bill_no": linea["numeroDocumento"],
		"bill_date": linea["fechaEmision"],
		"dte_documento_proveedor": next((n for n, t in cre.TIPOS.items() if t == linea["tipoDte"]), cre.OTRO),
	}
	articulo = {
		"item_code": FALTA,
		"description": FALTA,
		"qty": Decimal(1),
		"rate": monto(linea, "montoSujetoGrav"),
	}
	iva = {
		"category": "Total",
		"add_deduct_tax": "Add",
		"charge_type": "On Net Total",
		"account_head": conocido["cuenta_de_iva"] or FALTA,
		"rate": TASA_IVA,
		"description": "IVA",
	}
	return filas(cabecera, ("items", [articulo]), ("taxes", [iva]))


def proveedor(json_, nit):
	"""La fila de un proveedor que todavía no está en ERPNext. nit: su documento, sin guiones."""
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
	"""La fila con que se cobra una venta o se paga una compra a crédito. factura: doctype, name, company, persona, cuenta (la de la
	persona en la factura) y outstanding_amount, que en una devolución es negativo: ahí el dinero va al revés."""
	de_venta = factura["doctype"] == VENTA
	entra = de_venta == (factura["outstanding_amount"] >= 0)
	return {
		"payment_type": "Receive" if entra else "Pay",
		"company": factura["company"],
		"party_type": "Customer" if de_venta else "Supplier",
		"party": factura["persona"],
		"posting_date": FALTA,
		"paid_from": factura["cuenta"] if entra else FALTA,
		"paid_to": FALTA if entra else factura["cuenta"],
		"paid_amount": FALTA,
		"received_amount": Igual("paid_amount"),
		"source_exchange_rate": 1,
		"target_exchange_rate": 1,
		"reference_no": FALTA,
		"reference_date": Igual("posting_date"),
		"references.reference_doctype": factura["doctype"],
		"references.reference_name": factura["name"],
		"references.outstanding_amount": factura["outstanding_amount"],
		"references.allocated_amount": Igual("paid_amount", "-" if entra != de_venta else ""),
	}


# Las columnas que el Excel lleva siempre: ahí se agrega a mano lo que nunca tuvo un DTE.
SIEMPRE = {
	COMPRAS: (
		RECUPERADA,
		"supplier",
		"company",
		"set_posting_time",
		"posting_date",
		"posting_time",
		"bill_no",
		"bill_date",
		"dte_documento_proveedor",
		"dte_constancia_entregada",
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
		pago(dict.fromkeys(("doctype", "name", "company", "persona", "cuenta", "outstanding_amount"), 0))
	),
}


def columnas(hoja, filas):
	return list(dict.fromkeys((*SIEMPRE.get(hoja, ()), *(campo for fila in filas for campo in fila))))
