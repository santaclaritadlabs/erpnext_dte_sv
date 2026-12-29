"""El visto bueno de una persona a lo que hace un agente (ESP-018): pedirlo, darlo o negarlo. Al aprobar corre la validación de
ERPNext o la invalidación de siempre, con los permisos de quien aprueba. Las decisiones están en reglas/aprobacion.py."""

import hashlib
import json

import frappe
from frappe import _dict
from frappe.utils import escape_html, get_link_to_form, get_url_to_form, getdate

from erpnext_dte_sv import (
	agentes,
	aprobadores,
	archivos,
	bitacora,
	contingencia,
	correccion,
	datos,
	emision_validar,
	entrega,
	invalidacion,
	propuestas,
	registros,
	representacion,
)
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.lectura import D
from erpnext_dte_sv.registro import jws_vigente
from erpnext_dte_sv.reglas import agentes as limites
from erpnext_dte_sv.reglas import aprobacion as reglas
from erpnext_dte_sv.reglas.configuracion import NOMBRES, PRODUCCION, PRUEBAS

SOLICITUD = reglas.SOLICITUD
PAGO = "Payment Entry"
SOBRE_UN_DTE = {
	reglas.INVALIDAR: invalidacion.invalidar,
	reglas.CORREGIR_INVALIDACION: invalidacion.corregir,
	reglas.CORREGIR_NOTA: correccion.corregir,
}
# Una persona no los valida con un cliente, proveedor o artículo sin revisar; los demás, si dan un DTE.
FACTURAS = ("Sales Invoice", "POS Invoice", "Purchase Invoice")
# Primero, en la moneda de la empresa.
TOTALES = ("base_grand_total", "base_paid_amount", "grand_total", "total_debit", "total")
NOMBRES_DE_CONTRAPARTE = ("customer_name", "supplier_name", "party_name", "party")


# --- De qué trata ---


def _pagos(doc):
	"""Los pagos en borrador que una factura ya tiene aplicados: se aprueban con ella, en una sola solicitud."""
	nombres = {a.reference_name for a in doc.get("advances") or [] if a.reference_type == PAGO}
	return [p for p in (frappe.get_doc(PAGO, n) for n in sorted(nombres)) if p.docstatus.is_draft()]


def _revisar_pagos(doc):
	"""Los pagos de _pagos, si sirven para la factura."""
	pagos = _pagos(doc)
	for p in pagos:
		filas = [a for a in doc.advances if (a.reference_type, a.reference_name) == (PAGO, p.name)]
		parte = doc.get(frappe.scrub(p.party_type or ""))
		aplicados = [D(m) for a in filas for m in (a.advance_amount, a.allocated_amount)]
		datos.error(
			reglas.error_pago(
				{
					"nombre": p.name,
					"de_agente": p.get(limites.MARCA),
					"mismos": (p.company, p.party) == (doc.company, parte),
					"sentido": p.payment_type == ("Pay" if datos.es_compra(doc) else "Receive"),
					"filas": sum(len(p.get(t) or []) for t in ("references", "deductions", "taxes"))
					+ len(filas)
					- 1,
					"montos": [*aplicados, D(p.paid_amount), D(p.received_amount), D(p.unallocated_amount)],
				}
			)
		)
	return pagos


def _pagos_a_la_vista(doc):
	"""[(pago, forma, cuenta donde entra o de donde sale el dinero, monto)], para el aviso del formulario."""
	return [
		(p.name, p.mode_of_payment, p.paid_from if p.payment_type == "Pay" else p.paid_to, p.paid_amount)
		for p in _pagos(doc)
	]


def _tipo_dte(doc):
	return doc.dte_tipo_dte if doc.meta.has_field("dte_tipo_dte") and datos.aplica(doc) else None


