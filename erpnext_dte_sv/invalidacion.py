"""Invalidación de una factura con DTE sellado (ESP-009): lo que la factura muestra, el cuadro «Invalidar DTE», la
factura de reemplazo, «Corregir la invalidación» y «Descartar la invalidación». El envío está en invalidacion_envio.py;
las decisiones, en reglas/invalidacion.py."""

import datetime
import uuid

import frappe
from frappe.utils import cint, get_datetime, getdate

from erpnext_dte_sv import (
	__version__,
	agentes,
	ambiente_del_sitio,
	bitacora,
	conexion,
	contingencia,
	datos,
	entrega,
	lectura,
	liquidacion,
	notas,
)
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv import invalidacion_envio as envio
from erpnext_dte_sv import reemplazo as fr
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DT,
	INVALIDACION,
	INVALIDADO,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	del_tipo,
	escribir,
	hora,
)
from erpnext_dte_sv.reglas import acciones, correccion, plazos
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas.cle import CLE_06
from erpnext_dte_sv.reglas.configuracion import (
	CONTRAPARTE,
	ENTREGA,
	LIQUIDACION,
	NOMBRE_DE_CONTRAPARTE,
	REMISION,
)
from erpnext_dte_sv.reglas.documento import receptor_de
from erpnext_dte_sv.reglas.formatos import TIPO_DUI

RESPONSABLES = "Responsable de Invalidacion DTE"


def _otro_vencido(dte):
	"""(tipo, referencia, hasta cuándo se podía) del DTE cuyo plazo para invalidar ya venció, si el documento tiene dos
	vigentes: sin invalidar los dos, no se cancela. None si no hay."""
	otros = [d for d in base.otros_vigentes(dte.name, dte) if d.tipo_dte != dte.tipo_dte]
	return next(
		(
			(d.tipo_dte, d.numero_control or d.name, get_datetime(d.invalidar_hasta))
			for d in ((dte, *otros) if otros else ())
			if d.invalidar_hasta and ahora_sv() > get_datetime(d.invalidar_hasta)
		),
		None,
	)


def por_que_no(nombre, usuario, *, ensayar=True, corrige=False):
	"""El mensaje de la primera condición de «Cuándo se puede invalidar» que falta, o None. El ensayo de cancelación va
	al final, solo si lo demás se cumple. corrige: la invalidación es la de «Corregir NRE», que no cancela el documento."""
	dte = base.leer_dte(nombre)
	if impedimento := ambiente_del_sitio.impedimento(dte.ambiente)[1]:
		return impedimento
	empresa_sitio = frappe.db.get_value("Emisor DTE", dte.empresa, "sitio_autorizado")
	error = ri.por_que_no(
		{
			"es_admin": base.es_administrador(usuario),
			"puede_cancelar": frappe.has_permission(
				dte.documento_tipo, "cancel", dte.documento, user=usuario
			),
			"tipo": dte.tipo_dte,
			"estado": dte.estado,
			"en_curso": _en_curso_sin_nota(nombre) if corrige else base.en_curso(nombre),
			"otro_vencido": _otro_vencido(dte),
			"primero_invalidado": bool(dte.espera_a)
			and frappe.db.get_value(DT, dte.espera_a, "estado") == INVALIDADO,
			"invalidar_hasta": dte.invalidar_hasta and get_datetime(dte.invalidar_hasta),
			"ajuste": notas.todavia_se_ajusta(dte),
			"ahora": ahora_sv(),
			**({"devolucion": None} if corrige else _devolucion(dte)),
			"otra_liquidacion": dte.tipo_dte == LIQUIDACION and liquidacion.la_que_resta(dte.documento),
			"sitio_ok": empresa_sitio == conexion.identidad_actual(),
		}
	)
	if error or corrige or not ensayar:
		return error
	mensaje = base.ensayar_cancelacion(nombre, usuario)
	return ri.por_que_no_cancela(mensaje, dte.documento_tipo) if mensaje else None


def por_que_no_corregir(nombre, usuario):
	"""Por qué no se puede usar «Corregir NRE» en ese DTE, o None. No cancela la entrega: no la detienen su factura ni sus
	devoluciones."""
	dte = base.leer_dte(nombre)
	if (dte.tipo_dte, dte.documento_tipo, dte.estado) != (REMISION, ENTREGA, PROCESADO):
		return ri.msg_inv_01(correccion.SOLO_ENTREGAS)
	return por_que_no(nombre, usuario, corrige=True)


