"""Carga masiva de lo que se perdió (ESP-026): qué documentos son de una carga, «Revisar» y «Validar carga». Una carga es el Data Import que
crea «Subir Excel». Qué entra y cuándo se valida lo decide reglas/carga.py."""

import io
import json
from zipfile import BadZipFile

import frappe
from frappe.utils import escape_html, flt, getdate, strip_html
from frappe.utils.background_jobs import is_job_enqueued
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from erpnext_dte_sv import agentes, archivos, bitacora, cierre, compras, datos, recibidos, registro
from erpnext_dte_sv.reglas import carga as reglas
from erpnext_dte_sv.reglas import carga_compra as rcompra
from erpnext_dte_sv.reglas import cre
from erpnext_dte_sv.reglas import recibidos as rrec
from erpnext_dte_sv.reglas.configuracion import RETENCION

IMPORTACION, CAMPO, REVISION = reglas.IMPORTACION, reglas.CAMPO, reglas.REVISION
COMPRA, PAGO = reglas.COMPRA, reglas.PAGO
# Además del técnico, que ve todos los Data Import, estos roles ven las cargas.
VEN_LAS_CARGAS = (datos.ROL, "Accounts User")
HORAS_DEL_TRABAJO = 6
CORRELATIVO = "Correlativo DTE"
DE_LA_FACTURA = (
	"posting_time",
	"base_grand_total",
	"base_total_taxes_and_charges",
	"company",
	"is_return",
	"dte_recuperado",
)
CAMPOS = {
	reglas.VENTA: (*DE_LA_FACTURA, "customer_name"),
	COMPRA: (*DE_LA_FACTURA, "supplier_name", "bill_no"),
	PAGO: ("base_paid_amount", "party_name"),
}


# --- La marca ---


def antes_de_guardar_importacion(doc, method=None):
	"""La marca solo la pone subir(). Una carga crea borradores nuevos, sin validarlos ni escribirle a nadie."""
	antes = doc.get_doc_before_save()
	marcada = antes.get(CAMPO) if antes else doc.flags.dte_carga
	if bool(doc.get(CAMPO)) != bool(marcada):
		frappe.throw(reglas.MARCA)
	if not marcada:
		return
	doc.update({"import_type": "Insert New Records", "submit_after_import": 0, "mute_emails": 1})
	if antes:
		doc.reference_doctype = antes.reference_doctype
		doc.set(REVISION, antes.get(REVISION))


def al_borrar_importacion(doc, method=None):
	if doc.get(CAMPO):
		frappe.throw(reglas.NO_SE_BORRA)


def antes_de_guardar(doc, method=None):
	"""Un documento es de una carga si lo crea su Data Import, y lo sigue siendo siempre."""
	antes = doc.get_doc_before_save()
	suya = antes.get(CAMPO) if antes else _que_lo_crea(doc)
	if doc.doctype == COMPRA:
		if suya and not antes and not _es_recuperada(doc):
			suya = None
		doc.set(reglas.CAMPO_RECUPERADA, None)
	if doc.get(CAMPO) and doc.get(CAMPO) != suya:
		frappe.throw(reglas.MARCA)
	doc.set(CAMPO, suya)


def _que_lo_crea(doc):
	origen = doc.flags.updater_reference or {}
	nombre = origen.get("docname") if origen.get("doctype") == IMPORTACION else None
	return nombre if nombre and frappe.db.get_value(IMPORTACION, nombre, CAMPO) else None


def _es_recuperada(compra):
	"""Si la fila del Excel lleva la R. Sin ella es una compra nueva: entra como un borrador normal, con la fecha contable de hoy."""
	if compra.get(reglas.CAMPO_RECUPERADA) == reglas.R:
		return True
	if compra.get("dte_recuperado"):
		frappe.throw(reglas.SIN_LA_R)
	if compra.get("dte_constancia_entregada"):
		frappe.throw(reglas.NUEVA_CON_CONSTANCIA)
	escrita, ahora = getdate(compra.posting_date), bitacora.ahora_sv()
	compra.posting_date = reglas.fecha_contable(
		escrita, compra.bill_date and getdate(compra.bill_date), ahora.date()
	)
	if compra.posting_date != escrita:
		compra.posting_time = ahora.time()
	return False


