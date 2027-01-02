"""La constancia de retención de renta que recibe el proveedor (Código Tributario, art. 145; ESP-016): se crea al validar la compra o el
anticipo, sale en PDF por correo, y se reemplaza o se anula cuando cambia lo retenido."""

import json

import frappe
from frappe.model.naming import NamingSeries
from frappe.utils import escape_html, formatdate, getdate, now_datetime

from erpnext_dte_sv import (
	agentes,
	archivos,
	bitacora,
	conexion,
	datos,
	entrega,
	lectura,
	numeracion,
	renta_compra,
	renta_configuracion,
	representacion,
)
from erpnext_dte_sv.lectura import D
from erpnext_dte_sv.reglas import carga as rcarga
from erpnext_dte_sv.reglas import constancia_renta as reglas
from erpnext_dte_sv.reglas import cre, documento
from erpnext_dte_sv.reglas import renta_compra as rc
from erpnext_dte_sv.reglas import representacion as reglas_rg
from erpnext_dte_sv.reglas.bitacora import CONSTANCIA_DE_RENTA
from erpnext_dte_sv.reglas.configuracion import SUJETO_EXCLUIDO, codigo_ambiente
from erpnext_dte_sv.reglas.estados import CONTINGENCIA, PROCESADO

DT = archivos.CONSTANCIA
COMPRA, PAGO, ENTRADA = "Purchase Invoice", "Payment Entry", "Tax Withholding Entry"


# --- Crearla ---


def al_validar(doc, method=None):
	"""Al validar una compra, un anticipo o la devolución de una compra."""
	if not renta_configuracion.es_grupo_del_conector(doc.tax_withholding_group):
		return
	if doc.get("is_return"):
		if doc.return_against:
			antes = _vigentes(doc.return_against)
			_ajustar(doc.return_against, getdate(doc.posting_date), devolucion=True)
			if doc.get(rcarga.CAMPO) and _vigentes(doc.return_against) != antes:
				frappe.throw(rcarga.NOTA_CON_RENTA)
		return
	montos = renta_compra.por_categoria(
		e for e in doc.tax_withholding_entries if e.withholding_name == doc.name and D(e.withholding_amount)
	)
	if montos:
		_crear(doc, montos)


def al_cancelar(doc, method=None):
	if doc.flags.dte_se_deshace:  # el proveedor conserva la suya: lo que se deshace es solo el registro
		return
	if doc.get("is_return"):
		if doc.return_against:
			_ajustar(doc.return_against, getdate(), devolucion=False)
	elif constancia := _ultima(doc.doctype, doc.name):
		_poner(constancia, {}, getdate(), devolucion=False)


