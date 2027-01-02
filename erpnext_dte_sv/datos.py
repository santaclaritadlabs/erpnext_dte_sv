"""Lecturas de la base de datos que usan los controladores y los hooks. Sin decisiones."""

from decimal import Decimal

import frappe
from frappe.contacts.doctype.address.address import get_default_address
from frappe.utils import cstr

from erpnext_dte_sv import compras, traslados
from erpnext_dte_sv.reglas import clientes, configuracion, cre, estados, factura, nota_retencion, proveedores
from erpnext_dte_sv.reglas.consignacion import LIQUIDADA
from erpnext_dte_sv.reglas.formatos import solo_digitos

ROL = "Administrador DTE"
TECNICO = "System Manager"
ROLES_DE_GESTION = (TECNICO, ROL)
VALIDAN_SALDOS = {*ROLES_DE_GESTION, "Accounts Manager"}
# Del DTE que ajusta una nota o un retorno.
CAMPOS_DEL_ORIGINAL = [
	"name",
	"estado",
	"motivo_espera",
	"ambiente",
	"tipo_dte",
	"fecha_emision",
	"documento",
	"retornar_hasta",
]


def D(valor):
	"""El Decimal de un número de ERPNext, sin los decimales de más del float."""
	return Decimal(cstr(valor or 0))


def nit(empresa):
	"""NIT de la empresa, solo dígitos: como lo pide el MH."""
	return solo_digitos(frappe.db.get_value("Company", empresa, "tax_id"))


def persona_con(tipo, nit):
	"""El proveedor o el cliente con ese NIT, si es uno solo."""
	con_ese_nit = frappe.db.sql(
		f"select name from `tab{tipo}` where replace(replace(tax_id, '-', ''), ' ', '') = %s and disabled = 0 limit 2",
		nit,
		pluck=True,
	)
	return con_ese_nit[0] if len(con_ese_nit) == 1 else None


def emisor_activo(empresa):
	return bool(empresa) and bool(frappe.db.get_value("Emisor DTE", {"name": empresa, "activo": 1}))


def tipos(empresa):
	"""Tipos de DTE del Emisor DTE de la empresa."""
	return _tipos(empresa, "Emisor DTE")


def emite(empresa, tipo):
	return emisor_activo(empresa) and tipo in tipos(empresa)


def tipos_del_sitio():
	"""Los tipos de DTE que emite algún emisor activo del sitio."""
	activos = frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name")
	return frappe.get_all(
		"Tipo DTE Emisor",
		filters={"parenttype": "Emisor DTE", "parent": ["in", activos]},
		pluck="tipo_documento",
		distinct=True,
	)


def tipos_del_punto_de_venta(punto_de_venta):
	"""Su lista «Tipos de DTE que emite»: vacía si emite todos los del emisor."""
	return _tipos(punto_de_venta, "Punto de Venta DTE") if punto_de_venta else []


def _tipos(parent, parenttype):
	return frappe.get_all(
		"Tipo DTE Emisor",
		filters={"parent": parent, "parenttype": parenttype},
		pluck="tipo_documento",
		order_by="idx",
	)


def punto_de_venta_con_tipo(empresa, tipo):
	"""Título de un punto de venta de la empresa que tiene el tipo en su lista, o None."""
	hija = frappe.qb.DocType("Tipo DTE Emisor")
	pdv = frappe.qb.DocType("Punto de Venta DTE")
	fila = (
		frappe.qb.from_(hija)
		.join(pdv)
		.on(pdv.name == hija.parent)
		.select(pdv.titulo)
		.where(
			(hija.parenttype == "Punto de Venta DTE")
			& (hija.tipo_documento == tipo)
			& (pdv.empresa == empresa)
		)
		.limit(1)
		.run(pluck=True)
	)
	return fila[0] if fila else None


def doc_ventas_caja():
	"""POS Settings decide, para todo el sitio, cómo se guardan las ventas de caja."""
	return frappe.db.get_single_value("POS Settings", "invoice_type") or "Sales Invoice"


def tiene_cajas(empresa):
	return bool(frappe.db.exists("POS Profile", {"company": empresa, "disabled": 0}))