def _asunto_de(que, doc):
	"""Lo que la solicitud dice de un documento, de un DTE o de unos cambios para reconocerla y para saber quién la aprueba."""
	if que == reglas.GUARDAR:
		clase, cambios = doc
		titulo = reglas.asunto(que, None, f"{clase} ({len(cambios)})", None)
		return _dict(clase=clase, ambiente=_ambiente(None), titulo=titulo)
	if que in reglas.SOBRE_UN_DTE:
		dte = base.leer_dte(doc.dte_invalidado if que == reglas.CORREGIR_INVALIDACION else doc.name)
		tipo, empresa, contraparte, total = dte.tipo_dte, dte.empresa, dte.receptor, dte.total_pagar
		vence = dte.invalidar_hasta
	else:
		tipo, empresa, vence = _tipo_dte(doc), doc.get("company"), None
		contraparte = next((doc.get(c) for c in NOMBRES_DE_CONTRAPARTE if doc.get(c)), None)
		total = next((doc.get(c) for c in TOTALES if doc.get(c)), None)
	clase = reglas.clase(que, doc.doctype, tipo)
	nombre = NOMBRES[tipo] if tipo else frappe._(doc.doctype, lang="es")
	return _dict(
		tipo_dte=tipo,
		empresa=empresa,
		contraparte=contraparte,
		total=total,
		vence=vence,
		clase=clase,
		ambiente=_ambiente(empresa),
		titulo=reglas.asunto(
			que,
			reglas.con_su_pago(nombre) if que == reglas.VALIDAR and _pagos(doc) else nombre,
			contraparte,
			total and abs(total),
		),
	)


def _ambiente(empresa):
	"""Producción, si la empresa o, sin ella, alguna del sitio ya emite ahí."""
	filtros = {"ambiente": PRODUCCION, **({"name": empresa} if empresa else {})}
	return PRODUCCION if frappe.db.exists("Emisor DTE", filtros) else PRUEBAS


def _aprobadores(que, doc, asunto):
	"""Los de la tabla que además tienen ese permiso sobre ese documento."""
	usuarios = aprobadores.de(asunto.clase, None if asunto.clase in reglas.SIN_EMPRESA else asunto.empresa)
	if que == reglas.GUARDAR:
		return [u for u in usuarios if propuestas.puede_guardarlos(u, doc[1])]
	if que not in reglas.SOBRE_UN_DTE:
		de_sus_pagos = [_aprobadores(que, p, _asunto_de(que, p)) for p in _pagos(doc)]
		return [
			u for u in usuarios if _puede_hacerlo(que, doc, u) and all(u in otros for otros in de_sus_pagos)
		]
	dte = base.leer_dte(doc.dte_invalidado if que == reglas.CORREGIR_INVALIDACION else doc.name)
	return [
		u
		for u in usuarios
		if base.es_administrador(u)
		and frappe.has_permission(dte.documento_tipo, "cancel", dte.documento, user=u)
	]


def _puede_hacerlo(que, doc, usuario):
	"""ERPNext lee los artículos al validar: quien solo tiene Accounts Manager puede validar la factura, pero no leerlos."""
	permiso = "write" if que == reglas.ACTIVAR else "submit"
	return frappe.has_permission(doc.doctype, permiso, doc, user=usuario) and (
		not doc.get("items") or frappe.has_permission("Item", "read", user=usuario)
	)


def _lo_que_dira(doc):
	"""El contenido del DTE, si da uno, y el nombre de la ficha, que ERPNext vuelve a copiar al documento cuando se valida."""
	if not _tipo_dte(doc):
		return None
	persona = datos.contraparte(doc)
	return [emision_validar.lo_que_dira(doc), persona and persona.get_title()]


def _huella(que, doctype, name, solicitud, modificado=None):
	"""El hash de lo que vio quien aprueba. solicitud: el JSON de los datos de una invalidación o de los cambios. modificado: cuándo
	cambió el documento, si ya se está guardando."""
	if que == reglas.GUARDAR:
		visto = [propuestas.anteriores(json.loads(solicitud)[1]), solicitud]
	elif que in reglas.SOBRE_UN_DTE:
		visto = [frappe.db.get_value(doctype, name, "estado"), solicitud]
	else:
		doc = frappe.get_doc(doctype, name)
		nuevos = [str(frappe.db.get_value(*r, "modified")) for r in registros.sin_revisar(doc)]
		visto = [
			str(modificado or doc.modified),
			_lo_que_dira(doc),
			nuevos,
			*(str(p.modified) for p in _pagos(doc)),
		]
	return hashlib.sha256(json.dumps(visto, sort_keys=True, default=str).encode()).hexdigest()


# --- Pedir ---