def _crear(doc, montos):
	proveedor = frappe.get_cached_doc("Supplier", doc.get("supplier") or doc.party)
	quien = renta_configuracion.para_retener(proveedor, doc.posting_date)
	anticipo = doc.doctype == PAGO
	tasas = {e.tax_withholding_category: e.tax_rate for e in doc.tax_withholding_entries}
	orden = [it.tax_withholding_category for it in doc.get("items") or ()]
	lineas = [
		{
			"concepto": reglas.concepto(
				_nombres(doc, categoria), rc.CATEGORIAS[categoria], anticipo=anticipo
			),
			"tipo_de_renta": rc.CATEGORIAS[categoria],
			"base": str(base),
			"tasa": str(tasas[categoria]),
			"renta": str(retenida),
			"base_legal": reglas.base_legal(rc.CATEGORIAS[categoria], quien, anticipo=anticipo),
			"categoria": categoria,
		}
		for categoria, (base, retenida) in sorted(
			montos.items(), key=lambda m: orden.index(m[0]) if m[0] in orden else len(orden)
		)
		if categoria in rc.CATEGORIAS
	]
	entregada = _ya_entregada(doc)
	if doc.get(rcarga.CAMPO) and not entregada:
		frappe.throw(rcarga.CON_RENTA)
	espera = not anticipo and doc.get("dte_tipo_dte") == SUJETO_EXCLUIDO and datos.aplica(doc)
	copia = {
		"agente": _agente(doc.company),
		"sujeto": _sujeto(proveedor, quien, _correo(doc, proveedor)),
		"domiciliado": bool(proveedor.dte_domiciliado),
		"asume": bool(doc.get("dte_asume_renta")),
		"respaldo": _respaldo(doc, proveedor),
		"firma": frappe.db.get_value(
			"Emisor DTE", doc.company, ["firma_nombre as nombre", "firma_cargo as cargo"], as_dict=True
		),
		"lineas": lineas,
	}
	c = entregada and frappe.db.exists(DT, entregada) and frappe.get_doc(DT, entregada)
	deshecha = c and c.estado != reglas.ANULADA
	valores = {
		"estado": _estado_al_crear(entregada=entregada and not deshecha, espera=espera),
		"empresa": doc.company,
		"ambiente": frappe.db.get_value("Emisor DTE", doc.company, "ambiente"),
		"fecha_emision": doc.posting_date,
		"documento_tipo": doc.doctype,
		"documento": doc.name,
		"proveedor": proveedor.name,
		"nombre_del_proveedor": proveedor.supplier_name,
		"correo": _correo(doc, proveedor),
		"datos": json.dumps(copia, ensure_ascii=False, default=str, indent=1),
	}
	if not deshecha:
		_insertar(valores, lineas, entregada)
		return
	# El proveedor ya la tiene: cambia solo si se corrigió lo retenido.
	_escribir(c.name, documento_tipo=doc.doctype, documento=doc.name)
	if _retenido(c) != montos:
		_reemplazar(c, valores, lineas, reglas.CORRECCION)


def _estado_al_crear(*, entregada, espera):
	if entregada:
		return reglas.ENTREGADA
	return reglas.ESPERA_SELLO if espera else reglas.POR_GENERAR


def _ya_entregada(doc):
	"""El número de la constancia que el proveedor ya tenía, o None. Un número más alto que los de ERPNext adelanta el contador, para no
	repetirlo."""
	if not doc.get("dte_constancia_entregada"):
		return None
	ano = getdate(doc.posting_date).year
	leido = reglas.leer_numero(doc.dte_constancia_entregada)
	datos.error(reglas.error_del_numero(leido, ano))
	numero, _, consecutivo = leido
	# El contador se bloquea primero: dos compras a la vez no se quedan con el mismo número.
	contador = _contador(ano)
	ultima = contador.get_current_value()
	c = frappe.db.get_value(
		DT,
		numero,
		[
			"estado",
			"ya_entregada",
			"reemplazada_por",
			"documento_tipo",
			"documento",
			"proveedor",
			"nombre_del_proveedor",
		],
		as_dict=True,
		for_update=True,
	)
	otra_vez = c and _se_usa_otra_vez(c)
	recuperada = bool(doc.get(rcarga.CAMPO) or otra_vez)
	datos.error(
		reglas.error_de_la_entregada(
			leido,
			ultima,
			tras_restaurar=recuperada or numeracion.pudo_perder_constancias(doc.company, doc.posting_date),
			administra=bool(set(datos.ROLES_DE_GESTION) & set(frappe.get_roles())),
		)
	)
	if consecutivo > ultima:
		contador.update_counter(consecutivo)
	if c and not otra_vez:
		datos.error(reglas.msg_ya_registrada(numero, c.documento))
	if c and c.estado != reglas.ANULADA and c.proveedor != (doc.get("supplier") or doc.party):
		datos.error(reglas.msg_de_otro_proveedor(numero, escape_html(c.nombre_del_proveedor)))
	return numero


def _se_usa_otra_vez(c):
	"""Su documento se canceló o, con «Deshacer», se deshizo solo su registro, y la constancia siguió valiendo."""
	if c.reemplazada_por:
		return False
	if c.estado == reglas.ANULADA:
		return c.ya_entregada
	return frappe.db.get_value(c.documento_tipo, c.documento, "docstatus") == 2


def _contador(ano):
	return NamingSeries(f"{reglas.SERIE}{ano}-.#####")


