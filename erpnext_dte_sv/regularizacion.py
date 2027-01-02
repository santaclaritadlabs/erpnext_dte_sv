"""Regularización de una contingencia (ESP-008): la consulta previa, el Evento de Contingencia y los lotes."""

import datetime
import json
import uuid

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	__version__,
	archivos,
	bitacora,
	conexion,
	contingencia,
	datos,
	lectura,
	registro,
	relacionados,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DT,
	EVENTO,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
	escribir,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import notas
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.reglas.correlativo import NUM_05
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible

LT = "Lote DTE"
RUTA_EVENTO = "/fesv/contingencia"
RUTA_LOTE = "/fesv/recepcionlote"
RUTA_CONSULTA_LOTE = "/fesv/recepcion/consultadtelote/"


# --- Regularización ---


def regularizar(nombre):
	"""Consulta previa, eventos, lotes y su consulta, en ese orden. La revisión periódica lo retoma si se interrumpe. Hace commit."""
	c = frappe.db.get_value(
		contingencia.CT, nombre, ["estado", "informe_requerido", "informe_fecha"], as_dict=True
	)
	if c.estado not in (rc.ENVIANDO, rc.EVENTO_RECHAZADO, rc.DETENIDA):
		return
	detenidos = contingencia.plazos(nombre)
	if c.informe_requerido and not c.informe_fecha:  # NCT 13.2.1.1: el informe técnico va antes del evento
		return
	if _consulta_previa(nombre):
		_enviar_eventos(nombre, detenidos)
	_enviar_lotes(nombre, detenidos)
	_consultar_lotes(nombre)
	contingencia.actualizar_estado(nombre)
	frappe.db.commit()


def _consulta_previa(nombre):
	"""Obligatoria antes del evento (PMH-05). False si alguna consulta no respondió: no se arma el evento todavía."""
	for d in contingencia.dtes_de(
		nombre,
		consultar_antes_evento=1,
		rechazo_004=0,
		evento=["is", "not set"],
		motivo_espera=["!=", NUM_05],
	):
		salida, http, cuerpo = transmision.consultar(d)
		if salida in (resp.PROCESADO, resp.RECHAZADO) or rc.no_lo_tiene(cuerpo):
			transmision.aplicar_consulta(d, salida, http, cuerpo)
		else:
			contingencia.anotar_error(
				"Consulta en el MH",
				frappe.db.get_value(contingencia.CT, nombre, "empresa"),
				d,
				{"motivo": "consulta previa al evento sin respuesta", "salida": salida, "http": http},
			)
			return False
	return True


def _enviar_eventos(nombre, detenidos):
	"""Reenvía los eventos sin respuesta y crea los que faltan. Hace commit antes de cada envío."""
	for e in contingencia.eventos_de(
		nombre, estado=TRANSMITIENDO
	):  # sin respuesta: se reenvía el mismo evento firmado
		if not rc.vencido(
			contingencia.hora_sv(frappe.db.get_value(contingencia.CT, nombre, "evento_hasta")),
			ahora_sv(),
			contingencia.hora_sv(frappe.db.get_value(contingencia.CT, nombre, "prorroga_hasta")),
		):
			escribir(
				e.name,
				envios=cint(frappe.db.get_value(DT, e.name, "envios")) + 1,
				ultimo_envio=now_datetime(),
			)
			frappe.db.commit()
			transmitir_evento(e.name)
	pendientes = [
		d
		for d in contingencia.dtes_de(
			nombre,
			etapa_contingencia=rc.SIN_INFORMAR,
			evento=["is", "not set"],
			consultar_antes_evento=0,
			rechazo_004=0,
			motivo_espera=["!=", NUM_05],
		)
		if d not in detenidos
	]
	if not pendientes:
		return
	filas = frappe.get_all(
		DT,
		filters={"name": ["in", pendientes]},
		fields=["name", "punto_de_venta", "fecha_emision", "hora_emision"],
	)
	grupos = rc.agrupar([(f.punto_de_venta, _emision(f), f.name) for f in filas])
	faltan = set()
	for pdv, codigos in grupos:
		est = frappe.db.get_value("Punto de Venta DTE", pdv, "establecimiento")
		if not frappe.db.get_value("Establecimiento DTE", est, "responsable_nombre"):
			faltan.add(est)
			continue
		crear_evento(nombre, pdv, codigos)
	if faltan:
		datos.avisar(
			datos.administradores_y_tecnicos(),
			"[DTE-CONT-09] Establecimientos sin responsable",
			rc.msg_cont_09(sorted(faltan)),
			contingencia.CT,
			nombre,
		)
		frappe.db.commit()