@frappe.whitelist(methods=["POST"])
def pedir(doctype, name, que=reglas.VALIDAR, solicitud=None):
	"""Un agente pide que una persona valide su borrador, active su cuenta bancaria, o invalide o corrija un DTE (doctype «DTE»).
	solicitud: en una invalidación, los datos de su cuadro. Pedir dos veces lo mismo no manda otro correo."""
	frappe.only_for(limites.ROL)
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read" if que in reglas.SOBRE_UN_DTE else "write")
	if not _se_puede_pedir(que, doc):
		frappe.throw(reglas.NO_HACE_FALTA)
	pagos = _revisar_pagos(doc)
	asunto = _asunto_de(que, doc)
	personas = _aprobadores(que, doc, asunto)
	if not personas:
		de_la_factura = aprobadores.de(asunto.clase, asunto.empresa) if pagos else []
		solo_el_pago = any(_puede_hacerlo(que, doc, u) for u in de_la_factura)
		frappe.throw(reglas.msg_pago_de_otros(pagos[0].name) if solo_el_pago else reglas.SIN_APROBADOR)
	texto = _texto(_ensayar(que, doc, solicitud, personas[0]))
	huella = _huella(que, doctype, name, texto)
	frappe.db.get_value(doctype, name, "name", for_update=True)  # dos a la vez: una sola solicitud
	previa = _pendiente({"documento_tipo": doctype, "documento": name})
	if previa and (previa.que, previa.huella) != (que, huella):
		_resolver(previa, reglas.ANULADA)
		previa = None
	datos_ = {"que": que, "documento_tipo": doctype, "documento": name, "solicitud": texto, "huella": huella}
	return _crear(previa, {**datos_, **asunto}, personas)


@frappe.whitelist(methods=["POST"])
def pedir_cambios(cambios):
	"""Un agente propone precios, o datos de clientes, proveedores y artículos que ya existen. cambios: [{doctype, name, valores: {campo:
	valor}}], sin name si es un registro nuevo. Todo va en una sola solicitud, que se aprueba o se rechaza completa."""
	frappe.only_for(limites.ROL)
	propuesta = propuestas.leer(cambios)
	asunto = _asunto_de(reglas.GUARDAR, propuesta)
	personas = _aprobadores(reglas.GUARDAR, propuesta, asunto)
	if not personas:
		frappe.throw(reglas.SIN_APROBADOR)
	with base.deshacer(), base.como(personas[0]):
		propuestas.aplicar(propuesta[1])
	texto = _texto(propuesta)
	huella = _huella(reglas.GUARDAR, None, None, texto)
	previa = _pendiente({"huella": huella, "pedida_por": frappe.session.user})
	datos_ = {"que": reglas.GUARDAR, "solicitud": texto, "huella": huella}
	return _crear(previa, {**datos_, "cambios": propuestas.filas(propuesta[1]), **asunto}, personas)


def _texto(solicitud):
	return json.dumps(solicitud, ensure_ascii=False, sort_keys=True)


def _crear(previa, datos_, personas):
	"""La solicitud, con sus avisos. previa: la que ya espera por lo mismo, que no se repite."""
	if previa:
		return {"solicitud": previa.name, "estado": previa.estado}
	s = frappe.get_doc(
		{
			"doctype": SOLICITUD,
			"estado": reglas.ESPERA,
			"pedida_por": frappe.session.user,
			"pedida_el": ahora_sv(),
			**datos_,
		}
	)
	contingencia.como_conector(s.insert, ignore_permissions=True)
	_avisar(s, personas)
	bitacora.anotar("Aprobación pedida", s.empresa, detalle=_detalle(s))
	return {"solicitud": s.name, "estado": s.estado}


def _se_puede_pedir(que, doc):
	if que in reglas.SOBRE_UN_DTE:
		if que == reglas.CORREGIR_INVALIDACION and not doc.get("dte_invalidado"):
			frappe.throw(reglas.NO_ES_INVALIDACION)
		return doc.doctype == "DTE"
	if not doc.get(limites.MARCA):  # lo de una persona lo valida ella
		return False
	if que == reglas.ACTIVAR:
		return doc.doctype == limites.CUENTA_BANCARIA and doc.disabled
	return que == reglas.VALIDAR and doc.docstatus.is_draft() and _necesita(doc)


def _necesita(doc):
	return doc.meta.is_submittable and limites.necesita_aprobacion(
		doc.doctype, doc.get("purpose"), con_dte=_tipo_dte(doc), es_devolucion=doc.get("is_return")
	)


