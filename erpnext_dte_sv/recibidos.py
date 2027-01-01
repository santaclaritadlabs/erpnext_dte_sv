"""«Documentos recibidos» (ESP-017): guarda el DTE, el evento, la factura del exterior o el documento en papel que entregó un
proveedor, y lo enlaza a su compra o a su venta. Las decisiones y los textos están en reglas/recibidos.py."""

from decimal import Decimal

import frappe
from frappe import _dict
from frappe.utils import cint, cstr, escape_html, getdate

from erpnext_dte_sv import agentes, archivos, bitacora, compras, datos, lectura_pdf, renta_compra
from erpnext_dte_sv.dte_sv.doctype.dte.dte import MSG, del_conector
from erpnext_dte_sv.reglas import bitacora as bitacora_reglas
from erpnext_dte_sv.reglas import cre, representacion, union_pdf
from erpnext_dte_sv.reglas import recibidos as reglas
from erpnext_dte_sv.reglas.agentes import MARCA
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, LIQUIDACION

DT = reglas.DOCTYPE
ENLACE = "Enlace de Documento Recibido"
EMISOR = "Emisor DTE"
COMPRA, VENTA = reglas.COMPRA, reglas.VENTA
EDITABLES = ("contraparte", "enlaces")
EN_LA_COMPRA = "dte_documento_recibido"
GUARDADO, YA_ESTABA, OTROS_DATOS, RECHAZADO, PREGUNTAR, FALTA_COMPRA, OTRO_DTE = (
	"guardado",
	"ya_estaba",
	"otros_datos",
	"rechazado",
	"preguntar",
	"falta_compra",
	"otro_dte",
)


# --- Quién puede ---


def _puede(empresa):
	"""Si la persona puede guardar documentos recibidos de esa empresa."""
	return bool(frappe.db.exists(EMISOR, empresa)) and frappe.has_permission(
		DT, "write", frappe.get_doc({"doctype": DT, "empresa": empresa})
	)


def revisar_acceso(empresa):
	if not _puede(empresa):
		frappe.throw("No tiene acceso a los documentos recibidos de esa empresa.", frappe.PermissionError)


@frappe.whitelist()
def empresas():
	"""Las empresas de las que la persona puede subir documentos."""
	return [e for e in frappe.get_all(EMISOR, pluck="name", order_by="name") if _puede(e)]


# --- Subir ---


def respuesta_de(situacion, texto=None, documento=None):
	return {"situacion": situacion, "texto": texto, "documento": documento}


def del_pedido(campo="file"):
	"""(nombre, contenido) del archivo que trae el pedido en ese campo."""
	archivo = frappe.request.files.get(campo) if frappe.request else None
	if not archivo:
		frappe.throw("Falta el PDF." if campo == "pdf" else "Falta el archivo.")
	return archivo.filename, archivo.stream.read()


@frappe.whitelist(methods=["POST"])
def subir(empresa, compra=None, reemplazar=False, confirmado=False):
	"""Un archivo de un proveedor: el JSON de un DTE o de un evento, o el PDF con su código de generación en el nombre. Con compra, el
	pedido trae el JSON y además su PDF, y los enlaza a ella. Devuelve qué pasó: {situacion, texto, documento}. reemplazar: la persona
	ya vio que está guardado con otros datos. confirmado: ya vio que el PDF dice ser de otro DTE."""
	reemplazar = bool(cint(reemplazar))
	if compra:
		return recibir_con_pdf(
			compra,
			del_pedido(),
			del_pedido("pdf"),
			reemplazar=reemplazar,
			confirmado=bool(cint(confirmado)),
		)
	return recibir(empresa, *del_pedido(), reemplazar=reemplazar)


