"""Las filas que el conector pone en los impuestos de la factura de venta y de compra, con las mismas reglas del JSON: la retención y
la percepción de IVA (RF-031) y la propina (ESP-020)."""

import frappe
from frappe.model.document import Document
from frappe.utils import escape_html

from erpnext_dte_sv import cargos, compras, datos, lectura, notas, renta_compra
from erpnext_dte_sv.reglas import ccf, configuracion, cre, tipos
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.cargos import PROPINA
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL, SIN_RETENCION
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA

RETENCION = "Retención IVA 1 % (art. 162 CT)"
PERCEPCION = "Percepción IVA 1 % (art. 163 CT)"
NADA = ([], {"ivaRete": rd.CERO, "ivaPerci": rd.CERO}, False)
# La cuenta del Emisor DTE en que va cada fila.
CUENTAS = {
	RETENCION: "cuenta_iva_retenido",
	PERCEPCION: "cuenta_iva_percibido",
	cre.ROTULOS[cre.UNO]: "cuenta_iva_retenido_proveedores",
	cre.ROTULOS[cre.TRECE]: "cuenta_iva_retenido_no_inscritos",
	PROPINA: cargos.CUENTA,
}
# Las que faltan se avisan a los técnicos: (código, asunto, mensaje).
SIN_CUENTA = {
	PERCEPCION: (ccf.CCF_02, "Falta la cuenta de IVA percibido", ccf.SIN_CUENTA_DE_PERCEPCION),
	cre.ROTULOS[cre.UNO]: (cre.CRE_03, "Falta la cuenta de IVA retenido a proveedores", cre.SIN_CUENTA),
	cre.ROTULOS[cre.TRECE]: (
		cre.CRE_07,
		"Falta la cuenta de IVA retenido 13 % a no inscritos",
		cre.SIN_CUENTA_DEL_TRECE,
	),
}


def es_fila_de_retencion(t):
	return t.charge_type == "Actual" and t.description == RETENCION


def _preparar_venta(inv):
	"""Lo que las filas del conector necesitan: los impuestos de la venta con su fila de turismo, y la propina. Una entrega solo usa lo
	primero. Devuelve lo que da cargos.descontar_la_devolucion."""
	if not inv.get("taxes"):
		# Factura creada por la API sin impuestos: carga la plantilla, como hace el formulario.
		inv.set_taxes()
		if inv.get("taxes"):
			inv.calculate_taxes_and_totals()
	if datos.es_venta(inv):
		if cargos.poner_fila_de_turismo(inv):
			inv.calculate_taxes_and_totals()
		if datos.condicion(inv) == configuracion.DEVOLUCION:
			quedan, hay_previas = notas.cargos_por_devolver(inv)
			if cargos.al_guardar_devolucion(inv, quedan, hay_previas=hay_previas):
				inv.calculate_taxes_and_totals()
			return cargos.descontar_la_devolucion(inv, quedan)
		cargos.al_guardar(inv, _venta(inv))
	return None


def _es_del_conector(t):
	return t.charge_type == "Actual" and t.description in CUENTAS


def poner_filas(inv):
	"""Las pone, cambia o quita el conector al guardar, y ERPNext recalcula los totales con ellas ya puestas. No se tocan
	en una factura ya registrada; sí en una que llega validada en un solo paso por la API (nueva con docstatus 1)."""
	if inv.docstatus != 0 and not (inv.docstatus == 1 and inv.is_new()):
		return
	es_compra = datos.es_compra(inv)
	descuento = None if es_compra else _preparar_venta(inv)
	_cambiar_filas(inv, es_compra=es_compra)
	if descuento is not None:
		cargos.dejar_en_porcentaje(inv, descuento)


def _cambiar_filas(inv, *, es_compra):
	montos = _montos_de_la_compra(inv) if es_compra else _montos(inv)
	actuales = [t for t in inv.taxes if _es_del_conector(t)]
	repetidas = _repetidas(inv, next(iter(montos))) if montos and es_compra else []
	if [(t.description, datos.D(t.tax_amount)) for t in actuales] == list(montos.items()) and not repetidas:
		return
	if repetidas:
		datos.aviso(cre.FILA_REPETIDA)
	pagada = _pagada_completa(inv, inv.rounded_total or inv.grand_total)
	for t in (*actuales, *repetidas):
		inv.remove(t)
	for rotulo, monto in montos.items():
		inv.append(
			"taxes",
			{
				"charge_type": "Actual",
				"account_head": _cuenta(inv.company, rotulo),
				"description": rotulo,
				"tax_amount": monto,
				"cost_center": inv.get("cost_center")
				or frappe.get_cached_value("Company", inv.company, "cost_center"),
				**({"category": "Total", "add_deduct_tax": "Deduct"} if es_compra else {}),
			},
		)
	inv.calculate_taxes_and_totals()
	if pagada:
		_volver_a_llenar_el_pago(inv)


