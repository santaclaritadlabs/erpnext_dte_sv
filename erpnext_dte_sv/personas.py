"""Hooks del cliente y del proveedor: su tipo de documento, su domicilio y sus advertencias (ESP-010 y ESP-012)."""

import frappe
from frappe.utils import cint, escape_html, get_link_to_form

from erpnext_dte_sv import compras, datos, renta_configuracion
from erpnext_dte_sv.reglas import clientes, fex, formatos, proveedores, tercero
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.renta_configuracion import DOMICILIADO, PARAISO, alguna_empresa_calcula

TIPO_DE_DOCUMENTO = "dte_tipo_documento_identificacion"
EXCLUIDO = "dte_sujeto_excluido"


def validar_cliente(doc, method=None):
	_validar_persona(doc)
	datos.error(fex.error_actividad_del_cliente(doc.get("dte_actividad_texto")))
	datos.error(
		tercero.error_fuera_del_pais(
			escape_html(doc.customer_name), datos.pais(doc), es_mandante=doc.get("dte_es_mandante")
		)
	)
	if doc.tax_id and doc.has_value_changed("tax_id"):
		tipo = doc.get(TIPO_DE_DOCUMENTO)
		datos.aviso(
			clientes.aviso_duplicado(
				tipo, escape_html(doc.tax_id), _clientes_con_el_documento(doc.name, tipo, doc.tax_id)
			)
		)


def validar_proveedor(doc, method=None):
	antes = doc.get_doc_before_save()
	if antes:
		_seguir(doc, antes, DOMICILIADO, _domicilio_propuesto(antes), _domicilio_propuesto(doc))
		_seguir(doc, antes, EXCLUIDO, _excluido_propuesto(antes), _excluido_propuesto(doc))
	if not cint(doc.get(DOMICILIADO)):
		doc.set(EXCLUIDO, 0)  # el formulario no lo ofrece sin domicilio
	_validar_persona(doc)
	renta_configuracion.validar_proveedor(doc)


def al_guardar_cliente(doc, method=None):
	if doc.flags.in_insert and not datos.direccion_en_el_salvador(doc):
		doc.db_set(_documento_de_otro_pais(doc), update_modified=False)
	_poner_distrito(doc)


def _documento_de_otro_pais(doc):
	"""{campo: valor} que quita el NIT o el DUI que se propuso antes de saber que su dirección está en otro país: con él, el formulario
	rechazaría su número de identificación. El que ya tiene número conserva su tipo."""
	propio = doc.tax_id or doc.get(TIPO_DE_DOCUMENTO) not in (formatos.TIPO_NIT, formatos.TIPO_DUI)
	return {TIPO_DE_DOCUMENTO: doc.get(TIPO_DE_DOCUMENTO) if propio else None}


def _poner_distrito(doc):
	"""ERPNext crea la dirección que se escribe en la creación rápida sin el distrito, que no conoce."""
	distrito = doc.flags.in_insert and doc.get("dte_distrito")
	if distrito and doc.get("address_line1"):
		direccion = frappe.get_doc("Address", datos.direccion_principal(doc))
		direccion.dte_distrito = distrito
		direccion.save(ignore_permissions=True)  # la acaba de crear la misma persona


def al_guardar_proveedor(doc, method=None):
	"""La dirección que se escribe en la creación rápida nace después de validar el proveedor: si es de otro país, el
	proveedor nuevo no queda domiciliado."""
	if doc.flags.in_insert and not _domicilio_propuesto(doc):
		doc.db_set({DOMICILIADO: 0, EXCLUIDO: 0, **_documento_de_otro_pais(doc)}, update_modified=False)
	_poner_distrito(doc)
	renta_configuracion.proveedor_guardado(doc)


def al_guardar_direccion(doc, method=None):
	"""La dirección principal de un proveedor se guarda aparte de su ficha: su domicilio y su renta la siguen."""
	antes = doc.get_doc_before_save()
	aqui_antes = cint(clientes.esta_en_el_salvador(antes and antes.country))
	aqui = cint(clientes.esta_en_el_salvador(doc.country))
	for proveedor in renta_configuracion.proveedores_de_la_direccion(doc):
		if proveedor.get(DOMICILIADO) == aqui_antes != aqui:
			documento = {} if aqui else _documento_de_otro_pais(proveedor)
			proveedor.db_set({DOMICILIADO: aqui, EXCLUIDO: 0, **documento}, update_modified=False)
			if not aqui and tipos_configurados("Supplier"):
				pais = renta_configuracion.nombre_del_pais(doc.country)
				datos.aviso(proveedores.aviso_sin_domicilio(escape_html(proveedor.supplier_name), pais))
		renta_configuracion.direccion_guardada(proveedor)


