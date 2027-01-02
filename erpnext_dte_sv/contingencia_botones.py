"""Lo que una persona hace con una contingencia desde los formularios: iniciar, terminar, informe, prórroga y resúmenes."""

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	agentes,
	ambiente_del_sitio,
	archivos,
	bitacora,
	conexion,
	contingencia,
	datos,
	registro,
	regularizacion,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	DE_ORIGEN,
	DT,
	EVENTO,
	RECHAZADO,
	TRANSMITIENDO,
	escribir,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.archivo import SUFIJO_RECHAZADO
from erpnext_dte_sv.reglas.pendientes import cuanto_falta

# --- Botones ---


def _solo_roles(nombre=None, empresa=None):
	"""El rol y, como en iniciar_contingencia, el permiso sobre la empresa (permisos de usuario por empresa)."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	empresa = empresa or (frappe.db.get_value(contingencia.CT, nombre, "empresa") if nombre else None)
	if nombre and not empresa:
		frappe.throw("No existe esa contingencia.", frappe.DoesNotExistError)
	if empresa:
		frappe.has_permission(contingencia.EMISOR, "read", empresa, throw=True)


@frappe.whitelist(methods=["POST"])
def iniciar_contingencia(empresa, tipo, motivo=None, hasta=None):
	"""Contingencia manual: la empresa sabe que no podrá transmitir aunque el conector no lo detecte."""
	agentes.solo_personas()
	_solo_roles()
	frappe.has_permission(contingencia.EMISOR, "read", empresa, throw=True)
	ambiente = frappe.db.get_value(contingencia.EMISOR, empresa, "ambiente")
	datos.error(ambiente_del_sitio.impedimento(ambiente)[1])
	ahora = ahora_sv()
	hasta = get_datetime(hasta) if hasta else None
	datos.error(rc.error_contingencia_manual(tipo, motivo, hasta, ahora))
	if contingencia.activa(empresa, ambiente):
		frappe.throw("Ya hay una contingencia Activa para esta empresa y ambiente.")
	return contingencia.iniciar(
		empresa, ambiente, ahora, int(tipo), (motivo or "").strip() or None, frappe.session.user, hasta
	)


@frappe.whitelist(methods=["POST"])
def terminar_contingencia(nombre):
	agentes.solo_personas()
	_solo_roles(nombre)
	if frappe.db.get_value(contingencia.CT, nombre, ["como", "estado"]) != ("Manual", rc.ACTIVA):
		frappe.throw("Solo se termina a mano una contingencia manual Activa.")
	contingencia.terminar(nombre, frappe.session.user, "Contingencia terminada a mano")


@frappe.whitelist(methods=["POST"])
def cambiar_hasta(nombre, hasta=None):
	"""Botón «Cambiar hasta» de una contingencia manual Activa. Hace commit."""
	agentes.solo_personas()
	_solo_roles(nombre)
	c = frappe.db.get_value(contingencia.CT, nombre, ["como", "estado", "empresa", "hasta"], as_dict=True)
	if (c.como, c.estado) != ("Manual", rc.ACTIVA):
		frappe.throw("«Hasta» solo se cambia en una contingencia manual Activa.")
	hasta = get_datetime(hasta) if hasta else None
	if hasta and hasta <= ahora_sv():
		frappe.throw("«Hasta» debe ser posterior a ahora.")
	contingencia.escribir_contingencia(nombre, hasta=hasta)
	bitacora.anotar(
		"Cambio de «Hasta»", c.empresa, detalle={"contingencia": nombre, "antes": c.hasta, "despues": hasta}
	)
	frappe.db.commit()


def _adjuntar(url, nombre):
	"""El comprobante subido en el cuadro queda privado y adjunto al registro Contingencia DTE."""
	f = (
		frappe.db.get_value(
			"File",
			{"file_url": url, "owner": frappe.session.user},
			["name", "is_private", "attached_to_doctype", "attached_to_name"],
			as_dict=True,
		)
		if url
		else None
	)
	if not f:
		frappe.throw("Adjunta el comprobante.")
	if not f.is_private or (
		f.attached_to_doctype and (f.attached_to_doctype, f.attached_to_name) != (contingencia.CT, nombre)
	):
		frappe.throw("El comprobante tiene que ser un archivo privado que subiste en este cuadro.")
	archivo = f.name
	contingencia.como_conector(
		frappe.db.set_value,
		"File",
		archivo,
		{"attached_to_doctype": contingencia.CT, "attached_to_name": nombre},
	)
	return url


@frappe.whitelist(methods=["POST"])
def confirmar_informe(nombre, fecha, comprobante):
	"""Botón que registra la presentación del informe técnico y reanuda la regularización. Hace commit."""
	agentes.solo_personas()
	_solo_roles(nombre)
	c = frappe.db.get_value(contingencia.CT, nombre, ["estado", "empresa", "inicio"], as_dict=True)
	if c.estado != rc.ESPERANDO_INFORME:
		frappe.throw("Esta contingencia no espera el informe técnico.")
	if not fecha:
		frappe.throw("Escribe la fecha de presentación del informe.")
	contingencia.escribir_contingencia(
		nombre,
		informe_fecha=getdate(fecha),
		informe_comprobante=_adjuntar(comprobante, nombre),
		estado=rc.ENVIANDO,
		situacion=rc.situacion_contingencia(rc.ENVIANDO, get_datetime(c.inicio)),
	)
	bitacora.anotar(
		"Informe técnico confirmado",
		c.empresa,
		detalle={"contingencia": nombre, "fecha": fecha, "comprobante": comprobante},
	)
	frappe.db.commit()
	contingencia.encolar_regularizacion(nombre)


@frappe.whitelist(methods=["POST"])
def enviar_evento_de_nuevo(evento):
	"""El dato corregido entra en el evento, con el mismo código de generación (NCT 10, PMH-28). Hace commit."""
	agentes.solo_personas()
	ev = frappe.db.get_value(
		DT,
		evento,
		["clase", "estado", "documento", "punto_de_venta", "empresa", "corregir_hasta"],
		as_dict=True,
	)
	if not ev:
		frappe.throw("No existe ese evento.", frappe.DoesNotExistError)
	_solo_roles(empresa=ev.empresa)
	if (ev.clase, ev.estado) != (EVENTO, RECHAZADO):
		frappe.throw("Solo se envía de nuevo un Evento de Contingencia rechazado.")
	if rc.vencido(
		contingencia.hora_sv(ev.corregir_hasta),
		ahora_sv(),
		contingencia.hora_sv(frappe.db.get_value(contingencia.CT, ev.documento, "prorroga_hasta")),
	):
		frappe.throw("Venció el plazo para corregir el evento: registre la prórroga del MH primero.")
	for d in contingencia.dtes_de(
		ev.documento, evento=evento, documento_vigente=registro.VIGENTE_CONTINGENCIA
	):  # se repite la consulta previa
		salida, http, cuerpo = transmision.consultar(d)
		if salida in (resp.PROCESADO, resp.RECHAZADO):
			transmision.aplicar_consulta(d, salida, http, cuerpo, frappe.session.user)
		elif not rc.no_lo_tiene(cuerpo):
			frappe.throw(
				"El MH no respondió la consulta previa de los DTE del evento. Intenta de nuevo en unos minutos."
			)
	codigos = contingencia.dtes_de(ev.documento, evento=evento)
	if not codigos:
		contingencia.actualizar_estado(ev.documento)
		frappe.db.commit()
		return
	c, _, documento = regularizacion.armar_evento(ev.documento, ev.punto_de_venta, codigos, evento)
	firmado = conexion.firmar(c.empresa, rd.compacto(documento), c.ambiente)
	archivos.renombrar_anterior(evento, f"{evento}.jws", SUFIJO_RECHAZADO)
	h = archivos.guardar(evento, f"{evento}.jws", firmado.encode())
	escribir(
		evento,
		estado=TRANSMITIENDO,
		envios=1,
		ultimo_envio=now_datetime(),
		corregir_hasta=ev.corregir_hasta,
		situacion="Evento corregido enviado al MH, esperando su respuesta.",
	)
	bitacora.anotar(
		"Evento de contingencia",
		ev.empresa,
		evento,
		detalle={"corregido": True, "dte": codigos, "archivos": {f"{evento}.jws": h}},
	)
	frappe.db.commit()
	regularizacion.transmitir_evento(evento)


@frappe.whitelist(methods=["POST"])
def registrar_prorroga(nombre, fecha, referencia, nuevo_plazo, comprobante):
	"""Botón que registra la prórroga concedida y reanuda la regularización. Hace commit."""
	agentes.solo_personas()
	_solo_roles(nombre)
	c = frappe.db.get_value(contingencia.CT, nombre, ["estado", "empresa"], as_dict=True)
	if c.estado != rc.DETENIDA:
		frappe.throw("Solo se registra una prórroga en una contingencia detenida por plazo vencido.")
	nuevo_plazo = get_datetime(nuevo_plazo) if nuevo_plazo else None
	if not (fecha and (referencia or "").strip() and nuevo_plazo):
		frappe.throw("Completa la fecha de la autorización, la referencia, el nuevo plazo y el comprobante.")
	if nuevo_plazo <= ahora_sv():
		frappe.throw("El nuevo plazo debe ser posterior a ahora.")
	doc = frappe.get_doc(contingencia.CT, nombre)
	fila = doc.append(
		"prorrogas",
		{
			"fecha_autorizacion": getdate(fecha),
			"referencia": referencia.strip(),
			"nuevo_plazo": nuevo_plazo,
			"comprobante": _adjuntar(comprobante, nombre),
			"registrada_por": frappe.session.user,
		},
	)
	contingencia.como_conector(fila.db_insert)
	sin_informe = cint(doc.informe_requerido) and not doc.informe_fecha
	estado = rc.ESPERANDO_INFORME if sin_informe else rc.ENVIANDO
	contingencia.escribir_contingencia(
		nombre,
		prorroga_hasta=nuevo_plazo,
		estado=estado,
		avisos="[]",
		situacion=rc.situacion_contingencia(estado, get_datetime(doc.inicio)),
	)
	for d in contingencia.dtes_de(nombre, transmision_detenida=1):
		escribir(d, transmision_detenida=0)
	bitacora.anotar(
		"Prórroga registrada",
		c.empresa,
		detalle={
			"contingencia": nombre,
			"fecha": fecha,
			"referencia": referencia,
			"nuevo_plazo": nuevo_plazo,
			"comprobante": comprobante,
		},
	)
	frappe.db.commit()
	contingencia.encolar_regularizacion(nombre)


@frappe.whitelist(methods=["POST"])
def enviar_lotes_pendientes(nombre):
	"""Botón que reanuda el envío de los lotes detenidos. Hace commit."""
	agentes.solo_personas()
	_solo_roles(nombre)
	if not cint(frappe.db.get_value(contingencia.CT, nombre, "lotes_detenidos")):
		frappe.throw("No hay lotes detenidos en esta contingencia.")
	contingencia.escribir_contingencia(nombre, lotes_detenidos=0)
	bitacora.anotar(
		"Lote",
		frappe.db.get_value(contingencia.CT, nombre, "empresa"),
		detalle={"contingencia": nombre, "reanudado_por": frappe.session.user},
	)
	frappe.db.commit()
	contingencia.encolar_regularizacion(nombre)


@frappe.whitelist()
def resumen_emisor(empresa):
	"""Para el Emisor DTE: contingencias abiertas (la Activa primero), establecimientos sin responsable y DTE-CONT-12."""
	frappe.has_permission(contingencia.EMISOR, "read", empresa, throw=True)
	abiertas = frappe.get_all(
		contingencia.CT,
		filters={"empresa": empresa, "estado": ["in", contingencia.ABIERTAS]},
		fields=["name", "estado", "inicio", "como", "situacion"],
		order_by="inicio asc",
	)
	abiertas.sort(key=lambda c: c.estado != rc.ACTIVA)
	return {
		"abiertas": abiertas,
		"sin_responsable": contingencia.sin_responsable(empresa),
		"sin_revision": rc.msg_cont_12(contingencia.ultima_revision())
		if contingencia.sin_revision()
		else None,
		"tipos": [contingencia.texto_del_tipo(t) for t in rc.TIPOS],
	}


def plazo_del_evento(ev, *, abierta):
	"""El plazo que corre para un evento: para corregirlo si fue rechazado, o para enviar sus lotes. Cuánto falta se dice solo
	mientras la contingencia está abierta."""
	campo, nombre = (
		("corregir_hasta", "Corregir evento hasta")
		if ev.estado == RECHAZADO
		else ("lotes_hasta", "Lotes hasta")
	)
	if not ev[campo]:
		return None
	falta, color = cuanto_falta(get_datetime(ev[campo]), ahora_sv()) if abierta else (None, None)
	return {"nombre": nombre, "hasta": ev[campo], "falta": falta, "color": color}


@frappe.whitelist()
def resumen_contingencia(nombre):
	"""DTE afectados por estado y eventos con su estado y plazos, para el formulario Contingencia DTE."""
	frappe.has_permission(contingencia.CT, "read", nombre, throw=True)
	from collections import Counter

	por_estado = Counter(
		frappe.get_all(DT, filters={"contingencia": nombre, "clase": ["in", DE_ORIGEN]}, pluck="estado")
	)
	eventos = frappe.get_all(
		DT,
		filters={"clase": EVENTO, "documento_tipo": contingencia.CT, "documento": nombre},
		fields=["name", "estado", "punto_de_venta", "sello", "corregir_hasta", "lotes_hasta", "situacion"],
		order_by="creation asc",
	)
	abierta = frappe.db.get_value(contingencia.CT, nombre, "estado") in contingencia.ABIERTAS
	for ev in eventos:
		ev.plazo = plazo_del_evento(ev, abierta=abierta)
	return {
		"por_estado": por_estado,
		"eventos": eventos,
		"sin_revision": rc.msg_cont_12(contingencia.ultima_revision())
		if contingencia.sin_revision()
		else None,
	}


def informe_de_contingencia(doc):
	"""Formato «Informe de contingencia»: base para el informe al MH, no lo reemplaza."""
	from html import escape

	from markupsafe import Markup

	frappe.only_for(datos.ROLES_DE_GESTION)
	f = lambda v: rc.fecha(get_datetime(v)) if v else ""  # noqa: E731
	datos_c = [
		("Empresa", doc.empresa),
		("Ambiente", doc.ambiente),
		("Inicio", f(doc.inicio)),
		("Fin", f(doc.fin) or "en curso"),
		("Tipo de contingencia", doc.tipo_contingencia),
		("Motivo", doc.motivo or ""),
		("Cómo empezó", doc.como or ""),
	]
	intentos = [(f(i.hora), f"{i.servicio}: {i.error}") for i in doc.get("intentos")]
	dtes = frappe.get_all(
		DT,
		filters={"contingencia": doc.name, "clase": ["in", DE_ORIGEN]},
		fields=["name", "numero_control", "fecha_emision", "estado"],
		order_by="fecha_emision asc, name asc",
	)

	def tabla(titulo, encabezado, filas):
		th = "".join(f"<th>{escape(h)}</th>" for h in encabezado)
		tr = "".join(
			"<tr>" + "".join(f"<td>{escape(str(c or ''))}</td>" for c in fila) + "</tr>" for fila in filas
		)
		return f'<h3>{escape(titulo)}</h3><table class="table table-condensed table-bordered"><tr>{th}</tr>{tr}</table>'

	return Markup(
		f"<h2>Informe de contingencia {escape(doc.name)}</h2>"
		+ tabla("Datos", ("Dato", "Valor"), datos_c)
		+ tabla("Intentos fallidos", ("Hora", "Servicio y error"), intentos)
		+ tabla(
			"DTE afectados",
			("Código de generación", "Número de control", "Fecha", "Estado"),
			[(d.name, d.numero_control, d.fecha_emision, d.estado) for d in dtes],
		)
	)