def quitar_filas(inv):
	"""Las que quedaron en un borrador que pasó a ser un saldo inicial: ese saldo ya las tiene restadas."""
	if filas := [t for t in inv.taxes if _es_del_conector(t)]:
		for t in filas:
			inv.remove(t)
		inv.calculate_taxes_and_totals()


def descontar_renta_del_pago(inv):
	"""ERPNext llena la cantidad pagada con el total de la compra y después le resta la renta: la compra queda pagada de más
	y no se puede validar. Una cantidad distinta de ese total la escribió una persona y no se toca."""
	renta = sum(datos.D(t.tax_amount) for t in inv.taxes if t.is_tax_withholding_account)
	if renta and _pagada_completa(inv, datos.D(inv.rounded_total or inv.grand_total) + renta):
		_volver_a_llenar_el_pago(inv)


def _volver_a_llenar_el_pago(inv):
	"""ERPNext llenó la cantidad pagada con el total sin una retención."""
	inv.paid_amount = 0
	inv.calculate_taxes_and_totals()
	inv.calculate_paid_amount()
	inv.calculate_taxes_and_totals()


def _pagada_completa(inv, total):
	return bool(
		inv.get("is_paid")
		and inv.cash_bank_account
		and not inv.is_return
		and datos.D(inv.paid_amount)
		and datos.D(inv.paid_amount) == datos.D(total) - datos.D(inv.total_advance)
	)


def lleva_retencion(compra):
	"""Si el conector decide la fila de retención de la compra o de la devolución."""
	if compra.get("is_return"):
		return datos.emisor_activo(compra.company) and bool(datos.retencion_original(compra))
	return datos.empresa_retiene(compra.company) and not datos.es_saldo_inicial(compra)


def _montos_de_la_compra(inv):
	"""{rótulo: monto} de la fila que le deduce al proveedor lo que la empresa le retiene o, en una devolución, la parte que se
	revierte: ERPNext copia en ella la fila completa de la compra."""
	if inv.get("is_return"):
		if not datos.devuelve_retencion(inv):
			return {}
		codigo, revertido = notas.retencion_que_se_revierte(inv)
		return {cre.ROTULOS[codigo]: -revertido} if revertido else {}
	if configuracion.RETENCION not in datos.tipos(inv.company):
		return {}
	retencion = lectura.retencion_al_proveedor(inv)
	return {cre.ROTULOS[retencion.codigo]: retencion.monto} if retencion else {}


def _repetidas(inv, rotulo):
	"""Las filas con que alguien descontó a mano la misma retención."""
	cuenta = _cuenta(inv.company, rotulo)
	return [t for t in inv.taxes if t.account_head == cuenta and not _es_del_conector(t)]


def pide_documento(compra):
	"""Si la compra pide el documento del proveedor: solo la retención del 1 % lo relaciona."""
	proveedor = datos.contraparte(compra)
	return bool(proveedor) and compras.codigo_de_retencion(compra, proveedor) == cre.UNO


def pide_numero(compra):
	"""Si la compra no se valida sin el número del documento del proveedor. No lo da un sujeto excluido, porque el documento lo emite la
	empresa, ni una compra a otra sucursal de la misma empresa."""
	proveedor = datos.contraparte(compra)
	return (
		bool(proveedor)
		and datos.emisor_activo(compra.company)
		and not compra.get("is_return")
		and not datos.es_saldo_inicial(compra)
		and not proveedor.dte_sujeto_excluido
		and not (proveedor.is_internal_supplier and proveedor.represents_company == compra.company)
	)


class Compra(Document):
	@frappe.whitelist()  # como el de Frappe, que también se llama por la API
	def submit(self):
		"""La que ERPNext crea y valida sola (Auto Repeat, Subscription) queda en borrador hasta que llegue el documento del proveedor.
		Detenerla la perdería: Subscription no la crea y Auto Repeat se desactiva, sin avisar en la pantalla."""
		automatica = (self.flags.updater_reference or {}).get("doctype") == "Auto Repeat" or (
			self.subscription
			and self.flags.ignore_mandatory  # así la crea Subscription; al validarla, una persona no lo trae
		)
		if automatica and pide_numero(self):
			self.bill_no = None  # Auto Repeat copia el de la compra que repite
			return self.save()
		return super().submit()


def aviso_por_opcion(compra):
	"""Lo que confirma quien registra una compra a una persona inscrita por opción, o None."""
	if compra.get("is_return") or not compras.retenido(compra):
		return None
	return cre.AVISO_POR_OPCION if compras.retiene_por_opcion(compra, datos.contraparte(compra)) else None