def _del_excel(doc):
	"""Si lo creó «Subir Excel», también sin R."""
	suyo = bool(doc.get(CAMPO) or _que_lo_crea(doc))
	if suyo or doc.doctype != COMPRA:
		return suyo
	origen = frappe.get_all("Data Import Log", {"docname": doc.name, "success": 1}, pluck="data_import")
	return bool(origen and frappe.db.exists(IMPORTACION, {"name": ["in", origen], CAMPO: 1}))


def dia_del_dano(empresa):
	"""El del daño más reciente que el técnico anotó al reanudar la numeración, o None."""
	suyas = {"empresa": empresa, "ambiente": frappe.db.get_value(recibidos.EMISOR, empresa, "ambiente")}
	ultima = frappe.get_all(
		CORRELATIVO,
		{**suyas, "hora_dano": ["is", "set"]},
		pluck="hora_dano",
		order_by="hora_dano desc",
		limit=1,
	)
	return getdate(ultima[0]) if ultima else None


def puede_ver(doc, ptype=None, user=None, debug=False):
	"""Quien no es técnico ve solo las cargas, no los demás Data Import, que traen datos de cualquier parte del sistema."""
	return bool(doc.get(CAMPO)) or datos.TECNICO in frappe.get_roles(user)


def solo_las_cargas(user=None):
	return "" if datos.TECNICO in frappe.get_roles(user) else f"`tab{IMPORTACION}`.`{CAMPO}` = 1"


# --- Qué no entra ---


def validar(doc, method=None):
	"""validate de una compra y de un pago: nada de un Excel entra dos veces. Cuenta también los borradores."""
	if not _del_excel(doc):
		return
	buscar = {COMPRA: _compra_repetida, PAGO: _pago_repetido}.get(doc.doctype)
	if repetida := _dte_repetido(doc) or (buscar and buscar(doc)):
		frappe.throw(reglas.msg_repetida(*repetida))


def _dte_repetido(doc):
	"""Otro documento que recupera el mismo DTE."""
	if not doc.get("dte_recuperado"):
		return None
	iguales = {"dte_recuperado": doc.dte_recuperado, "docstatus": ["<", 2], "name": ["!=", doc.name]}
	otro = frappe.db.get_value(doc.doctype, iguales)
	return otro and (f"El DTE {doc.dte_recuperado}", otro)


def _compra_repetida(compra):
	"""(qué se repite, la otra compra), o None."""
	if not compra.bill_no:
		return None
	if cre.no_trae_numero(compra.bill_no):
		_avisar_si_hay_otra_igual(compra)
		return None
	codigo = cre.numero(compra.bill_no)
	es_dte = cre.tipo_de_generacion(codigo) == cre.ELECTRONICO
	otra = frappe.db.get_value(
		COMPRA,
		{
			"company": compra.company,
			"bill_no": codigo if es_dte else compra.bill_no,
			"docstatus": ["<", 2],
			"name": ["!=", compra.name],
			**({} if es_dte else {"supplier": compra.supplier}),
		},
	)
	if not otra and es_dte and (d := _su_dte(compra)):
		otra = recibidos.otra_compra_del_dte(frappe.get_doc(recibidos.DT, d.name), compra.name)
	que = f"El DTE {codigo}" if es_dte else f"La factura {compra.bill_no} de {compra.supplier_name}"
	return (que, otra) if otra else None


def _avisar_si_hay_otra_igual(compra):
	iguales = {
		"company": compra.company,
		"supplier": compra.supplier,
		"bill_no": compra.bill_no,
		"bill_date": compra.bill_date,
		"grand_total": compra.grand_total,
		"docstatus": ["<", 2],
		"name": ["!=", compra.name],
	}
	if otra := frappe.db.get_value(COMPRA, iguales):
		compra.flags.dte_avisos = [reglas.msg_sin_numero(otra)]