def con_rol(rol):
	"""Usuarios habilitados con el rol, sin Administrator: no es una persona y nadie lee sus avisos."""
	has_role = frappe.qb.DocType("Has Role")
	user = frappe.qb.DocType("User")
	return (
		frappe.qb.from_(has_role)
		.join(user)
		.on(user.name == has_role.parent)
		.select(has_role.parent)
		.distinct()
		.where((has_role.role == rol) & (has_role.parenttype == "User") & (user.enabled == 1))
		.where(has_role.parent.notin(["Administrator", "Guest"]))
		.orderby(has_role.parent)
		.run(pluck=True)
	)


def administradores():
	return con_rol(ROL)


def tecnicos():
	return con_rol(TECNICO)


CONTADOR = "Accounts Manager"


def contadores():
	return con_rol(CONTADOR)


def administradores_y_tecnicos():
	return sorted(set(administradores()) | set(tecnicos()))


def notificar(usuario, asunto, texto, doctype, nombre):
	"""Una notificación de ERPNext."""
	frappe.get_doc(
		{
			"doctype": "Notification Log",
			"for_user": usuario,
			"type": "Alert",
			"subject": asunto,
			"email_content": texto,
			"document_type": doctype,
			"document_name": nombre,
		}
	).insert(ignore_permissions=True)


def avisar(usuarios, asunto, texto, doctype="Emisor DTE", nombre=None):
	"""Notificación dentro de ERPNext a cada usuario y una entrada en el registro de errores de Frappe. Una vez por causa:
	el mismo aviso (asunto y documento) no se repite a la misma persona en 24 horas."""
	desde = frappe.utils.add_to_date(frappe.utils.now_datetime(), hours=-24)
	nuevos = [
		u
		for u in dict.fromkeys(usuarios)
		if not frappe.db.exists(
			"Notification Log",
			{
				"for_user": u,
				"subject": asunto,
				"document_type": doctype,
				"document_name": nombre,
				"creation": [">", desde],
			},
		)
	]
	for usuario in nuevos:
		notificar(usuario, asunto, texto, doctype, nombre)
	if nuevos or not usuarios:
		frappe.log_error(asunto[:140], texto, doctype, nombre)


def hay_numeros_de_produccion(empresa, ano):
	"""Emitidos o escritos como punto de partida. Una serie en uso cuenta aunque esté en 0: un respaldo la dejó atrás."""
	serie = {"empresa": empresa, "ejercicio": ano, "ambiente": configuracion.PRODUCCION}
	return any(
		frappe.db.exists("Correlativo DTE", serie | usada)
		for usada in ({"ultimo_numero": [">", 0]}, {"en_uso": 1})
	)


def puntos_de_venta_activos(empresa):
	pdv = frappe.qb.DocType("Punto de Venta DTE")
	est = frappe.qb.DocType("Establecimiento DTE")
	return (
		frappe.qb.from_(pdv)
		.join(est)
		.on(pdv.establecimiento == est.name)
		.select(pdv.name)
		.where((pdv.empresa == empresa) & (pdv.activo == 1) & (est.activo == 1))
		.orderby(pdv.name)
		.run(pluck=True)
	)


def punto_de_venta_del_perfil(pos_profile):
	return pos_profile and frappe.db.get_value(
		"Punto de Venta DTE", {"pos_profile": pos_profile, "activo": 1}
	)


def punto_de_venta_del_usuario(empresa, usuario, excluir=None):
	filtros = {"empresa": empresa, "activo": 1}
	if excluir:
		filtros["name"] = ["!=", excluir]
	nombres = frappe.get_all("Punto de Venta DTE", filters=filtros, pluck="name")
	if not nombres:
		return None
	return frappe.db.get_value(
		"Usuario Punto de Venta DTE",
		{"parenttype": "Punto de Venta DTE", "parent": ["in", nombres], "usuario": usuario},
		"parent",
	)


def encargados(establecimiento):
	"""Los encargados de tienda del establecimiento que siguen habilitados."""
	elegidos = frappe.get_all(
		"Usuario Punto de Venta DTE",
		filters={"parenttype": "Establecimiento DTE", "parent": establecimiento},
		pluck="usuario",
		order_by="idx",
	)
	return frappe.get_all("User", filters={"name": ["in", elegidos], "enabled": 1}, pluck="name")