def recibir_con_pdf(compra, json_, pdf, *, reemplazar=False, confirmado=False):
	"""El DTE de una compra con sus dos archivos, cada uno (nombre, contenido). Si uno no sirve, no guarda ninguno."""
	inv = _revisar_compra(compra)
	if not lectura_pdf.se_abre(pdf[1]):
		return respuesta_de(RECHAZADO, reglas.msg_no_es_pdf(pdf[0]))
	leido, error = reglas.leer(*json_)
	if error:
		return respuesta_de(RECHAZADO, error)
	if not confirmado and (pregunta := _pregunta_de_otro(pdf, leido.codigo, leido.numero)):
		return respuesta_de(OTRO_DTE, pregunta)
	respuesta = recibir(inv.company, *json_, compra=compra, reemplazar=reemplazar)
	documento, situacion = respuesta["documento"], respuesta["situacion"]
	if situacion in (OTROS_DATOS, RECHAZADO):
		return respuesta
	# Mientras la persona no contesta, el PDF que el DTE ya tenía sigue valiendo.
	if situacion != PREGUNTAR or reemplazar or not _con_pdf(documento):
		guardar_pdf(documento, *pdf)
	return respuesta


def _con_pdf(documento):
	return reglas.tiene_pdf(frappe.db.get_value(DT, documento, "descargables"))


def recibir(empresa, archivo, contenido, compra=None, *, reemplazar=False):
	"""Lo que hace subir() con el contenido. Deshace la transacción si otra persona subió el mismo DTE a la vez."""
	revisar_acceso(empresa)
	if compra:
		_revisar_compra(compra, empresa)
	if reglas.es_pdf(contenido):
		if not lectura_pdf.se_abre(contenido):
			return respuesta_de(RECHAZADO, reglas.msg_no_es_pdf(archivo))
		return _pdf_de_un_dte(empresa, archivo, contenido)
	leido, de_quien, error = leer_para(empresa, archivo, contenido)
	if error:
		return respuesta_de(RECHAZADO, error)
	try:
		respuesta = _guardar(leido, de_quien, (archivo, contenido), reemplazar=reemplazar)
	except frappe.UniqueValidationError, frappe.DuplicateEntryError:
		frappe.db.rollback()
		respuesta = _guardar(leido, de_quien, (archivo, contenido), reemplazar=reemplazar)
	if not compra or leido.clase != reglas.DTE or respuesta["situacion"] in (OTROS_DATOS, RECHAZADO):
		return respuesta
	if de_quien != empresa:
		return respuesta | {"texto": reglas.msg_en_otra_empresa(de_quien)}
	return _a_la_compra(respuesta, compra)


def leer_para(empresa, archivo, contenido):
	"""(Leido, la empresa que lo recibe, None), o (None, None, error) si el JSON no se puede guardar."""
	leido, error = reglas.leer(archivo, contenido)
	if error:
		return None, None, error
	de_quien = _para_quien(leido, empresa)
	if not de_quien:
		return None, None, reglas.msg_de_otro(empresa)
	error = reglas.error_de_ambiente(
		leido.ambiente, frappe.db.get_value(EMISOR, de_quien, "ambiente")
	) or _error_del_evento(leido, de_quien)
	return (None, None, error) if error else (leido, de_quien, None)


def _pregunta_de_otro(pdf, codigo, numero):
	"""La pregunta si el PDF (nombre, contenido) dice ser de otro DTE, o None."""
	del_pdf = lectura_pdf.leer(pdf[1])
	return union_pdf.es_de_otro(del_pdf, codigo, numero) and union_pdf.msg_de_otro(pdf[0], del_pdf, codigo)


def _para_quien(leido, empresa):
	"""La empresa que recibe: la elegida o, si el documento nombra a otra del sitio a la que la persona tiene acceso, esa. None si no
	es de ninguna."""
	for candidata in (empresa, *(e for e in empresas() if e != empresa)):
		nrc = frappe.db.get_value("Company", candidata, "dte_nrc")
		if reglas.es_para(leido, datos.nit(candidata), nrc):
			return candidata
	return None


def _error_del_evento(leido, empresa):
	emisor = leido.relacionado and frappe.db.get_value(
		DT, {"codigo": leido.relacionado, "empresa": empresa}, "emisor_nit"
	)
	return reglas.EVENTO_DE_OTRO if emisor and emisor != leido.emisor else None