def _ensayar(que, doc, solicitud, persona):
	"""Revisa lo que se pide sin dejar nada escrito, para no molestar a nadie con algo que fallaría. Devuelve los datos de la
	invalidación, completos."""
	if que not in reglas.SOBRE_UN_DTE:
		for pago in _pagos(doc):
			_ensayar(que, pago, None, persona)
		with base.deshacer(), agentes.ensayando():
			copia = frappe.get_doc(doc.doctype, doc.name)
			copia.save()
			if que == reglas.VALIDAR:
				copia.run_method("before_submit")
		return None
	with base.deshacer(), base.como(persona):
		completa = {**_personas(que, doc), **(frappe.parse_json(solicitud) or {})}
		SOBRE_UN_DTE[que](doc.name, completa)
	return completa


def _personas(que, doc):
	"""Quién la solicita y quién la realiza, como los propone el cuadro a la persona que aprueba. Vacío si el DTE no tiene su documento
	firmado: la invalidación dice por qué no se puede."""
	dte = base.leer_dte(doc.dte_invalidado if que == reglas.CORREGIR_INVALIDACION else doc.name)
	return invalidacion.personas_del_cuadro(dte) if archivos.existe(dte.name, jws_vigente(dte.name)) else {}


def _avisar(s, personas):
	"""Un aviso en ERPNext y un correo con un solo enlace. El correo no aprueba: abre el documento, o la solicitud si trae los cambios,
	después de iniciar sesión."""
	donde = (s.documento_tipo, s.documento) if s.documento else (SOLICITUD, s.name)
	cuerpo = representacion.entorno.get_template("correo_aprobacion.html").render(
		{
			"pedida_por": s.pedida_por,
			"titulo": s.titulo,
			"url": get_url_to_form(*donde),
		}
	)
	for persona in personas:
		datos.notificar(persona, escape_html(s.titulo), "", *donde)
		correo = frappe.db.get_value("User", persona, "email")
		try:
			entrega.encolar_correo(
				s.empresa or "", correo, (SOLICITUD, s.name), interno=True, subject=s.titulo, message=cuerpo
			)
		except entrega.CorreoQueNoSaldria as e:  # el aviso queda en ERPNext y la solicitud dice qué falta
			contingencia.como_conector(s.db_set, "error_correo", str(e))


# --- Resolver ---


def _detalle(s, **mas):
	return {
		"solicitud": s.name,
		"que": s.que,
		"documento": [s.documento_tipo, s.documento],
		"pedida_por": s.pedida_por,
		**mas,
	}


def _pendiente(filtros):
	nombre = frappe.db.get_value(SOLICITUD, {**filtros, "estado": reglas.ESPERA}, "name", for_update=True)
	return nombre and frappe.get_doc(SOLICITUD, nombre)


def _resolver(s, estado, motivo=None, **mas):
	contingencia.como_conector(
		s.db_set,
		{
			"estado": estado,
			"resuelta_por": frappe.session.user,
			"resuelta_el": ahora_sv(),
			"motivo": motivo,
		},
	)
	bitacora.anotar(
		"Aprobación resuelta", s.empresa, detalle=_detalle(s, estado=estado, motivo=motivo, **mas)
	)


def _revisar_vigencia(s, modificado=None):
	"""Lo que se aprueba es lo que se vio. Si cambió, la solicitud queda anulada después de deshacer lo demás. Hace commit entonces."""
	if _huella(s.que, s.documento_tipo, s.documento, s.solicitud, modificado) == s.huella:
		return

	def anular():
		_resolver(s, reglas.ANULADA)
		frappe.db.commit()

	frappe.db.after_rollback.add(anular)
	frappe.throw(reglas.CAMBIO)


def _revisar_persona(que, doc):
	personas = _aprobadores(que, doc, _asunto_de(que, doc))
	if frappe.session.user not in personas:
		frappe.throw(reglas.msg_otro_aprueba([frappe.utils.get_fullname(p) for p in personas]))


def _con_quien_aprueba(s):
	"""Los datos que mandó el agente. Quien realiza la invalidación es quien la aprueba, si sus datos ya están en el Emisor DTE."""
	propuestas = _personas(s.que, frappe.get_doc(s.documento_tipo, s.documento))
	propias = {campo: valor for campo, valor in propuestas.items() if campo.startswith("realiza_")}
	return {**frappe.parse_json(s.solicitud), **(propias if propias.get("realiza_nombre") else {})}