def _pago_repetido(pago):
	iguales = {
		"company": pago.company,
		"party_type": pago.party_type,
		"party": pago.party,
		"payment_type": pago.payment_type,
		"paid_from": pago.paid_from,
		"paid_to": pago.paid_to,
		"posting_date": pago.posting_date,
		"paid_amount": pago.paid_amount,
		"docstatus": ["<", 2],
		"name": ["!=", pago.name],
	}
	if pago.reference_no:
		otro = frappe.db.get_value(PAGO, {**iguales, "reference_no": pago.reference_no})
		return otro and ("Un pago igual", otro)
	if otro := frappe.db.get_value(PAGO, {**iguales, "reference_no": ["is", "not set"]}):
		pago.flags.dte_avisos = [reglas.msg_sin_referencia(otro)]
	return None


def antes_de_validar(doc, method=None):
	"""before_submit: los documentos de una carga se validan solo desde ella, y ninguno emite un DTE nuevo. De la constancia de renta se ocupa
	constancia_renta.al_validar."""
	if not doc.get(CAMPO):
		return
	if not doc.flags.dte_de_la_carga:
		frappe.throw(reglas.msg_valida_la_carga(doc.name, doc.get(CAMPO)))
	if doc.doctype == PAGO:
		return
	if doc.get("dte_recuperado"):
		doc.flags.dte_comparado = True  # lo compara recuperacion.revisar, y si no coincide se detiene
	elif datos.aplica(doc):
		frappe.throw(reglas.EMITE)
	if doc.doctype == COMPRA:
		_revisar_compra(doc)
		contable, del_proveedor = getdate(doc.posting_date), doc.bill_date and getdate(doc.bill_date)
		if del_proveedor and contable < del_proveedor:
			anterior = reglas.msg_fecha_anterior(contable, del_proveedor)
			doc.flags.dte_avisos = [*(doc.flags.dte_avisos or []), anterior]


def _su_dte(compra):
	"""El documento recibido cuyo código lleva la compra, o None."""
	return frappe.db.get_value(
		recibidos.DT,
		{"codigo": cre.numero(compra.bill_no), "empresa": compra.company, "clase": rrec.DTE},
		["name", "codigo", "estado", "tipo_dte", "tipo", "emisor_nit", "fecha_emision", "total"],
		as_dict=True,
	)


def _revisar_compra(compra):
	"""Una compra con el código de un DTE de su proveedor tiene que ser igual a él."""
	codigo = cre.numero(compra.bill_no)
	if cre.tipo_de_generacion(codigo) != cre.ELECTRONICO:
		return
	d = _su_dte(compra)
	if not d or d.estado != rrec.CON_SELLO:
		frappe.throw(rcompra.msg_dte_sin_usar(codigo, d and d.estado))
	factura = recibidos.factura_para_comparar(compra)
	errores, avisos = rcompra.comparar(
		d,
		json_del_dte(d).get("resumen") or {},
		{
			"documento": compra.get("dte_documento_proveedor"),
			"devolucion": bool(compra.is_return),
			"nit": factura["nit"],
			"fecha": compra.bill_date and getdate(compra.bill_date),
			"totales": factura["totales"],
			"retenido": abs(compras.retenido(compra)),
			"otros_impuestos": compras.otros_impuestos(compra),
			"montos": compras.montos(compra),
		},
	)
	if errores:
		frappe.throw(escape_html(" ".join(errores)))
	compra.flags.update({"dte_avisos": avisos, "dte_comparado": True})


def json_del_dte(d):
	"""Lo que firmó el proveedor. d: name y codigo de su documento recibido."""
	return rrec.datos_firmados(archivos.leer(d.name, f"{d.codigo}.json"))


# --- «Subir Excel» ---


@frappe.whitelist(methods=["POST"])
def subir():
	"""El Excel que eligió la persona en el cuadro para subir archivos de Frappe. Devuelve el nombre de la carga."""
	agentes.solo_personas()
	return crear(frappe.local.uploaded_filename, frappe.local.uploaded_file)