def _guardar(leido, empresa, subido, *, reemplazar):
	"""El registro del DTE o del evento con su JSON, o el que ya estaba. Si ese tiene otros datos, solo cambia con reemplazar. subido:
	(nombre que traía el archivo, contenido)."""
	original, contenido = subido
	archivo = f"{leido.codigo}.json"
	guardado = frappe.db.get_value(
		DT,
		{"codigo": leido.codigo},
		[
			"name",
			"empresa",
			"creation",
			"tipo",
			"sello",
			"emisor_nit",
			"emisor_nombre",
			"fecha_emision",
			"total",
		],
		as_dict=True,
		for_update=True,
	)
	if guardado and guardado.empresa != empresa:
		return respuesta_de(RECHAZADO, reglas.EN_OTRA_EMPRESA)
	if guardado and (error := reglas.error_al_reemplazar(leido, guardado)):
		return respuesta_de(RECHAZADO, error)
	igual = guardado and reglas.es_el_mismo(leido, guardado)
	if guardado and not igual and not reemplazar:
		return respuesta_de(OTROS_DATOS, reglas.msg_otros_datos(leido, guardado), guardado.name)
	if not guardado:
		d = _crear(
			{
				"empresa": empresa,
				**_datos(leido),
				"enlaces": _que_lo_nombran(leido, empresa),
			}
		)
		anotar(d, "guardado", {archivo: archivos.guardar(d.name, archivo, contenido, original=original)})
	elif not igual:
		d = frappe.get_doc(DT, guardado.name)
		h = archivos.guardar_conservando_el_anterior(
			d.name, archivo, contenido, "anterior", original=original
		)
		_cambiar(d.name, **_datos(leido))
		anotar(d, "reemplazado con otros datos", {archivo: h})
	elif leido.sello and not guardado.sello:
		d = frappe.get_doc(DT, guardado.name)
		h = archivos.guardar_conservando_el_anterior(
			d.name, archivo, contenido, "sin-sello", original=original
		)
		_cambiar(d.name, sello=leido.sello, estado=reglas.estado_de(leido.sello))
		anotar(d, "completado con su sello", {archivo: h})
	else:
		return respuesta_de(YA_ESTABA, reglas.msg_ya_esta(getdate(guardado.creation)), guardado.name)
	_unir(leido, empresa)
	return respuesta_de(GUARDADO, None if leido.sello else reglas.SIN_SU_SELLO, d.name)


def _datos(leido):
	"""Los campos del registro que salen del JSON."""
	tipo = reglas.lo_entrega(leido.tipo_dte)
	return {
		"clase": leido.clase,
		"tipo": leido.tipo,
		"tipo_dte": leido.tipo_dte,
		"numero": leido.numero,
		"codigo": leido.codigo,
		"fecha_emision": leido.fecha,
		"hora": leido.hora,
		"ambiente": leido.ambiente,
		"sello": leido.sello,
		"estado": reglas.estado_de(leido.sello),
		"emisor_nit": leido.emisor,
		"emisor_nombre": leido.emisor_nombre,
		"contraparte_tipo": tipo,
		"contraparte": _persona_con(tipo, leido.emisor),
		"total": leido.total,
		"valor_liquidado": leido.liquidado[0],
		"iva_liquidado": leido.liquidado[1],
		"moneda": "USD",
		"codigo_relacionado": leido.relacionado,
	}


def _crear(valores):
	with archivos.del_conector():
		return frappe.get_doc({"doctype": DT, **valores}).insert(ignore_permissions=True)


def _cambiar(nombre, **valores):
	"""Guarda esos datos en el registro, con lo que eso cambia en sus compras y en la bitácora."""
	with archivos.del_conector():
		d = frappe.get_doc(DT, nombre)
		d.update(valores)
		d.save(ignore_permissions=True)


def _persona_con(tipo, nit):
	"""El proveedor o el cliente con ese NIT, si es uno solo."""
	con_ese_nit = frappe.db.sql(
		f"select name from `tab{tipo}` where replace(replace(tax_id, '-', ''), ' ', '') = %s and disabled = 0 limit 2",
		nit,
		pluck=True,
	)
	return con_ese_nit[0] if len(con_ese_nit) == 1 else None


def _que_lo_nombran(leido, empresa):
	"""Los enlaces a la compra o a la venta que ya llevan su código de generación."""
	tipo = reglas.se_enlaza_a(leido.clase, leido.tipo_dte)[0]
	campo = {COMPRA: "bill_no", VENTA: "dte_cle_recibido"}.get(tipo)
	if not campo:
		return []
	filtros = {campo: leido.codigo, "company": empresa, "docstatus": ["<", 2]}
	return [{"documento_tipo": tipo, "documento": n} for n in frappe.get_all(tipo, filtros, pluck="name")]


