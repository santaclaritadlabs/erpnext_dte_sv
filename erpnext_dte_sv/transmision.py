"""El intercambio de un DTE con el MH (ESP-007 y ESP-008): envío a recepción, consulta, y qué se guarda y a quién
se avisa según la respuesta. Lo usan la emisión y la contingencia; no depende de ninguna de las dos."""

import datetime
import json

import frappe
from frappe.utils import cint, get_datetime

from erpnext_dte_sv import archivos, asuetos, bitacora, conexion, datos, numeracion, turnos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONECTOR,
	CONTINGENCIA,
	DT,
	PENDIENTE,
	PROCESADO,
	RECHAZADO,
	VIGENTE_CONTINGENCIA,
	VIGENTE_ORIGINAL,
	destinatarios_con_quien_valido,
	encolar_entrega,
	encolar_notas,
	entrega_que_corrige,
	escribir,
	jws_vigente,
	observaciones,
	revisar_invalidaciones,
)
from erpnext_dte_sv.reglas import cle, correccion, factura, retorno, validacion
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, LIQUIDACION
from erpnext_dte_sv.reglas.correlativo import NUM_04, NUM_05, SITUACION_SIN_ORIGINAL, msg_sin_original
from erpnext_dte_sv.reglas.documento import tipo as tipo_de
from erpnext_dte_sv.reglas.plazos import EN_DIAS_HABILES

LT = "Lote DTE"
RUTA_RECEPCION = "/fesv/recepciondte"
RUTA_CONSULTA = "/fesv/recepcion/consultadte/"


def enviar(nombre):
	"""Envía el documento firmado a recepciondte. (http, JSON, token_rechazado)."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "ambiente", "tipo_dte", "envios"], as_dict=True)
	firmado = archivos.leer(nombre, f"{nombre}.jws").decode()
	cuerpo = resp.cuerpo_recepcion(AMBIENTES[dte.ambiente], cint(dte.envios), dte.tipo_dte, firmado, nombre)
	return conexion.llamar_mh(dte.empresa, dte.ambiente, RUTA_RECEPCION, cuerpo)


def consultar(nombre):
	"""consultadte de un DTE. (salida, http, JSON): salida Procesado, Rechazado, Token o Sin respuesta (incluye 999)."""
	return consultar_codigo(nombre, *frappe.db.get_value(DT, nombre, ["empresa", "ambiente", "tipo_dte"]))


def consultar_codigo(codigo, empresa, ambiente, tipo):
	"""Como consultar, de un DTE que puede no estar en ERPNext."""
	cuerpo = {"nitEmisor": datos.nit(empresa), "tdte": tipo, "codigoGeneracion": codigo}
	http, r, token = conexion.llamar_mh(empresa, ambiente, RUTA_CONSULTA, cuerpo)
	salida, r = resp.clasificar([codigo], http, r, token)
	return salida, http, r


def transmitir(nombre, usuario=CONECTOR):
	"""Pasos 9 a 11. El DTE ya está en Transmitiendo y confirmado."""
	http, r, token_rechazado = enviar(nombre)
	# Es el primer envío de este archivo: si el MH ya tiene el DTE, lo selló con otro.
	if isinstance(r, dict) and not token_rechazado and resp.codigo_repetido(r):
		sin_original(nombre, r, usuario)
		return
	guardar_respuesta(nombre, http, r, token_rechazado, usuario)


def guardar_respuesta(nombre, http, cuerpo, token_rechazado=False, usuario=CONECTOR):
	"""Paso 10, la respuesta de un envío: la clasifica por estado y sello, la guarda y avisa. Devuelve la salida.
	Confirma la transacción."""
	salida, r = resp.clasificar([nombre], http, cuerpo, token_rechazado)
	if salida in (resp.SIN_RESPUESTA, resp.TOKEN):
		return _sin_respuesta_clara(nombre, http, salida, usuario)
	if salida == resp.RECHAZADO and str(r.get("codigoMsg")) == resp.CODIGO_DUPLICADO:
		decision = resolver_004(nombre, r, usuario)
		if decision != rc.REAL_004:
			return decision
	return guardar_resultado(nombre, salida, r, usuario)


def sin_original(nombre, r, usuario=CONECTOR):
	"""El sello del MH es de otro archivo: no se guarda, y el DTE espera su JSON original sin volver a enviarse. Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "documento"], as_dict=True)
	escribir(
		nombre,
		estado=PENDIENTE,
		motivo_espera=NUM_04,
		situacion=SITUACION_SIN_ORIGINAL,
		etapa_contingencia=None,
		transmision_detenida=0,
		rechazo_004=0,
		consultar_antes_evento=0,
	)
	campos = ("estado", "codigoMsg", "descripcionMsg", "selloRecibido", "fhProcesamiento")
	detalle = {"motivo": NUM_04, **{c: r.get(c) for c in campos}}
	bitacora.anotar("Respuesta del MH", dte.empresa, nombre, "Error", detalle, usuario)
	texto = msg_sin_original(nombre, dte.documento)
	datos.avisar(
		destinatarios_con_quien_valido(nombre), f"[{NUM_04}] Falta el original de {nombre}", texto, DT, nombre
	)
	frappe.db.commit()


