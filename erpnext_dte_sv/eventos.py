"""Hooks en documentos de ERPNext: traen los datos, llaman a las reglas y guardan el resultado."""

import frappe
from frappe import _dict
from frappe.model.rename_doc import rename_doc
from frappe.utils import cint, escape_html, get_link_to_form, getdate

from erpnext_dte_sv import datos, emision, emision_validar, lectura, notas, retencion
from erpnext_dte_sv.reglas import asociados, clientes, factura, fex, formatos, tercero
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import correlativo as corr
from erpnext_dte_sv.reglas import documento as rd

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


def validar_cliente(doc, method=None):
	_proponer_tipo_de_documento(doc)
	datos.error(formatos.error_nrc(doc.get("dte_nrc")))
	datos.error(fex.error_actividad_del_cliente(doc.get("dte_actividad_texto")))
	datos.error(
		formatos.error_documento_identificacion(doc.get("dte_tipo_documento_identificacion"), doc.tax_id)
	)
	datos.error(
		tercero.error_fuera_del_pais(
			escape_html(doc.customer_name),
			datos.pais_del_cliente(doc),
			es_mandante=doc.get("dte_es_mandante"),
		)
	)
	if doc.tax_id and doc.has_value_changed("tax_id"):
		tipo = doc.get("dte_tipo_documento_identificacion")
		datos.aviso(
			clientes.aviso_duplicado(
				tipo, escape_html(doc.tax_id), _clientes_con_el_documento(doc.name, tipo, doc.tax_id)
			)
		)


def _proponer_tipo_de_documento(doc):
	"""Al crear el cliente sin tipo de documento, y al cambiar su tipo de persona o su NRC si el tipo que tiene era el
	propuesto: uno que eligió una persona no se cambia."""
	campo, en_el_salvador = "dte_tipo_documento_identificacion", datos.cliente_en_el_salvador(doc)
	propuesto = formatos.tipo_de_documento(
		doc.customer_type, doc.get("dte_nrc"), en_el_salvador=en_el_salvador
	)
	antes = doc.get_doc_before_save()
	if not antes:
		doc.set(campo, doc.get(campo) or propuesto)
		return
	anterior = formatos.tipo_de_documento(
		antes.customer_type, antes.get("dte_nrc"), en_el_salvador=en_el_salvador
	)
	if propuesto != anterior and doc.get(campo) == antes.get(campo) == anterior:
		# Con el número que ya tiene, el tipo nuevo puede no ser válido: entonces se queda el anterior, con su advertencia.
		if not formatos.error_documento_identificacion(propuesto, doc.tax_id):
			doc.set(campo, propuesto)


@frappe.whitelist()
def documento_del_cliente(cliente):
	"""Para el formulario del cliente, sin guardar: el tipo de documento que se propone y la advertencia del elegido."""
	doc = frappe.get_doc(frappe.parse_json(cliente))
	frappe.has_permission(
		"Customer", "create" if doc.is_new() else "read", None if doc.is_new() else doc.name, throw=True
	)
	p = datos.persona(doc)
	return {
		"propuesto": formatos.tipo_de_documento(
			p["tipo_de_persona"], p["nrc"], en_el_salvador=p["en_el_salvador"]
		),
		"advertencia": formatos.aviso_tipo_de_documento(p),
		"pide_actividad": conf.EXPORTACION in tipos_configurados() and not p["en_el_salvador"],
		# Marcada en un cliente que pasó a otro país se sigue viendo: hay que poder quitarla (DTE-TER-03).
		"ofrece_mandante": conf.LIQUIDACION in datos.tipos_del_sitio()
		and bool(p["en_el_salvador"] or doc.get("dte_es_mandante")),
	}


def _clientes_con_el_documento(cliente, tipo, numero):
	"""[(enlace al cliente, deshabilitado)] de los demás clientes, de cualquier empresa, con ese documento."""
	documento = clientes.documento_comparable(tipo, numero)
	# La base de datos descarta los demás sin leerlos; la regla decide según el tipo de documento de cada uno.
	candidatos = frappe.db.sql(
		"""select name, customer_name, disabled, tax_id, dte_tipo_documento_identificacion as tipo from `tabCustomer`
		where replace(replace(tax_id, '-', ''), ' ', '') = %s and name != %s order by disabled, name""",
		(documento.replace("-", ""), cliente),
		as_dict=True,
	)
	return [
		(get_link_to_form("Customer", c.name, escape_html(c.customer_name)), c.disabled)
		for c in candidatos
		if clientes.documento_comparable(c.tipo, c.tax_id) == documento
	]