def _unir(leido, empresa):
	"""Une el evento con el DTE del mismo emisor al que se refiere, llegue primero uno u otro. Una invalidación con sello lo deja
	Invalidado."""
	dte = frappe.db.get_value(
		DT,
		{"codigo": leido.relacionado or leido.codigo, "empresa": empresa, "clase": reglas.DTE},
		["name", "codigo", "emisor_nit", "sello", "estado"],
		as_dict=True,
	)
	if not dte:
		return
	eventos = frappe.get_all(
		DT,
		{"codigo_relacionado": dte.codigo, "empresa": empresa, "emisor_nit": dte.emisor_nit},
		["name", "tipo", "sello", "relacionado"],
	)
	for e in eventos:
		if e.relacionado != dte.name:
			frappe.db.set_value(DT, e.name, "relacionado", dte.name, update_modified=False)
	invalidado = any(e.tipo == reglas.INVALIDACION and e.sello for e in eventos)
	estado = reglas.estado_de(dte.sello, invalidado=invalidado)
	if estado != dte.estado:
		_cambiar(dte.name, estado=estado)


def _pdf_de_un_dte(empresa, archivo, contenido):
	"""El PDF que lleva en su nombre el código de un documento guardado se une a él. De otro hace falta saber su compra."""
	codigo = reglas.codigo_en(archivo)
	d = codigo and frappe.db.get_value(
		DT, {"codigo": codigo, "empresa": empresa}, ["name", "numero"], as_dict=True
	)
	if not d:
		return respuesta_de(FALTA_COMPRA)
	if pregunta := _pregunta_de_otro((archivo, contenido), codigo, d.numero):
		return respuesta_de(OTRO_DTE, pregunta, d.name)
	return guardar_pdf(d.name, archivo, contenido)


@frappe.whitelist(methods=["POST"])
def agregar_pdf(documento, confirmado=False):
	"""El PDF de un DTE o de un evento que ya está guardado. confirmado: la persona ya vio que dice ser de otro."""
	d = frappe.get_doc(DT, documento)
	d.check_permission("write")
	archivo, contenido = del_pedido()
	if not lectura_pdf.se_abre(contenido):
		return respuesta_de(RECHAZADO, reglas.msg_no_es_pdf(archivo))
	if not cint(confirmado) and (pregunta := _pregunta_de_otro((archivo, contenido), d.codigo, d.numero)):
		return respuesta_de(OTRO_DTE, pregunta, documento)
	return guardar_pdf(documento, archivo, contenido)


def guardar_pdf(nombre, original, contenido):
	"""El PDF del documento recibido, con el nombre que traía. El que ya tenía se conserva."""
	d = frappe.get_doc(DT, nombre)
	archivo = f"{d.codigo or d.name}.pdf"
	if any(a.nombre == archivo and a.sha256 == archivos.sha256(contenido) for a in d.archivos):
		return respuesta_de(YA_ESTABA, reglas.PDF_YA_ESTA, nombre)
	h = archivos.guardar_conservando_el_anterior(nombre, archivo, contenido, "anterior", original=original)
	anotar(d, "PDF guardado", {archivo: h})
	return respuesta_de(GUARDADO, None, nombre)


@frappe.whitelist(methods=["POST"])
def subir_pdf(compra, archivo=None, confirmado=False):
	"""El PDF de una factura del exterior o de un documento en papel, con los datos de su compra. archivo: el File que la compra ya
	tiene adjunto; sin él, el del pedido."""
	if archivo:
		f = frappe.get_doc("File", archivo)
		if (f.attached_to_doctype, f.attached_to_name) != (COMPRA, compra):
			frappe.throw("Ese archivo no está adjunto a la compra.", frappe.PermissionError)
		return recibir_pdf(compra, f.file_name, f.get_content(encodings=[]), confirmado=cint(confirmado))
	return recibir_pdf(compra, *del_pedido(), confirmado=cint(confirmado))


