"""Hooks en documentos de ERPNext: traen los datos, llaman a las reglas y guardan el resultado."""

import frappe
from frappe import _dict
from frappe.model.rename_doc import rename_doc
from frappe.utils import cint, escape_html, getdate

from erpnext_dte_sv import (
	caja,
	cargos,
	cierre,
	compras,
	consignacion,
	constancia_renta,
	correccion,
	datos,
	emision,
	emision_validar,
	lectura,
	notas,
	numeracion,
	recuperacion,
	reemplazo,
	renta_cobro,
	renta_compra,
	renta_configuracion,
	retencion,
	traslados,
)
from erpnext_dte_sv.reglas import asociados, clientes, cre, factura, fex, formatos, nre, tercero
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import correlativo as corr
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import panel as rp
from erpnext_dte_sv.reglas import traslados as rt
from erpnext_dte_sv.reglas.cargos import PROPINA

# --- Registros maestros ---


def validar_empresa(doc, method=None):
	datos.error(formatos.error_nrc(doc.get("dte_nrc")))
	datos.error(formatos.error_nit_de_emisor(doc.tax_id, frappe.db.exists("Emisor DTE", doc.name)))
	certificados = frappe.db.get_value(
		"Emisor DTE", doc.name, ["certificado_cargado", "certificado_cargado_produccion"]
	)
	antes = doc.get_doc_before_save()
	# el mismo NIT escrito con o sin guiones no es un cambio
	cambiado = bool(antes) and formatos.solo_digitos(antes.tax_id) != formatos.solo_digitos(doc.tax_id)
	datos.error(conf.error_nit_fijo(doc.name, cambiado, any(certificados or ())))
	emitio = cambiado and frappe.db.exists("DTE", {"empresa": doc.name, "numero_control": ["is", "set"]})
	datos.error(conf.error_nit_de_empresa_que_emitio(doc.name, antes and antes.tax_id, cambiado, emitio))


def antes_de_renombrar_empresa(doc, method=None, anterior=None, nuevo=None, fusionar=False):
	datos.error(
		conf.error_fusionar_empresas(
			fusionar,
			anterior,
			nuevo,
			frappe.db.exists("Emisor DTE", anterior) or frappe.db.exists("Emisor DTE", nuevo),
		)
	)


def al_renombrar_empresa(doc, method=None, anterior=None, nuevo=None, fusionar=False):
	"""Cambio de razón social: el Emisor DTE y su correlativo centralizado se identifican por el nombre de la
	empresa y se renombran con ella, en la misma transacción, para que la numeración siga."""
	if not frappe.db.exists("Emisor DTE", anterior):
		return
	renombrar = {"force": True, "ignore_permissions": True, "show_alert": False}
	rename_doc(doctype="Emisor DTE", old=anterior, new=nuevo, **renombrar)
	for nombre in frappe.get_all(
		"Correlativo DTE", filters={"empresa": nuevo, "establecimiento": ["is", "not set"]}, pluck="name"
	):
		rename_doc(
			doctype="Correlativo DTE",
			old=nombre,
			new=corr.nombre_tras_renombrar(nombre, anterior, nuevo),
			**renombrar,
		)


def validar_direccion(doc, method=None):
	"""Al elegir el distrito se completan municipio y departamento; una combinación incorrecta se rechaza. En otro país no hay
	ninguno de los tres."""
	if not clientes.esta_en_el_salvador(doc.country):
		antes = doc.get_doc_before_save()
		if doc.get("dte_departamento") and antes and doc.state == antes.state:
			doc.state = None  # el del departamento que se quita
		doc.update({"dte_distrito": None, "dte_municipio": None, "dte_departamento": None})
	if doc.get("dte_distrito"):
		distrito = frappe.get_cached_doc("Distrito MH", doc.dte_distrito)
		doc.dte_municipio = doc.dte_municipio or distrito.padre
		datos.error(
			conf.error_jerarquia(
				distrito.nombre,
				distrito.padre,
				frappe.db.get_value("Municipio MH", distrito.padre, "nombre"),
				doc.dte_municipio,
			)
		)
	if doc.get("dte_municipio"):
		municipio = frappe.get_cached_doc("Municipio MH", doc.dte_municipio)
		doc.dte_departamento = doc.dte_departamento or municipio.padre
		datos.error(
			conf.error_municipio_de_otro_departamento(municipio.nombre, municipio.padre, doc.dte_departamento)
		)
	if doc.get("dte_distrito") and doc.has_value_changed("dte_distrito"):
		# El formulario muestra «Departamento» en lugar de «State/Province», que ERPNext imprime.
		doc.state = frappe.db.get_value("Departamento MH", doc.dte_departamento, "nombre")
	for cliente in _mandantes_de_la_direccion(doc):
		datos.error(tercero.error_fuera_del_pais(escape_html(cliente), doc.country, es_mandante=True))