def validar_direccion(doc, method=None):
	"""Al elegir el distrito se completan municipio y departamento; una combinación incorrecta se rechaza."""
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
def empresas_que_liquidan():
	"""Para el formulario de la liquidación a un mandante: las empresas que emiten su comprobante."""
	frappe.has_permission(conf.LIQUIDACION_A_MANDANTE, "create", throw=True)
	return [e for e in frappe.get_list("Company", pluck="name") if datos.emite(e, conf.LIQUIDACION)]


@frappe.whitelist()
def tipos_configurados():
	"""Tipos de DTE de venta que emite algún emisor activo del sitio: los que se ofrecen como tipo habitual del cliente. Vacío,
	el cliente no muestra la sección del MH. Sin permiso propio: lo lee quien edita un cliente y solo devuelve códigos
	de tipo de DTE."""
	return [tipo for tipo in datos.tipos_del_sitio() if tipo in conf.VENTAS]


@frappe.whitelist()
def empresa_exporta(empresa):
	"""Si la empresa emite facturas de exportación: su cuenta muestra «Concepto en la exportación»."""
	frappe.has_permission("Account", "read", throw=True)
	return datos.emite(empresa, conf.EXPORTACION)


def menu(bootinfo):
	"""Quita la liquidación a mandantes del menú y del buscador si ninguna empresa del sitio emite su comprobante."""
	if conf.LIQUIDACION in datos.tipos_del_sitio():
		return
	for campo, valor in bootinfo["user"].items():
		if campo.startswith("can_") and conf.LIQUIDACION_A_MANDANTE in valor:
			valor.remove(conf.LIQUIDACION_A_MANDANTE)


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
	pos_profile=None,
	posting_date=None,
	due_date=None,
	is_return=0,
	is_debit_note=0,
	is_consolidated=0,
	return_against=None,
	punto_de_venta=None,
	is_pos=0,
):
	"""Para el formulario: si la sección aplica al documento y sus valores propuestos. punto_de_venta: el que ya
	eligió la persona, que limita los tipos de DTE."""
	frappe.has_permission(doctype, "create", throw=True)
	doc = _dict(
		doctype=doctype,
		company=company,
		is_return=cint(is_return),
		is_debit_note=cint(is_debit_note),
		is_consolidated=cint(is_consolidated),
		return_against=return_against,
		is_pos=cint(is_pos),
	)
	if not datos.aplica(doc):
		return {"aplica": False}
	habilitados, condicion = datos.habilitados(doc), datos.condicion(doc)
	propuestos = _propuestos(
		habilitados,
		company,
		customer,
		pos_profile,
		(posting_date, due_date),
		punto_de_venta,
		en_caja=datos.en_caja(doc),
	)
	return {
		"aplica": True,
		"tipo_fijo": condicion != conf.VENTA,
		"con_mandantes": datos.emite(company, conf.LIQUIDACION),
		**propuestos,
		**_del_original(doc),
	}


def _propuestos(habilitados, company, customer, pos_profile, fechas, punto_de_venta=None, *, en_caja=False):
	"""habilitados: los tipos que el emisor emite desde este documento. fechas: (fecha del documento, vencimiento)."""
	posting_date, due_date = fechas
	habitual = customer and frappe.db.get_value("Customer", customer, "dte_tipo_dte_habitual")
	del_perfil = datos.punto_de_venta_del_perfil(pos_profile)
	pdv = factura.punto_de_venta_propuesto(
		del_perfil,
		punto_de_venta or datos.punto_de_venta_del_usuario(company, frappe.session.user),
		datos.puntos_de_venta_activos(company),
	)
	habilitados = conf.tipos_del_punto_de_venta(habilitados, datos.tipos_del_punto_de_venta(pdv))
	return {
		"habilitados": habilitados,
		"dte_tipo_dte": factura.tipo_propuesto(habitual, habilitados, en_caja=en_caja),
		"dte_punto_venta": pdv,
		"dte_establecimiento": pdv and frappe.db.get_value("Punto de Venta DTE", pdv, "establecimiento"),
		"dte_condicion_operacion": factura.condicion_propuesta(
			getdate(posting_date), due_date and getdate(due_date)
		),
		"punto_de_venta_fijo": bool(del_perfil),
		"documentos_asociados": asociados.opciones(
			frappe.db.get_value("Company", company, "dte_actividad_economica")
		),
	}