def _en_curso_sin_nota(nombre):
	"""La invalidación en curso de una nota que se corrige, salvo que la nota nueva ya no pueda salir: entonces se corrige otra vez."""
	evento = base.en_curso(nombre)
	nueva = evento and frappe.db.get_value(DT, evento, "dte_reemplazo")
	return None if nueva and correccion.no_saldra(*base.de_la_nueva(nueva)) else evento


@frappe.whitelist(methods=["POST"])
def de_la_factura(doctype, name, dte):
	"""Lo que la sección «Facturación electrónica (MH)» de la factura (y el registro DTE) muestra de la invalidación de uno de sus
	DTE: el plazo, la invalidación en curso o sellada, las acciones y, para quien administra, por qué no se puede invalidar."""
	frappe.has_permission(doctype, "read", name, throw=True)
	nombre = frappe.db.get_value(DT, {"name": dte, "documento_tipo": doctype, "documento": name}, "name")
	dte = nombre and base.leer_dte(nombre)
	if not dte or dte.tipo_dte not in ri.TIPOS:
		return None
	admin = base.es_administrador()
	evento = base.en_curso(nombre) or dte.invalidado_por
	ev = evento and frappe.db.get_value(DT, evento, ["estado", "situacion"], as_dict=True)
	salida = {
		"dte": nombre,
		"invalidar_hasta": dte.invalidar_hasta,
		"evento": evento,
		"situacion": ev.situacion if ev else None,
		"acciones": acciones.de_la_invalidacion(
			ev.estado,
			{
				"es_administrador": admin,
				"en_la_factura": True,
				"con_correo": bool(dte.correo_receptor),
				"con_pdf": entrega.tiene_pdf_para_entregar(evento, ev.estado),
			},
		)
		if ev
		else [],
		"por_que_no": None,
	}
	if admin and not ev and dte.estado in (PROCESADO, CONTINGENCIA):
		salida["por_que_no"] = por_que_no(nombre, frappe.session.user)
		if not salida["por_que_no"]:
			salida["acciones"].append(acciones.INVALIDAR)
	if admin and not por_que_no_corregir(nombre, frappe.session.user):
		salida["acciones"].append(acciones.CORREGIR_NRE)
	return salida


def _responsable(empresa, usuario):
	fila = frappe.db.get_value(
		RESPONSABLES,
		{"parent": empresa, "parenttype": "Emisor DTE", "usuario": usuario},
		["nombre", "tipo_documento", "numero_documento"],
		as_dict=True,
	)
	return (fila.nombre, fila.tipo_documento, fila.numero_documento) if fila else ("", TIPO_DUI, "")


def _momento(dte):
	"""La fecha y la hora que llevaría el evento si se pide ahora."""
	emision = datetime.datetime.combine(getdate(dte.fecha_emision), hora(dte.hora_emision))
	return ri.momento_del_evento(dte.tipo_dte, emision, ahora_sv())


def _motivos(tipo):
	return [
		{"value": m.codigo, "label": f"{m.codigo} · {m.nombre}"}
		for m in frappe.get_all(
			"Motivo de invalidacion MH",
			filters={"vigente": 1, "codigo": ["in", [str(m) for m in ri.motivos_del_cuadro(tipo)]]},
			fields=["codigo", "nombre"],
			order_by="codigo",
		)
	]


def personas_propuestas(dte, documento):
	"""Quién solicita y quién realiza, como los propone el cuadro. documento: el firmado."""
	campos = ("nombre", "tipo", "numero")
	return {
		"solicita": dict(zip(campos, ri.solicitante_propuesto(receptor_de(documento)), strict=True)),
		"realiza": dict(zip(campos, _responsable(dte.empresa, frappe.session.user), strict=True)),
		"tipo_dui": TIPO_DUI,
	}


def personas_del_cuadro(dte):
	"""Las mismas, con los nombres de los campos del cuadro."""
	propuestas = personas_propuestas(dte, lectura.firmado_vigente(dte.name))
	return {
		f"{quien}_{campo}": valor
		for quien in ("solicita", "realiza")
		for campo, valor in propuestas[quien].items()
	}