def recibir_pdf(compra, archivo, contenido, *, confirmado=False):
	"""Lo que hace subir_pdf() con el contenido."""
	inv = _revisar_compra(compra)
	contenido = contenido.encode() if isinstance(contenido, str) else contenido
	if not lectura_pdf.se_abre(contenido):
		return respuesta_de(RECHAZADO, reglas.msg_no_es_pdf(archivo))
	clase = {reglas.ADJUNTAR_PAPEL: reglas.EN_PAPEL, reglas.ADJUNTAR_DEL_EXTERIOR: reglas.DEL_EXTERIOR}
	clase = next((clase[b] for b in _botones(inv, _vigente(inv)) if b in clase), None)
	if not clase:
		return respuesta_de(RECHAZADO, reglas.msg_ya_tiene(compra))
	if not confirmado and (otra := _otra_compra_con(inv.company, archivos.sha256(contenido))):
		return respuesta_de(PREGUNTAR, reglas.msg_repetido("PDF", otra))
	d = _crear(
		{
			"empresa": inv.company,
			"clase": clase,
			"tipo": clase,
			"contraparte_tipo": "Supplier",
			"contraparte": inv.supplier,
			"enlaces": [{"documento_tipo": COMPRA, "documento": compra}],
		}
	)
	h = archivos.guardar(d.name, f"{d.name}.pdf", contenido, original=archivo)
	anotar(d, "guardado", {f"{d.name}.pdf": h})
	return respuesta_de(GUARDADO, None, d.name)


def _otra_compra_con(empresa, h):
	"""La compra que ya tiene ese mismo PDF, o None."""
	con_el_pdf = frappe.get_all("DTE Archivo", {"parenttype": DT, "sha256": h}, pluck="parent")
	return con_el_pdf and frappe.db.get_value(
		DT,
		{
			"name": ["in", con_el_pdf],
			"empresa": empresa,
			"clase": ["in", reglas.SIN_DTE],
			"enlazados": ["is", "set"],
		},
		"enlazados",
	)


def anotar(d, accion, hashes=None, cambios=None):
	bitacora.anotar(
		bitacora_reglas.DOCUMENTO_RECIBIDO,
		d.empresa,
		detalle={
			"documento_recibido": d.name,
			"accion": accion,
			**({"archivos": hashes} if hashes else {}),
			**({"cambios": cambios} if cambios else {}),
		},
	)


# --- El enlace con la compra o la venta ---


def _revisar_compra(compra, empresa=None):
	inv = frappe.get_doc(COMPRA, compra)
	inv.check_permission("write")
	revisar_acceso(inv.company)
	if inv.docstatus == 2 or (empresa and inv.company != empresa):
		frappe.throw("Esa compra no puede recibir el documento.")
	return inv


def _factura(doc):
	"""La compra o la venta, como la comparan las reglas."""
	if doc.doctype == VENTA:
		quien, persona, totales = (
			"factura de venta",
			doc.customer,
			[doc.base_rounded_total, doc.base_grand_total],
		)
		tipo, nombre = "Customer", doc.customer_name
	else:
		total = Decimal(str(renta_compra.total_del_proveedor(doc)))
		totales = [total, total + compras.retenido(doc), doc.base_grand_total]
		quien, persona, tipo, nombre = "factura de compra", doc.supplier, "Supplier", doc.supplier_name
	return {
		"de": quien,
		"nombre": nombre,
		"nit": frappe.db.get_value(tipo, persona, "tax_id"),
		"totales": [abs(Decimal(str(t))) for t in totales if t] or [Decimal(0)],
	}


def _a_la_compra(respuesta, compra):
	"""Enlaza a la compra el DTE que se subió desde ella. Si ya es de otra o no coinciden, lo pregunta."""
	d = frappe.get_doc(DT, respuesta["documento"])
	if COMPRA not in reglas.se_enlaza_a(d.clase, d.tipo_dte):
		return respuesta | {"texto": reglas.msg_no_es_de_compra(d.tipo)}
	if otra := _otra_compra_del_dte(d, compra):
		return respuesta | {"situacion": PREGUNTAR, "texto": reglas.msg_repetido("DTE", otra)}
	factura = _factura(frappe.get_doc(COMPRA, compra))
	if not reglas.coinciden(d.as_dict(), factura):
		texto = reglas.msg_no_coinciden(d.as_dict(), factura, pregunta=True)
		return respuesta | {"situacion": PREGUNTAR, "texto": texto}
	enlazar(d.name, compra)
	return respuesta if respuesta["situacion"] == GUARDADO else respuesta_de(GUARDADO, None, d.name)


