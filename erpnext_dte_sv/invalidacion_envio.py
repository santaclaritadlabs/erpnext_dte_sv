"""El envío de una invalidación (ESP-009): la espera en cola, el ensayo de cancelación, el trabajo que firma y envía el
evento, la respuesta del MH, la cancelación de la factura y la revisión periódica. Las decisiones están en
reglas/invalidacion.py; aquí se lee, se llama a la regla y se guarda."""

import json
import time

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import bitacora, conexion, conservacion, contingencia, datos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DESCARTADO,
	DT,
	INVALIDACION,
	INVALIDADO,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
	encolar_entrega,
	escribir,
	jws_vigente,
	observaciones,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import fe, validacion
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible

ENSAYO = "dte_ensayo_cancelacion"
EN_CURSO = (PENDIENTE, TRANSMITIENDO, RECHAZADO)
CAMPOS_EVENTO = (
	"name",
	"estado",
	"empresa",
	"ambiente",
	"dte_invalidado",
	"motivo_invalidacion",
	"descripcion_invalidacion",
	"reemplazo_tipo",
	"factura_reemplazo",
	"dte_reemplazo",
	"solicita_nombre",
	"solicita_tipo",
	"solicita_numero",
	"realiza_nombre",
	"realiza_tipo",
	"realiza_numero",
	"fecha_emision",
	"hora_emision",
	"validado_por",
	"envios",
	"sin_respuesta_desde",
	"motivo_espera",
	"contingencia_espera",
	"transmitir_antes",
	"ultimo_envio",
)


def leer_evento(codigo, bloquear=False):
	return frappe.db.get_value(DT, codigo, CAMPOS_EVENTO, as_dict=True, for_update=bloquear)


def leer_dte(nombre):
	return frappe.db.get_value(
		DT,
		nombre,
		[
			"name",
			"estado",
			"empresa",
			"ambiente",
			"tipo_dte",
			"documento_tipo",
			"documento",
			"numero_control",
			"fecha_emision",
			"receptor",
			"total_pagar",
			"sello",
			"invalidar_hasta",
			"fecha_evento_hasta",
			"transmitir_invalidacion_hasta",
			"invalidado_por",
			"contingencia",
			"correo_receptor",
		],
		as_dict=True,
	)


def en_curso(nombre):
	"""La invalidación Pendiente, Transmitiendo o Rechazada sin descartar del DTE, o None (un evento por DTE)."""
	return frappe.db.get_value(
		DT, {"clase": INVALIDACION, "dte_invalidado": nombre, "estado": ["in", EN_CURSO]}, "name"
	)


def firmado_vigente(nombre):
	"""El JSON firmado vigente del DTE: de él sale el evento, no de los datos actuales de ERPNext."""
	jws = conservacion.leer(nombre, jws_vigente(nombre)).decode()
	return json.loads(conservacion.contenido_firmado(jws))


def es_administrador(usuario=None):
	return bool(set(datos.ROLES_DE_GESTION) & set(frappe.get_roles(usuario)))


def quien_pidio_y(ev, usuarios):
	"""Quien pidió la invalidación (si sigue activo) más los usuarios dados."""
	activos = set(usuarios)
	if ev.validado_por and frappe.db.get_value("User", ev.validado_por, "enabled"):
		activos.add(ev.validado_por)
	return sorted(activos - {"Administrator", "Guest"})


def ensayar_cancelacion(nombre, usuario):
	"""None si ERPNext deja cancelar la factura del DTE con ese usuario; si no, su mensaje. ERPNext cancela de verdad
	dentro de un punto de guardado que se deshace enseguida: no queda nada escrito. Los trabajos y avisos que la
	cancelación dejó para después de confirmar se descartan, así que se llama sin nada pendiente en la transacción."""
	doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"], as_dict=True)
	quien, mensajes = frappe.session.user, len(frappe.local.message_log)
	frappe.db.savepoint(ENSAYO)
	try:
		frappe.set_user(usuario)
		escribir(nombre, estado=INVALIDADO)  # como estará al cancelar de verdad, después del sello
		frappe.get_doc(doc.documento_tipo, doc.documento).cancel()
		return None
	except Exception as e:  # el mensaje de ERPNext es la respuesta del ensayo
		return frappe.utils.strip_html(str(e)).strip() or type(e).__name__
	finally:
		frappe.db.rollback(save_point=ENSAYO)
		for callbacks in (
			frappe.db.before_commit,
			frappe.db.after_commit,
			frappe.db.before_rollback,
			frappe.db.after_rollback,
		):
			callbacks.reset()
		del frappe.local.message_log[mensajes:]
		frappe.set_user(quien)