def _mandantes_de_la_direccion(doc):
	"""Los nombres de los mandantes que tienen esta dirección como principal."""
	enlazados = [l.link_name for l in doc.links if l.link_doctype == "Customer"]
	mandantes = frappe.get_all(
		"Customer", filters={"name": ["in", enlazados], "dte_es_mandante": 1}, pluck="name"
	)
	fichas = [frappe.get_cached_doc("Customer", m) for m in mandantes]
	return [f.customer_name for f in fichas if datos.direccion_principal(f) == doc.name]


def validar_item(doc, method=None):
	doc.dte_tipo_item = conf.tipo_de_item_propuesto(doc.get("dte_tipo_item"), doc.is_stock_item)
	if doc.get("dte_mandante") and doc.has_value_changed("dte_mandante"):
		mandante = frappe.get_cached_doc("Customer", doc.dte_mandante)
		datos.error(
			tercero.error_no_es_mandante(
				escape_html(mandante.customer_name), es_mandante=mandante.dte_es_mandante
			)
		)


@frappe.whitelist()
def con_mandantes():
	"""Si alguna empresa del sitio emite el comprobante de liquidación: el ítem muestra «Se vende por cuenta de»."""
	frappe.has_permission("Item", "read", throw=True)
	return conf.LIQUIDACION in datos.tipos_del_sitio()


@frappe.whitelist()
def empresas_que_emiten(doctype):
	"""Para el formulario de una liquidación o de una donación: las empresas que emiten su comprobante."""
	frappe.has_permission(doctype, "create", throw=True)
	tipo = conf.DEL_CONECTOR[doctype]
	return [e for e in frappe.get_list("Company", pluck="name") if datos.emite(e, tipo)]


@frappe.whitelist()
def empresa_exporta(empresa):
	"""Si la empresa emite facturas de exportación: su cuenta muestra «Concepto en la exportación»."""
	frappe.has_permission("Account", "read", throw=True)
	return datos.emite(empresa, conf.EXPORTACION)


@frappe.whitelist()
def empresa_remite(doctype, empresa):
	"""Si la empresa emite notas de remisión: sus almacenes y sus establecimientos muestran dónde está cada almacén. doctype: el del
	formulario que pregunta."""
	frappe.has_permission(doctype, "read", throw=True)
	return datos.emite(empresa, conf.REMISION)


def menu(bootinfo):
	"""Quita del menú y del buscador la liquidación a mandantes y la donación, si ninguna empresa del sitio emite su
	comprobante."""
	del_sitio = datos.tipos_del_sitio()
	for doctype, tipo in conf.DEL_CONECTOR.items():
		if tipo in del_sitio:
			continue
		for campo, valor in bootinfo["user"].items():
			if campo.startswith("can_") and doctype in valor:
				valor.remove(doctype)
	_administracion(bootinfo)


def _administracion(bootinfo):
	"""La barra «Administración DTE» completa es de quien administra los DTE. Los demás ven en ella solo los reportes que su rol
	puede abrir, como los de renta retenida; sin ninguno, no la ven. Quien administra también la abre desde los menús de ERPNext."""
	barras = bootinfo["module_sidebars"]
	if set(datos.ROLES_DE_GESTION) & set(frappe.get_roles()):
		emisores = frappe.get_list("Emisor DTE", fields=["name", "ambiente"], order_by="name")
		bootinfo["dte_emisores"] = {e.name: e.ambiente for e in emisores}
		# El filtro «Ambiente» de los reportes solo se ofrece a la empresa que tiene DTE en los dos.
		bootinfo["dte_en_dos_ambientes"] = [
			e.name
			for e in emisores
			if frappe.db.exists("DTE", {"empresa": e.name, "ambiente": ["!=", e.ambiente]})
		]
		if rp.BARRA in barras:
			barras[rp.BARRA]["items"] = rp.sin_titulos_vacios(barras[rp.BARRA]["items"])
		for menu in rp.MENUS.keys() & barras.keys():
			barras[menu]["items"] = rp.con_entrada(menu, barras[menu].get("items") or [])
		return
	barra = barras.pop(rp.BARRA, None)
	if reportes := [i for i in (barra or {}).get("items", []) if i.get("link_type") == "Report"]:
		barras[rp.BARRA] = {**barra, "items": reportes}