def empresas_de_la_direccion(direccion):
	return frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "parent": direccion, "link_doctype": "Company"},
		pluck="link_name",
	)


def _facturas(campo, valor):
	"""En cualquier estado, también canceladas: el chequeo de enlaces de Frappe las ignora."""
	return sum(frappe.db.count(dt, {campo: valor}) for dt in configuracion.DOCTYPES_DE_ORIGEN)


def usos_de_establecimiento(nombre):
	return {
		"facturas": _facturas("dte_establecimiento", nombre),
		"DTE": frappe.db.count("DTE", {"establecimiento": nombre}),
		"puntos de venta": frappe.db.count("Punto de Venta DTE", {"establecimiento": nombre}),
		"correlativos": frappe.db.count("Correlativo DTE", {"establecimiento": nombre}),
	}


def usos_de_punto_de_venta(nombre):
	return {
		"facturas": _facturas("dte_punto_venta", nombre),
		"DTE": frappe.db.count("DTE", {"punto_de_venta": nombre}),
	}


def error(mensaje, titulo=None):
	"""Detiene el guardado con el mensaje de una regla, si la regla devolvió uno."""
	if mensaje:
		frappe.throw(mensaje, title=titulo)


def fallar(texto, codigo, exc=frappe.ValidationError, titulo=None):
	"""Lanza el error con su código DTE- como valor (exc.codigo): quien lo atrapa no lo busca dentro del texto."""
	try:
		frappe.throw(texto, exc=exc, title=titulo)
	except exc as e:
		e.codigo = codigo
		raise


def fallar_con_copia(empresa, codigo, asunto, texto, usuarios=None):
	"""Detiene el guardado con el mensaje y lo avisa a los usuarios, o a los técnicos, después de que se deshace. Hace commit
	entonces."""

	def copia():
		avisar(usuarios or tecnicos(), f"[{codigo}] {asunto}", texto, "Emisor DTE", empresa)
		frappe.db.commit()

	frappe.db.after_rollback.add(copia)
	fallar(texto, codigo, titulo="Facturación electrónica (MH)")


def aviso(mensaje):
	"""Aviso que no impide guardar."""
	if mensaje:
		frappe.msgprint(mensaje, indicator="orange")


def avisar_a_los_formularios(evento, doctype, nombre):
	"""Quien tiene abierto el DTE o la constancia, o su documento de origen, ve el cambio sin recargar la página."""
	origen = frappe.db.get_value(doctype, nombre, ["documento_tipo", "documento"])
	for tipo, documento in (origen, (doctype, nombre)):
		if documento:  # sin él, el aviso le llegaría a todo el sitio
			frappe.publish_realtime(
				evento,
				{"doctype": tipo, "docname": documento},
				doctype=tipo,
				docname=documento,
				after_commit=True,
			)


def sujeta(doc):
	"""Si el documento está sujeto a DTE: emisor activo y una fila de ORIGENES para el documento y su condición."""
	return factura.sujeta(emisor_activo(doc.company), doc.doctype, condicion(doc))


def codigo_de_contraparte(dte):
	"""El código de ERPNext del cliente o del proveedor del documento de origen de un DTE (documento_tipo, documento)."""
	return frappe.db.get_value(
		dte.documento_tipo, dte.documento, configuracion.CONTRAPARTE[dte.documento_tipo]
	)


def contraparte(doc):
	"""El cliente o el proveedor de un documento de origen, o None si todavía no lo tiene."""
	nombre = doc.get(configuracion.CONTRAPARTE[doc.doctype])
	return frappe.get_cached_doc("Supplier" if es_compra(doc) else "Customer", nombre) if nombre else None


def direccion_principal(persona):
	"""La dirección principal de un cliente o un proveedor; si no la eligió, la que ERPNext toma por defecto."""
	return persona.get(f"{persona.doctype.lower()}_primary_address") or (
		not persona.is_new() and get_default_address(persona.doctype, persona.name)
	)