def soltar_reemplazo(ev):
	if ev.factura_reemplazo and frappe.db.exists(ev.reemplazo_tipo, ev.factura_reemplazo):
		frappe.db.set_value(
			ev.reemplazo_tipo, ev.factura_reemplazo, "dte_reemplaza_a", None, update_modified=False
		)


def descartar_evento(ev, causa):
	"""Descartada por una persona (causa None) o por el conector (DTE-INV-10)."""
	escribir(ev.name, estado=DESCARTADO, motivo_espera=None, situacion=ri.situacion(DESCARTADO))
	soltar_reemplazo(ev)
	bitacora.anotar(
		"Invalidación descartada",
		ev.empresa,
		ev.name,
		detalle={"causa": causa or "la descartó una persona"},
		usuario="Conector" if causa else None,
	)
	if causa:
		numero = frappe.db.get_value(DT, ev.dte_invalidado, "numero_control")
		datos.avisar(
			quien_pidio_y(ev, datos.administradores()),
			f"[DTE-INV-10] Invalidación {ev.name} descartada",
			ri.msg_inv_10(numero, causa),
			DT,
			ev.name,
		)


def _espera_del_reemplazo(ev):
	"""Motivo de espera, DESCARTAR con su causa, o (None, None) si el reemplazo ya tiene sello. Sigue al DTE de B, no a la
	factura: la corrección de un rechazo cancela B y la corrige con el mismo DTE."""
	if not ev.dte_reemplazo and ev.factura_reemplazo:
		dte_b = frappe.db.get_value(ev.reemplazo_tipo, ev.factura_reemplazo, "dte")
		if dte_b:
			escribir(ev.name, dte_reemplazo=dte_b)
			ev.dte_reemplazo = dte_b
	b = ev.dte_reemplazo and frappe.db.get_value(
		DT, ev.dte_reemplazo, ["estado", "contingencia", "corregir_hasta", "documento"], as_dict=True
	)
	if b and b.documento != ev.factura_reemplazo:  # la corrección de B es otra factura con el mismo DTE
		escribir(ev.name, factura_reemplazo=b.documento)
		frappe.db.set_value(
			ev.reemplazo_tipo,
			b.documento,
			"dte_reemplaza_a",
			frappe.db.get_value(DT, ev.dte_invalidado, "documento"),
			update_modified=False,
		)
	docstatus = (
		frappe.db.get_value(ev.reemplazo_tipo, ev.factura_reemplazo, "docstatus")
		if ev.factura_reemplazo
		else None
	)
	espera = ri.espera_del_reemplazo(
		{
			"docstatus": docstatus,
			"estado": b.estado if b else None,
			"en_lote": bool(b and b.contingencia),
			"corregir_hasta": b and b.corregir_hasta and get_datetime(b.corregir_hasta),
			"ahora": ahora_sv(),
		}
	)
	if espera == ri.DESCARTAR:
		return espera, ri.REEMPLAZO_SIN_CORRECCION if b else ri.REEMPLAZO_BORRADO
	return espera, None