# --- Ventas de caja sin DTE ---


def validar_perfil_de_caja(doc, method=None):
	"""DTE-CAJA-02: no se crea una caja de una empresa cuyo emisor no tiene la factura."""
	datos.error(
		conf.error_caja_02(
			doc.company, datos.emisor_activo(doc.company), datos.tipos(doc.company), datos.tecnicos()
		)
	)


# --- Documento de origen ---


@frappe.whitelist()
def valores_propuestos(
	doctype,
	company,
	customer=None,
	supplier=None,
	pos_profile=None,
	posting_date=None,
	due_date=None,
	is_return=0,
	is_debit_note=0,
	is_consolidated=0,
	return_against=None,
	punto_de_venta=None,
	is_pos=0,
	documento=None,
	is_opening=None,
):
	"""Para el formulario: si la sección aplica al documento y sus valores propuestos. punto_de_venta: el que ya
	eligió la persona, que limita los tipos de DTE. documento: el de una compra o una entrega, entero, porque lo que lleva dice si da un
	DTE o se retiene; de una venta, su operación y la factura que reemplaza."""
	frappe.has_permission(doctype, "create", throw=True)
	doc = _dict(
		frappe.parse_json(documento or None) or {},  # El navegador envía null como texto vacío.
		doctype=doctype,
		company=company,
		customer=customer,
		supplier=supplier,
		is_return=cint(is_return),
		is_debit_note=cint(is_debit_note),
		is_consolidated=cint(is_consolidated),
		return_against=return_against,
		is_pos=cint(is_pos),
		is_opening=is_opening,
	)
	retiene = datos.es_compra(doc) and bool(retencion.lleva_retencion(doc))
	pide_documento = retiene and retencion.pide_documento(doc)
	siempre = {
		"retiene": retiene,
		"pide_documento": pide_documento,
		"pide_numero": datos.es_compra(doc) and retencion.pide_numero(doc),
		"en_consignacion": consignacion.almacenes(doc),
		"renta": datos.es_compra(doc) and _renta_del_proveedor(doc),
	}
	if not datos.aplica(doc):
		return {"aplica": False, "saldo_inicial": _es_saldo_sin_dte(doc) and factura.SALDO_INICIAL, **siempre}
	habilitados, condicion = datos.habilitados(doc), datos.condicion(doc)
	propuestos = _propuestos(doc, habilitados, pos_profile, (posting_date, due_date), punto_de_venta)
	return {
		"aplica": True,
		**siempre,
		"tipo_fijo": condicion not in conf.PRIMERAS or datos.es_entrega(doc),
		"con_mandantes": datos.emite(company, conf.LIQUIDACION) and datos.es_venta(doc),
		"con_propina": _con_propina(doc, condicion, propuestos["dte_punto_venta"]),
		**propuestos,
		**_del_original(doc),
	}


def _con_propina(doc, condicion, punto_de_venta):
	if condicion == conf.DEVOLUCION and datos.es_venta(doc):
		quedan, _ = notas.cargos_por_devolver(doc)
		return bool(quedan.get(PROPINA))
	return condicion == conf.VENTA and cargos.se_ofrece(doc.company, punto_de_venta)


def _renta_del_proveedor(doc):
	"""Si la compra calcula la renta y si el proveedor cobra completo."""
	proveedor = datos.contraparte(doc)
	calcula = renta_configuracion.calcula(doc.company)
	return {
		"calcula": calcula,
		"constancia_entregada": calcula and numeracion.pudo_perder_constancias(doc.company, doc.posting_date),
		"asume": cint(proveedor and proveedor.dte_asume_renta),
	}