@frappe.whitelist(methods=["POST"])
def datos_del_cuadro(nombre):
	"""Los datos de solo lectura y las propuestas del cuadro, con el mismo control que el botón."""
	error = por_que_no(nombre, frappe.session.user)
	if error:
		frappe.throw(error)
	dte = base.leer_dte(nombre)
	documento = lectura.firmado_vigente(nombre)
	momento = _momento(dte)
	otros = base.otros_vigentes(nombre, dte)
	return {
		"numero_control": dte.numero_control,
		"codigo_generacion": dte.name,
		"fecha": dte.fecha_emision,
		"contraparte": NOMBRE_DE_CONTRAPARTE[CONTRAPARTE[dte.documento_tipo]],
		"cliente": dte.receptor,
		"total": dte.total_pagar,
		"sello": dte.sello,
		"invalidar_hasta": dte.invalidar_hasta,
		"factura": dte.documento,
		"motivos": _motivos(dte.tipo_dte),
		"ayuda_de_motivos": ri.AYUDA_DE_MOTIVOS[dte.tipo_dte],
		**personas_propuestas(dte, documento),
		"fecha_evento": momento,
		"periodo": plazos.periodo(momento),
		"con_reemplazo": [str(m) for m in ri.con_reemplazo_en_el_cuadro(dte.tipo_dte)],
		"advertencia": liquidacion.aviso_al_invalidar(dte),
		"confirmacion": ri.confirmacion(
			dte.tipo_dte, dte.referencia, dte.documento, dte.documento_tipo, con_otro=bool(otros)
		),
		"aviso": ri.aviso_otro_vigente(
			dte.tipo_dte,
			otros[0].tipo_dte,
			otros[0].numero_control or otros[0].name,
			otros[0].invalidar_hasta and get_datetime(otros[0].invalidar_hasta),
		)
		if otros
		else None,
		# Si este reemplazo es el que sobra, la factura que reemplazaba es la que queda vigente.
		"reemplazo_propuesto": fr.original_sin_cierre(dte.documento_tipo, dte.documento),
	}


def _marca_de_devolucion(a):
	"""El campo que marca una devolución en el documento del DTE; ninguno en el que no se devuelve con otro igual, como una donación o
	una transferencia de material."""
	return ("is_return",) if frappe.get_meta(a.documento_tipo).has_field("return_against") else ()


def _devolucion(a):
	"""La devolución vigente del documento del DTE y si la creó «Corregir NRE»; primero, la que hizo una persona."""
	if not _marca_de_devolucion(a):
		return {"devolucion": None}
	marca = [correccion.MARCA] if a.documento_tipo == ENTREGA else []
	d = frappe.db.get_value(
		a.documento_tipo,
		{"return_against": a.documento, "docstatus": 1},
		["name", *marca],
		order_by=f"{correccion.MARCA} asc" if marca else None,
		as_dict=True,
	)
	return {"devolucion": d and d.name, "de_correccion": bool(d and d.get(correccion.MARCA))}


def _datos_reemplazo(a, factura):
	"""Lo que ri.error_reemplazo_elegido necesita saber de la factura B elegida como reemplazo de A."""
	b = frappe.db.get_value(
		a.documento_tipo,
		factura,
		["name", "company", "docstatus", "dte", "dte_reemplaza_a", *_marca_de_devolucion(a)],
		as_dict=True,
	)
	if not b:
		frappe.throw(ri.msg_inv_02(ri.no_existe(factura)))
	codigo_b = del_tipo(a.documento_tipo, b.name, a.tipo_dte) or b.dte
	dte_b = codigo_b and frappe.db.get_value(
		DT, codigo_b, ["estado", "ambiente", "tipo_dte", "corregir_hasta", "contingencia"], as_dict=True
	)
	estado = dte_b.estado if dte_b else None
	return {
		"nombre": b.name,
		"misma_empresa": b.company == a.empresa,
		"docstatus": b.docstatus,
		"mismo_ambiente": bool(dte_b) and dte_b.ambiente == a.ambiente,
		"estado": estado,
		"es_la_misma": b.name == a.documento,
		# La que ya reemplaza al otro DTE de la misma compra.
		"reemplaza_a": None if b.dte_reemplaza_a == a.documento else b.dte_reemplaza_a,
		"invalidacion_propia": bool(
			codigo_b and (base.en_curso(codigo_b) or frappe.db.get_value(DT, codigo_b, "invalidado_por"))
		),
		"devolucion": bool(b.get("is_return")),
		"mismo_tipo": bool(dte_b) and dte_b.tipo_dte == a.tipo_dte,
		"corregible": bool(
			dte_b
			and not dte_b.contingencia
			and dte_b.corregir_hasta
			and get_datetime(dte_b.corregir_hasta) >= ahora_sv()
		),
	}