def espera(ev, a):
	"""(motivo de espera o DESCARTAR, causa del descarte), o (None, None) si nada detiene el envío. En el orden de la
	tabla «En cola»; el ensayo de cancelación lo hace el trabajo de envío."""
	if a.estado == RECHAZADO:
		return ri.DESCARTAR, ri.RECHAZADO_EN_LOTE
	if a.estado == CONTINGENCIA:
		_esperar_contingencia(ev, a.contingencia)
		return ri.ESPERA_SELLO_DTE, None
	cont = contingencia.activa(a.empresa, a.ambiente)
	if cont:
		_esperar_contingencia(ev, cont)
		return ri.ESPERA_MH, None
	if a.transmitir_invalidacion_hasta and ahora_sv() > get_datetime(a.transmitir_invalidacion_hasta):
		return ri.DESCARTAR, ri.VENCIO
	if cint(ev.motivo_invalidacion) in ri.CON_REEMPLAZO:
		motivo, causa = _espera_del_reemplazo(ev)
		if motivo == ri.ESPERA_REEMPLAZO and _vencio(a):
			return ri.DESCARTAR, ri.VENCIO
		if motivo:
			return motivo, causa
	return None, None


def _vencio(a):
	return bool(a.invalidar_hasta) and ahora_sv() > get_datetime(a.invalidar_hasta)


def _esperar_contingencia(ev, cont):
	"""Las 24 horas desde el fin de la contingencia que la detuvo (NCT 9, cuadro 5): se anotan cuando tiene «Fin»."""
	if cont and cont != ev.contingencia_espera:
		escribir(ev.name, contingencia_espera=cont)
		ev.contingencia_espera = cont


def _plazo_de_contingencia(ev):
	if ev.contingencia_espera and not ev.transmitir_antes:
		fin = frappe.db.get_value(contingencia.CT, ev.contingencia_espera, "fin")
		if fin:
			ev.transmitir_antes = get_datetime(fin) + ri.PLAZO_CONTINGENCIA
			escribir(ev.name, transmitir_antes=ev.transmitir_antes)


def _poner_en_espera(ev, motivo):
	if ev.motivo_espera == motivo:
		return
	escribir(ev.name, motivo_espera=motivo, situacion=ri.situacion(PENDIENTE, motivo))
	bitacora.anotar(
		"Invalidación en espera", ev.empresa, ev.name, detalle={"motivo": motivo}, usuario="Conector"
	)


def encolar(codigo):
	"""Un trabajo por evento a la vez, en la cola short: no espera detrás de las representaciones gráficas ni de las
	copias (ESP-009, «Qué puede atrasar el envío»)."""
	frappe.enqueue(
		"erpnext_dte_sv.invalidacion_envio.transmitir",
		queue="short",
		job_id=f"dte-invalidacion-{codigo}",
		deduplicate=True,
		timeout=rc.TIEMPO_DEL_TRABAJO,
		codigo=codigo,
	)


def transmitir(codigo):
	"""El trabajo de envío del evento: espera en cola, ensayo de cancelación con quien la pidió, armado, firma, envío y
	respuesta. Uno a la vez por evento (RNF-007). Hace commit."""
	ev = leer_evento(codigo)
	if not ev or ev.estado not in (PENDIENTE, TRANSMITIENDO):
		return
	a = leer_dte(ev.dte_invalidado)
	motivo, causa = espera(ev, a)
	_plazo_de_contingencia(ev)
	if motivo == ri.DESCARTAR and ev.estado == PENDIENTE:
		descartar_evento(ev, causa)
		frappe.db.commit()
		return
	if motivo in (ri.ESPERA_MH, ri.ESPERA_SELLO_DTE) or (motivo and ev.estado == PENDIENTE):
		if ev.estado == PENDIENTE:
			_poner_en_espera(ev, motivo)
		frappe.db.commit()
		return
	frappe.db.commit()
	if ev.estado == TRANSMITIENDO:
		_enviar(codigo, frappe.db.get_value(DT, codigo, "envios"))
		return
	mensaje = _ensayo_al_enviar(ev)
	if mensaje:
		_no_deja_cancelar(ev, a, mensaje)
		frappe.db.commit()
		return
	if _firmar(codigo):
		_enviar(codigo, frappe.db.get_value(DT, codigo, "envios"))