def avisar_ambos(inv):
	"""DTE-CCF-04 al guardar el borrador de un crédito fiscal, cuando todavía se puede dividir la línea."""
	if inv.docstatus == 0 and inv.dte_tipo_dte == CREDITO_FISCAL:
		aviso = ccf.aviso_ambos(*_calcular(inv))
		datos.aviso(aviso and escape_html(aviso))


def _venta(inv):
	"""Lo que calcular de la factura necesita; None si todavía no tiene cliente, tipo de DTE o su fila de IVA."""
	filas = lectura.filas_de_iva(inv)
	if not (inv.customer and inv.dte_tipo_dte in tipos.REGLAS and len(filas) == 1):
		return None
	return lectura.ventas(inv, filas[0])


def _calcular(inv):
	"""(cuerpo, resumen, si la empresa percibe) de la factura; todo vacío si nadie retiene ni percibe."""
	d = _venta(inv)
	if not (d and (d["agente_retencion"] or d["percibe"])):
		return NADA
	if inv.dte_tipo_dte == configuracion.RETORNO:
		d["original"] = lectura.documento_original(inv)
	return *tipos.REGLAS[inv.dte_tipo_dte].calcular(d), d["percibe"]


def _montos(inv):
	"""{rótulo: monto} de las filas que le tocan a la factura: la retención resta; la percepción y la propina suman."""
	if inv.dte_tipo_dte in SIN_RETENCION or inv.get("dte_operacion") == LIQUIDADA:
		return {}
	_, resumen, _ = _calcular(inv)
	signo = -1 if inv.get("is_return") else 1  # ERPNext lleva una devolución en negativo
	montos = {
		RETENCION: -resumen["ivaRete"],
		PERCEPCION: resumen.get("ivaPerci"),
		PROPINA: cargos.propina(inv),
	}
	return {rotulo: signo * monto for rotulo, monto in montos.items() if monto}


def _cuenta(empresa, rotulo):
	cuenta = frappe.db.get_value("Emisor DTE", empresa, CUENTAS[rotulo])
	if cuenta:
		return cuenta
	if rotulo in SIN_CUENTA:
		codigo, asunto, texto = SIN_CUENTA[rotulo]
		datos.fallar_con_copia(empresa, codigo, f"{asunto} de {empresa}", texto)
	frappe.throw(rd.SIN_CUENTA_DE_RETENCION, title="Facturación electrónica (MH)")


CAMPOS_DE_LA_FILA = ("description", "account_head", "tax_amount", "category", "add_deduct_tax")


@frappe.whitelist()
def aviso_al_validar(doc):
	"""Lo que quien valida la compra confirma antes (DTE-CRE-04 y DTE-RENTA-04), o None."""
	compra = frappe.get_doc(frappe.parse_json(doc))
	compra.check_permission("submit")
	de_otro_mes = lectura.aviso_de_otro_mes(compra) if datos.aplica(compra) else None
	return " ".join(filter(None, (de_otro_mes, renta_compra.aviso_al_validar(compra)))) or None


@frappe.whitelist()
def filas_propuestas(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar. Devuelve los rótulos de las filas
	del conector y las que le tocan a la factura y, en una compra con retención, el aviso del total."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	es_compra = datos.es_compra(inv)
	if not (inv.supplier and lleva_retencion(inv) if es_compra else datos.aplica(inv)):
		return None
	if not es_compra:
		inv.items = [it for it in inv.items if it.item_code]  # ERPNext abre la venta con una línea vacía
	inv.run_method("set_missing_values")
	if datos.es_venta(inv):
		inv.taxes = [t for t in inv.taxes if not cargos.es_propina(t)]
	inv.calculate_taxes_and_totals()
	if datos.es_venta(inv):
		if datos.condicion(inv) != configuracion.DEVOLUCION:
			cargos.proponer_propina(inv, _venta(inv))
		else:
			quedan, hay_previas = notas.cargos_por_devolver(inv)
			cargos.proponer_propina_de_devolucion(inv, quedan, hay_previas=hay_previas)
	poner_filas(inv)
	# Un no inscrito no entrega un documento con que comparar el total.
	del_uno = [t for t in inv.taxes if t.description == cre.ROTULOS[cre.UNO]]
	retenido = es_compra and not inv.is_return and del_uno
	return {
		"total_al_proveedor": cre.aviso_del_total(
			inv.dte_documento_proveedor, renta_compra.total_del_proveedor(inv)
		)
		if retenido
		else "",
		"rotulos": list(CUENTAS),
		"propina": inv.get("dte_propina"),
		"porcentaje_de_descuento": inv.get("additional_discount_percentage"),
		"filas": [
			{campo: t.get(campo) for campo in CAMPOS_DE_LA_FILA if t.get(campo)}
			for t in inv.taxes
			if _es_del_conector(t)
		],
	}