def ultima_del_ano(ano):
	"""El consecutivo de la última constancia que dio ERPNext, 0 si ninguna."""
	return _contador(ano).get_current_value()


def continuar_desde(texto, ano):
	"""«Reanudar numeración»: la siguiente constancia lleva el número que sigue a esa. No confirma la transacción."""
	leido = reglas.leer_numero(texto)
	datos.error(reglas.error_ultima_constancia(leido, ano, ultima_del_ano(ano)))
	_contador(ano).update_counter(leido[2])


def _nombres(doc, categoria):
	"""Los artículos que se pagan. Un anticipo los toma de su orden de compra."""
	if doc.doctype == PAGO:
		ordenes = [f.reference_name for f in doc.references if f.reference_doctype == "Purchase Order"]
		return ordenes and frappe.get_all(
			"Purchase Order Item", {"parent": ["in", ordenes]}, pluck="item_name", order_by="parent, idx"
		)
	return [
		it.item_name or it.item_code
		for it in doc.items
		if it.apply_tds and it.tax_withholding_category == categoria
	]


def _correo(doc, proveedor):
	return doc.get("contact_email") or proveedor.email_id or None


def _agente(empresa):
	c = frappe.db.get_value("Company", empresa, ["company_name", "tax_id", "dte_nrc"], as_dict=True)
	domicilio = frappe.db.get_value(
		"Establecimiento DTE", {"emisor": empresa, "activo": 1}, "direccion", order_by="creation"
	)
	return {
		"nombre": c.company_name,
		"iniciales": reglas_rg.iniciales(c.company_name),
		"celdas": [
			("Nombre", c.company_name, 2),
			("NIT", c.tax_id, 1),
			("NRC", c.dte_nrc, 1),
			("Domicilio", _domicilio(domicilio), 4),
		],
	}


def _domicilio(nombre):
	"""Con el distrito del catálogo del MH o, en otro país, como está escrita."""
	if del_mh := lectura.direccion(nombre):
		return reglas_rg.direccion(del_mh, representacion.nombres)
	a = nombre and frappe.db.get_value(
		"Address", nombre, ["address_line1", "address_line2", "city", "state", "pincode", "country"]
	)
	return ", ".join(filter(None, (*a[:5], renta_configuracion.nombre_del_pais(a[5])))) if a else None


def _sujeto(proveedor, quien, correo):
	domiciliado = bool(proveedor.dte_domiciliado)
	numero = proveedor.tax_id if domiciliado else f"{proveedor.tax_id} (del país de residencia)"
	celdas = [
		("Nombre", proveedor.supplier_name, 1),
		("Tipo de persona", reglas.persona(proveedor.supplier_type, domiciliado=domiciliado), 1),
		("NIT" if domiciliado else "Identificación tributaria", numero, 1),
		("Correo", correo, 1),
		("Domicilio", _domicilio(datos.direccion_principal(proveedor)), 4 if domiciliado else 2),
	]
	if quien.tasas:
		vence = f"Certificado de residencia válido hasta el {quien.hasta:%d/%m/%Y}"
		celdas.append((f"Convenio con {quien.convenio}", vence, 2))
	elif quien.ofrece_paraiso:
		es = "Sí" if proveedor.dte_paraiso_fiscal else "No"
		celdas.append(
			("Régimen fiscal preferente", f"{es}: {proveedor.dte_motivo_paraiso or quien.razon}", 2)
		)
	return celdas


def _respaldo(doc, proveedor):
	if doc.doctype == PAGO:
		return [
			("Documento", "Pago de anticipo", 1),
			("Fecha", formatdate(doc.posting_date, "dd/MM/yyyy"), 1),
			("Número del pago", doc.name, 2),
		]
	numero = cre.numero(doc.bill_no)
	tipo = doc.dte_documento_proveedor if doc.dte_documento_proveedor in cre.TIPOS else None
	if not tipo:
		tipo = "Factura del proveedor" if proveedor.dte_domiciliado else "Factura del exterior"
	electronico = numero and cre.tipo_de_generacion(numero) == cre.ELECTRONICO
	return [
		("Documento", tipo if numero else "Registro de la compra", 1),
		("Fecha", formatdate((numero and doc.bill_date) or doc.posting_date, "dd/MM/yyyy"), 1),
		("Código de generación" if electronico else "Número", numero or doc.name, 2),
	]