def _firmado_el(nombre):
	"""La hora en que el conector firmó el archivo que vale hoy, de la bitácora; None si no lo firmó este sitio."""
	h = archivos.hash_en_bitacora(nombre, jws_vigente(nombre))
	lineas = h and frappe.get_all(
		"Bitacora DTE",
		filters={"dte": nombre, "detalle": ["like", f"%{h}%"]},
		pluck="fecha",
		order_by="numero asc",
		limit=1,
	)
	return get_datetime(lineas[0]) if lineas else None


def _sin_respuesta_clara(nombre, http, salida, usuario):
	"""Sin respuesta o con una respuesta que no decide: lo deja anotado y encola los reintentos. Hace commit."""
	empresa = frappe.db.get_value(DT, nombre, "empresa")
	if salida == resp.SIN_RESPUESTA:
		# ESP-008: el conector consulta y reenvía solo (MT 3.3); nadie tiene que consultarlo a mano.
		escribir(nombre, situacion="Sin respuesta del MH: el conector lo consulta y lo reenvía solo.")
		bitacora.anotar(
			"Respuesta del MH", empresa, nombre, "Error", {"http": http, "salida": salida}, usuario
		)
		frappe.db.commit()
		encolar_reintentos(nombre)
		return salida
	situacion = "Sin confirmar: el MH no aceptó las credenciales o el token."
	escribir(nombre, situacion=situacion)
	bitacora.anotar("Respuesta del MH", empresa, nombre, "Error", {"http": http, "salida": salida}, usuario)
	texto = resp.msg_tx_01(nombre, situacion)
	datos.avisar(
		datos.administradores_y_tecnicos(), f"[DTE-TX-01] DTE {nombre} sin confirmar", texto, DT, nombre
	)
	frappe.db.commit()
	return salida


