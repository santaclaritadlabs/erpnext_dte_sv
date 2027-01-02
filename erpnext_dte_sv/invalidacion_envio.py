"""El envío de una invalidación (ESP-009): la espera en cola, el trabajo que firma y envía el
evento, la respuesta del MH, la cancelación de la factura y la revisión periódica. Las decisiones están en
reglas/invalidacion.py; aquí se lee, se llama a la regla y se guarda."""

import json
import time

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	archivos,
	bitacora,
	conexion,
	contingencia,
	datos,
	lectura,
	reemplazo,
	turnos,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.invalidacion_base import (
	como,
	de_la_nueva,
	ensayar_cancelacion,
	es_correccion,
	leer_dte,
	leer_evento,
	otros_vigentes,
	quien_pidio_y,
)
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
	del_tipo,
	encolar_entrega,
	escribir,
	observaciones,
	poner_principal,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import correccion, validacion
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, RETORNO, en_corto
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible


def _reemplazo_en_uso(ev):
	"""Si la invalidación del otro DTE del documento usa la misma factura de reemplazo."""
	return frappe.db.exists(
		DT,
		{
			"clase": INVALIDACION,
			"factura_reemplazo": ev.factura_reemplazo or "",
			"name": ["!=", ev.name],
			"estado": ["!=", DESCARTADO],
		},
	)


def soltar_reemplazo(ev):
	"""Quita «Reemplaza a» de la factura de reemplazo, salvo que la use la invalidación del otro DTE del documento o que el reemplazo
	salga del mismo documento, que no la lleva."""
	if es_correccion(ev, leer_dte(ev.dte_invalidado)) or _reemplazo_en_uso(ev):
		return
	if ev.factura_reemplazo and frappe.db.exists(ev.reemplazo_tipo, ev.factura_reemplazo):
		frappe.db.set_value(
			ev.reemplazo_tipo, ev.factura_reemplazo, "dte_reemplaza_a", None, update_modified=False
		)


def borradores_de_reemplazo(ev, bloquear=False):
	"""Los borradores que se borran si ev se descarta: el de la factura de reemplazo, el de su corrección o la copia de la
	liquidación. Ninguno si los usa la invalidación del otro DTE del documento, o si el DTE ya quedó invalidado por otro
	camino: entonces el borrador es el único documento de la operación."""
	a = leer_dte(ev.dte_invalidado)
	lleva_borrador = ev.factura_reemplazo or ri.lleva_copia(a.tipo_dte, cint(ev.motivo_invalidacion))
	if not lleva_borrador or es_correccion(ev, a) or a.estado == INVALIDADO or _reemplazo_en_uso(ev):
		return []
	return frappe.db.get_values(
		a.documento_tipo,
		{"dte_reemplaza_a": a.documento, "docstatus": 0},
		"name",
		for_update=bloquear,
		pluck=True,
	)


def _borrar_borradores(ev):
	"""Borra los borradores de reemplazo sin pedir permiso de borrar, porque los creó el conector. Devuelve los textos para
	el aviso. El que ERPNext no deja borrar queda como una factura normal."""
	textos, doctype = [], frappe.db.get_value(DT, ev.dte_invalidado, "documento_tipo")
	for borrador in borradores_de_reemplazo(ev, bloquear=True):
		frappe.db.savepoint("borrador_de_reemplazo")
		try:
			frappe.delete_doc(doctype, borrador, ignore_permissions=True)
			textos.append(ri.msg_borrador_borrado(borrador))
		except frappe.ValidationError as e:
			frappe.db.rollback(save_point="borrador_de_reemplazo")
			frappe.clear_last_message()  # va en el aviso
			frappe.db.set_value(doctype, borrador, "dte_reemplaza_a", None, update_modified=False)
			textos.append(ri.msg_borrador_sin_borrar(borrador, frappe.utils.strip_html(str(e))))
	return textos