def _del_original(doc):
	"""El tipo de DTE y la condición de la operación de una devolución o de una nota de débito, que fija su factura
	original. Vacío en una venta."""
	condicion = datos.condicion(doc)
	if condicion == conf.VENTA:
		return {}
	return {
		"dte_tipo_dte": factura.AJUSTE[datos.tipo_del_original(doc), condicion],
		"dte_condicion_operacion": frappe.db.get_value(
			doc.doctype, doc.return_against, "dte_condicion_operacion"
		),
	}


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
				or datos.cliente_en_el_salvador(frappe.get_cached_doc("Customer", doc.customer)),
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
	propuestos = _propuestos(
		habilitados, doc.company, doc.customer, None, (doc.posting_date, None), doc.dte_punto_venta
	)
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


def validar_documento(doc, method=None):
	"""Al guardar: completa lo que falte con los valores propuestos y comprueba la coherencia."""
	quitar_dte_copiado(doc)
	doc.dte_mandante = (
		None  # nunca el que escribió una persona: lo pone _completar_borrador con el de los ítems
	)
	if not datos.aplica(doc):
		return
	if doc.customer and doc.has_value_changed("customer"):
		datos.aviso(
			formatos.aviso_tipo_de_documento(datos.persona(frappe.get_cached_doc("Customer", doc.customer)))
		)
	habilitados = datos.habilitados(doc)
	doc.update(_del_original(doc))
	propuestos = _propuestos(
		habilitados,
		doc.company,
		doc.get("customer"),
		doc.get("pos_profile"),
		(doc.posting_date, doc.get("due_date")),
		doc.dte_punto_venta,
		en_caja=datos.en_caja(doc),
	)
	sin_condicion = not doc.get("dte_condicion_operacion")
	for campo, _ in factura.CAMPOS:
		doc.set(campo, doc.get(campo) or propuestos[campo])
	retencion.poner_filas(doc)
	if sin_condicion:
		# Por lo cobrado (ESP-007): sin saldo, contado; nada cobrado, crédito; en parte, otro.
		doc.dte_condicion_operacion = rd.condicion_propuesta(lectura.total_factura(doc), lectura.saldo(doc))

	datos.error(fex.error_en_caja(doc.dte_tipo_dte, en_caja=datos.en_caja(doc)))
	datos.error(conf.error_empresa_no_emite(doc.company, doc.dte_tipo_dte, habilitados))
	if doc.dte_tipo_dte not in conf.VENTAS_LOCALES:
		doc.set(
			"dte_liquidacion", None
		)  # el formulario no la ofrece; solo una factura o un crédito fiscal la relaciona
	_completar_borrador(doc, habilitados)
	pdv = revisar_punto_de_venta(doc, habilitados)
	datos.error(
		rd.error_tope_ticket(pdv.get("impresion_dte"), pdv.get("maximo_items_ticket"), len(doc.items))
	)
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
	if not datos.sujeta(doc):
		return
	if datos.condicion(doc) == conf.VENTA:
		_revisar_caja(doc)
	else:
		notas.revisar_original(doc)
	if not datos.aplica(doc):
		return
	datos.error(factura.error_falta_campo({campo: doc.get(campo) for campo, _ in factura.CAMPOS}))
	emision_validar.antes_de_validar(doc)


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


def al_validar_documento(doc, method=None):
	if datos.aplica(doc):
		emision_validar.al_validar(doc)


def antes_de_cancelar_documento(doc, method=None):
	emision.antes_de_cancelar(doc)


def al_cancelar_documento(doc, method=None):
	emision.al_cancelar(doc)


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