def _para_resolver(nombre):
	"""La solicitud, bloqueada, si sigue pendiente y la resuelve quien la abrió."""
	agentes.solo_personas()
	s = frappe.get_doc(SOLICITUD, nombre, for_update=True)
	if s.estado != reglas.ESPERA:
		frappe.throw(reglas.msg_ya_resuelta(s.estado))
	_revisar_persona(s.que, _de_que_trata(s))
	return s


def _de_que_trata(s):
	return (
		json.loads(s.solicitud) if s.que == reglas.GUARDAR else frappe.get_doc(s.documento_tipo, s.documento)
	)


@frappe.whitelist(methods=["POST"])
def aprobar(nombre, solicitud=None):
	"""Hace lo pedido con los permisos de la persona. solicitud: los datos del cuadro de una invalidación, si los cambió."""
	agentes.solo_personas()
	s = _para_resolver(nombre)
	if s.que in SOBRE_UN_DTE:
		_revisar_vigencia(s)
		salida = SOBRE_UN_DTE[s.que](s.documento, solicitud or _con_quien_aprueba(s))
		_resolver(
			s, reglas.APROBADA
		)  # después: el ensayo de la cancelación olvida lo que la bitácora tuviera sin escribir
		return salida
	if s.que == reglas.GUARDAR:
		_revisar_vigencia(s)
		propuestas.aplicar(_de_que_trata(s)[1])
		_resolver(s, reglas.APROBADA)
		return None
	doc = frappe.get_doc(s.documento_tipo, s.documento)
	if s.que == reglas.ACTIVAR:
		doc.disabled = 0
		doc.save()
	else:
		doc.submit()  # antes_de_validar da por aprobada la solicitud
	return None


@frappe.whitelist(methods=["POST"])
def aprobar_varias(nombres):
	"""Solo en Pruebas. Devuelve [{solicitud, error}] de las que no se pudieron. Hace commit después de cada una."""
	agentes.solo_personas()
	fallos = []
	for nombre in frappe.parse_json(nombres):
		try:
			if frappe.db.get_value(SOLICITUD, nombre, "ambiente") != PRUEBAS:
				frappe.throw(reglas.UNA_POR_UNA)
			aprobar(nombre)
			frappe.db.commit()
		except (frappe.ValidationError, frappe.PermissionError) as e:  # no detiene las demás
			frappe.db.rollback()
			fallos.append({"solicitud": nombre, "error": frappe.utils.strip_html(str(e))})
	frappe.clear_messages()
	return fallos


@frappe.whitelist(methods=["POST"])
def rechazar(nombre, motivo):
	agentes.solo_personas()
	if not (motivo or "").strip():
		frappe.throw(reglas.SIN_MOTIVO)
	_resolver(_para_resolver(nombre), reglas.RECHAZADA, motivo.strip())


# --- Eventos de los documentos ---


def _de(doc):
	return _pendiente({"documento_tipo": doc.doctype, "documento": doc.name})


def _aprobar_al_guardar(que, doc):
	"""Si había una solicitud, que queda aprobada."""
	_revisar_persona(que, doc)
	if s := _de(doc):
		# Un pago escribe su estado, y con él la fecha de cambio, antes de llegar aquí.
		_revisar_vigencia(s, doc.get_doc_before_save().modified)
		_resolver(s, reglas.APROBADA, pagos=_pagos_a_la_vista(doc))
	return bool(s)


def poner_al_dia(doc, method=None):
	"""before_validate: ERPNext le pone a un borrador la fecha del día en que se aprueba, pero no mueve su vencimiento. El de una factura
	de contado se mueve con ella; un plazo acordado no se toca."""
	if doc.doctype not in FACTURAS or not doc.get(limites.MARCA) or doc.get("set_posting_time"):
		return
	if doc.get("due_date") and getdate(doc.due_date) == getdate(doc.posting_date) < getdate():
		doc.due_date = doc.posting_date = getdate()
		doc.payment_schedule = []


def antes_de_validar(doc, method=None):
	"""before_submit: el borrador que hizo o cambió un agente solo lo valida su aprobador, y así da por aprobada la solicitud. Una factura
	con un registro sin revisar no se valida, salvo que la solicitud lo cubra: entonces queda revisado. Sus pagos en borrador se
	validan antes que ella: si la factura falla, se deshacen los dos."""
	if agentes.es_agente() or frappe.flags.dte_ensayo:
		return
	pedida = doc.get(limites.MARCA) and _necesita(doc) and _aprobar_al_guardar(reglas.VALIDAR, doc)
	if doc.get(limites.MARCA):
		for pago in _revisar_pagos(doc):
			pago.submit()
	if doc.doctype not in FACTURAS and not _tipo_dte(doc):
		return
	for doctype, nombre in registros.sin_revisar(doc):
		if not pedida:
			frappe.throw(reglas.msg_sin_revisar(get_link_to_form(doctype, nombre)))
		registros.dar_por_revisado(doctype, nombre)