def _olvidar_reemplazo_borrado(ev):
	"""ERPNext puede dar a otra factura el número de un borrador borrado: ninguna invalidación lo sigue nombrando."""
	if ev.factura_reemplazo and not frappe.db.exists(ev.reemplazo_tipo, ev.factura_reemplazo):
		nombran = {"clase": INVALIDACION, "reemplazo_tipo": ev.reemplazo_tipo}
		nombran["factura_reemplazo"] = ev.factura_reemplazo
		for evento in frappe.get_all(DT, filters=nombran, pluck="name"):
			escribir(evento, factura_reemplazo=None)


def descartar_evento(ev, causa):
	"""Descartada por una persona (causa None) o por el conector (DTE-INV-10). El borrador de su reemplazo se borra."""
	escribir(ev.name, estado=DESCARTADO, motivo_espera=None, situacion=ri.situacion(DESCARTADO))
	borrados = _borrar_borradores(ev)
	soltar_reemplazo(ev)
	_olvidar_reemplazo_borrado(ev)
	bitacora.anotar(
		"Invalidación descartada",
		ev.empresa,
		ev.name,
		detalle={
			"causa": causa or "la descartó una persona",
			"reemplazo": ev.factura_reemplazo,
			"borrador": borrados,
		},
		usuario="Conector" if causa else None,
	)
	a = leer_dte(ev.dte_invalidado)
	que_hacer = _que_hacer(ev, a)
	if causa:
		datos.avisar(
			quien_pidio_y(ev, datos.administradores()),
			f"[DTE-INV-10] Invalidación {ev.name} descartada",
			ri.msg_inv_10(a.referencia, causa, " ".join([*borrados, que_hacer])),
			DT,
			ev.name,
		)
	else:
		datos.aviso(" ".join([*borrados, *([que_hacer] if que_hacer != ri.PIDE_OTRA else [])]))


def _que_hacer(ev, a):
	if es_correccion(ev, a):
		nueva = de_la_nueva(ev.dte_reemplazo)
		numero = frappe.db.get_value(DT, ev.dte_reemplazo, "numero_control")
		if correccion.no_saldra(*nueva):
			escribir(ev.dte_reemplazo, estado=DESCARTADO, situacion=correccion.NUEVA_DESCARTADA)
		return correccion.que_hacer_si_se_descarta(
			a.documento,
			a.referencia,
			numero or ev.dte_reemplazo,
			dos_notas=not correccion.se_descarta(*nueva),
		)
	b = (
		frappe.db.get_value(
			ev.reemplazo_tipo, ev.factura_reemplazo, ["name", "docstatus", "dte"], as_dict=True
		)
		if ev.factura_reemplazo
		else None
	)
	if not b:
		return ri.PIDE_OTRA
	original = frappe.get_doc(a.documento_tipo, a.documento)
	return ri.que_hacer_si_se_descarta(
		{
			"factura": original.name,
			"estado": a.estado,
			"reemplazo": b.name,
			"reemplazo_validado": b.docstatus == 1,
			"estado_reemplazo": b.dte and frappe.db.get_value(DT, b.dte, "estado"),
			"en_cierre": bool(
				turnos.cierre_de(ev.reemplazo_tipo, b.name)
				and not turnos.en_cierre(a.documento_tipo, a.documento)
			),
			"caja_abierta": bool(turnos.es_de_caja(original) and turnos.del_documento(original)),
			"vencida": _vencio(a),
		}
	)


CAMPOS_DEL_REEMPLAZO = ["estado", "contingencia", "corregir_hasta", "documento", "espera_a"]


def _dte_de_reemplazo(ev):
	return ev.dte_reemplazo and frappe.db.get_value(DT, ev.dte_reemplazo, CAMPOS_DEL_REEMPLAZO, as_dict=True)


def _seguir_a(ev, dte_b):
	if dte_b:
		escribir(ev.name, dte_reemplazo=dte_b)
		ev.dte_reemplazo = dte_b