def _otra_compra_del_dte(d, compra):
	"""La otra compra sin cancelar que ya tiene ese DTE, o None. Si compra ya lo tiene, no hay nada que preguntar."""
	suyas = [e.documento for e in d.enlaces if e.documento_tipo == COMPRA]
	if not suyas or compra in suyas:
		return None
	return frappe.db.get_value(COMPRA, {"name": ["in", suyas], "docstatus": ["<", 2]})


@frappe.whitelist(methods=["POST"])
def enlazar(documento, compra):
	"""Enlaza un documento recibido a esa compra y llena en su borrador lo que esté vacío."""
	inv = _revisar_compra(compra)
	d = frappe.get_doc(DT, documento)
	d.check_permission("write")
	if d.empresa != inv.company or COMPRA not in reglas.se_enlaza_a(d.clase, d.tipo_dte):
		frappe.throw(f"{escape_html(d.tipo)} no se puede enlazar a {escape_html(compra)}.")
	_enlazar(d, inv)
	if inv.docstatus == 0 and d.codigo:
		propuestos = {
			"bill_no": d.codigo,
			"bill_date": d.fecha_emision,
			"dte_documento_proveedor": next((k for k, tipo in cre.TIPOS.items() if tipo == d.tipo_dte), None),
		}
		vacios = {campo: v for campo, v in propuestos.items() if v and not inv.get(campo)}
		if vacios:
			# lo que llena un agente también lo ve el aprobador
			inv.db_set({**vacios, **({MARCA: 1} if agentes.es_agente() else {})})


def _enlazar(d, doc):
	if any((e.documento_tipo, e.documento) == (doc.doctype, doc.name) for e in d.enlaces):
		return
	d.append("enlaces", {"documento_tipo": doc.doctype, "documento": doc.name})
	d.contraparte = d.contraparte or doc.get("supplier") or doc.get("customer")
	with archivos.del_conector():
		d.save(ignore_permissions=True)


def _enlazados_a(doctype, nombre):
	"""Los documentos recibidos de una compra o de una venta, del más nuevo al más antiguo."""
	filtros = {"documento_tipo": doctype, "documento": nombre, "parenttype": DT}
	recibidos = frappe.get_all(ENLACE, filtros, pluck="parent")
	return frappe.get_all(
		DT,
		{"name": ["in", recibidos or [""]]},
		["name", "clase", "estado", "descargables"],
		order_by="creation desc",
	)


def _poner_en_la_compra(compra):
	frappe.db.set_value(
		COMPRA,
		compra,
		EN_LA_COMPRA,
		reglas.el_de_la_compra(_enlazados_a(COMPRA, compra)),
		update_modified=False,
	)


# --- El registro ---


def validar(d):
	"""Antes de guardar un documento recibido: lo que una persona no puede cambiar vuelve a lo guardado, y cada enlace tiene que ser de
	su empresa."""
	if not del_conector():
		if d.is_new():
			frappe.throw(MSG, frappe.PermissionError)
		antes = d.get_doc_before_save()
		for campo in d.meta.fields:
			if campo.fieldname not in EDITABLES and campo.fieldtype not in frappe.model.no_value_fields:
				d.set(campo.fieldname, antes.get(campo.fieldname))
		d.archivos = antes.archivos
		_revisar_enlaces(d)
	d.enlazados = ", ".join(e.documento for e in d.enlaces) or None
	if d.clase in reglas.SIN_DTE and d.enlaces:
		_tomar_de_la_compra(d)


def _revisar_enlaces(d):
	permitidos = reglas.se_enlaza_a(d.clase, d.tipo_dte)
	vistos = set()
	for e in d.enlaces:
		clave = (e.documento_tipo, e.documento)
		if e.documento_tipo not in permitidos or clave in vistos:
			frappe.throw(f"{d.tipo} no se puede enlazar a {escape_html(e.documento)}.")
		vistos.add(clave)
		frappe.has_permission(e.documento_tipo, "read", e.documento, throw=True)
		if frappe.db.get_value(e.documento_tipo, e.documento, "company") != d.empresa:
			frappe.throw(f"{escape_html(e.documento)} es de otra empresa.")