@frappe.whitelist(methods=["POST"])
def facturas_de_reemplazo(nombre, otros_clientes=0):
	"""Las facturas que pueden ser el reemplazo de la del DTE, de la más reciente a la más antigua: del mismo cliente,
	o de todos con «Mostrar facturas de otros clientes»."""
	if por_que_no(nombre, frappe.session.user, ensayar=False):
		frappe.throw(ri.msg_inv_01(ri.NO_PUEDES))
	a = base.leer_dte(nombre)
	if not ri.con_reemplazo_en_el_cuadro(a.tipo_dte):
		return []
	contraparte = CONTRAPARTE[a.documento_tipo]
	filtros = {"company": a.empresa, "docstatus": 1, "name": ["!=", a.documento]}
	filtros |= dict.fromkeys(_marca_de_devolucion(a), 0)
	if not cint(otros_clientes):
		filtros[contraparte] = datos.codigo_de_contraparte(a)
	salida = []
	# shortcut: revisa las 200 facturas más recientes y ofrece hasta 50; sin búsqueda por texto. Agregarla si un
	# emisor necesita reemplazar con una factura más antigua.
	for f in frappe.get_all(
		a.documento_tipo,
		filters={**filtros, "dte": ["is", "set"]},
		or_filters=[["dte_reemplaza_a", "is", "not set"], ["dte_reemplaza_a", "=", a.documento]],
		fields=["name", f"{contraparte}_name as nombre", "posting_date", "base_grand_total", "dte"],
		order_by="posting_date desc, creation desc",
		limit=200,
	):
		b = _datos_reemplazo(a, f.name)
		if len(salida) < 50 and not ri.error_reemplazo_elegido(b):
			salida.append(
				{
					"value": f.name,
					"label": f"{f.name} · {f.nombre} · {getdate(f.posting_date):%d/%m/%Y} · "
					f"${f.base_grand_total:,.2f} · {b['estado']}",
					"cliente": f.nombre,
					"fecha": f.posting_date,
					"total": f.base_grand_total,
				}
			)
	return salida


def _personas(s):
	return [
		("Quién la solicita", s.get("solicita_nombre"), s.get("solicita_tipo"), s.get("solicita_numero")),
		("Quién la realiza", s.get("realiza_nombre"), s.get("realiza_tipo"), s.get("realiza_numero")),
	]


def revisar_solicitud(s, tipo):
	"""Los datos que escribió la persona, ya limpios. Detiene con el primer error."""
	s = {k: (v.strip() if isinstance(v, str) else v) for k, v in s.items()}
	s["motivo"] = cint(s.get("motivo"))
	error = ri.error_solicitud(tipo, s["motivo"], s.get("descripcion"), _personas(s))
	if error:
		frappe.throw(error, title="Invalidar DTE")
	return s


def agregar_responsable(empresa, s):
	"""La primera vez que alguien invalida, sus datos quedan en «Responsables de invalidación» del Emisor DTE."""
	usuario = frappe.session.user
	if frappe.db.exists(RESPONSABLES, {"parent": empresa, "parenttype": "Emisor DTE", "usuario": usuario}):
		return
	idx = frappe.db.count(RESPONSABLES, {"parent": empresa, "parenttype": "Emisor DTE"}) + 1
	fila = {
		"usuario": usuario,
		"nombre": s["realiza_nombre"],
		"tipo_documento": s["realiza_tipo"],
		"numero_documento": s["realiza_numero"],
	}
	frappe.get_doc(
		{
			"doctype": RESPONSABLES,
			"parent": empresa,
			"parenttype": "Emisor DTE",
			"parentfield": "responsables_invalidacion",
			"idx": idx,
			**fila,
		}
	).db_insert()
	# Quien tenga el Emisor DTE abierto recibe el aviso de que cambió, en vez de borrar la fila al guardar.
	frappe.db.set_value("Emisor DTE", empresa, "modified", frappe.utils.now(), update_modified=False)
	bitacora.anotar(
		"Cambio en responsables de invalidación",
		empresa,
		detalle={"documento": ["Emisor DTE", empresa], "agregado": {**fila, "numero_documento": "…"}},
	)


def _elegida(a, factura):
	"""La factura ya emitida que la persona eligió: se revisa de nuevo con bloqueo y se le escribe «Reemplaza a»."""
	frappe.db.get_value(a.documento_tipo, factura, "name", for_update=True)
	error = ri.error_reemplazo_elegido(_datos_reemplazo(a, factura))
	if error:
		frappe.throw(error)
	frappe.db.set_value(a.documento_tipo, factura, "dte_reemplaza_a", a.documento, update_modified=False)
	return factura