def _espera_del_reemplazo(ev):
	"""Motivo de espera, DESCARTAR con su causa, o (None, None) si el reemplazo ya tiene sello. Sigue al DTE de B, no a la
	factura: la corrección de un rechazo cancela B y la corrige con el mismo DTE."""
	tipo = frappe.db.get_value(DT, ev.dte_invalidado, "tipo_dte")
	if not ev.dte_reemplazo and ev.factura_reemplazo:
		_seguir_a(ev, del_tipo(ev.reemplazo_tipo, ev.factura_reemplazo, tipo))
	b = _dte_de_reemplazo(ev)
	if b and b.espera_a and b.estado == DESCARTADO:
		# El segundo DTE de una compra que se corrige se descarta con ella: se sigue al primero, que conserva su código.
		b = frappe.db.get_value(DT, b.espera_a, CAMPOS_DEL_REEMPLAZO, as_dict=True)
		if b.documento != ev.factura_reemplazo:
			_seguir_a(ev, del_tipo(ev.reemplazo_tipo, b.documento, tipo))
			b = _dte_de_reemplazo(ev)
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
	if espera == ri.DESCARTAR and b and b.estado == DESCARTADO:
		return espera, ri.REEMPLAZO_DESCARTADO
	if espera == ri.DESCARTAR and not b and docstatus == 1:
		return espera, ri.REEMPLAZO_SIN_ESE_DTE
	if espera == ri.DESCARTAR:
		return espera, ri.REEMPLAZO_SIN_CORRECCION if b else ri.REEMPLAZO_BORRADO
	return espera, None


def espera(ev, a):
	"""(motivo de espera o DESCARTAR, causa del descarte), o (None, None) si nada detiene el envío. En el orden de la
	tabla «En cola»; el ensayo de cancelación lo hace el trabajo de envío."""
	if a.estado == INVALIDADO:
		return ri.DESCARTAR, ri.YA_INVALIDADO_POR_OTRA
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
	if ri.lleva_reemplazo(a.tipo_dte, cint(ev.motivo_invalidacion)):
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
	escribir(
		ev.name,
		motivo_espera=motivo,
		situacion=ri.situacion(PENDIENTE, motivo, reemplazo=ev.factura_reemplazo),
	)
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
	que_hacer = ri.que_hacer(ev.estado, motivo, en_plazo=not transmision_vencida(a))
	if que_hacer == ri.DESCARTAR:
		descartar_evento(ev, causa)
	elif que_hacer == ri.ESPERAR and ev.estado == PENDIENTE:
		_poner_en_espera(ev, motivo)
	frappe.db.commit()
	if que_hacer == ri.REENVIAR:  # sigue Transmitiendo: el envío anterior quedó sin respuesta registrada
		_enviar(codigo, cint(frappe.db.get_value(DT, codigo, "envios")) + 1, reenvio=True)
	if que_hacer != ri.ENVIAR:
		return
	mensaje = None if es_correccion(ev, a) else _ensayo_al_enviar(ev)
	if mensaje:
		_no_deja_cancelar(ev, a, mensaje)
		frappe.db.commit()
		return
	if _pedir_token(ev) and _firmar(codigo):
		_enviar(codigo, frappe.db.get_value(DT, codigo, "envios"))


def transmision_vencida(a):
	return bool(a.transmitir_invalidacion_hasta) and ahora_sv() > get_datetime(
		a.transmitir_invalidacion_hasta
	)