def antes_de_guardar_cuenta(doc, method=None):
	"""validate de Bank Account: la cuenta que creó un agente solo la activa su aprobador."""
	antes = doc.get_doc_before_save()
	activa = antes and antes.disabled and not doc.disabled
	if doc.get(limites.MARCA) and activa and not agentes.es_agente():
		_aprobar_al_guardar(reglas.ACTIVAR, doc)


def al_borrar(doc, method=None):
	"""on_trash: lo que esperaba aprobación ya no existe."""
	if doc.doctype in limites.MARCADOS and (s := _de(doc)):
		_resolver(s, reglas.ANULADA)


# --- Quién la ve y qué ve en el documento ---


def puede_ver(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	return bool(
		base.es_administrador(user)
		or doc.pedida_por == user
		or user in aprobadores.de(doc.clase, None if doc.clase in reglas.SIN_EMPRESA else doc.empresa)
	)


def solo_las_suyas(user=None):
	"""permission_query_conditions: las que pidió o las que puede aprobar."""
	user = user or frappe.session.user
	if base.es_administrador(user):
		return ""
	tabla = f"`tab{SOLICITUD}`"
	condiciones = [f"{tabla}.pedida_por = {frappe.db.escape(user)}"]
	for s in frappe.get_all(SOLICITUD, fields=["clase", "empresa"], distinct=True, order_by=None):
		if user in aprobadores.de(s.clase, None if s.clase in reglas.SIN_EMPRESA else s.empresa):
			empresa = frappe.db.escape(s.empresa or "")
			condiciones.append(
				f"({tabla}.clase = {frappe.db.escape(s.clase)} and ifnull({tabla}.empresa, '') = {empresa})"
			)
	return f"({' or '.join(condiciones)})"


@frappe.whitelist(methods=["POST"])
def del_documento(doctype, name):
	"""Lo que muestra el formulario: la solicitud pendiente, o la última si se rechazó, los pagos que se registran con ella y si esta persona la resuelve o puede validar el
	borrador de un agente."""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	ultima = frappe.get_all(
		SOLICITUD,
		filters={"documento_tipo": doctype, "documento": name},
		fields=["name", "que", "estado", "solicitud", "motivo", "pedida_por"],
		order_by="creation desc",
		limit=1,
	)
	s = ultima[0] if ultima and ultima[0].estado in (reglas.ESPERA, reglas.RECHAZADA) else None
	espera = bool(s) and s.estado == reglas.ESPERA
	que = s.que if espera else reglas.VALIDAR
	de_un_agente = espera or (doc.get(limites.MARCA) and doc.docstatus.is_draft() and _necesita(doc))
	aprueba = (
		de_un_agente
		and not agentes.es_agente()
		and frappe.session.user in _aprobadores(que, doc, _asunto_de(que, doc))
	)
	return {
		"solicitud": s,
		"espera": espera,
		"pagos": _pagos_a_la_vista(doc) if de_un_agente else [],
		"aprueba": bool(aprueba),
		"ajeno": bool(de_un_agente and not aprueba),
	}


@frappe.whitelist(methods=["POST"])
def puede_resolver(nombre):
	"""Si el formulario de una solicitud de cambios ofrece «Aprobar» y «Rechazar». Las demás se resuelven en su documento."""
	s = frappe.get_doc(SOLICITUD, nombre)
	s.check_permission("read")
	if (s.que, s.estado) != (reglas.GUARDAR, reglas.ESPERA) or agentes.es_agente():
		return False
	propuesta = _de_que_trata(s)
	return frappe.session.user in _aprobadores(s.que, propuesta, _asunto_de(s.que, propuesta))


@frappe.whitelist(methods=["POST"])
def hay_en_pruebas():
	"""Si la lista ofrece aprobar varias a la vez."""
	return not agentes.es_agente() and bool(
		frappe.get_list(SOLICITUD, filters={"ambiente": PRUEBAS, "estado": reglas.ESPERA}, limit=1)
	)