def _ensayo_al_enviar(ev):
	"""Tercer ensayo, con el usuario que pidió la invalidación (D5): algo pudo cambiar en ERPNext mientras esperaba."""
	return ensayar_cancelacion(ev.dte_invalidado, ev.validado_por)


def _no_deja_cancelar(ev, a, mensaje):
	_poner_en_espera(ev, ri.ESPERA_CANCELAR)
	datos.avisar(
		quien_pidio_y(ev, datos.administradores() + datos.contadores()),
		f"[DTE-INV-07] Invalidación de {a.documento} detenida",
		ri.msg_inv_07(a.documento, frappe.utils.escape_html(mensaje)),
		DT,
		ev.name,
	)
	if _vencio(a):
		descartar_evento(ev, ri.VENCIO)


def _version(codigo):
	"""La siguiente versión firmada: 1 la primera, 2 la primera corrección…"""
	n = 1
	while conservacion.existe(codigo, ri.jws(codigo, n)):
		n += 1
	return n


def _jws_actual(codigo):
	return ri.jws(codigo, _version(codigo) - 1)


def _solicitud(ev):
	return {
		"tipo": cint(ev.motivo_invalidacion),
		"descripcion": ev.descripcion_invalidacion,
		"reemplazo": ev.dte_reemplazo,
		"realiza": (
			ev.realiza_nombre,
			_codigo_documento(ev.realiza_tipo),
			rc.numero_responsable(ev.realiza_numero),
		),
		"solicita": (
			ev.solicita_nombre,
			_codigo_documento(ev.solicita_tipo),
			rc.numero_responsable(ev.solicita_numero),
		),
	}


def _codigo_documento(tipo):
	return frappe.db.get_value("Tipo de documento de identificacion MH", tipo, "codigo") or tipo