def crear(archivo, contenido):
	"""Lo que hace subir() con el contenido. Hace commit, para que el trabajo en segundo plano encuentre la carga."""
	frappe.has_permission(IMPORTACION, "create", throw=True)
	creados = reglas.HOJAS.get(_hoja(contenido))
	if not creados:
		frappe.throw(reglas.msg_no_es_de_la_carga(escape_html(archivo)))
	f = frappe.get_doc(
		{"doctype": "File", "file_name": archivo, "content": contenido, "is_private": 1}
	).insert()
	doc = frappe.get_doc(
		{
			"doctype": IMPORTACION,
			"reference_doctype": creados,
			"import_file": f.file_url,
			"import_type": "Insert New Records",
			CAMPO: 1,
		}
	)
	doc.flags.dte_carga = True
	doc.insert()
	frappe.db.commit()
	doc.start_import()
	return doc.name


def _hoja(contenido):
	"""El nombre de la hoja de un Excel, o None si el archivo no lo es."""
	try:
		libro = load_workbook(io.BytesIO(contenido), read_only=True)
	except InvalidFileException, BadZipFile, KeyError, ValueError:
		return None
	return libro.active and libro.active.title


# --- Revisar y validar ---


def _documentos(carga):
	"""[{doctype, name, docstatus, modified…}] de la carga, en el orden en que se validan."""
	doctype = frappe.db.get_value(IMPORTACION, carga, "reference_doctype")
	if doctype not in CAMPOS:  # un proveedor no se valida
		return []
	campos = ["name", "docstatus", "modified", "creation", "posting_date", *CAMPOS[doctype]]
	encontrados = frappe.get_all(doctype, {CAMPO: carga}, campos)
	return sorted((d.update({"doctype": doctype}) for d in encontrados), key=reglas.orden)


def _borradores(carga):
	return [d for d in _documentos(carga) if d.docstatus == 0]


def ultima_revision(carga):
	return json.loads(frappe.db.get_value(IMPORTACION, carga, REVISION) or "{}")


def guardar_revision(carga, revision):
	frappe.db.set_value(
		IMPORTACION, carga, REVISION, json.dumps(revision, ensure_ascii=False), update_modified=False
	)


def _trabajo(carga):
	return f"dte-carga-{carga}"


def encolar(carga, metodo, **datos_):
	"""metodo: con su módulo. Una carga hace una sola cosa a la vez."""
	if is_job_enqueued(_trabajo(carga)):
		frappe.throw(reglas.EN_CURSO)
	frappe.enqueue(
		metodo,
		queue="long",
		timeout=HORAS_DEL_TRABAJO * 3600,
		job_id=_trabajo(carga),
		deduplicate=True,
		carga=carga,
		**datos_,
	)


def abrir(carga):
	doc = frappe.get_doc(IMPORTACION, carga)
	doc.check_permission("read")
	if not doc.get(CAMPO):
		raise frappe.DoesNotExistError
	return doc


@frappe.whitelist(methods=["POST"])
def revisar(carga):
	"""Prueba la carga en segundo plano, sin guardar nada."""
	agentes.solo_personas()
	frappe.has_permission(abrir(carga).reference_doctype, "write", throw=True)
	encolar(carga, f"{__name__}.probar")


@frappe.whitelist(methods=["POST"])
def validar_carga(carga):
	"""Deja en firme los borradores de la carga, en segundo plano. Solo el Administrador DTE, y solo lo que la última revisión aceptó."""
	frappe.only_for(datos.ROL)
	frappe.has_permission(abrir(carga).reference_doctype, "submit", throw=True)
	if not _se_puede_validar(carga):
		frappe.throw(reglas.SIN_REVISION)
	encolar(carga, f"{__name__}.dejar_en_firme")


def _se_puede_validar(carga):
	return reglas.se_puede_validar(
		ultima_revision(carga), {d.name: str(d.modified) for d in _borradores(carga)}
	)