def _emision(f):
	return datetime.datetime.combine(getdate(f.fecha_emision), registro.hora(f.hora_emision))


def _emisor_del_evento(empresa, pdv):
	c = frappe.db.get_value("Company", empresa, ["tax_id", "company_name", "phone_no", "email"], as_dict=True)
	p = frappe.db.get_value("Punto de Venta DTE", pdv, ["codigo_mh", "establecimiento"], as_dict=True)
	e = frappe.db.get_value(
		"Establecimiento DTE",
		p.establecimiento,
		[
			"codigo_mh",
			"tipo_establecimiento",
			"responsable_nombre",
			"responsable_tipo_documento",
			"responsable_documento",
		],
		as_dict=True,
	)
	tipo_doc = (
		frappe.db.get_value("Tipo de documento de identificacion MH", e.responsable_tipo_documento, "codigo")
		or e.responsable_tipo_documento
	)
	tipo_est = (
		frappe.db.get_value("Tipo de establecimiento MH", e.tipo_establecimiento, "codigo")
		or e.tipo_establecimiento
	)
	return p.establecimiento, {
		"nit": lectura.solo_digitos(c.tax_id),
		"nombre": rd.texto(c.company_name),
		"nombreResponsable": rd.texto(e.responsable_nombre),
		"tipoDocResponsable": tipo_doc,
		"numeroDocResponsable": rc.numero_responsable(e.responsable_documento),
		"tipoEstablecimiento": tipo_est,
		"codEstableMH": e.codigo_mh,
		"codPuntoVentaMH": p.codigo_mh,
		"telefono": rd.texto(c.phone_no),
		"correo": rd.texto(c.email),
	}


def armar_evento(nombre, pdv, codigos, codigo):
	c = frappe.db.get_value(
		contingencia.CT,
		nombre,
		["empresa", "ambiente", "inicio", "fin", "tipo_contingencia", "motivo"],
		as_dict=True,
	)
	filas = frappe.get_all(
		DT,
		filters={"name": ["in", codigos]},
		fields=["name", "tipo_dte", "fecha_emision", "hora_emision", "numero_control"],
	)
	filas.sort(key=lambda f: (_emision(f), f.numero_control or ""))
	establecimiento, emisor = _emisor_del_evento(c.empresa, pdv)
	inicio, fin = rc.periodo(get_datetime(c.inicio), get_datetime(c.fin), [_emision(f) for f in filas])
	documento = rc.evento(
		AMBIENTES[c.ambiente],
		codigo,
		ahora_sv(),
		emisor,
		[(f.tipo_dte, f.name) for f in filas],
		inicio,
		fin,
		contingencia.codigo_del_tipo(c.tipo_contingencia),
		c.motivo,
	)
	problemas = rc.problemas_evento(documento)
	if problemas:
		frappe.throw(rc.msg_json_01_evento(problemas))
	return c, establecimiento, documento