def _firmar(codigo):
	"""Arma el evento desde el documento firmado vigente del DTE, lo valida, lo firma y lo deja en Transmitiendo con
	«Envíos» + 1 antes de enviarlo (RNF-031). Devuelve False si algo lo detiene. Hace commit."""
	ev = leer_evento(codigo, bloquear=True)
	if ev.estado != PENDIENTE:
		frappe.db.commit()
		return False
	a = leer_dte(ev.dte_invalidado)
	momento = get_datetime(f"{getdate(ev.fecha_emision)} {ev.hora_emision}")
	documento = ri.evento(codigo, momento, firmado_vigente(a.name), a.sello, _solicitud(ev))
	problemas = ri.problemas(documento)
	try:
		if problemas:
			datos.fallar(ri.msg_json_01(problemas), fe.JSON_01)
		firmado = conexion.firmar(ev.empresa, fe.compacto(documento), ev.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		texto = frappe.utils.strip_html(str(e))
		escribir(codigo, situacion=f"Invalidación en espera: {texto}"[:500], motivo_espera=None)
		frappe.log_error(f"Invalidación {codigo} sin firmar", texto, DT, codigo)
		frappe.db.commit()
		return False
	archivo = ri.jws(codigo, _version(codigo))
	h = conservacion.guardar(codigo, archivo, firmado.encode())
	envios = cint(ev.envios) + 1
	escribir(
		codigo,
		estado=TRANSMITIENDO,
		envios=envios,
		ultimo_envio=now_datetime(),
		motivo_espera=None,
		situacion=ri.situacion(TRANSMITIENDO),
	)
	bitacora.anotar(
		"Envío de invalidación",
		ev.empresa,
		codigo,
		detalle={"envio": envios, "archivos": {archivo: h}},
		usuario=ev.validado_por,
	)
	frappe.db.commit()
	return True


def _enviar(codigo, envios):
	"""Envía el mismo archivo firmado; sin respuesta, hasta dos reenvíos seguidos con pausa de 10 s. Nunca consulta,
	nunca inicia una contingencia, nunca cambia el código ni la fecha. Hace commit."""
	ev = leer_evento(codigo)
	firmado = conservacion.leer(codigo, _jws_actual(codigo)).decode()
	for intento in range(ri.REENVIOS + 1):
		if intento:
			time.sleep(rc.PAUSA)
			envios = cint(envios) + 1
			escribir(codigo, envios=envios, ultimo_envio=now_datetime())
			bitacora.anotar(
				"Envío de invalidación",
				ev.empresa,
				codigo,
				detalle={"envio": envios, "reenvio": True},
				usuario="Conector",
			)
			frappe.db.commit()
		http, r, token = conexion.llamar_mh(
			ev.empresa, ev.ambiente, ri.RUTA, ri.cuerpo(AMBIENTES[ev.ambiente], cint(envios), firmado)
		)
		salida = ri.clasificar(http, r, token, bool(ev.sin_respuesta_desde))
		if salida != ri.SIN_RESPUESTA:
			break
		if not ev.sin_respuesta_desde:
			ev.sin_respuesta_desde = now_datetime()
		escribir(codigo, sin_respuesta_desde=ev.sin_respuesta_desde, situacion=ri.situacion(TRANSMITIENDO))
		bitacora.anotar(
			"Respuesta a la invalidación",
			ev.empresa,
			codigo,
			"Error",
			{"http": http, "salida": salida},
			"Conector",
		)
		frappe.db.commit()
	else:
		return
	_guardar_respuesta(ev, salida, r, http)


def _guardar_respuesta(ev, salida, r, http):
	"""Hace commit."""
	if salida == ri.TOKEN:
		escribir(
			ev.name,
			situacion="Invalidación sin enviar: el MH no aceptó las credenciales. Saldrá cuando se corrijan.",
		)
		bitacora.anotar(
			"Respuesta a la invalidación",
			ev.empresa,
			ev.name,
			"Error",
			{"http": http, "salida": salida},
			"Conector",
		)
		frappe.db.commit()
		return
	archivo = f"{ev.name}-respuesta.json"
	h = conservacion.guardar_conservando_el_anterior(
		ev.name, archivo, json.dumps(r, ensure_ascii=False).encode(), "respuesta"
	)
	bitacora.anotar(
		"Respuesta a la invalidación",
		ev.empresa,
		ev.name,
		"Correcto" if salida in (ri.PROCESADO, ri.YA_LO_TENIA) else "Error",
		{
			"estado": r.get("estado"),
			"codigoMsg": r.get("codigoMsg"),
			"descripcionMsg": r.get("descripcionMsg"),
			"sello": r.get("selloRecibido"),
			"salida": salida,
			"archivos": {archivo: h},
		},
		"Conector",
	)
	{
		ri.PROCESADO: _sellado,
		ri.YA_LO_TENIA: _sellado,
		ri.YA_INVALIDADO: _invalidado_fuera,
		ri.RECHAZADO: _rechazado,
	}[salida](ev, r)


def _comunes(r):
	return {
		"codigo_msg": r.get("codigoMsg"),
		"descripcion_msg": r.get("descripcionMsg"),
		"clasifica_msg": r.get("clasificaMsg"),
		"fecha_procesamiento": resp.fecha_procesamiento(r.get("fhProcesamiento")),
	}


def _sellado(ev, r):
	"""El evento queda Procesado (con sello, o confirmado sin él por un 004 después de un envío sin respuesta); el DTE pasa
	a Invalidado y se cancela la factura (D2). La representación gráfica y la entrega van en otro trabajo. Hace commit."""
	sello = r.get("selloRecibido") if str(r.get("estado")).upper() == "PROCESADO" else None
	firmado = conservacion.leer(ev.name, _jws_actual(ev.name)).decode()
	contenido = json.dumps(
		ri.archivo(json.loads(conservacion.contenido_firmado(firmado)), firmado, sello),
		ensure_ascii=False,
		separators=(",", ":"),
	).encode()
	h = conservacion.guardar(ev.name, f"{ev.name}.json", contenido)
	ahora = ahora_sv()
	escribir(
		ev.name,
		estado=PROCESADO,
		sello=sello,
		corregir_hasta=None,
		motivo_espera=None,
		situacion=ri.situacion(PROCESADO, fecha=ahora) if sello else ri.SIN_SELLO,
		**_comunes(r),
	)
	if not sello:
		observaciones(ev.name, [(ri.SIN_SELLO, None, None)])
	escribir(
		ev.dte_invalidado,
		estado=INVALIDADO,
		invalidado_por=ev.name,
		situacion=f"DTE invalidado el {ahora:%d/%m/%Y} (evento {ev.name[:8]}…).",
	)
	bitacora.anotar(
		"DTE invalidado",
		ev.empresa,
		ev.dte_invalidado,
		detalle={"evento": ev.name, "archivos": {f"{ev.name}.json": h}},
		usuario="Conector",
	)
	frappe.db.commit()
	cancelar_factura(ev.name)
	encolar_entrega(ev.name)


def cancelar_factura(codigo):
	"""ERPNext cancela la factura del DTE invalidado con los permisos de quien pidió la invalidación (D5). Si no deja,
	la factura queda validada con el DTE Invalidado y sale DTE-INV-07. Hace commit."""
	ev = leer_evento(codigo)
	a = leer_dte(ev.dte_invalidado)
	if frappe.db.get_value(a.documento_tipo, a.documento, "docstatus") != 1:
		return
	quien = frappe.session.user
	try:
		frappe.set_user(ev.validado_por)
		factura = frappe.get_doc(a.documento_tipo, a.documento)
		cobrado = factura.get("grand_total", 0) - factura.get("outstanding_amount", 0)
		factura.cancel()
		bitacora.anotar(
			"Factura cancelada por invalidación",
			a.empresa,
			a.name,
			detalle={"factura": [a.documento_tipo, a.documento], "evento": codigo},
		)
		frappe.db.commit()
	except Exception as e:  # el mensaje de ERPNext va en el aviso; la factura queda para cancelarla a mano
		frappe.db.rollback()
		escribir(a.name, factura_sin_cancelar=1)
		datos.avisar(
			quien_pidio_y(ev, datos.administradores() + datos.contadores()),
			f"[DTE-INV-07] Factura {a.documento} sin cancelar",
			ri.msg_inv_07(
				a.documento, frappe.utils.escape_html(frappe.utils.strip_html(str(e))), despues_del_sello=True
			),
			DT,
			a.name,
		)
		frappe.db.commit()
		return
	finally:
		frappe.set_user(quien)
	if cobrado > 0 and ev.factura_reemplazo:
		datos.avisar(
			quien_pidio_y(ev, datos.administradores() + datos.contadores()),
			f"Pago de {a.documento} sin asignar",
			ri.pago_sin_asignar(a.documento, ev.factura_reemplazo, cobrado),
			DT,
			a.name,
		)
		frappe.db.commit()


def _rechazado(ev, r):
	"""El DTE sigue Procesado y válido (MF VII): se corrige con el mismo código o se descarta. Hace commit."""
	filas = resp.observaciones(r, validacion.etiqueta)
	observaciones(ev.name, filas)
	motivo = "; ".join(f"{t} {e or ''}".strip() for t, _, e in filas) or "sin motivo"
	escribir(
		ev.name, estado=RECHAZADO, situacion=f"El MH rechazó la invalidación: {motivo}"[:500], **_comunes(r)
	)
	a = leer_dte(ev.dte_invalidado)
	documento = firmado_vigente(a.name)
	medicamentos = (
		str(r.get("codigoMsg")) == ri.CODIGO_FUERA_DE_PLAZO
		and documento["emisor"].get("codActividad") in ri.MEDICAMENTOS
		and getdate(ev.fecha_emision) > getdate(a.fecha_evento_hasta)
	)
	hasta = get_datetime(a.transmitir_invalidacion_hasta) if a.transmitir_invalidacion_hasta else ahora_sv()
	datos.avisar(
		quien_pidio_y(ev, datos.administradores_y_tecnicos()),
		f"[DTE-INV-04] Invalidación {ev.name} rechazada",
		ri.msg_inv_04(a.numero_control, frappe.utils.escape_html(motivo), hasta, medicamentos=medicamentos),
		DT,
		ev.name,
	)
	frappe.db.commit()


def _invalidado_fuera(ev, r):
	"""015 en el primer envío: otro evento, que el conector no envió, ya invalidó el DTE (DTE-INV-08). Hace commit."""
	escribir(
		ev.name,
		estado=DESCARTADO,
		situacion="Descartada: el DTE ya estaba invalidado por otro evento.",
		**_comunes(r),
	)
	escribir(
		ev.dte_invalidado,
		estado=INVALIDADO,
		invalidado_fuera=1,
		factura_sin_cancelar=1,
		situacion="DTE invalidado fuera del conector.",
	)
	bitacora.anotar(
		"DTE invalidado fuera del conector",
		ev.empresa,
		ev.dte_invalidado,
		detalle={"evento_del_conector": ev.name},
		usuario="Conector",
	)
	numero = frappe.db.get_value(DT, ev.dte_invalidado, "numero_control")
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[DTE-INV-08] DTE {numero} invalidado fuera del conector",
		ri.msg_inv_08(numero),
		DT,
		ev.dte_invalidado,
	)
	frappe.db.commit()