def _validar_persona(doc):
	datos.error(formatos.error_tipo_de_persona(doc.doctype, datos.tipo_de_persona(doc)))
	propuesto = _documento_propuesto(doc)
	sirve = not formatos.error_documento_identificacion(propuesto, doc.tax_id)
	antes = doc.get_doc_before_save()
	if not antes:
		# Sin una empresa que use estos datos, el campo no se ve: un número de otro formato (el de una empresa extranjera)
		# se guarda sin tipo, en vez de detener el guardado.
		if sirve or tipos_configurados(doc.doctype):
			doc.set(TIPO_DE_DOCUMENTO, doc.get(TIPO_DE_DOCUMENTO) or propuesto)
	# Con el número que ya tiene, el tipo nuevo puede no ser válido: entonces se queda el anterior, con su advertencia.
	elif sirve:
		_seguir(doc, antes, TIPO_DE_DOCUMENTO, _documento_propuesto(antes), propuesto)
	datos.error(formatos.error_nrc(doc.get("dte_nrc")))
	datos.error(formatos.error_documento_identificacion(doc.get(TIPO_DE_DOCUMENTO), doc.tax_id))


def _seguir(doc, antes, campo, propuesto_antes, propuesto):
	doc.set(
		campo,
		formatos.tras_un_cambio(
			doc.get(campo), guardado=antes.get(campo), propuesto_antes=propuesto_antes, propuesto=propuesto
		),
	)


def _documento_propuesto(doc):
	p = datos.persona(doc)
	return formatos.tipo_de_documento(p["tipo_de_persona"], p["nrc"], en_el_salvador=p["en_el_salvador"])


def _domicilio_propuesto(doc):
	return cint(datos.direccion_en_el_salvador(doc))


def _excluido_propuesto(doc):
	return cint(
		proveedores.excluido_propuesto(
			datos.tipo_de_persona(doc), doc.get("dte_nrc"), domiciliado=doc.get(DOMICILIADO)
		)
	)


@frappe.whitelist()
def propuestas(doc):
	"""Para el formulario del cliente o del proveedor, sin guardar: {campo: valor propuesto}, la advertencia del tipo de
	documento elegido, si se pide la actividad de un cliente del extranjero, si puede ser mandante y, en el proveedor, la pregunta por su
	domicilio."""
	doc = frappe.get_doc(frappe.parse_json(doc))
	if doc.doctype not in conf.TIPOS_POR_PERSONA:
		frappe.throw(f"{doc.doctype} no es un cliente ni un proveedor.")
	frappe.has_permission(
		doc.doctype, "create" if doc.is_new() else "read", None if doc.is_new() else doc.name, throw=True
	)
	# Sin una empresa que use el tipo de documento, el formulario no lo muestra y no propone uno que detenga el guardado.
	tipos, persona = tipos_configurados(doc.doctype), datos.persona(doc)
	salida = {
		"propuestos": {TIPO_DE_DOCUMENTO: _documento_propuesto(doc) if tipos else None},
		"advertencia": formatos.aviso_tipo_de_documento(persona),
		"pide_actividad": conf.EXPORTACION in tipos and not persona["en_el_salvador"],
	}
	if doc.doctype == "Customer":
		# Marcada en un cliente que pasó a otro país se sigue viendo: hay que poder quitarla (DTE-TER-03).
		salida["ofrece_mandante"] = conf.LIQUIDACION in datos.tipos_del_sitio() and bool(
			persona["en_el_salvador"] or doc.get("dte_es_mandante")
		)
	else:
		s = renta_configuracion.situacion(doc)
		salida["propuestos"] |= {
			DOMICILIADO: _domicilio_propuesto(doc),
			EXCLUIDO: _excluido_propuesto(doc),
			PARAISO: s.propuesto,
		}
		if alguna_empresa_calcula():
			salida["renta"] = s
		salida["pregunta"] = proveedores.pregunta_domicilio(escape_html(doc.supplier_name or "El proveedor"))
	return salida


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


@frappe.whitelist()
def tipos_configurados(doctype="Customer"):
	"""Los tipos de DTE por los que un cliente (los de venta) o un proveedor (los de compra) lleva los datos del MH, entre
	los que emite algún emisor activo del sitio. Vacío, el formulario no muestra la sección del MH. Sin permiso propio: lo
	lee quien edita un cliente o un proveedor y solo devuelve códigos de tipo de DTE."""
	return [tipo for tipo in datos.tipos_del_sitio() if tipo in conf.TIPOS_POR_PERSONA[doctype]]


@frappe.whitelist()
def se_retiene_a_no_inscritos():
	"""Si el artículo muestra su casilla de la retención del 13 %: algún emisor activo emite los dos DTE que da esa compra. Sin
	permiso propio, como tipos_configurados."""
	return any(map(compras.emite_los_dos, frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name")))


@frappe.whitelist()
def se_calcula_la_renta():
	"""Si el artículo muestra su tipo de renta: alguna empresa del sitio la calcula. Sin permiso propio, como tipos_configurados."""
	return alguna_empresa_calcula()


@frappe.whitelist()
def campos_por_tipo():
	"""{campo: si se muestra} de los campos del proveedor que sirven a un solo tipo de DTE. Sin permiso propio, como
	tipos_configurados."""
	tipos = tipos_configurados("Supplier")
	visibles = {campo: tipo in tipos for tipo, campos in conf.CAMPOS_DE_UN_TIPO.items() for campo in campos}
	return visibles | {DOMICILIADO: visibles[DOMICILIADO] or alguna_empresa_calcula()}