@frappe.whitelist(methods=["POST"])
def invalidar(nombre, solicitud):
	"""Confirma el cuadro: segundo ensayo de cancelación, registro DTE del evento en Pendiente con la fecha y hora de
	ahora (D1) y, si hace falta, la factura de reemplazo o la copia de la liquidación. El envío sale en un trabajo aparte. Devuelve
	el código del evento y, para abrirlo, el borrador creado con su aviso."""
	agentes.pide_aprobacion()
	error = por_que_no(nombre, frappe.session.user)
	if error:
		frappe.throw(error)
	a = base.leer_dte(nombre)
	s = revisar_solicitud(frappe.parse_json(solicitud), a.tipo_dte)
	if s["motivo"] not in ri.motivos_del_cuadro(a.tipo_dte):
		frappe.throw(ri.SIN_MOTIVO, title="Invalidar DTE")
	frappe.db.get_value(DT, nombre, "name", for_update=True)  # dos personas a la vez: una sola invalidación
	if base.en_curso(nombre, bloquear=True):
		frappe.throw(ri.msg_inv_01(ri.EN_CURSO))
	reemplazo = creada = None
	con_reemplazo = ri.lleva_reemplazo(a.tipo_dte, s["motivo"])
	if con_reemplazo:
		if s.get("reemplazo_modo") == "elegir":
			reemplazo = s.get("reemplazo") and _elegida(a, s["reemplazo"])
		else:
			# La invalidación del otro DTE del documento ya pudo crear la suya.
			reemplazo = frappe.db.get_value(
				a.documento_tipo, {"dte_reemplaza_a": a.documento, "docstatus": ["<", 2]}
			)
			if not reemplazo:
				reemplazo = creada = fr.crear(a)
		datos.error(ri.error_reemplazo(a.tipo_dte, s["motivo"], reemplazo))
	codigo = crear_evento(a, s, reemplazo)
	agregar_responsable(a.empresa, s)
	frappe.db.after_commit.add(lambda: envio.encolar(codigo))
	if aviso := liquidacion.aviso_al_invalidar(a):
		datos.avisar(datos.administradores(), f"[{CLE_06}] DTE {a.referencia} liquidado", aviso, DT, nombre)
	if ri.lleva_copia(a.tipo_dte, s["motivo"]):
		creada = liquidacion.copia_para_corregir(a.documento)
	return {
		"evento": codigo,
		"borrador": creada,
		"aviso": creada and ri.msg_borrador(a.tipo_dte, creada),
		"doctype": a.documento_tipo,
	}


def crear_evento(a, s, reemplazo, dte_reemplazo=None):
	"""El registro DTE del Evento de Invalidación, Pendiente. dte_reemplazo: si ya se sabe cuál es el DTE nuevo."""
	codigo = str(uuid.uuid4()).upper()
	momento = _momento(a)
	ajustes = frappe.db.get_value(
		DT,
		a.name,
		["tamano_rg", "margen_carta", "ancho_ticket", "letra_ticket", "qr_ticket", "corte_ticket"],
		as_dict=True,
	)
	contingencia.como_conector(
		frappe.get_doc(
			{
				"doctype": DT,
				"codigo_generacion": codigo,
				"clase": INVALIDACION,
				"estado": PENDIENTE,
				"empresa": a.empresa,
				"ambiente": a.ambiente,
				"documento_tipo": DT,
				"documento": a.name,
				"dte_invalidado": a.name,
				"motivo_invalidacion": str(s["motivo"]),
				"descripcion_invalidacion": s["descripcion"],
				"reemplazo_tipo": a.documento_tipo if reemplazo else None,
				"factura_reemplazo": reemplazo,
				"dte_reemplazo": dte_reemplazo,
				**{k: s[k] for k in ("solicita_nombre", "solicita_tipo", "solicita_numero")},
				**{k: s[k] for k in ("realiza_nombre", "realiza_tipo", "realiza_numero")},
				"receptor": a.receptor,
				"correo_receptor": a.correo_receptor,
				"establecimiento": frappe.db.get_value(DT, a.name, "establecimiento"),
				"punto_de_venta": frappe.db.get_value(DT, a.name, "punto_de_venta"),
				"fecha_emision": momento.date(),
				"hora_emision": momento.strftime("%H:%M:%S"),
				"validado_por": frappe.session.user,
				"envios": 0,
				"copia_externa": None,
				"situacion": ri.situacion(PENDIENTE),
				"titulo": f"Invalidación · {a.referencia} · {a.receptor}"[:140],
				"version_conector": __version__,
				**ajustes,
			}
		).insert,
		ignore_permissions=True,
	)
	bitacora.anotar(
		"Invalidación solicitada",
		a.empresa,
		codigo,
		detalle={
			"dte": a.name,
			"factura": [a.documento_tipo, a.documento],
			"motivo": s["motivo"],
			"reemplazo": reemplazo,
			"fecha_evento": str(momento),
		},
	)
	return codigo