def _insertar(valores, lineas, entregada=None):
	"""entregada: el número de la que el proveedor ya tenía. Si se canceló para registrar otra vez la operación, se vuelve a usar."""
	if not entregada and numeracion.serie_detenida(valores["empresa"]):
		datos.error(reglas.msg_constancia_detenida())
	existe = entregada and frappe.db.exists(DT, entregada)
	doc = frappe.get_doc(DT, entregada) if existe else frappe.new_doc(DT)
	doc.update(
		{
			**valores,
			"ya_entregada": bool(entregada),
			"base": sum(D(f["base"]) for f in lineas),
			"renta": sum(D(f["renta"]) for f in lineas),
		}
	)
	doc.set("lineas", lineas)
	doc.flags.numero = entregada
	with _como_conector():
		doc.save(ignore_permissions=True)
	_anotar(
		doc,
		"Ya entregada" if entregada else "Creada",
		{"documento": doc.documento, "renta": str(doc.renta), "reemplaza": doc.reemplaza},
	)
	if doc.estado == reglas.POR_GENERAR:
		_encolar(doc.name)
	return doc.name


class _como_conector:
	def __enter__(self):
		self.antes, frappe.flags.dte_conector = frappe.flags.dte_conector, True

	def __exit__(self, *_):
		frappe.flags.dte_conector = self.antes


def _escribir(nombre, **valores):
	"""Un cambio de estado llega solo a los formularios abiertos: el PDF y el correo terminan después de la acción."""
	frappe.db.set_value(DT, nombre, valores)
	if "estado" in valores:
		datos.avisar_a_los_formularios("dte_constancia", DT, nombre)


def _anotar(constancia, accion, detalle=None, resultado="Correcto"):
	bitacora.anotar(
		CONSTANCIA_DE_RENTA,
		empresa=constancia.empresa,
		resultado=resultado,
		detalle={"constancia": constancia.name, "accion": accion, **(detalle or {})},
	)


# --- Lo que queda retenido después de una devolución o de cancelarla ---


def _ultima(doctype, nombre):
	return frappe.db.get_value(
		DT, {"documento_tipo": doctype, "documento": nombre, "reemplazada_por": ["is", "not set"]}
	)


def _vigentes(compra):
	return {_ultima(COMPRA, compra), *(_ultima(PAGO, pago) for pago in renta_compra.anticipos(compra))}


def _retenido(constancia):
	"""{categoría: (base, renta)} de lo que dice."""
	return {f.categoria: (D(f.base), D(f.renta)) for f in constancia.lineas}


def _original(constancia):
	"""{categoría: (base, renta)} de lo que se retuvo al principio, antes de cualquier devolución."""
	lineas = json.loads(frappe.db.get_value(DT, constancia, "datos"))["lineas"] if constancia else []
	return {f["categoria"]: (D(f["base"]), D(f["renta"])) for f in lineas}


def _ajustar(compra, fecha, *, devolucion):
	"""Las constancias de la compra y de los anticipos que se le asignaron, después de validar o cancelar una devolución suya."""
	_poner(_ultima(COMPRA, compra), _reparto(compra)[None], fecha, devolucion=devolucion)
	for pago in renta_compra.anticipos(compra):
		quitado = {}
		for otra in frappe.get_all(
			ENTRADA, {**_de_un_pago(pago), "taxable_doctype": COMPRA}, pluck="taxable_name", distinct=True
		):
			for categoria, (base, retenida) in _reparto(otra)[pago].items():
				antes = quitado.get(categoria, (D(0), D(0)))
				quitado[categoria] = (antes[0] + base, antes[1] + retenida)
		_poner(_ultima(PAGO, pago), quitado, fecha, devolucion=devolucion)