def _tomar_de_la_compra(d):
	"""Los datos y el estado de una factura del exterior o de un documento en papel son los de su compra."""
	inv = frappe.get_doc(COMPRA, d.enlaces[-1].documento)
	d.update(
		reglas.datos_de_la_compra(
			{
				"bill_no": inv.bill_no,
				"bill_date": inv.bill_date,
				"posting_date": inv.posting_date,
				"total": abs(inv.rounded_total or inv.grand_total or 0),
				"moneda": inv.currency,
				"nombre": inv.supplier_name,
				"nit": frappe.db.get_value("Supplier", inv.supplier, "tax_id")
				if d.clase == reglas.EN_PAPEL
				else None,
			}
		)
	)
	d.contraparte = inv.supplier
	d.estado = reglas.COMPRA_CANCELADA if inv.docstatus == 2 else reglas.CON_PDF


def al_guardar(d):
	"""Después de guardar un documento recibido: sus compras muestran cuál vale, y la bitácora, qué cambió."""
	antes = d.get_doc_before_save()
	suyas = {e.documento for x in (antes, d) if x for e in x.enlaces if e.documento_tipo == COMPRA}
	for compra in suyas:
		_poner_en_la_compra(compra)
	if not antes:
		return
	campos = ("numero", "fecha_emision", "total", "estado", "contraparte", "enlazados")
	cambios = {
		d.meta.get_label(c): [cstr(antes.get(c)), cstr(d.get(c))]
		for c in campos
		if cstr(antes.get(c)) != cstr(d.get(c))
	}
	if cambios:
		anotar(d, "cambiado", cambios=cambios)


def para_el_registro(d):
	"""Lo que muestra el formulario del registro y no está en sus campos."""
	invalidacion = d.estado == reglas.INVALIDADO and frappe.db.get_value(
		DT, {"relacionado": d.name, "tipo": reglas.INVALIDACION}, ["name", "owner"], as_dict=True
	)
	puede_cambiar = d.clase not in reglas.SIN_DTE and d.has_permission("write")
	con_pdf = reglas.tiene_pdf(d.descargables)
	ident = {"ambiente": AMBIENTES.get(d.ambiente), "codigoGeneracion": d.codigo, "fecEmi": d.fecha_emision}
	return {
		"se_enlaza_a": reglas.se_enlaza_a(d.clase, d.tipo_dte),
		"consulta": representacion.url_consulta(ident) if d.clase == reglas.DTE else None,
		"agregar_pdf": puede_cambiar and not con_pdf,
		"pasar_pdf": puede_cambiar and con_pdf,
		"invalidado": invalidacion and reglas.msg_invalidado(frappe.utils.get_fullname(invalidacion.owner)),
		"evento": invalidacion and invalidacion.name,
	}


# --- La factura de compra y la de venta ---


def cle_de_las_ventas():
	"""La consulta de los comprobantes de liquidación con sello y sus facturas de venta: (r, enlace, consulta sin columnas)."""
	r, enlace = frappe.qb.DocType(DT), frappe.qb.DocType(ENLACE)
	consulta = (
		frappe.qb.from_(r)
		.join(enlace)
		.on((enlace.parent == r.name) & (enlace.parenttype == DT) & (enlace.documento_tipo == VENTA))
		.where((r.tipo_dte == LIQUIDACION) & (r.estado == reglas.CON_SELLO))
	)
	return r, enlace, consulta


@frappe.whitelist()
def de_la_compra(compra):
	"""Lo que la compra ofrece para adjuntar el documento de su proveedor, los PDF que ya tiene adjuntos y su documento recibido."""
	inv = frappe.get_doc(COMPRA, compra)
	puede = _puede(inv.company)
	actual = _vigente(inv) if puede else _dict()
	if inv.docstatus == 2 or not puede or not inv.has_permission("write"):
		return {"botones": [], "pdf": [], "documento": actual.name}
	filtros = {"attached_to_doctype": COMPRA, "attached_to_name": compra, "file_name": ["like", "%.pdf"]}
	return {
		"botones": _botones(inv, actual),
		"documento": actual.name,
		"pdf": frappe.get_all("File", filtros, ["name", "file_name"], order_by="creation desc"),
	}