def _propuestos(doc, habilitados, pos_profile, fechas, punto_de_venta=None):
	"""habilitados: los tipos que el emisor emite desde este documento. fechas: (fecha del documento, vencimiento)."""
	posting_date, due_date = fechas
	company, contraparte = doc.company, datos.contraparte(doc)
	habitual = contraparte and contraparte.get("dte_tipo_dte_habitual")
	del_perfil = datos.punto_de_venta_del_perfil(pos_profile)
	pdv = factura.punto_de_venta_propuesto(
		del_perfil,
		punto_de_venta or datos.punto_de_venta_del_usuario(company, frappe.session.user),
		datos.puntos_de_venta_activos(company),
	)
	habilitados = conf.tipos_del_punto_de_venta(habilitados, datos.tipos_del_punto_de_venta(pdv))
	return {
		"habilitados": habilitados,
		"dte_tipo_dte": factura.tipo_propuesto(
			habitual, habilitados, en_caja=datos.en_caja(doc), es_venta=datos.es_venta(doc)
		),
		"dte_punto_venta": pdv,
		"dte_establecimiento": pdv and frappe.db.get_value("Punto de Venta DTE", pdv, "establecimiento"),
		"dte_condicion_operacion": factura.condicion_propuesta(
			getdate(posting_date), due_date and getdate(due_date)
		),
		**_titulo_de_los_bienes(doc),
		"punto_de_venta_fijo": bool(del_perfil),
		"documentos_asociados": asociados.opciones(
			frappe.db.get_value("Company", company, "dte_actividad_economica")
		),
	}


def _titulo_de_los_bienes(doc):
	"""El que se propone en una entrega; en una transferencia, el título y el cliente que dicen los almacenes."""
	if doc.doctype != conf.TRANSFERENCIA:
		return {"dte_titulo_bienes": nre.PROPIEDAD}
	e = traslados.envio(doc)
	return {"dte_titulo_bienes": e.titulo, "dte_cliente": e.llega_a.cliente}


def _del_original(doc):
	"""El tipo de DTE y la condición de la operación de una devolución o de una nota de débito, que fija su factura
	original. Vacío en una venta o una compra."""
	condicion = datos.condicion(doc)
	if condicion in conf.PRIMERAS:
		return {}
	return {
		"dte_tipo_dte": factura.AJUSTE[datos.tipo_del_original(doc), condicion],
		"dte_condicion_operacion": frappe.db.get_value(
			doc.doctype, doc.return_against, "dte_condicion_operacion"
		),
	}


def _marcas_de_correccion(doc):
	"""«Corrige a» solo la pone «Corregir venta de caja cerrada»; la marca de la devolución, el botón o el conector, si el
	botón no puede corregir esa venta. Quien guarda el documento a mano o por la API no las cambia. Al enmendar una venta
	corregida se conservan las de la anterior."""
	if doc.flags.dte_correccion or not datos.es_venta(doc):
		return
	campos = ("dte_corrige_a", "dte_correccion_no_aceptada")
	anterior = (
		doc.get("amended_from") and frappe.db.get_value(doc.doctype, doc.amended_from, campos, as_dict=True)
	) or {}
	for campo in campos:
		doc.set(campo, anterior.get(campo))
	if not doc.dte_correccion_no_aceptada:
		doc.dte_correccion_no_aceptada = caja.devolucion_sin_dte(doc)


def _mandante(doc, lineas):
	"""El de los ítems en una venta; el del documento que ajusta en una nota o un retorno. lineas: las de lectura.mandantes."""
	if doc.dte_tipo_dte in conf.AJUSTES:
		return frappe.db.get_value(doc.doctype, doc.return_against, "dte_mandante")
	return tercero.mandante(lineas)


def _borrador(doc, habilitados):
	"""Lo que la sección muestra según los ítems: el mandante, el aviso y, en una exportación, si pide los datos aduaneros,
	el tipo del régimen elegido y de quién puede ser un documento asociado."""
	mandantes = lectura.mandantes(doc)
	exporta, lineas = doc.dte_tipo_dte == conf.EXPORTACION, lectura.articulos(doc)
	tipo_de_regimen = exporta and fex.tipo_de_regimen(doc.get("dte_regimen"))
	return {
		"exporta": exporta,
		"con_aduana": exporta and fex.con_bienes(lineas),
		"mandante": _mandante(doc, mandantes),
		"nota": (doc.dte_tipo_dte not in conf.AJUSTES and tercero.error_mezcla(mandantes))
		or fex.nota_del_borrador(
			{
				"tipo": doc.dte_tipo_dte,
				"habilitados": habilitados,
				"lineas": lineas,
				"en_el_salvador": not doc.customer
				or datos.direccion_en_el_salvador(frappe.get_cached_doc("Customer", doc.customer)),
			}
		),
		"tipo_de_regimen": tipo_de_regimen
		and frappe.db.get_value("Tipo de regimen MH", tipo_de_regimen, "titulo"),
		"documentos_asociados": asociados.opciones(
			frappe.db.get_value("Company", doc.company, "dte_actividad_economica"), exportacion=exporta
		),
	}