def revisar():
	"""Cada 5 minutos y después de cada sello o fin de contingencia: encola cada invalidación que espera o que quedó sin
	respuesta, y manda los avisos de plazo. Hace commit."""
	ahora = ahora_sv()
	for ev in frappe.get_all(
		DT,
		filters={"clase": INVALIDACION, "estado": ["in", (PENDIENTE, TRANSMITIENDO)]},
		fields=CAMPOS_EVENTO,
	):
		try:
			_avisos_de_plazo(ev, leer_dte(ev.dte_invalidado), ahora)
			frappe.db.commit()
			reenviar = ev.estado == PENDIENTE or (
				ev.ultimo_envio and now_datetime() - get_datetime(ev.ultimo_envio) >= ri.REENVIAR_DESPUES
			)
			if reenviar:
				encolar(ev.name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(
				f"Revisión de la invalidación {ev.name}", reference_doctype=DT, reference_name=ev.name
			)


def _avisos_de_plazo(ev, a, ahora):
	"""DTE-INV-05, 06, 09 y 11, y DTE-INV-07 otra vez 6 horas antes de «Invalidar hasta»; una vez por causa."""
	numero = a.numero_control
	pidio_y_admins = quien_pidio_y(ev, datos.administradores())
	transmitir = a.transmitir_invalidacion_hasta and get_datetime(a.transmitir_invalidacion_hasta)
	invalidar = a.invalidar_hasta and get_datetime(a.invalidar_hasta)
	avisos = []
	if rc.toca_aviso(transmitir, ahora):
		avisos.append(
			(
				"DTE-INV-05",
				ri.msg_inv_05(numero, transmitir),
				quien_pidio_y(ev, datos.administradores_y_tecnicos()),
			)
		)
	antes = ev.transmitir_antes and get_datetime(ev.transmitir_antes)
	if antes and ev.estado == PENDIENTE and (rc.toca_aviso(antes, ahora) or ahora > antes):
		avisos.append(("DTE-INV-06", ri.msg_inv_06(numero, antes, vencido=ahora > antes), pidio_y_admins))
	sin_respuesta = ev.sin_respuesta_desde and get_datetime(ev.sin_respuesta_desde)
	if (
		ev.estado == TRANSMITIENDO
		and sin_respuesta
		and now_datetime() - sin_respuesta >= ri.AVISO_SIN_RESPUESTA
	):
		avisos.append(("DTE-INV-09", ri.msg_inv_09(numero), pidio_y_admins))
	if ev.motivo_espera == ri.ESPERA_REEMPLAZO and rc.toca_aviso(invalidar, ahora):
		avisos.append(
			("DTE-INV-11", ri.msg_inv_11(ev.factura_reemplazo, a.documento, invalidar), pidio_y_admins)
		)
	for codigo, texto, usuarios in avisos:
		datos.avisar(usuarios, f"[{codigo}] Invalidación {ev.name}", texto, DT, ev.name)