def pais(persona):
	"""El de su dirección principal."""
	direccion = direccion_principal(persona)
	return direccion and frappe.db.get_value("Address", direccion, "country")


def direccion_en_el_salvador(persona):
	return clientes.esta_en_el_salvador(pais(persona))


def tipo_de_persona(persona):
	"""«Customer Type» o «Supplier Type»."""
	return persona.get(f"{persona.doctype.lower()}_type")


def persona(doc):
	"""Lo que formatos.aviso_tipo_de_documento necesita de un cliente o de un proveedor. Un proveedor dice en su casilla si
	está domiciliado; un cliente, en su dirección."""
	es_proveedor = doc.doctype == "Supplier"
	return {
		"nombre": frappe.utils.escape_html(doc.get(f"{doc.doctype.lower()}_name")),
		"tipo_de_persona": tipo_de_persona(doc),
		"nrc": doc.get("dte_nrc"),
		"en_el_salvador": bool(doc.get("dte_domiciliado")) if es_proveedor else direccion_en_el_salvador(doc),
		"tipo": doc.get("dte_tipo_documento_identificacion"),
	}


def nombre_de_contraparte(doc):
	"""El nombre del cliente o del proveedor del documento de origen, o el de la empresa si los bienes van a otro local suyo."""
	if doc.doctype == configuracion.TRANSFERENCIA:
		cliente = contraparte(doc)
		return (
			cliente.customer_name
			if cliente
			else frappe.get_cached_value("Company", doc.company, "company_name")
		)
	return doc.get(f"{configuracion.CONTRAPARTE[doc.doctype]}_name")


def correo_del_receptor(doc):
	"""Adonde se envía el DTE. Una transferencia no tiene contacto: es el de la ficha del cliente, y ninguno entre locales propios."""
	if doc.doctype != configuracion.TRANSFERENCIA:
		return doc.get("contact_email")
	cliente = contraparte(doc)
	return cliente and cliente.email_id


def es_compra(doc):
	return configuracion.CONTRAPARTE.get(doc.doctype) == "supplier"


def es_entrega(doc):
	return doc.doctype in configuracion.ENTREGAS


def es_venta(doc):
	"""Una factura de venta o de punto de venta, o una nota sobre ella."""
	return not es_compra(doc) and not es_entrega(doc)


def condicion(doc):
	return factura.condicion(
		es_devolucion=doc.get("is_return")
		and doc.doctype != configuracion.TRANSFERENCIA,  # la suya no quita la nota
		es_nota_de_debito=doc.get("is_debit_note"),
		es_compra=es_compra(doc),
		sin_dte=_devolucion_sin_dte(doc)
		or es_saldo_inicial(doc)
		or venta_liquidada(doc)
		or entrega_interna(doc)
		or (doc.doctype == configuracion.TRANSFERENCIA and not traslados.envio(doc))
		or any(doc.get(campo) for campo in factura.SIN_DTE),
	)


def venta_liquidada(doc):
	"""La que el consignatario ya documentó con su comprobante de liquidación, o su devolución."""
	if doc.doctype != "Sales Invoice":
		return False
	if doc.get("is_return"):
		return LIQUIDADA == frappe.db.get_value(doc.doctype, doc.get("return_against"), "dte_operacion")
	return doc.get("dte_operacion") == LIQUIDADA


def entrega_interna(doc):
	"""La entrega a un cliente interno que es la misma empresa: mueve sus bienes, no se los entrega a otro."""
	return (
		es_entrega(doc)
		and bool(doc.get("customer"))
		and frappe.db.get_value("Customer", doc.customer, ["is_internal_customer", "represents_company"])
		== (1, doc.company)
	)


def es_saldo_inicial(doc):
	"""Una entrega o una transferencia no carga saldos de clientes ni de proveedores, aunque lleve la marca."""
	return not es_entrega(doc) and factura.es_saldo_inicial(
		doc.get("is_opening"),
		en_caja=en_caja(doc),
		ajusta_otra=doc.get("is_return") or doc.get("is_debit_note"),
	)