def _completar_borrador(doc, habilitados):
	"""Al guardar: el mandante, el aviso y el tipo de régimen, y vacíos los datos aduaneros que ese DTE no lleva."""
	e = _borrador(doc, habilitados)
	doc.update(
		{
			"dte_mandante": e["mandante"],
			"dte_nota": e["nota"],
			"dte_tipo_regimen": e["tipo_de_regimen"] or None,
		}
	)
	if e["exporta"] and not e["con_aduana"]:
		doc.update(
			{
				"dte_recinto_fiscal": None,
				"dte_regimen": None,
				"dte_tipo_regimen": None,
				"dte_transportes": [],
			}
		)


@frappe.whitelist()
def borrador(doc):
	"""Para el formulario, sin guardar: lo mismo que el servidor pondrá en la sección al guardar."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "create" if inv.is_new() else "write", throw=True)
	return _borrador(inv, datos.habilitados(inv))


def quitar_dte_copiado(doc):
	"""«Modificar» (amend) copia hasta los campos no_copy: el DTE del documento nuevo lo pone el conector."""
	if doc.is_new():
		for campo in (
			"dte",
			"dte_estado",
			"dte_situacion",
			"dte_numero_control",
			"dte_codigo_generacion",
			"dte_valor_ajustado",
		):
			doc.set(campo, None)


def completar_punto_de_venta(doc, habilitados):
	"""El punto de venta y el establecimiento propuestos, si la persona no los eligió."""
	propuestos = _propuestos(doc, habilitados, None, (doc.posting_date, None), doc.dte_punto_venta)
	for campo in ("dte_punto_venta", "dte_establecimiento"):
		doc.set(campo, doc.get(campo) or propuestos[campo])


def revisar_punto_de_venta(doc, habilitados):
	"""Que el establecimiento y el punto de venta estén activos, se correspondan y emitan ese tipo. Devuelve el punto de venta."""
	est = (
		frappe.db.get_value(
			"Establecimiento DTE", doc.dte_establecimiento, ["emisor", "codigo_mh", "activo"], as_dict=True
		)
		or {}
	)
	datos.error(
		factura.error_establecimiento_de_otra_empresa(est.get("codigo_mh"), est.get("emisor"), doc.company)
	)
	datos.error(factura.error_inactivo("El establecimiento", est.get("codigo_mh"), est.get("activo")))
	pdv = (
		frappe.db.get_value(
			"Punto de Venta DTE",
			doc.dte_punto_venta,
			["establecimiento", "codigo_mh", "activo", "impresion_dte", "maximo_items_ticket", "titulo"],
			as_dict=True,
		)
		or {}
	)
	datos.error(
		factura.error_tipo_del_punto_de_venta(
			pdv.get("titulo"),
			doc.dte_tipo_dte,
			conf.tipos_del_punto_de_venta(habilitados, datos.tipos_del_punto_de_venta(doc.dte_punto_venta)),
		)
	)
	datos.error(factura.error_inactivo("El punto de venta", pdv.get("codigo_mh"), pdv.get("activo")))
	datos.error(
		factura.error_punto_de_venta_de_otro_establecimiento(
			doc.dte_punto_venta,
			pdv.get("establecimiento"),
			doc.dte_establecimiento,
			pdv.get("codigo_mh"),
			est.get("codigo_mh"),
		)
	)
	return pdv


def _preparar_compra(doc):
	"""El tipo de DTE de una compra depende de sus líneas y de su proveedor: el que ya no le toca se vuelve a proponer. La fila de
	retención se pone o se quita aunque la compra ya no dé un DTE."""
	if doc.dte_tipo_dte and doc.dte_tipo_dte not in datos.habilitados(doc):
		doc.dte_tipo_dte = None
	renta_compra.completar(doc)
	if datos.emisor_activo(doc.company):
		retencion.descontar_renta_del_pago(
			doc
		)  # antes de la fila de IVA, que parte de una compra pagada completa
	if retencion.lleva_retencion(doc):
		doc.bill_no = cre.numero(doc.bill_no)
		retencion.poner_filas(doc)
		if doc.docstatus == 0:
			datos.aviso(retencion.aviso_por_opcion(doc))
	renta_compra.avisar(doc)


def _preparar(doc):
	"""Lo que se limpia o se completa aunque la empresa no emita DTE."""
	_marcas_de_correccion(doc)
	if doc.doctype == conf.TRANSFERENCIA:
		traslados.preparar(doc)
	elif doc.doctype == conf.ENTREGA:
		correccion.al_guardar(doc)
	elif datos.es_compra(doc):
		_preparar_compra(doc)
	elif datos.es_venta(doc):
		doc.dte_mandante = None  # nunca el que escribió una persona: _completar_borrador pone el de los ítems
		consignacion.preparar(doc)
	_preparar_saldo_inicial(doc)
	if doc.get("dte_recuperado"):
		recuperacion.completar(doc)


def _es_saldo_sin_dte(doc):
	"""El saldo inicial de una empresa que emite DTE: en las demás, el conector no toca la factura."""
	return datos.es_saldo_inicial(doc) and datos.emisor_activo(doc.company)


def _preparar_saldo_inicial(doc):
	"""El motivo por el que no emite queda en «Situación»; los datos del DTE y las filas de retención se quitan."""
	if _es_saldo_sin_dte(doc):
		doc.update(dict.fromkeys(campo for campo, _ in factura.CAMPOS))
		doc.update({"dte_nota": None, "dte_situacion": factura.SALDO_INICIAL})
		retencion.quitar_filas(doc)
	elif doc.get("dte_situacion") == factura.SALDO_INICIAL:
		doc.dte_situacion = None


def _revisar_saldo_inicial(doc):
	if not _es_saldo_sin_dte(doc):
		return
	cuenta = "expense_account" if datos.es_compra(doc) else "income_account"
	tipos = [frappe.get_cached_value("Account", it.get(cuenta), "account_type") for it in doc.items]
	datos.error(
		factura.error_saldo_inicial(tipos, mueve_inventario=doc.update_stock, con_impuestos=bool(doc.taxes))
	)


def antes_de_cambiar_documento_validado(doc, method=None):
	"""ERPNext deja cambiar en una compra validada la marca de apertura y la cuenta de cada línea."""
	if not datos.es_entrega(doc) and doc.has_value_changed("is_opening") and datos.emisor_activo(doc.company):
		datos.error(factura.SALDO_YA_VALIDADO)
	cierre.antes_de_cambiar_cuenta(doc)
	_revisar_saldo_inicial(doc)


def _poner_saldo(doc):
	"""El saldo con lo pagado y los anticipos: la condición que se propone y la revisión de los pagos salen de él."""
	if doc.get("is_paid") or doc.get("allocate_advances_automatically"):
		# ERPNext pone el pago de la compra y los anticipos después de calcular el saldo.
		doc.calculate_taxes_and_totals()


def _completar_operacion(doc, *, sin_condicion):
	"""Las retenciones, el saldo y, si nadie la eligió, la condición de la operación de una venta o una compra."""
	if not datos.es_compra(doc):
		retencion.poner_filas(doc)
		retencion.avisar_ambos(doc)
	elif doc.docstatus == 0 and doc.dte_tipo_dte == conf.SUJETO_EXCLUIDO:
		if not renta_configuracion.calcula(doc.company):  # DTE-RENTA-03 lo reemplaza
			datos.aviso(lectura.aviso_de_renta(doc))
	_poner_saldo(doc)
	if sin_condicion:
		# ESP-007: sin saldo, contado; nada cobrado o pagado, crédito; en parte, otro.
		doc.dte_condicion_operacion = rd.condicion_propuesta(lectura.por_liquidar(doc), lectura.saldo(doc))


def validar_documento(doc, method=None):
	"""Al guardar: completa lo que falte con los valores propuestos y comprueba la coherencia."""
	quitar_dte_copiado(doc)
	_preparar(doc)
	if not datos.aplica(doc):
		return
	contraparte = datos.contraparte(doc)
	if contraparte and doc.has_value_changed(conf.CONTRAPARTE[doc.doctype]):
		datos.aviso(formatos.aviso_tipo_de_documento(datos.persona(contraparte)))
	habilitados = datos.habilitados(doc)
	doc.update(_del_original(doc))
	propuestos = _propuestos(
		doc,
		habilitados,
		doc.get("pos_profile"),
		(doc.posting_date, doc.get("due_date")),
		doc.dte_punto_venta,
	)
	sin_condicion = not doc.get("dte_condicion_operacion")
	for campo, _ in factura.campos(doc.doctype):
		doc.set(campo, doc.get(campo) or propuestos[campo])
	if doc.doctype == conf.ENTREGA:
		retencion.poner_filas(doc)  # quita las que ERPNext copia de la factura de la que sale la entrega
	elif not datos.es_entrega(doc):
		_completar_operacion(doc, sin_condicion=sin_condicion)
	datos.error(fex.error_en_caja(doc.dte_tipo_dte, en_caja=datos.en_caja(doc)))
	datos.error(conf.error_empresa_no_emite(doc.company, doc.dte_tipo_dte, habilitados))
	if datos.es_venta(doc):
		if doc.dte_tipo_dte not in conf.VENTAS_LOCALES:
			doc.set("dte_liquidacion", None)  # solo una factura o un crédito fiscal la relaciona
		_completar_borrador(doc, habilitados)
	if doc.get("dte_recuperado"):  # no se emite: su punto de venta pudo cerrarse después
		return
	pdv = revisar_punto_de_venta(doc, habilitados)
	datos.error(
		rd.error_tope_ticket(pdv.get("impresion_dte"), pdv.get("maximo_items_ticket"), len(doc.items))
	)
	if (
		doc.flags.dte_correccion
	):  # conserva el punto de venta del DTE rechazado, aunque se corrija en otra caja
		return
	del_perfil = datos.punto_de_venta_del_perfil(doc.get("pos_profile"))
	datos.error(
		factura.error_punto_de_venta_de_la_caja(
			doc.dte_punto_venta,
			del_perfil,
			doc.get("pos_profile"),
			del_perfil and frappe.db.get_value("Punto de Venta DTE", del_perfil, "codigo_mh"),
		)
	)


@frappe.whitelist()
def tope_de_items(pos_profile):
	"""Tope de ítems por venta de la caja, para que la pantalla de punto de venta no agregue más; 0 sin tope de ticket."""
	frappe.has_permission("POS Profile", "read", pos_profile, throw=True)
	pdv = datos.punto_de_venta_del_perfil(pos_profile)
	v = pdv and frappe.db.get_value(
		"Punto de Venta DTE", pdv, ["impresion_dte", "maximo_items_ticket"], as_dict=True
	)
	return (
		rd.tope_de_items(v.impresion_dte, v.maximo_items_ticket) if v and v.impresion_dte == rd.TICKET else 0
	)


def antes_de_validar_documento(doc, method=None):
	"""Al validar (submit): la última barrera de las ventas de caja, la factura original de una devolución o de una nota de
	débito, y los cuatro campos obligatorios."""
	if datos.emite(doc.company, conf.REMISION) and (sin_lugar := traslados.error(doc)):
		_detener_transferencia(doc, sin_lugar)
	consignacion.revisar(doc)
	if _es_saldo_sin_dte(doc) and not datos.VALIDAN_SALDOS & set(frappe.get_roles()):
		datos.error(factura.SALDO_SIN_ROL)
	_revisar_saldo_inicial(doc)
	if datos.es_compra(doc):
		_revisar_numero(doc)
		renta_compra.revisar_datos(doc)
	if not datos.sujeta(doc):
		return
	renta_cobro.revisar_venta(doc)
	condicion = datos.condicion(doc)
	if condicion == conf.VENTA:
		if not doc.get("dte_recuperado"):
			_revisar_caja(doc)
	elif condicion not in conf.PRIMERAS:
		notas.revisar_original(doc)
	if not datos.aplica(doc):
		return
	datos.error(factura.error_falta_campo(doc.as_dict()))
	if doc.get("dte_recuperado"):
		recuperacion.revisar(doc)
	else:
		emision_validar.antes_de_validar(doc)


def _revisar_numero(compra):
	"""DTE-COMPRA-01. Con el comprobante de retención lo pide DTE-CRE-01, junto con los demás datos del documento."""
	if compra.dte_tipo_dte != conf.RETENCION and retencion.pide_numero(compra):
		datos.error(cre.error_sin_numero(compra.bill_no, frappe._(compra.meta.get_label("bill_no"))))


def _detener_transferencia(doc, texto):
	"""DTE-NRE-05 y 09. Solo la primera se avisa a los administradores DTE: son quienes ponen cada almacén en su establecimiento."""
	if not texto.startswith(rt.SIN_ESTABLECIMIENTO):
		datos.error(texto)
	asunto = f"Transferencia de material sin validar en {doc.company}"
	datos.fallar_con_copia(doc.company, rt.SIN_ESTABLECIMIENTO, asunto, texto, datos.administradores())


def _revisar_caja(doc):
	"""DTE-CAJA-04: una venta de caja no se completa si su punto de venta no puede emitir la factura."""
	pdv = doc.get("dte_punto_venta") or datos.punto_de_venta_del_perfil(doc.get("pos_profile"))
	bloqueo = conf.error_caja_04(
		doc.company,
		doc.doctype,
		doc.get("pos_profile"),
		conf.tipos_del_punto_de_venta(datos.tipos(doc.company), datos.tipos_del_punto_de_venta(pdv)),
		(pdv and frappe.db.get_value("Punto de Venta DTE", pdv, "titulo")) or "sin elegir",
	)
	if bloqueo:
		_avisar_bloqueo_de_caja(doc, bloqueo[1])
		frappe.throw(f"{bloqueo[0]}<br><br>{bloqueo[1]}", title="Venta no completada")


def antes_de_guardar_documento(doc, method=None):
	reemplazo.antes_de_guardar(doc)
	if datos.es_compra(doc):
		renta_compra.proponer(doc)


def al_validar_documento(doc, method=None):
	reemplazo.al_validar(doc)
	if doc.get("dte_recuperado"):
		recuperacion.unir(doc)
	elif datos.aplica(doc):
		emision_validar.al_validar(doc)
	elif doc.get("dte_correccion_no_aceptada") and not doc.flags.dte_correccion:
		datos.aviso(rcj.msg_devolucion_sin_dte(doc.return_against))
	elif retencion.lleva_retencion(doc) and doc.is_return:
		notas.avisar_sin_nota(doc, abs(compras.retenido(doc)))
	if datos.es_compra(doc):
		constancia_renta.al_validar(doc)


def antes_de_cancelar_documento(doc, method=None):
	emision.antes_de_cancelar(doc)
	reemplazo.antes_de_cancelar(doc)


def al_cancelar_documento(doc, method=None):
	emision.al_cancelar(doc)
	reemplazo.al_cancelar(doc)
	correccion.al_cancelar(doc)
	if datos.es_compra(doc):
		renta_compra.al_cancelar(doc)
		constancia_renta.al_cancelar(doc)


def _avisar_bloqueo_de_caja(doc, detalle):
	"""DTE-CAJA-04: avisa a los System Manager, con copia a los administradores DTE, y lo anota en el registro
	de errores de Frappe, después de que la venta se deshace. Hace commit."""
	empresa, cajero, perfil = doc.company, frappe.session.user, doc.get("pos_profile")

	def avisar():
		asunto = f"[DTE-CAJA-04] Venta de caja bloqueada en {perfil or 'una caja'} de {empresa}"
		datos.avisar(
			datos.administradores_y_tecnicos(),
			asunto,
			f"{detalle} Usuario en caja: {cajero}.",
			"Emisor DTE",
			empresa,
		)
		frappe.db.commit()

	frappe.db.after_rollback.add(avisar)


def validar_plantilla_de_impuestos(doc, method=None):
	"""«Venta no sujeta» solo en una plantilla que no cobra IVA."""
	cobra = any(
		t.tax_rate and frappe.get_cached_value("Account", t.tax_type, "dte_tributo") == rd.TRIBUTO_IVA
		for t in doc.get("taxes") or []
	)
	if doc.get("dte_no_sujeta") and cobra:
		frappe.throw(
			"Esta plantilla cobra IVA, así que sus ventas no pueden ser no sujetas. Desmarca la casilla."
		)