def probar(carga):
	"""Valida todos los borradores en una sola transacción, para que dos ventas de la última unidad choquen, y la deshace completa: así
	tampoco se ejecuta lo que quedó en la cola para después de confirmar. Deshace la transacción y después hace commit del resultado."""
	try:
		revision = sin_choque(lambda: _probar_todos(carga))
	except frappe.QueryDeadlockError:
		frappe.db.rollback()
		revision = {
			d.name: {"modificado": str(d.modified), "error": reglas.CHOQUE, "avisos": [], "comparado": False}
			for d in _borradores(carga)
		}
	guardar_revision(carga, revision)
	frappe.db.commit()


def sin_choque(hacer):
	"""Lo intenta otra vez si otra persona guardó lo mismo a la vez, por ejemplo una venta nueva: MariaDB ya deshizo la transacción. Deshace
	la transacción antes de repetir."""
	try:
		return hacer()
	except frappe.QueryDeadlockError:
		frappe.db.rollback()
		return hacer()


def _probar_todos(carga):
	"""La revisión de cada borrador. Deshace la transacción."""
	revision = {}
	try:
		for d in _borradores(carga):
			frappe.db.savepoint("revisar")
			revision[d.name] = _validar_uno(d)
			if revision[d.name]["error"]:
				frappe.db.rollback(save_point="revisar")
	finally:
		# Lo que un rechazo deja para después de deshacer, como un aviso al administrador, tampoco sale de una prueba.
		frappe.db.after_rollback.reset()
		bitacora.olvidar()
		frappe.db.rollback()
	return revision


def dejar_en_firme(carga):
	"""Valida los borradores uno por uno, con un commit por cada uno: si uno falla, los demás quedan en firme."""
	if not _se_puede_validar(carga):  # alguien cambió un borrador mientras esperaba su turno
		return
	revision = ultima_revision(carga)
	for d in _borradores(carga):
		try:
			revision[d.name] = sin_choque(lambda d=d: _validar_uno(d))
		except frappe.QueryDeadlockError:
			revision[d.name] |= {"error": reglas.CHOQUE}
		if revision[d.name]["error"]:
			frappe.db.rollback()
		guardar_revision(carga, revision)
		frappe.db.commit()


def _validar_uno(d):
	"""{modificado, error, avisos}: qué pasó al validar ese borrador. No deshace nada."""
	frappe.clear_messages()
	error, doc = None, frappe.get_doc(d.doctype, d.name)
	doc.flags.dte_de_la_carga = True
	try:
		doc.submit()
	except frappe.QueryDeadlockError:
		raise
	except Exception as e:  # noqa: BLE001 — cualquier rechazo se le muestra a la persona, que corrige ese borrador
		error = strip_html(str(e) or _ultimo_mensaje()) or type(e).__name__
		if not isinstance(e, frappe.ValidationError | frappe.PermissionError):
			frappe.log_error(f"Carga: no se pudo validar {d.name}", defer_insert=True)
	frappe.clear_messages()
	return {
		"modificado": str(d.modified),
		"error": error,
		"avisos": doc.flags.dte_avisos or [],
		"comparado": bool(doc.flags.dte_comparado),
	}


def _ultimo_mensaje():
	"""Lo que Frappe le diría a la persona: la falta de un permiso no lo lleva en su error."""
	mensajes = frappe.get_message_log()
	return mensajes[-1].get("message") if mensajes else ""


@frappe.whitelist()
def estado(carga):
	"""Lo que muestra la carga: cada documento con su resultado, lo que suman, y qué se puede hacer ahora."""
	doc = abrir(carga)
	revision, documentos = ultima_revision(carga), _documentos(carga)
	vigentes = [d for d in documentos if d.docstatus < 2]
	borradores = [d for d in vigentes if d.docstatus == 0]
	en_curso = is_job_enqueued(_trabajo(carga))
	de_compra = doc.reference_doctype == COMPRA
	return {
		"sin_r": _sin_r(carga) if de_compra else None,
		"meses": _por_mes(carga, documentos) if de_compra else [],
		"documentos": sorted(
			(_en_pantalla(d, revision.get(d.name)) for d in documentos),
			key=lambda d: reglas.PRIMERO.index(d["color"]),
		),
		"por_validar": {
			"cuantos": len(borradores),
			"dte": _suman_sus_dte(borradores),
			"total": sum(_total(d) for d in borradores),
			"iva": sum(flt(d.get("base_total_taxes_and_charges")) for d in borradores),
		},
		"en_curso": en_curso,
		"no_se_deshizo": revision.get(reglas.DESHACER),
		"deshacer": not en_curso
		and len(borradores) < len(vigentes)
		and datos.ROL in frappe.get_roles()
		and frappe.has_permission(doc.reference_doctype, "cancel"),
		"revisar": bool(borradores)
		and not en_curso
		and frappe.has_permission(doc.reference_doctype, "write"),
		"validar": not en_curso
		and datos.ROL in frappe.get_roles()
		and frappe.has_permission(doc.reference_doctype, "submit")
		and _se_puede_validar(carga),
	}