def _pedir_token(ev):
	"""El token antes de firmar (ESP-009, «El envío»): sin él, el evento sigue Pendiente y no cuenta como enviado.
	Hace commit."""
	try:
		conexion.obtener_token(ev.empresa, ev.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		_sin_enviar(ev, e)
		return False
	return True


def _sin_enviar(ev, e):
	"""El evento sigue Pendiente con la causa a la vista; la revisión periódica lo intenta de nuevo. Una causa que no
	se arregla sola (esquema, certificado, credenciales) se avisa una vez al día. Hace commit."""
	texto = frappe.utils.strip_html(str(e))
	escribir(ev.name, situacion=f"Invalidación en espera: {texto}"[:500], motivo_espera=None)
	if not isinstance(e, conexion.SinRespuestaMH):
		datos.avisar(
			quien_pidio_y(ev, datos.administradores_y_tecnicos()),
			f"Invalidación {ev.name} sin enviar",
			frappe.utils.escape_html(texto),
			DT,
			ev.name,
		)
	frappe.db.commit()


def _ensayo_al_enviar(ev):
	"""Tercer ensayo, con el usuario que pidió la invalidación (D5): algo pudo cambiar en ERPNext mientras esperaba."""
	return ensayar_cancelacion(ev.dte_invalidado, ev.validado_por)


def _no_deja_cancelar(ev, a, mensaje):
	_poner_en_espera(ev, ri.ESPERA_CANCELAR)
	datos.avisar(
		quien_pidio_y(ev, datos.administradores() + datos.contadores()),
		f"[DTE-INV-07] Invalidación de {a.documento} detenida",
		ri.msg_inv_07(a.documento, frappe.utils.escape_html(mensaje), a.documento_tipo),
		DT,
		ev.name,
	)
	if _vencio(a):
		descartar_evento(ev, ri.VENCIO)


def _version(codigo):
	"""La siguiente versión firmada: 1 la primera, 2 la primera corrección…"""
	n = 1
	while archivos.existe(codigo, rei.jws(codigo, n)):
		n += 1
	return n


def _jws_actual(codigo):
	return rei.jws(codigo, _version(codigo) - 1)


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


def _documento_firmado(a):
	"""El JSON firmado vigente del DTE que se invalida. El emisor de un retorno no lleva teléfono ni correo, que el evento de
	invalidación pide: van los de su factura original."""
	documento = lectura.firmado_vigente(a.name)
	if a.tipo_dte == RETORNO:
		original = lectura.firmado_vigente(documento["documentoRelacionado"][0]["codigoGeneracion"])
		documento["emisor"] = original["emisor"] | documento["emisor"]
	return documento


def _firmar(codigo):
	"""Arma el evento desde el documento firmado vigente del DTE, lo valida, lo firma y lo deja en Transmitiendo con
	«Envíos» + 1 antes de enviarlo (RNF-031). Devuelve False si algo lo detiene. Hace commit."""
	ev = leer_evento(codigo, bloquear=True)
	if ev.estado != PENDIENTE:
		frappe.db.commit()
		return False
	a = leer_dte(ev.dte_invalidado)
	momento = get_datetime(f"{getdate(ev.fecha_emision)} {ev.hora_emision}")
	documento = rei.evento(codigo, momento, _documento_firmado(a), a.sello, _solicitud(ev))
	problemas = rei.problemas(documento)
	try:
		if problemas:
			datos.fallar(ri.msg_json_01(problemas), rd.JSON_01)
		firmado = conexion.firmar(ev.empresa, rd.compacto(documento), ev.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		_sin_enviar(ev, e)
		return False
	archivo = rei.jws(codigo, _version(codigo))
	h = archivos.guardar(codigo, archivo, firmado.encode())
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


def _enviar(codigo, envios, *, reenvio=False):
	"""Envía el mismo archivo firmado; sin respuesta, hasta dos reenvíos seguidos con pausa de 10 s. Nunca consulta,
	nunca inicia una contingencia, nunca cambia el código ni la fecha. reenvio: el evento ya estaba Transmitiendo, así
	que un envío anterior quedó sin respuesta registrada (aunque el trabajo muriera antes de anotarlo). Hace commit."""
	ev = leer_evento(codigo)
	firmado = archivos.leer(codigo, _jws_actual(codigo)).decode()
	for intento in range(ri.REENVIOS + 1):
		if intento or reenvio:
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
			ev.empresa, ev.ambiente, rei.RUTA, rei.cuerpo(AMBIENTES[ev.ambiente], cint(envios), firmado)
		)
		salida = rei.clasificar(
			[codigo, ev.dte_invalidado],
			(http, r, token),
			hubo_sin_respuesta=reenvio or bool(ev.sin_respuesta_desde),
		)
		if salida != rei.SIN_RESPUESTA:
			break
		if not ev.sin_respuesta_desde:
			ev.sin_respuesta_desde = now_datetime()
		escribir(codigo, sin_respuesta_desde=ev.sin_respuesta_desde, situacion=ri.situacion(TRANSMITIENDO))
		_anotar_fallo(ev, http, salida)
		frappe.db.commit()
	else:
		return
	_guardar_respuesta(ev, salida, r, http)


def _anotar_fallo(ev, http, salida):
	bitacora.anotar(
		"Respuesta a la invalidación",
		ev.empresa,
		ev.name,
		"Error",
		{"http": http, "salida": salida},
		"Conector",
	)


def _guardar_respuesta(ev, salida, r, http):
	"""Hace commit."""
	if salida == rei.TOKEN:
		escribir(
			ev.name,
			situacion="Invalidación sin enviar: el MH no aceptó las credenciales. Saldrá cuando se corrijan.",
		)
		_anotar_fallo(ev, http, salida)
		frappe.db.commit()
		return
	archivo = f"{ev.name}-respuesta.json"
	h = archivos.guardar_conservando_el_anterior(
		ev.name, archivo, json.dumps(r, ensure_ascii=False).encode(), "respuesta"
	)
	bitacora.anotar(
		"Respuesta a la invalidación",
		ev.empresa,
		ev.name,
		"Correcto" if salida in (rei.PROCESADO, rei.YA_LO_TENIA) else "Error",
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
		rei.PROCESADO: _sellado,
		rei.YA_LO_TENIA: _ya_lo_tenia,
		rei.YA_INVALIDADO: _invalidado_fuera,
		rei.RECHAZADO: _rechazado,
	}[salida](ev, r)


def _comunes(r):
	return {
		"codigo_msg": r.get("codigoMsg"),
		"descripcion_msg": r.get("descripcionMsg"),
		"clasifica_msg": r.get("clasificaMsg"),
		"fecha_procesamiento": resp.fecha_procesamiento(r.get("fhProcesamiento")),
	}


def _ya_lo_tenia(ev, r):
	_sellado(ev, r, con_sello=False)


def _sellado(ev, r, *, con_sello=True):
	"""El evento queda Procesado (con sello, o confirmado sin él por un 004 después de un envío sin respuesta); el DTE pasa
	a Invalidado y se cancela la factura (D2). La representación gráfica y la entrega van en otro trabajo. Hace commit."""
	sello = r.get("selloRecibido") if con_sello else None
	firmado = archivos.leer(ev.name, _jws_actual(ev.name)).decode()
	contenido = json.dumps(
		rei.archivo(json.loads(archivos.contenido_firmado(firmado)), firmado, sello),
		ensure_ascii=False,
		separators=(",", ":"),
	).encode()
	h = archivos.guardar(ev.name, f"{ev.name}.json", contenido)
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
	pasar_al_reemplazo(ev)
	frappe.db.commit()
	cancelar_factura(ev.name)
	encolar_entrega(ev.name)


def pasar_al_reemplazo(ev):
	"""La entrega corregida queda con la nota nueva como la suya. Devuelve si era una corrección."""
	a = leer_dte(ev.dte_invalidado)
	if not es_correccion(ev, a):
		return False
	poner_principal(a.documento_tipo, a.documento, ev.dte_reemplazo)
	return True


def cancelar_factura(codigo):
	"""ERPNext cancela la factura del DTE invalidado con los permisos de quien pidió la invalidación (D5). Si no deja,
	la factura queda validada con el DTE Invalidado y sale DTE-INV-07. Con otro DTE vigente no se cancela: lo hará la
	invalidación de ese. Hace commit."""
	ev = leer_evento(codigo)
	cancelar_la_del_dte(leer_dte(ev.dte_invalidado), ev)


def cancelar_la_del_dte(a, ev):
	"""a: el DTE invalidado. ev: validado_por, factura_reemplazo y name, el código del evento o None si lo invalidaron fuera del conector.
	Hace commit."""
	if frappe.db.get_value(a.documento_tipo, a.documento, "docstatus") != 1 or otros_vigentes(a.name, a):
		return
	try:
		with como(ev.validado_por):
			factura = frappe.get_doc(a.documento_tipo, a.documento)
			cobrado = ri.cobrado(
				factura.get("rounded_total") or factura.get("grand_total") or 0,
				factura.get("outstanding_amount") or 0,
				con_pago_propio=bool(factura.get("is_pos") or factura.get("is_paid")),
			)
			reemplazo.cancelar(factura)
		bitacora.anotar(
			"Factura cancelada por invalidación",
			a.empresa,
			a.name,
			detalle={"factura": [a.documento_tipo, a.documento], "evento": ev.name},
		)
		frappe.db.commit()
	except Exception as e:  # el mensaje de ERPNext va en el aviso; la factura queda para cancelarla a mano
		frappe.db.rollback()
		escribir(a.name, factura_sin_cancelar=1)
		datos.avisar(
			quien_pidio_y(ev, datos.administradores() + datos.contadores()),
			f"[DTE-INV-07] {en_corto(a.documento_tipo).capitalize()} {a.documento} sin cancelar",
			ri.msg_inv_07(
				a.documento,
				frappe.utils.escape_html(frappe.utils.strip_html(str(e))),
				a.documento_tipo,
				despues_del_sello=True,
			),
			DT,
			a.name,
		)
		frappe.db.commit()
		return
	if cobrado and ev.factura_reemplazo:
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
	filas = resp.observaciones(r, validacion.etiqueta, resp.EXPLICACIONES_DE_INVALIDACION)
	observaciones(ev.name, filas)
	motivo = "; ".join(f"{t} {e or ''}".strip() for t, _, e in filas) or "sin motivo"
	escribir(
		ev.name, estado=RECHAZADO, situacion=f"El MH rechazó la invalidación: {motivo}"[:500], **_comunes(r)
	)
	a = leer_dte(ev.dte_invalidado)
	documento = lectura.firmado_vigente(a.name)
	medicamentos = rei.rechazo_de_medicamentos(
		r.get("codigoMsg"),
		documento["emisor"].get("codActividad"),
		getdate(ev.fecha_emision),
		getdate(a.fecha_evento_hasta),
	)
	hasta = get_datetime(a.transmitir_invalidacion_hasta) if a.transmitir_invalidacion_hasta else ahora_sv()
	datos.avisar(
		quien_pidio_y(ev, datos.administradores_y_tecnicos()),
		f"[DTE-INV-04] Invalidación {ev.name} rechazada",
		ri.msg_inv_04(a.referencia, frappe.utils.escape_html(motivo), hasta, medicamentos=medicamentos),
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
		factura_sin_cancelar=0 if pasar_al_reemplazo(ev) else 1,
		situacion="DTE invalidado fuera del conector.",
	)
	bitacora.anotar(
		"DTE invalidado fuera del conector",
		ev.empresa,
		ev.dte_invalidado,
		detalle={"evento_del_conector": ev.name},
		usuario="Conector",
	)
	numero = leer_dte(ev.dte_invalidado).referencia
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[DTE-INV-08] DTE {numero} invalidado fuera del conector",
		ri.msg_inv_08(numero),
		DT,
		ev.dte_invalidado,
	)
	frappe.db.commit()