def _puede_gestionar(codigo, estados):
	"""Con el evento bloqueado: el trabajo de envío no lo cambia mientras una persona lo corrige o lo descarta."""
	ev = base.leer_evento(codigo, bloquear=True)
	if not ev or frappe.db.get_value(DT, codigo, "clase") != INVALIDACION:
		frappe.throw("Este registro no es un Evento de Invalidación.")
	a = base.leer_dte(ev.dte_invalidado)
	if not base.es_administrador() or not frappe.has_permission(a.documento_tipo, "cancel", a.documento):
		frappe.throw(ri.msg_inv_01(ri.SIN_PERMISO_DE_CANCELAR))
	if ev.estado not in estados:
		frappe.throw(ri.msg_inv_01(ri.no_se_puede_cambiar(ev.estado)))
	return ev, a


def cambiar_solicitud(codigo, s, **valores):
	"""Los datos que la persona escribió de nuevo en una invalidación que no ha salido. Devuelve los campos que se escribieron."""
	personas = ("solicita_nombre", "solicita_tipo", "solicita_numero")
	personas += ("realiza_nombre", "realiza_tipo", "realiza_numero")
	valores = {**{k: s[k] for k in personas}, **valores}
	escribir(codigo, descripcion_invalidacion=s["descripcion"], situacion=ri.situacion(PENDIENTE), **valores)
	return list(valores)


@frappe.whitelist(methods=["POST"])
def corregir(codigo, solicitud):
	"""«Corregir la invalidación» de una rechazada: los datos nuevos y el mismo código de generación (NCT 10). La nueva
	versión firmada se guarda como <código>-2.jws, y así."""
	agentes.pide_aprobacion()
	ev, a = _puede_gestionar(codigo, (RECHAZADO,))
	if a.transmitir_invalidacion_hasta and ahora_sv() > get_datetime(a.transmitir_invalidacion_hasta):
		frappe.throw(ri.msg_inv_03(get_datetime(a.transmitir_invalidacion_hasta)))
	s = revisar_solicitud({**frappe.parse_json(solicitud), "motivo": ev.motivo_invalidacion}, a.tipo_dte)
	valores = {}
	if (
		not base.es_correccion(ev, a)
		and ri.lleva_reemplazo(a.tipo_dte, cint(ev.motivo_invalidacion))
		and s.get("reemplazo")
		and s["reemplazo"] != ev.factura_reemplazo
	):
		envio.soltar_reemplazo(ev)
		valores = {"factura_reemplazo": _elegida(a, s["reemplazo"]), "dte_reemplazo": None}
	cambios = cambiar_solicitud(codigo, s, estado=PENDIENTE, sin_respuesta_desde=None, **valores)
	bitacora.anotar("Invalidación corregida", ev.empresa, codigo, detalle={"cambios": cambios})
	frappe.db.after_commit.add(lambda: envio.encolar(codigo))


@frappe.whitelist()
def confirmar_descarte(codigo):
	"""La pregunta de «Descartar la invalidación», con el borrador que se va a borrar."""
	agentes.solo_personas()
	ev, _ = _puede_gestionar(codigo, (PENDIENTE, RECHAZADO))
	return ri.confirmar_descarte(envio.borradores_de_reemplazo(ev))


@frappe.whitelist(methods=["POST"])
def descartar(codigo):
	"""«Descartar la invalidación» Pendiente o Rechazada: la factura vuelve a su estado normal. Una Transmitiendo no se
	descarta: el MH puede haberla recibido."""
	agentes.solo_personas()
	ev, a = _puede_gestionar(codigo, (PENDIENTE, RECHAZADO))
	if not base.se_descarta(ev, a):
		frappe.throw(ri.msg_inv_01(correccion.NO_SE_DESCARTA))
	envio.descartar_evento(ev, None)