def _sin_r(carga):
	"""Las compras de este Excel que quedaron fuera de la carga y nadie ha validado, por si alguien borró una R por error."""
	creadas = frappe.get_all("Data Import Log", {"data_import": carga, "success": 1}, pluck="docname")
	nuevas = frappe.get_all(
		COMPRA,
		{"name": ["in", creadas or [""]], "docstatus": 0, CAMPO: ["is", "not set"]},
		["name", "company", "posting_date", "bill_date"],
	)
	if not nuevas:
		return None
	dano = dia_del_dano(nuevas[0].company)
	del_dano = [c for c in nuevas if dano and (c.bill_date or c.posting_date) <= dano]
	return {"texto": reglas.msg_sin_r(len(nuevas), len(del_dano)), "compras": [c.name for c in nuevas]}


def _por_mes(carga, documentos):
	"""Por cada mes contable de la carga, lo que suman sus compras y las que ya estaban validadas, para compararlo con la declaración."""
	vigentes = [d for d in documentos if d.docstatus < 2]
	resultado = []
	for desde, hasta, mes in reglas.meses({d.posting_date for d in vigentes}):
		suyas = [d for d in vigentes if desde <= d.posting_date <= hasta]
		resultado.append(
			{
				"mes": mes.capitalize(),
				"desde": str(desde),
				"hasta": str(hasta),
				"de_la_carga": len(suyas),
				"cerrado": any(cierre.esta_cerrado(d) for d in {d.posting_date: d for d in suyas}.values()),
				**compras.totales(suyas[0].company, desde, hasta, carga),
			}
		)
	return resultado


def _suman_sus_dte(borradores):
	"""{cuantos, total} de los DTE con los que se comparan los borradores. Un comprobante de retención no dice el total de su compra."""
	propios, recibidos_ = {d.get("dte_recuperado") for d in borradores}, {}
	propios = dict(
		frappe.get_all(
			registro.DT,
			{"name": ["in", propios - {None} or {""}], "tipo_dte": ["!=", RETENCION]},
			["name", "total_pagar"],
			as_list=True,
		)
	)
	if codigos := {cre.numero(d.bill_no) for d in borradores if d.get("bill_no")}:
		recibidos_ = dict(
			frappe.get_all(
				recibidos.DT,
				{"empresa": borradores[0].company, "clase": rrec.DTE, "codigo": ["in", codigos]},
				["codigo", "total"],
				as_list=True,
			)
		)
	totales = [
		(-1 if d.is_return else 1) * flt(total)
		for d in borradores
		if (total := recibidos_.get(cre.numero(d.get("bill_no"))) or propios.get(d.get("dte_recuperado")))
	]
	return {"cuantos": len(totales), "total": flt(sum(totales), 2)}


def _total(d):
	return flt(d.get("base_grand_total") or d.get("base_paid_amount"))


def _en_pantalla(d, revisado):
	texto, color = reglas.resultado(d.docstatus, revisado, str(d.modified))
	return {
		"doctype": d.doctype,
		"nombre": d.name,
		"persona": d.get("customer_name") or d.get("supplier_name") or d.get("party_name"),
		"fecha": str(d.posting_date),
		"total": _total(d),
		"resultado": texto,
		"validado": d.docstatus == 1,
		"color": color,
	}