def _de_un_pago(pago):
	return {"withholding_doctype": PAGO, "withholding_name": pago, "docstatus": 1}


def _reparto(compra):
	devoluciones = frappe.get_all(COMPRA, {"return_against": compra, "docstatus": 1}, pluck="name")
	revertida = renta_compra.por_categoria(
		frappe.get_all(
			ENTRADA,
			{"parenttype": COMPRA, "parent": ["in", devoluciones or [""]], "withholding_name": ["is", "set"]},
			["tax_withholding_category", "taxable_amount", "withholding_amount"],
		)
	)
	return reglas.repartir(_original(_ultima(COMPRA, compra)), renta_compra.anticipos(compra), revertida)


def _poner(nombre, quitado, fecha, *, devolucion):
	"""Deja vigente la constancia por lo original menos lo quitado. Cancelar el documento la anula."""
	if not nombre:
		return
	c = frappe.get_doc(DT, nombre)
	cancelado = frappe.db.get_value(c.documento_tipo, c.documento, "docstatus") == 2
	queda = {} if cancelado else reglas.restar(_original(nombre), quitado)
	if not queda:
		if c.estado != reglas.ANULADA:
			_anular(c)
		return
	if c.estado != reglas.ANULADA and _retenido(c) == queda:
		return
	lineas = [
		{**f, "base": str(queda[f["categoria"]][0]), "renta": str(queda[f["categoria"]][1])}
		for f in json.loads(c.datos)["lineas"]
		if f["categoria"] in queda
	]
	if c.estado == reglas.ESPERA_SELLO:  # todavía no salió: se corrige la misma
		c.update({"base": sum(D(f["base"]) for f in lineas), "renta": sum(D(f["renta"]) for f in lineas)})
		c.set("lineas", lineas)
		with _como_conector():
			c.save(ignore_permissions=True)
		return
	copiados = (
		"empresa",
		"ambiente",
		"documento_tipo",
		"documento",
		"proveedor",
		"nombre_del_proveedor",
		"correo",
		"datos",
	)
	valores = {campo: c.get(campo) for campo in copiados} | {
		"estado": reglas.POR_GENERAR,
		"fecha_emision": fecha,
	}
	_reemplazar(c, valores, lineas, reglas.DEVOLUCION if devolucion else reglas.DEVOLUCION_CANCELADA)


def _reemplazar(c, valores, lineas, motivo):
	sustituye = reglas.sustituye(c.name, getdate(c.fecha_emision), motivo)
	nueva = _insertar(valores | {"reemplaza": c.name, "sustituye": sustituye}, lineas)
	_escribir(
		c.name,
		reemplazada_por=nueva,
		estado=c.estado if c.estado == reglas.ANULADA else reglas.REEMPLAZADA,
	)


def _anular(c):
	_escribir(c.name, estado=reglas.ANULADA)
	_anotar(c, "Anulada", {"documento": c.documento})
	if (
		c.ya_entregada
	):  # puede ser solo para corregir el registro: si se le avisa al proveedor, lo decide una persona
		datos.aviso(reglas.msg_anulada_ya_entregada(c.name, escape_html(c.nombre_del_proveedor)))
		return
	# Si la vigente todavía no salió, el proveedor puede tener la que reemplazó.
	while c.reemplaza and not _llego(c):
		c = frappe.get_doc(DT, c.reemplaza)
	if not _llego(c):
		return
	if c.correo:
		frappe.enqueue(
			"erpnext_dte_sv.constancia_renta.avisar_anulacion", enqueue_after_commit=True, nombre=c.name
		)
	else:
		datos.aviso(reglas.msg_recuperar(escape_html(c.nombre_del_proveedor), c.name))


def _llego(c):
	return bool(c.fecha_entrega or c.ya_entregada) or c.estado in reglas.LLEGO_AL_PROVEEDOR


def avisar_anulacion(nombre):
	c = frappe.get_doc(DT, nombre)
	asunto, texto = reglas.correo_de_anulacion(_nombre_de(c.empresa), c.name, c.documento)
	try:
		entrega.encolar_correo(
			c.empresa, c.correo, (DT, c.name), subject=asunto, message=_cuerpo(texto, adjunta=False)
		)
	except entrega.CorreoQueNoSaldria as e:
		_detener(c, reglas.ANULADA, str(e))