def _devolucion_sin_dte(doc):
	"""La devolución de una compra solo da un DTE si ajusta uno del conector: el documento de las demás compras es del proveedor."""
	if not (es_compra(doc) and doc.get("is_return")):
		return False
	tipo, emision = _del_original(doc, ["tipo_dte", "fecha_emision"]) or (None, None)
	if tipo != configuracion.RETENCION:
		return not factura.ajustes(tipo, doc.doctype)
	# La del 13 % acompaña a una factura de sujeto excluido, que es la que decide.
	return sin_nota(doc, emision, cre.UNO)


def sin_nota(doc, emision, codigo):
	"""Ver nota_retencion.sin_nota. emision y codigo: los del comprobante de retención de la compra que se devuelve."""
	return nota_retencion.sin_nota(
		emision,
		frappe.utils.getdate(doc.get("posting_date")),
		codigo,
		compras.base_devuelta(doc, codigo),
	)


def _del_original(doc, campos):
	"""Los campos del DTE de la factura de «Return Against», o None."""
	dte = doc.get("return_against") and frappe.db.get_value(doc.doctype, doc.return_against, "dte")
	return dte and frappe.db.get_value("DTE", dte, campos)


def tipo_del_original(doc):
	return _del_original(doc, "tipo_dte")


def retencion_original(doc):
	"""El comprobante de retención de la compra que devuelve el documento, o None si no devuelve una compra que lo tenga."""
	if not (es_compra(doc) and doc.get("is_return") and doc.get("return_against")):
		return None
	return frappe.db.get_value(
		"DTE",
		{
			"documento_tipo": doc.doctype,
			"documento": doc.return_against,
			"tipo_dte": configuracion.RETENCION,
			"dte_nuevo": ["is", "not set"],
		},
		CAMPOS_DEL_ORIGINAL,
		as_dict=True,
	)


def devuelve_retencion(doc):
	"""Si el documento devuelve una compra con comprobante de retención. Uno invalidado ya no tiene retención que revertir."""
	comprobante = retencion_original(doc)
	return bool(comprobante) and comprobante.estado not in (estados.INVALIDADO, estados.DESCARTADO)


def es_nota_de_retencion(doc):
	"""Una compra solo da una nota de crédito sobre su comprobante de retención."""
	return es_compra(doc) and doc.get("dte_tipo_dte") == configuracion.NOTA_CREDITO


def en_caja(doc):
	return configuracion.es_venta_de_caja(doc.doctype, doc.get("is_pos"))


def _tipos_del_proveedor(doc):
	proveedor = contraparte(doc) if es_compra(doc) else None
	return (
		proveedores.tipos_de_la_compra(
			domiciliado=proveedor.dte_domiciliado,
			sujeto_excluido=proveedor.dte_sujeto_excluido,
			con_retencion=compras.retencion_al_proveedor(doc, proveedor),
		)
		if proveedor
		else ()
	)


def empresa_retiene(empresa):
	"""Si la empresa emite comprobantes de retención y les retiene IVA a proveedores."""
	casillas = frappe.db.get_value("Emisor DTE", empresa, compras.EMPRESA)
	return emisor_activo(empresa) and any(casillas) and configuracion.RETENCION in tipos(empresa)


def habilitados(doc, del_emisor=None):
	"""Tipos de DTE del emisor que salen de ese documento: por su DocType, su condición y, en una compra, su
	proveedor; en una devolución o una nota de débito, el DTE de su factura original. Con «DTE recuperado», solo el tipo de ese DTE. del_emisor: sus tipos, si ya se leyeron."""
	condicion_, original, del_proveedor = condicion(doc), tipo_del_original(doc), _tipos_del_proveedor(doc)
	recuperado = doc.get("dte_recuperado") and frappe.db.get_value("DTE", doc.dte_recuperado, "tipo_dte")
	return [
		tipo
		for tipo in ([recuperado] if recuperado else del_emisor or tipos(doc.company))
		if configuracion.sale_de(tipo, doc.doctype, condicion_, en_caja=en_caja(doc))
		and factura.corresponde(tipo, condicion_, original, del_proveedor)
	]


def aplica(doc):
	return factura.aplica(sujeta(doc), habilitados(doc))