def guardar_resultado(nombre, salida, r, usuario=CONECTOR, *, de_consulta=False):
	"""El sello o el rechazo que el MH dio a un DTE, venga de un envío, de una consulta o de un lote: guarda la
	respuesta, deja el DTE en Procesado o Rechazado y avisa. Devuelve la salida. Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "estado", "consultar_antes_evento"], as_dict=True)
	en_lote = dte.estado == CONTINGENCIA and not dte.consultar_antes_evento
	archivo = f"{nombre}-respuesta.json"
	hashes = {
		archivo: archivos.guardar_conservando_el_anterior(
			nombre, archivo, json.dumps(r, ensure_ascii=False).encode(), "respuesta"
		)
	}
	procesado = resp.fecha_procesamiento(r.get("fhProcesamiento"))
	filas = resp.observaciones(r, validacion.etiqueta)
	observaciones(nombre, filas)
	comunes = {
		"codigo_msg": r.get("codigoMsg"),
		"descripcion_msg": r.get("descripcionMsg"),
		"clasifica_msg": r.get("clasificaMsg"),
		"fecha_procesamiento": procesado,
		"etapa_contingencia": None,
		"transmision_detenida": 0,
		"rechazo_004": 0,
		"consultar_antes_evento": 0,
	}
	if salida == resp.PROCESADO:
		hashes[f"{nombre}.json"] = _sellar(nombre, dte.empresa, r, filas, comunes)
	elif en_lote:
		_rechazar_en_lote(nombre, filas, comunes)
	else:
		_rechazar(nombre, filas, comunes)
	if salida == resp.RECHAZADO and resp.numero_repetido(r):
		numeracion.detener_por_repetido(nombre)
	bitacora.anotar(
		"Consulta" if de_consulta else "Respuesta del MH",
		dte.empresa,
		nombre,
		"Correcto" if salida == resp.PROCESADO else "Error",
		{
			"estado": r.get("estado"),
			"codigoMsg": r.get("codigoMsg"),
			"descripcionMsg": r.get("descripcionMsg"),
			"sello": r.get("selloRecibido"),
			"archivos": hashes,
		},
		usuario,
	)
	frappe.db.commit()
	if salida == resp.PROCESADO:
		despues_del_sello(nombre)
	encolar_notas(nombre)
	revisar_invalidaciones()  # el DTE o la factura de reemplazo de una invalidación que espera
	return salida


def _sellar(nombre, empresa, r, filas, comunes):
	"""Guarda el Archivo DTE con el sello y deja el DTE en Procesado. Devuelve el hash del Archivo DTE."""
	firmado = archivos.leer(nombre, jws_vigente(nombre)).decode()
	documento = json.loads(archivos.contenido_firmado(firmado))
	archivo_dte = json.dumps(
		resp.archivo_dte(documento, firmado, r["selloRecibido"]),
		ensure_ascii=False,
		separators=(",", ":"),
	).encode()
	h = archivos.guardar(nombre, f"{nombre}.json", archivo_dte)
	con_obs = " con observaciones" if filas and r.get("codigoMsg") == "002" else ""
	escribir(
		nombre,
		estado=PROCESADO,
		sello=r["selloRecibido"],
		corregir_hasta=None,
		situacion=f"Procesado: el MH lo selló{con_obs}.",
		**comunes,
		**plazos_de_invalidacion(empresa, documento, comunes["fecha_procesamiento"]),
	)
	desfase = resp.reloj_desfasado(comunes["fecha_procesamiento"], ahora_sv())
	if desfase and not frappe.db.get_value(DT, nombre, "recuperado"):  # el de un recuperado es de hace días
		texto = resp.msg_hora_01(desfase)
		datos.avisar(
			datos.administradores_y_tecnicos(),
			"[DTE-HORA-01] Reloj del servidor desfasado",
			texto,
			"Emisor DTE",
			empresa,
		)
	return h


def plazos_de_invalidacion(empresa, documento, procesado):
	"""ESP-009 y ESP-010: los plazos para invalidar un DTE, y para retornar una factura, se fijan con su sello; el emisor es el del documento firmado."""
	tipo = tipo_de(documento)
	if tipo not in ri.TIPOS or not procesado:
		return {}
	fec_emi = datetime.date.fromisoformat(documento["identificacion"]["fecEmi"])
	actividad = documento["emisor"].get("codActividad")
	if tipo in EN_DIAS_HABILES:
		transmitir = invalidar = asuetos.vencimiento(empresa, procesado.date(), asuetos.del_emisor(empresa))
		evento = fec_emi  # el evento lleva la fecha del DTE
	else:
		evento, transmitir, invalidar = ri.plazos(tipo, fec_emi, procesado, actividad)
	retornar = (
		retorno.limite(tipo, fec_emi, procesado.date(), actividad) if factura.se_retorna(tipo) else None
	)
	return {
		"retornar_hasta": retornar,
		"fecha_evento_hasta": evento,
		"transmitir_invalidacion_hasta": transmitir,
		"invalidar_hasta": invalidar,
	}


def _rechazar_en_lote(nombre, filas, comunes):
	"""NCT 9.3, RF-137: un DTE de contingencia rechazado no se corrige con el mismo código; la corrección crea uno nuevo."""
	motivo = "; ".join(f"{t} — {c or ''} {e}" for t, c, e in filas) or "sin motivo"
	escribir(
		nombre,
		estado=RECHAZADO,
		corregir_hasta=None,
		situacion=(
			f"Rechazado por el MH en el lote: "
			f"{(filas[0][1] or filas[0][0]) if filas else 'sin motivo'}. Cancele y corrija la factura: se emite un DTE nuevo."
		)[:140],
		**comunes,
	)
	numero = frappe.db.get_value(DT, nombre, "numero_control")
	datos.avisar(
		destinatarios_con_quien_valido(nombre),
		f"[DTE-CONT-06] DTE {numero or nombre} rechazado en el lote",
		rc.msg_cont_06(nombre, numero, frappe.utils.escape_html(motivo)),
		DT,
		nombre,
	)
	turnos.avisar_no_aceptada(nombre, "DTE-CONT-06", rechazada=True)


def _rechazar(nombre, filas, comunes):
	"""Rechazo de un envío normal: se puede corregir con el mismo código hasta «Corregir hasta»."""
	primero = frappe.db.get_value(DT, nombre, "espera_a")
	hasta = None if primero else resp.corregir_hasta(comunes["fecha_procesamiento"] or ahora_sv())
	escribir(
		nombre,
		estado=RECHAZADO,
		corregir_hasta=hasta,
		situacion=resp.situacion_rechazo(filas[0] if filas else None, hasta),
		**comunes,
	)
	motivo = "<br>".join(f"{t} — {c or ''} {e}" for t, c, e in filas)
	_avisar_atrasada_rechazada(nombre)
	if primero:
		texto = resp.msg_tx_02_del_segundo(
			nombre, motivo, frappe.db.get_value(DT, primero, "numero_control") or primero
		)
	elif entrega := entrega_que_corrige(nombre):
		texto = correccion.msg_rechazada(nombre, entrega, motivo, hasta)
	else:
		texto = resp.msg_tx_02(nombre, motivo, hasta)
	datos.avisar(
		destinatarios_con_quien_valido(nombre), f"[DTE-TX-02] DTE {nombre} rechazado", texto, DT, nombre
	)
	turnos.avisar_no_aceptada(nombre, "DTE-TX-02", rechazada=True)


def _avisar_atrasada_rechazada(nombre):
	"""DTE-CLE-06: un comprobante de liquidación con la fecha del mes anterior."""
	dte = frappe.db.get_value(DT, nombre, ["tipo_dte", "fecha_emision", "documento"], as_dict=True)
	if dte.tipo_dte != LIQUIDACION or cle.periodo(dte.fecha_emision) == cle.periodo(ahora_sv()):
		return
	datos.avisar(
		datos.administradores(),
		f"[{cle.CLE_06}] Liquidación {dte.documento} rechazada",
		cle.msg_atrasada_rechazada(dte.documento, dte.fecha_emision),
		DT,
		nombre,
	)


def _salio_en_lote(nombre):
	"""True si la versión de contingencia salió hacia el MH en algún lote que no fue rechazado completo: entonces un
	sello del MH puede ser de esa versión, no del original."""
	lotes = frappe.get_all("DTE de Lote DTE", filters={"dte": nombre}, pluck="parent")
	return bool(lotes) and bool(
		frappe.db.exists(LT, {"name": ["in", lotes], "estado": ["!=", rc.LOTE_RECHAZADO]})
	)


def aplicar_consulta(nombre, salida, http, cuerpo, usuario=CONECTOR):
	"""La respuesta de consultadte de un DTE en Transmitiendo o Contingencia. Si el MH tiene sellado un DTE regenerado
	que nunca fue en un lote recibido, el sello es del original: vale el original (DTE-CONT-07). Un sello que es de otro archivo no se
	guarda, y con la numeración detenida ninguno: queda para «Reanudar numeración». Devuelve la salida. Hace commit."""
	if salida == resp.PROCESADO and numeracion.detenida(nombre):
		return salida
	dte = frappe.db.get_value(
		DT,
		nombre,
		["estado", "empresa", "documento_vigente", "consultar_antes_evento", "motivo_espera"],
		as_dict=True,
	)
	if salida == resp.PROCESADO and dte.motivo_espera == NUM_05:
		sin_original(nombre, cuerpo, usuario)
		return salida
	if (
		salida == resp.PROCESADO
		and dte.documento_vigente == VIGENTE_CONTINGENCIA
		and not _salio_en_lote(nombre)
	):
		escribir(nombre, documento_vigente=VIGENTE_ORIGINAL)
		datos.avisar(
			datos.administradores(), f"[DTE-CONT-07] DTE {nombre}", rc.msg_cont_07(nombre), DT, nombre
		)
	if salida == resp.PROCESADO and resp.sello_de_otro_archivo(
		resp.fecha_procesamiento(cuerpo.get("fhProcesamiento")), _firmado_el(nombre)
	):
		sin_original(nombre, cuerpo, usuario)
		return salida
	if salida in (resp.PROCESADO, resp.RECHAZADO):
		return guardar_resultado(nombre, salida, cuerpo, usuario, de_consulta=True)
	if dte.estado == CONTINGENCIA and dte.consultar_antes_evento and rc.no_lo_tiene(cuerpo):
		escribir(
			nombre, consultar_antes_evento=0
		)  # el MH no lo tiene: va en el evento con su versión de contingencia
		frappe.db.commit()
	return salida


def resolver_004(nombre, r004, usuario=CONECTOR):
	"""ESP-008, «Rechazo por repetido»: antes de dar por rechazado un 004, se consulta. Devuelve «Procesado» o
	«Rechazado» si la consulta lo resolvió, «real» si el 004 vale, «por confirmar» si la consulta no respondió. Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "estado", "etapa_contingencia"], as_dict=True)
	salida, http, cuerpo = consultar(nombre)
	decision = rc.decision_004(salida, cuerpo)
	if decision == rc.POR_CONFIRMAR_004:
		escribir(
			nombre,
			rechazo_004=1,
			descripcion_msg=r004.get("descripcionMsg"),  # dice si lo repetido es el código o el número
			situacion="Rechazo 004 por confirmar: el MH dice que ya existe y la consulta no "
			"respondió. El conector lo consulta en cada revisión.",
		)
		bitacora.anotar(
			"Respuesta del MH",
			dte.empresa,
			nombre,
			"Error",
			{"codigoMsg": "004", "descripcionMsg": r004.get("descripcionMsg"), "consulta": "sin respuesta"},
			usuario,
		)
		frappe.db.commit()
		return decision
	if decision == rc.REAL_004:
		escribir(nombre, rechazo_004=0)
		return decision
	if decision == resp.PROCESADO:
		bitacora.anotar(
			"Envío repetido",
			dte.empresa,
			nombre,
			detalle={
				"codigoMsg": "004",
				"descripcionMsg": r004.get("descripcionMsg"),
				"nota": "el MH ya lo tenía sellado",
			},
			usuario=usuario,
		)
	return aplicar_consulta(nombre, salida, http, cuerpo, usuario)


def encolar_reintentos(nombre):
	"""Un solo trabajo de reintentos por DTE (RNF-007), en la cola short (ver encolar_regularizacion): casi todo su tiempo
	son pausas, que en default frenarían la emisión."""
	frappe.enqueue(
		"erpnext_dte_sv.contingencia.reintentar",
		queue="short",
		job_id=f"dte-reintentos-{nombre}",
		deduplicate=True,
		timeout=rc.TIEMPO_DEL_TRABAJO,
		nombre=nombre,
	)


def despues_del_sello(nombre):
	"""Paso 11: representación gráfica y entrega, y copia externa, en trabajos aparte."""
	try:
		encolar_entrega(nombre)
	except Exception:
		frappe.log_error(
			f"DTE {nombre}: no se pudo encolar la entrega"
		)  # la retoma entrega.reintentar_representaciones
	tipo, doc, usuario = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento", "validado_por"])
	frappe.publish_realtime("dte_sellado", {"dte": nombre, "factura": doc, "doctype": tipo}, user=usuario)