# --- Generarla y entregarla ---


def _encolar(nombre):
	frappe.enqueue(
		"erpnext_dte_sv.constancia_renta.emitir",
		enqueue_after_commit=True,
		job_id=f"constancia-renta-{nombre}",
		deduplicate=True,
		nombre=nombre,
	)


def emitir(nombre):
	"""Genera el PDF una sola vez, lo guarda con su huella y lo entrega. Hace commit."""
	c = frappe.get_doc(DT, nombre, for_update=True)
	if c.estado != reglas.POR_GENERAR or not conexion.sitio_autorizado(c.empresa):
		return
	firma = representacion.imagen(frappe.db.get_value("Emisor DTE", c.empresa, "firma_imagen"))
	try:
		contenido = _pdf(c, firma)
	except Exception as e:
		frappe.db.rollback()
		_detener(c, reglas.POR_GENERAR, str(e) or type(e).__name__)
		frappe.db.commit()
		return
	_guardar(c, f"{c.name}.pdf", contenido)
	_entregar(c, con_firma=bool(firma))
	frappe.db.commit()


def _pdf(c, firma):
	modelo = reglas.modelo(
		{
			**json.loads(c.datos),
			"numero": c.name,
			"fecha": formatdate(c.fecha_emision, "dd/MM/yyyy"),
			"sustituye": c.sustituye,
			"lineas": [f.as_dict() for f in c.lineas],
			"leyenda": reglas_rg.LEYENDA_PRUEBAS if codigo_ambiente(c.ambiente) == "00" else None,
			"firma_uri": firma,
		}
	)
	ajustes = representacion.ajustes_de({})
	color = frappe.db.get_value("Emisor DTE", c.empresa, "color_rg")
	return representacion.pdf(representacion.html(modelo, ajustes, c.empresa, color), ajustes["tamano_rg"])


def _guardar(c, archivo, contenido):
	"""El último que se guarda es el que se entrega: la firmada a mano toma el lugar del que generó el conector."""
	h = archivos.guardar(c.name, archivo, contenido)
	c.archivo_vigente = archivo
	_escribir(c.name, archivo_vigente=archivo)
	_anotar(c, "PDF guardado", {"archivos": {archivo: h}, "bytes": len(contenido)})


def _entregar(c, *, con_firma):
	if detenida := reglas.por_entregar(con_firma=con_firma, correo=c.correo):
		_detener(c, detenida)
	else:
		_enviar(c, c.correo)


def _detener(c, estado, motivo=None):
	"""DTE-RENTA-09 a los administradores DTE y a quien registró la compra o el pago."""
	_escribir(c.name, estado=estado, error_de_entrega=motivo and motivo[:500])
	if motivo:
		_anotar(c, "Entrega", {"error": motivo[:500]}, resultado="Error")
	quien = frappe.db.get_value(c.documento_tipo, c.documento, "modified_by")
	usuarios = {*datos.administradores(), quien} - {None, "Administrator", "Guest"}
	texto = reglas.aviso_sin_entregar(
		c.name,
		escape_html(c.nombre_del_proveedor),
		reglas.ERROR_AL_ENVIAR if estado == reglas.ANULADA else estado,
		motivo,
	)
	datos.avisar(sorted(usuarios), f"[DTE-RENTA-09] Constancia {c.name}", texto, DT, c.name)


def _nombre_de(empresa):
	return frappe.db.get_value("Company", empresa, "company_name")


def _cuerpo(texto, *, adjunta):
	return representacion.entorno.get_template("correo_constancia.html").render(texto=texto, adjunta=adjunta)