def crear_evento(nombre, pdv, codigos):
	"""Un evento por punto de venta (RF-132), guardado como registro DTE de tipo «Evento de Contingencia» (D2). Hace commit."""
	codigo = str(uuid.uuid4()).upper()
	try:
		c, establecimiento, documento = armar_evento(nombre, pdv, codigos, codigo)
		firmado = conexion.firmar(c.empresa, rd.compacto(documento), c.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		frappe.log_error(f"Evento de la contingencia {nombre}", str(e), contingencia.CT, nombre)
		return None
	ahora = ahora_sv()
	contingencia.como_conector(
		frappe.get_doc(
			{
				"doctype": DT,
				"codigo_generacion": codigo,
				"clase": EVENTO,
				"estado": TRANSMITIENDO,
				"empresa": c.empresa,
				"ambiente": c.ambiente,
				"documento_tipo": contingencia.CT,
				"documento": nombre,
				"establecimiento": establecimiento,
				"punto_de_venta": pdv,
				"fecha_emision": ahora.date(),
				"hora_emision": ahora.strftime("%H:%M:%S"),
				"envios": 1,
				"ultimo_envio": now_datetime(),
				"copia_externa": None,
				"situacion": "Evento enviado al MH, esperando su respuesta.",
				"titulo": f"Evento de Contingencia · {nombre} · {pdv}",
				"version_conector": __version__,
			}
		).insert,
		ignore_permissions=True,
	)
	h = archivos.guardar(codigo, f"{codigo}.jws", firmado.encode())
	for d in codigos:
		escribir(d, evento=codigo)
	bitacora.anotar(
		"Evento de contingencia",
		c.empresa,
		codigo,
		detalle={
			"contingencia": nombre,
			"punto_de_venta": pdv,
			"dte": codigos,
			"archivos": {f"{codigo}.jws": h},
		},
	)
	frappe.db.commit()
	transmitir_evento(codigo)
	return codigo


def transmitir_evento(codigo):
	"""POST /fesv/contingencia (MT 4.4). Se clasifica por estado, no por HTTP. Un evento sin respuesta nunca se consulta,
	nunca inicia una contingencia y nunca se regenera: la revisión lo reenvía. Hace commit."""
	ev = frappe.db.get_value(DT, codigo, ["empresa", "ambiente", "documento", "envios"], as_dict=True)
	nit = datos.nit(ev.empresa)
	firmado = archivos.leer(codigo, f"{codigo}.jws").decode()
	http, r, token = conexion.llamar_mh(
		ev.empresa, ev.ambiente, RUTA_EVENTO, {"nit": nit, "documento": firmado}
	)
	salida = rc.clasificar_evento(http, None if token else r)
	ahora = ahora_sv()
	if salida == rc.SIN_RESPUESTA:
		escribir(codigo, situacion="Evento sin respuesta del MH: se reenvía en la próxima revisión.")
		bitacora.anotar(
			"Evento de contingencia",
			ev.empresa,
			codigo,
			"Error",
			{"http": http, "salida": "credenciales" if token else "sin respuesta", "envio": cint(ev.envios)},
		)
		frappe.db.commit()
		return salida
	archivo = f"{codigo}-respuesta.json"
	hashes = {
		archivo: archivos.guardar_conservando_el_anterior(
			codigo, archivo, json.dumps(r, ensure_ascii=False).encode(), "respuesta"
		)
	}
	observaciones = rc.observaciones_evento(r)
	repetido = salida == rc.RECHAZADO and cint(ev.envios) > 1 and rc.ya_lo_tenia(r, codigo)
	if salida == rc.RECIBIDO or repetido:
		procesado = resp.fecha_procesamiento(r.get("fechaHora")) or ahora
		escribir(
			codigo,
			estado=PROCESADO,
			sello=r.get("selloRecibido"),
			fecha_procesamiento=procesado,
			lotes_hasta=(ahora if repetido else procesado) + rc.PLAZO_LOTES,
			corregir_hasta=None,
			situacion="Evento recibido por el MH."
			if not repetido
			else "El MH ya lo tenía; el sello del primer envío no llegó.",
		)
		for d in contingencia.dtes_de(ev.documento, evento=codigo):
			escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
		registro.observaciones(codigo, [(t, None, None) for t in observaciones if repetido])
	else:
		hasta = ahora + rc.PLAZO_CORRECCION
		escribir(
			codigo,
			estado=RECHAZADO,
			corregir_hasta=hasta,
			situacion=f"Rechazado por el MH: {'; '.join(observaciones) if observaciones else 'sin motivo'}"[
				:140
			],
		)
		registro.observaciones(codigo, [(t, None, None) for t in observaciones])
		textos = [frappe.utils.escape_html(t) for t in observaciones] or ["sin motivo"]
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-CONT-03] Evento {codigo} rechazado",
			rc.msg_cont_03(ev.documento, codigo, textos, hasta),
			contingencia.CT,
			ev.documento,
		)
	bitacora.anotar(
		"Evento de contingencia",
		ev.empresa,
		codigo,
		"Correcto" if salida == rc.RECIBIDO or repetido else "Error",
		{
			"estado": r.get("estado"),
			"mensaje": r.get("mensaje"),
			"sello": r.get("selloRecibido"),
			"repetido": repetido,
			"archivos": hashes,
		},
	)
	contingencia.actualizar_estado(ev.documento)
	frappe.db.commit()
	return salida


# --- Lotes (MT 3.4, 4.2.2 y 4.3.2) ---


def _espera_a_otro(dte):
	"""Una nota va en un lote posterior al de su original (NCT 9.2), y el segundo DTE de un documento, al del primero. Si ese otro
	ya no va a tener sello, no lo espera: el MH rechaza la nota y así se puede cancelar. Igual con los que relaciona una factura o
	una nota de remisión."""
	falta = relacionados.sin_sello(frappe.db.get_value(DT, dte.name, "documento_validado"))
	if falta and falta["espera"] == notas.ESPERA_ORIGINAL:
		return True
	return any(
		notas.espera(frappe.db.get_value(DT, otro, "estado")) == notas.ESPERA_ORIGINAL
		for otro in (dte.documento_original, dte.espera_a)
		if otro
	)