def _vigente(inv):
	"""El documento recibido que vale en la compra, o uno vacío."""
	recibidos = {r.name: r for r in _enlazados_a(COMPRA, inv.name) if r.estado != reglas.INVALIDADO}
	return recibidos.get(reglas.el_de_la_compra(list(recibidos.values()))) or _dict()


def _botones(inv, actual):
	excluido, domiciliado = frappe.db.get_value(
		"Supplier", inv.supplier, ["dte_sujeto_excluido", "dte_domiciliado"]
	)
	return reglas.botones(
		{
			"es_nuestro": reglas.la_emite_la_empresa(excluido, domiciliado, inv.dte_tipo_dte),
			"domiciliado": bool(domiciliado),
			"clase": actual.clase,
			"con_pdf": reglas.tiene_pdf(actual.descargables),
		}
	)


def al_guardar_compra(inv, method=None):
	"""Al guardar o validar una compra: la corregida recibe los documentos de la cancelada, se enlaza el DTE cuyo código lleva, y una
	factura del exterior o un documento en papel toma sus datos."""
	if inv.amended_from and inv.flags.in_insert:
		_pasar(inv.amended_from, inv.name)
	_enlazar_por_codigo(inv, inv.bill_no)
	for r in _enlazados_a(COMPRA, inv.name):
		if r.clase in reglas.SIN_DTE:
			_cambiar(r.name)
	inv.set(EN_LA_COMPRA, frappe.db.get_value(COMPRA, inv.name, EN_LA_COMPRA))


def al_guardar_venta(inv, method=None):
	"""Al guardar o validar una venta en consignación: se enlaza el comprobante de liquidación cuyo código lleva."""
	_enlazar_por_codigo(inv, inv.get("dte_cle_recibido"))


def _enlazar_por_codigo(inv, codigo):
	codigo = cre.numero(codigo)
	if cre.tipo_de_generacion(codigo) != cre.ELECTRONICO:
		return
	nombre = frappe.db.get_value(DT, {"codigo": codigo, "empresa": inv.company, "clase": reglas.DTE})
	d = nombre and frappe.get_doc(DT, nombre)
	if not d or reglas.se_enlaza_a(d.clase, d.tipo_dte)[0] != inv.doctype:
		return
	if any(e.documento == inv.name for e in d.enlaces):
		return
	if inv.doctype == COMPRA and (otra := _otra_compra_del_dte(d, inv.name)):
		datos.aviso(escape_html(reglas.msg_repetido("DTE", otra, pregunta=False)))
	_enlazar(d, inv)
	factura = _factura(inv)
	if not reglas.coinciden(d.as_dict(), factura):
		datos.aviso(escape_html(reglas.msg_no_coinciden(d.as_dict(), factura, pregunta=False)))


def _pasar(de, a):
	"""Los documentos de una compra pasan a la que la corrige, o vuelven a ella si la corrección se borra."""
	for r in _enlazados_a(COMPRA, de):
		d = frappe.get_doc(DT, r.name)
		for e in d.enlaces:
			if (e.documento_tipo, e.documento) == (COMPRA, de):
				e.documento = a
		with archivos.del_conector():
			d.save(ignore_permissions=True)


def al_cancelar_compra(inv, method=None):
	for r in _enlazados_a(COMPRA, inv.name):
		if r.clase in reglas.SIN_DTE:
			_cambiar(r.name)


def al_borrar(doc, method=None):
	"""Un borrador que se borra deja libres sus documentos recibidos; la corrección de una compra los devuelve a la cancelada."""
	if doc.doctype == COMPRA and doc.amended_from:
		return _pasar(doc.name, doc.amended_from)
	for r in _enlazados_a(doc.doctype, doc.name):
		d = frappe.get_doc(DT, r.name)
		d.enlaces = [e for e in d.enlaces if (e.documento_tipo, e.documento) != (doc.doctype, doc.name)]
		with archivos.del_conector():
			d.save(ignore_permissions=True)