def _enviar(c, correo):
	archivo = c.archivo_vigente
	asunto, texto = reglas.correo(_nombre_de(c.empresa), c.name, c.renta)
	adjunto = {"fname": archivo, "fcontent": archivos.entregar(c.name, archivo, "correo")}
	try:
		cola = entrega.encolar_correo(
			c.empresa,
			correo,
			(DT, c.name),
			subject=asunto,
			message=_cuerpo(texto, adjunta=True),
			attachments=[adjunto],
		)
	except entrega.CorreoQueNoSaldria as e:
		_escribir(c.name, correo=correo)
		_detener(c, reglas.ERROR_AL_ENVIAR, str(e))
		return
	_escribir(c.name, estado=reglas.ENVIANDO, correo=correo, correo_cola=cola, error_de_entrega=None)


def revisar():
	"""Cada 5 minutos: las que esperan el sello, las que no se pudieron generar y los correos en la cola. Hace commit."""
	for nombre in _con_estado(reglas.ESPERA_SELLO):
		_citar_el_sello(frappe.get_doc(DT, nombre))
		frappe.db.commit()
	hace_poco = frappe.utils.add_to_date(now_datetime(), minutes=-2)
	for nombre in _con_estado(reglas.POR_GENERAR, modified=["<", hace_poco]):
		_encolar(nombre)
	for nombre in _con_estado(reglas.ENVIANDO):
		_revisar_correo(frappe.get_doc(DT, nombre))
		frappe.db.commit()
	frappe.db.commit()


def _con_estado(estado, **filtros):
	return frappe.get_all(DT, {"estado": estado, **filtros}, pluck="name", order_by="creation")


def _citar_el_sello(c):
	"""Con sello o en contingencia cita la factura de sujeto excluido. Si terminó el día sin ninguno de los dos, sale igual y cita la
	compra, porque el art. 145 pide entregarla al retener."""
	dte = frappe.db.get_value(COMPRA, c.documento, "dte")
	estado, emision = (dte and frappe.db.get_value("DTE", dte, ["estado", "fecha_emision"])) or (None, None)
	if estado in (PROCESADO, CONTINGENCIA):
		copia = json.loads(c.datos)
		copia["respaldo"] = [
			("Documento", "Factura de sujeto excluido", 1),
			("Fecha", formatdate(emision, "dd/MM/yyyy"), 1),
			("Código de generación", dte, 2),
		]
		_escribir(c.name, datos=json.dumps(copia, ensure_ascii=False, indent=1))
	elif bitacora.ahora_sv().date() <= (bitacora.ahora_sv() - (now_datetime() - c.creation)).date():
		return
	_escribir(c.name, estado=reglas.POR_GENERAR)
	_encolar(c.name)


def _revisar_correo(c):
	correo = entrega.resultado_del_correo(c.correo_cola)
	if not correo:
		return
	if correo.error:
		_detener(c, reglas.ERROR_AL_ENVIAR, correo.error)
		return
	_escribir(c.name, estado=reglas.ENVIADA, fecha_entrega=correo.fecha)
	_anotar(c, "Entrega", {"medio": "correo", "destinatario": c.correo, "message_id": correo.message_id})


# --- Botones ---


def _puede(c, permiso):
	"""Quien administra los DTE, o quien tiene ese permiso sobre la compra o el pago."""
	return bool(set(datos.ROLES_DE_GESTION) & set(frappe.get_roles())) or frappe.has_permission(
		c.documento_tipo, permiso, c.documento
	)


def _acciones(c):
	if agentes.es_agente():
		return []
	return reglas.acciones(
		c.estado,
		puede_firmar=_puede(c, "submit"),
		fallo=bool(c.error_de_entrega),
		con_pdf=bool(c.archivo_vigente),
	)


def _para(nombre, accion):
	c = frappe.get_doc(DT, nombre)
	if not _puede(c, "read"):
		frappe.throw("No puede leer el documento de esta constancia.", frappe.PermissionError)
	if accion not in _acciones(c):
		frappe.throw(f"La constancia {c.name} está en «{c.estado}» y no admite esta acción.")
	return c


@frappe.whitelist()
def del_documento(doctype, name):
	"""La constancia vigente de una compra o de un pago, con sus acciones, para quien puede leerlo; None si no tiene."""
	frappe.has_permission(doctype, "read", name, throw=True)
	nombre = _ultima(doctype, name)
	return nombre and _resumen(frappe.get_doc(DT, nombre))