def _enviar_lotes(nombre, detenidos):
	if cint(frappe.db.get_value(contingencia.CT, nombre, "lotes_detenidos")):
		return
	for e in contingencia.eventos_de(nombre, estado=PROCESADO):
		filas = frappe.get_all(
			DT,
			filters={
				"evento": e.name,
				"estado": CONTINGENCIA,
				"etapa_contingencia": rc.INFORMADO,
				"rechazo_004": 0,
				"motivo_espera": ["!=", NUM_05],
			},
			fields=[
				"name",
				"fecha_emision",
				"hora_emision",
				"numero_control",
				"documento_original",
				"espera_a",
			],
		)
		filas = [f for f in filas if f.name not in detenidos and not _espera_a_otro(f)]
		filas.sort(key=lambda f: (_emision(f), f.numero_control or ""))
		for parte in rc.lotes([f.name for f in filas]):
			enviar_lote(nombre, e.name, parte)


def enviar_lote(nombre, evento, codigos):
	"""Envía al MH un lote con los DTE de un evento sellado y guarda su respuesta. Hace commit antes y después del envío."""
	c = frappe.db.get_value(contingencia.CT, nombre, ["empresa", "ambiente"], as_dict=True)
	id_envio = str(uuid.uuid4()).upper()
	documentos = [archivos.leer(d, registro.jws_vigente(d)).decode() for d in codigos]
	lote = frappe.get_doc(
		{
			"doctype": LT,
			"contingencia": nombre,
			"evento": evento,
			"estado": rc.LOTE_ENVIADO,
			"id_envio": id_envio,
			"envio": now_datetime(),
			"dtes": [{"dte": d, "posicion": i, "resultado": "Pendiente"} for i, d in enumerate(codigos, 1)],
		}
	)
	contingencia.como_conector(lote.insert, ignore_permissions=True)
	for d in codigos:
		escribir(d, etapa_contingencia=rc.EN_LOTE, lote=lote.name, situacion=rc.SITUACION_DTE[rc.EN_LOTE])
	bitacora.anotar("Lote", c.empresa, evento, detalle={"lote": id_envio, "dte": codigos, "envio": True})
	frappe.db.commit()
	nit = datos.nit(c.empresa)
	http, r, token = conexion.llamar_mh(
		c.empresa, c.ambiente, RUTA_LOTE, rc.cuerpo_lote(AMBIENTES[c.ambiente], id_envio, nit, documentos)
	)
	salida, codigo_lote = rc.clasificar_lote(http, None if token else r)
	hashes = {}
	if isinstance(r, dict) and not token:
		archivo = f"lote-{id_envio}-envio.json"
		hashes[archivo] = archivos.guardar(evento, archivo, json.dumps(r, ensure_ascii=False).encode())
	proxima = now_datetime() + rc.LOTE_PRIMERA_CONSULTA
	if salida == rc.RECIBIDO:
		_escribir_lote(
			lote.name,
			estado=rc.LOTE_RECIBIDO,
			codigo_lote=codigo_lote,
			proxima_consulta=proxima,
			recepcion=resp.fecha_procesamiento(r.get("fhProcesamiento")),
			respuestas="\n".join(hashes),
		)
	elif salida == rc.RECHAZADO:
		_escribir_lote(lote.name, estado=rc.LOTE_RECHAZADO, respuestas="\n".join(hashes))
		for d in codigos:
			escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
		contingencia.escribir_contingencia(nombre, lotes_detenidos=1)
		motivo = frappe.utils.escape_html(
			str(r.get("descripcionMsg") or r.get("observaciones") or "sin motivo")
		)
		texto = rc.msg_cont_10(id_envio, motivo)
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-CONT-10] Lote {id_envio} rechazado",
			texto,
			contingencia.CT,
			nombre,
		)
		bitacora.anotar(
			"Lote rechazado completo", c.empresa, evento, "Error", {"lote": id_envio, "archivos": hashes}
		)
	else:
		_escribir_lote(lote.name, estado=rc.LOTE_SIN_RESPUESTA, proxima_consulta=proxima)
	bitacora.anotar(
		"Lote",
		c.empresa,
		evento,
		"Correcto" if salida == rc.RECIBIDO else "Error",
		{"lote": id_envio, "salida": salida, "codigoLote": codigo_lote, "archivos": hashes},
	)
	frappe.db.commit()
	return lote.name


def _escribir_lote(nombre, **valores):
	contingencia.como_conector(frappe.db.set_value, LT, nombre, valores, update_modified=True)