@frappe.whitelist()
def de_la_constancia(nombre):
	frappe.has_permission(DT, "read", nombre, throw=True)
	return _resumen(frappe.get_doc(DT, nombre))


def _resumen(c):
	linea, color = reglas.linea_de_estado(
		c.name,
		c.estado,
		escape_html(c.error_de_entrega),
		tiene_cuenta=c.estado != reglas.ERROR_AL_ENVIAR or entrega.tiene_cuenta_de_correo(c.empresa),
		puede_crearla=frappe.has_permission("Email Account", "create"),
	)
	return {
		"nombre": c.name,
		"estado": c.estado,
		"correo": c.correo,
		"acciones": _acciones(c),
		"rotulo_del_envio": reglas.REENVIAR_POR_CORREO if c.correo_cola else reglas.ENVIAR_POR_CORREO,
		"rotulos_del_envio": (reglas.ENVIAR_POR_CORREO, reglas.REENVIAR_POR_CORREO),
		"linea": linea,
		"color": color,
	}


@frappe.whitelist(methods=["POST"])
def generar(nombre):
	"""Reintenta el PDF que no se pudo generar, sin esperar la revisión de cada 5 minutos."""
	agentes.solo_personas()
	c = _para(nombre, reglas.GENERAR)
	_escribir(c.name, estado=reglas.POR_GENERAR, error_de_entrega=None)
	_encolar(c.name)


@frappe.whitelist()
def imprimir(nombre):
	"""El PDF guardado. Abrirlo no dice que el proveedor lo recibió: eso lo marca una persona. Hace commit."""
	agentes.solo_personas()
	c = _para(nombre, reglas.IMPRIMIR)
	archivo = c.archivo_vigente
	contenido = archivos.entregar(c.name, archivo, "imprimir")
	_anotar(c, "PDF abierto", {"archivo": archivo})
	frappe.db.commit()
	entrega.respuesta_archivo(None, contenido, archivo)


@frappe.whitelist(methods=["POST"])
def marcar_entregada(nombre):
	"""La que se le dio al proveedor en papel o por otro medio."""
	agentes.solo_personas()
	c = _para(nombre, reglas.ENTREGAR)
	_escribir(c.name, estado=reglas.ENTREGADA, fecha_entrega=now_datetime(), error_de_entrega=None)
	_anotar(c, "Entrega", {"medio": "marcada por una persona", "archivo": c.archivo_vigente})


@frappe.whitelist(methods=["POST"])
def reenviar(nombre, correo):
	agentes.solo_personas()
	c = _para(nombre, reglas.REENVIAR)
	correo = (correo or "").strip()
	if not documento.CORREO.match(correo):
		frappe.throw("Escriba un correo válido.")
	_enviar(c, correo)
	return frappe.db.get_value(DT, c.name, "estado") == reglas.ENVIANDO


@frappe.whitelist(methods=["POST"])
def adjuntar_firmada(nombre, archivo):
	"""La constancia firmada a mano y escaneada: se guarda con su huella y se entrega. archivo: el file_url de lo que se subió."""
	agentes.solo_personas()
	c = _para(nombre, reglas.ADJUNTAR)
	subido = frappe.db.get_value(
		"File", {"file_url": archivo, "owner": frappe.session.user, "attached_to_name": ["is", "not set"]}
	)
	if not subido:
		frappe.throw(reglas.ERROR_ARCHIVO_FIRMADO)
	subido = frappe.get_doc("File", subido)
	contenido = subido.get_content()
	contenido = contenido.encode() if isinstance(contenido, str) else contenido
	extension = reglas.extension_de_la_firmada(contenido)
	if not extension:
		frappe.throw(reglas.ERROR_ARCHIVO_FIRMADO)
	subido.delete(ignore_permissions=True)
	_guardar(c, f"{c.name}-firmada.{extension}", contenido)
	_entregar(c, con_firma=True)