def _consultar_lotes(nombre):
	"""Marca como sin respuesta los lotes que se quedaron en «Enviado» y consulta los que toca. Hace commit."""
	ahora = now_datetime()
	# Un lote que sigue «Enviado» a los 10 minutos: el trabajo se cortó antes de la respuesta (reinicio, despliegue).
	for l in frappe.get_all(
		LT,
		filters={
			"contingencia": nombre,
			"estado": rc.LOTE_ENVIADO,
			"envio": ["<", ahora - rc.LOTE_ENVIADO_CORTADO],
		},
		pluck="name",
	):
		_escribir_lote(l, estado=rc.LOTE_SIN_RESPUESTA, proxima_consulta=ahora)
	frappe.db.commit()
	for l in frappe.get_all(
		LT,
		filters={
			"contingencia": nombre,
			"estado": ["in", (rc.LOTE_RECIBIDO, rc.LOTE_SIN_RESPUESTA)],
			"proxima_consulta": ["<=", ahora],
		},
		fields=["name", "estado", "codigo_lote", "evento", "envio", "recepcion"],
	):
		consultar_lote(l.name)


def _resultado(d, r):
	"""Resultado de un DTE en la consulta del lote: guarda como cualquier respuesta (004 incluido)."""
	if frappe.db.get_value(DT, d, "estado") != CONTINGENCIA:
		return
	transmision.guardar_respuesta(d, 202, r)


def consultar_lote(lote):
	"""Consulta un lote en el MH, o cada DTE si el lote no tuvo respuesta, y guarda los resultados. Hace commit."""
	l = frappe.db.get_value(
		LT,
		lote,
		["name", "estado", "codigo_lote", "evento", "envio", "contingencia", "id_envio"],
		as_dict=True,
	)
	c = frappe.db.get_value(contingencia.CT, l.contingencia, ["empresa", "ambiente"], as_dict=True)
	pendientes = frappe.get_all(
		"DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, pluck="dte"
	)
	if l.estado == rc.LOTE_RECIBIDO:
		http, r, token = conexion.llamar_mh(c.empresa, c.ambiente, RUTA_CONSULTA_LOTE + l.codigo_lote)
		if isinstance(r, dict) and not token and http and http < 500:
			archivo = f"lote-{l.id_envio}-consulta.json"
			h = archivos.guardar_conservando_el_anterior(
				l.evento, archivo, json.dumps(r, ensure_ascii=False).encode(), "anterior"
			)
			bitacora.anotar(
				"Lote",
				c.empresa,
				l.evento,
				detalle={"lote": l.id_envio, "consulta": True, "archivos": {archivo: h}},
			)
			resultados = rc.resultados_lote(r)
			for d in pendientes:
				if d.upper() in resultados:
					_resultado(d, resultados[d.upper()])
			frappe.db.commit()
		sin_resultado = now_datetime() - get_datetime(l.envio) > rc.LOTE_SIN_RESULTADO
	else:
		sin_resultado = True  # envío sin respuesta: se consulta cada DTE
	if sin_resultado:
		for d in frappe.get_all(
			"DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, pluck="dte"
		):
			if frappe.db.get_value(DT, d, "estado") != CONTINGENCIA:
				continue
			salida, http, cuerpo = transmision.consultar(d)
			if salida in (resp.PROCESADO, resp.RECHAZADO):
				transmision.aplicar_consulta(d, salida, http, cuerpo)
			elif rc.no_lo_tiene(
				cuerpo
			):  # el MH no lo tiene: vuelve a «Informado en evento» y va en un lote nuevo
				escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
				_fila_lote(lote, d, rc.SIN_RESULTADO)
	_actualizar_filas(lote)
	frappe.db.commit()


def _fila_lote(lote, d, resultado):
	frappe.db.set_value(
		"DTE de Lote DTE", {"parent": lote, "dte": d}, "resultado", resultado, update_modified=False
	)


def _actualizar_filas(lote):
	for fila in frappe.get_all(
		"DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, fields=["name", "dte"]
	):
		estado = frappe.db.get_value(DT, fila.dte, "estado")
		if estado in (PROCESADO, RECHAZADO):
			frappe.db.set_value("DTE de Lote DTE", fila.name, "resultado", estado, update_modified=False)
	if frappe.db.exists("DTE de Lote DTE", {"parent": lote, "resultado": "Pendiente"}):
		_escribir_lote(lote, proxima_consulta=now_datetime() + rc.LOTE_CONSULTA_CADA)
	else:
		_escribir_lote(lote, estado=rc.LOTE_CONSULTADO, proxima_consulta=None)
