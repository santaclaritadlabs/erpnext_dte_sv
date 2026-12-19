"""Reintentos y contingencia (ESP-008): consulta y reenvío del MT 3.3, la contingencia y su registro, la emisión y
regeneración en contingencia, el Evento de Contingencia, los lotes, los plazos y la revisión periódica.

Las reglas puras están en reglas/contingencia.py. Cada llamada al MH pasa por emision.llamar_mh."""

import datetime
import json
import time
import uuid

import frappe
from frappe.utils import cint, get_datetime, get_fullname, getdate, now_datetime

from erpnext_dte_sv import bitacora, conexion, conservacion, datos, emision, lectura
from erpnext_dte_sv.emision import (
	CONTINGENCIA,
	DT,
	EVENTO,
	PROCESADO,
	RECHAZADO,
	TRANSMITIENDO,
	ahora_sv,
	escribir,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import fe, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible

CT = "Contingencia DTE"
LT = "Lote DTE"
EMISOR = "Emisor DTE"
RUTA_EVENTO = "/fesv/contingencia"
RUTA_LOTE = "/fesv/recepcionlote"
RUTA_CONSULTA_LOTE = "/fesv/recepcion/consultadtelote/"
ROLES = ("System Manager", datos.ROL)
ULTIMA_REVISION = "erpnext_dte_sv_ultima_revision"
ABIERTAS = (rc.ACTIVA, rc.ESPERANDO_INFORME, rc.ENVIANDO, rc.EVENTO_RECHAZADO, rc.DETENIDA)


def _como_conector(fn, *args, **kw):
	frappe.flags.dte_conector = True
	try:
		return fn(*args, **kw)
	finally:
		frappe.flags.dte_conector = False


def _escribir_c(nombre, **valores):
	_como_conector(frappe.db.set_value, CT, nombre, valores, update_modified=True)


def _tipo(texto):
	return int(str(texto).split(" ", 1)[0])


def _texto_tipo(tipo):
	return f"{int(tipo)} · {rc.TIPOS[int(tipo)]}"


def _hora_sv(valor):
	return get_datetime(valor) if valor else None


# --- La contingencia ---


def activa(empresa, ambiente, bloquear=False):
	"""Nombre de la contingencia Activa del emisor en ese ambiente, o None. Con bloquear, lee con bloqueo de fila."""
	nombre = frappe.db.get_value(CT, {"empresa": empresa, "ambiente": ambiente, "estado": rc.ACTIVA}, "name")
	if nombre and bloquear:
		nombre = frappe.db.get_value(CT, {"name": nombre, "estado": rc.ACTIVA}, "name", for_update=True)
	return nombre


def tipo_y_motivo(nombre):
	tipo, motivo = frappe.db.get_value(CT, nombre, ["tipo_contingencia", "motivo"])
	return _tipo(tipo), motivo


def iniciar(empresa, ambiente, inicio, tipo=rc.TIPO_AUTOMATICO, motivo=None, quien=None, hasta=None,
	intento_fallido=None):
	"""Inicia la contingencia, o devuelve la Activa si ya hay una: solo una por emisor y ambiente."""
	frappe.db.get_value(EMISOR, empresa, "name", for_update=True)  # una sola a la vez
	existente = activa(empresa, ambiente)
	if existente:
		return existente
	doc = frappe.get_doc({"doctype": CT, "empresa": empresa, "ambiente": ambiente, "estado": rc.ACTIVA,
		"como": "Manual" if quien else "Automática", "iniciada_por": quien, "inicio": inicio, "hasta": hasta,
		"tipo_contingencia": _texto_tipo(tipo), "motivo": motivo if int(tipo) == rc.TIPO_OTRO else None,
		"situacion": rc.situacion_contingencia(rc.ACTIVA, inicio, manual=bool(quien)), "avisos": "[]"})
	if intento_fallido:
		doc.append("intentos", {"hora": ahora_sv(), "servicio": intento_fallido[0], "error": intento_fallido[1][:500]})
	_como_conector(doc.insert, ignore_permissions=True)
	bitacora.anotar("Contingencia iniciada", empresa, detalle={"contingencia": doc.name, "inicio": inicio,
		"tipo": int(tipo), "motivo": doc.motivo, "como": doc.como, "hasta": hasta}, usuario=quien or "Conector")
	datos.avisar(datos.administradores_y_tecnicos(), f"[DTE-CONT-01] Contingencia {doc.name}",
		rc.msg_cont_01(doc.name, inicio, tipo, get_fullname(quien) if quien else None), CT, doc.name)
	frappe.db.commit()
	return doc.name


def _anotar_error(tipo, empresa, dte, detalle):
	"""Un error que se repite en cada revisión (credenciales rechazadas, MH sin responder) se anota al empezar, no cada
	5 minutos: si la última línea del DTE ya es ese mismo error, no se agrega otra."""
	ultima = frappe.get_all("Bitacora DTE", filters={"dte": dte}, fields=["tipo", "resultado"], order_by="numero desc",
		limit=1)
	if ultima and (ultima[0].tipo, ultima[0].resultado) == (tipo, "Error"):
		return
	bitacora.anotar(tipo, empresa, dte, "Error", detalle)
	frappe.db.commit()


def _intento(nombre, servicio, error):
	doc = frappe.get_doc(CT, nombre)
	fila = doc.append("intentos", {"hora": ahora_sv(), "servicio": servicio, "error": (error or "sin respuesta")[:500]})
	_como_conector(fila.db_insert)


def terminar(nombre, usuario="Conector", tipo_linea="Contingencia terminada"):
	"""Registra el fin bajo el mismo bloqueo que la emisión: desde aquí ninguna venta se emite en contingencia."""
	c = frappe.db.get_value(CT, {"name": nombre, "estado": rc.ACTIVA}, ["name", "empresa", "inicio"], as_dict=True,
		for_update=True)
	if not c:
		return False
	fin = ahora_sv()
	informe = rc.necesita_informe(get_datetime(c.inicio), fin)
	estado = rc.ESPERANDO_INFORME if informe else rc.ENVIANDO
	_escribir_c(nombre, fin=fin, estado=estado, evento_hasta=fin + rc.PLAZO_EVENTO, informe_requerido=int(informe),
		situacion=rc.situacion_contingencia(estado, get_datetime(c.inicio)))
	bitacora.anotar(tipo_linea, c.empresa, detalle={"contingencia": nombre, "fin": fin}, usuario=usuario)
	frappe.db.commit()
	encolar_regularizacion(nombre)
	return True


def encolar_regularizacion(nombre):
	# Cola short: tiene su propio worker en producción; en long esperaría detrás de las copias y de la verificación de la
	# bitácora (hasta 1 h), y en default frenaría la emisión.
	frappe.enqueue("erpnext_dte_sv.contingencia.regularizar", queue="short", job_id=f"dte-regularizar-{nombre}",
		deduplicate=True, timeout=rc.TIEMPO_DEL_TRABAJO, nombre=nombre)


# --- Reintentos (MT 3.3) ---


def _primer_envio(nombre):
	"""Hora del primer envío del DTE, de la bitácora: el inicio de una contingencia automática."""
	fechas = frappe.get_all("Bitacora DTE", filters={"dte": nombre, "tipo": "Transmisión"}, pluck="fecha",
		order_by="numero asc", limit=1)
	return get_datetime(fechas[0]) if fechas else ahora_sv()


def reintentar(nombre):
	"""Trabajo de reintentos: pausa de 10 s y consulta; si el MH no lo tiene, reenvía el mismo archivo firmado, hasta tres
	envíos en total; si aun así no hay respuesta, pasa a contingencia."""
	for _ in range(2 * rc.MAX_ENVIOS):  # tope de vueltas: cada vuelta consulta y, como mucho, reenvía una vez
		dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente", "tipo_dte", "envios", "rechazo_004", "clase"],
			as_dict=True)
		if not dte or dte.estado != TRANSMITIENDO or dte.rechazo_004 or dte.clase == EVENTO:
			return
		# ESP-008 1.1, DTE en vuelo: si otro DTE ya inició la contingencia, este pasa directo, sin pausa ni consulta; la
		# consulta previa al evento detecta si el MH selló el original.
		if dte.tipo_dte in rc.ADMITEN and activa(dte.empresa, dte.ambiente):
			_a_contingencia(nombre)
			return
		time.sleep(rc.PAUSA)
		salida, http, cuerpo = emision.consultar(nombre)
		paso = rc.siguiente_paso(salida, cint(dte.envios))
		if paso == rc.GUARDAR:
			emision.guardar_respuesta(nombre, http, cuerpo, usuario="Conector", consulta=True)
			return
		bitacora.anotar("Consulta en el MH", dte.empresa, nombre, "Error", {"http": http, "salida": salida,
			"codigoMsg": cuerpo.get("codigoMsg") if isinstance(cuerpo, dict) else None, "envios": cint(dte.envios)})
		frappe.db.commit()
		if paso == rc.DETENER:  # credenciales: el aviso es de ESP-006; la revisión lo retoma cuando estén corregidas
			return
		if paso == rc.CONTINGENCIA:
			_a_contingencia(nombre)
			return
		envios = cint(dte.envios) + 1
		escribir(nombre, envios=envios, ultimo_envio=now_datetime())
		bitacora.anotar("Reenvío", dte.empresa, nombre, detalle={"envio": envios})
		frappe.db.commit()
		http, cuerpo, token = emision.enviar(nombre)
		if resp.clasificar(http, cuerpo, token)[0] in (resp.PROCESADO, resp.RECHAZADO):
			emision.guardar_respuesta(nombre, http, cuerpo)
			return
		bitacora.anotar("Respuesta del MH", dte.empresa, nombre, "Error", {"http": http, "envio": envios,
			"salida": "token" if token else "sin respuesta"})
		frappe.db.commit()
		if token:
			return


def _a_contingencia(nombre):
	dte = frappe.db.get_value(DT, nombre, ["empresa", "ambiente", "tipo_dte"], as_dict=True)
	if dte.tipo_dte not in rc.ADMITEN:
		# shortcut: hoy solo se emite la factura (01), que admite contingencia; los demás tipos llegan en la parte f.
		return
	cont = iniciar(dte.empresa, dte.ambiente, _primer_envio(nombre),
		intento_fallido=("recepción y consulta", f"DTE {nombre}: sin respuesta después de {rc.MAX_ENVIOS} envíos"))
	regenerar(nombre, cont)


def regenerar(nombre, cont):
	"""RNF-023: una sola vez, desde el documento firmado original, cambiando solo los cuatro campos de contingencia.
	El original se conserva: puede que el MH sí lo haya recibido."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente"], as_dict=True, for_update=True)
	if dte.estado != TRANSMITIENDO or conservacion._fila(nombre, f"{nombre}-contingencia.jws"):
		return
	tipo, motivo = tipo_y_motivo(cont)
	original = conservacion.leer(nombre, f"{nombre}.jws").decode()
	contenido = fe.compacto(rc.regenerado(fe.leer(conservacion.contenido_firmado(original)), tipo, motivo))
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:  # no debería pasar: solo cambian cuatro campos del esquema; queda a la vista y en el registro de errores
		frappe.log_error(f"DTE {nombre}: el regenerado no pasa la validación", validacion.mensaje(problemas), DT, nombre)
		return
	try:
		firmado = conexion.firmar(dte.empresa, contenido, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		escribir(nombre, situacion=f"Sin respuesta del MH y sin poder firmar en contingencia: {frappe.utils.strip_html(str(e))}"[:140])
		frappe.db.commit()
		return
	h = conservacion.guardar(nombre, f"{nombre}-contingencia.jws", firmado.encode())
	escribir(nombre, estado=CONTINGENCIA, etapa_contingencia=rc.SIN_INFORMAR, contingencia=cont, consultar_antes_evento=1,
		documento_vigente="Contingencia", situacion=rc.SITUACION_DTE[rc.SIN_INFORMAR])
	bitacora.anotar("Regeneración en contingencia", dte.empresa, nombre, detalle={"contingencia": cont,
		"archivos": {f"{nombre}-contingencia.jws": h}})
	frappe.db.commit()
	despues_de_emitir(nombre)


def despues_de_emitir(nombre):
	"""Entrega sin sello, aviso a la pantalla de caja y aviso si la revisión periódica no corre (DTE-CONT-12)."""
	frappe.enqueue("erpnext_dte_sv.entrega.generar_y_entregar", queue="default", job_id=f"dte-entrega-{nombre}",
		deduplicate=True, nombre=nombre)
	tipo, doc, usuario, empresa = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento", "validado_por", "empresa"])
	frappe.publish_realtime("dte_contingencia", {"dte": nombre, "factura": doc, "doctype": tipo}, user=usuario)
	_avisar_sin_revision(empresa)


# --- Rechazo por repetido (004) y respuesta de una consulta ---


def _salio_en_lote(nombre):
	"""True si la versión de contingencia salió hacia el MH en algún lote que no fue rechazado completo: entonces un
	sello del MH puede ser de esa versión, no del original."""
	lotes = frappe.get_all("DTE de Lote DTE", filters={"dte": nombre}, pluck="parent")
	return bool(lotes) and bool(frappe.db.exists(LT, {"name": ["in", lotes], "estado": ["!=", "Rechazado completo"]}))


def aplicar_consulta(nombre, salida, http, cuerpo, usuario="Conector"):
	"""La respuesta de consultadte de un DTE en Transmitiendo o Contingencia. Si el MH tiene sellado un DTE regenerado
	que nunca fue en un lote recibido, el sello es del original: vale el original (DTE-CONT-07). Devuelve la salida."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "documento_vigente", "consultar_antes_evento"],
		as_dict=True)
	if salida == resp.PROCESADO and dte.documento_vigente == "Contingencia" and not _salio_en_lote(nombre):
		escribir(nombre, documento_vigente="Original")
		datos.avisar(datos.administradores(), f"[DTE-CONT-07] DTE {nombre}", rc.msg_cont_07(nombre), DT, nombre)
	if salida in (resp.PROCESADO, resp.RECHAZADO):
		return emision.guardar_respuesta(nombre, http, cuerpo, usuario=usuario, consulta=True)
	if dte.estado == CONTINGENCIA and dte.consultar_antes_evento and rc.no_lo_tiene(cuerpo):
		escribir(nombre, consultar_antes_evento=0)  # el MH no lo tiene: va en el evento con su versión de contingencia
		frappe.db.commit()
	return salida


def resolver_004(nombre, r004, usuario="Conector"):
	"""ESP-008, «Rechazo por repetido»: antes de dar por rechazado un 004, se consulta. Devuelve «Procesado» o
	«Rechazado» si la consulta lo resolvió, «real» si el 004 vale, «por confirmar» si la consulta no respondió."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "estado", "etapa_contingencia"], as_dict=True)
	salida, http, cuerpo = emision.consultar(nombre)
	decision = rc.decision_004(salida, cuerpo)
	if decision == "por confirmar":
		escribir(nombre, rechazo_004=1, situacion="Rechazo 004 por confirmar: el MH dice que ya existe y la consulta no "
			"respondió. El conector lo consulta en cada revisión.")
		bitacora.anotar("Respuesta del MH", dte.empresa, nombre, "Error", {"codigoMsg": "004",
			"descripcionMsg": r004.get("descripcionMsg"), "consulta": "sin respuesta"}, usuario)
		frappe.db.commit()
		return decision
	if decision == "real":
		escribir(nombre, rechazo_004=0)
		return decision
	if decision == resp.PROCESADO:
		bitacora.anotar("Envío repetido", dte.empresa, nombre, detalle={"codigoMsg": "004",
			"descripcionMsg": r004.get("descripcionMsg"), "nota": "el MH ya lo tenía sellado"}, usuario=usuario)
	return aplicar_consulta(nombre, salida, http, cuerpo, usuario)


# --- Responsable del establecimiento ---


def sin_responsable(empresa=None):
	filtros = {"activo": 1, "responsable_nombre": ["is", "not set"]}
	if empresa:
		filtros["emisor"] = empresa
	return frappe.get_all("Establecimiento DTE", filters=filtros, pluck="name", order_by="name")


def avisar_sin_responsable():
	"""DTE-CONT-09 al instalar esta versión, una vez, si hay establecimientos sin responsable."""
	nombres = sin_responsable()
	if nombres:
		texto = rc.msg_cont_09(nombres)
		datos.avisar(datos.administradores_y_tecnicos(), "[DTE-CONT-09] Establecimientos sin responsable", texto)


# --- Revisión periódica ---


def revisar():
	"""Cada 5 minutos (entre 4 y 8 por el programador de Frappe): envíos interrumpidos, 004 por confirmar, prueba de
	conexión, plazos y regularización de cada contingencia abierta."""
	frappe.db.set_global(ULTIMA_REVISION, str(ahora_sv()))
	frappe.db.commit()
	limite = now_datetime() - rc.INTERRUMPIDO
	for nombre in frappe.get_all(DT, filters={"estado": TRANSMITIENDO, "clase": ["!=", EVENTO], "rechazo_004": 0,
			"ultimo_envio": ["<", limite]}, pluck="name"):
		emision.encolar_reintentos(nombre)
	for nombre in frappe.get_all(DT, filters={"rechazo_004": 1, "estado": ["in", (TRANSMITIENDO, CONTINGENCIA)]},
			pluck="name"):
		_confirmar_004(nombre)
	for c in frappe.get_all(CT, filters={"estado": ["in", ABIERTAS]}, pluck="name"):
		try:
			if frappe.db.get_value(CT, c, "estado") == rc.ACTIVA:
				_probar(c)
			else:
				_plazos(c)
				encolar_regularizacion(c)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(f"Revisión de la contingencia {c}", reference_doctype=CT, reference_name=c)


def _confirmar_004(nombre):
	salida, _, cuerpo = emision.consultar(nombre)
	decision = rc.decision_004(salida, cuerpo)
	if decision == "por confirmar":
		return
	escribir(nombre, rechazo_004=0)
	if decision == "real":
		r = json.loads(conservacion.leer(nombre, f"{nombre}-respuesta.json")) if conservacion._fila(
			nombre, f"{nombre}-respuesta.json") else None
		if r and str(r.get("codigoMsg")) == resp.CODIGO_DUPLICADO:
			emision.guardar_respuesta(nombre, 400, r, consulta=True)
			return
		# El 004 llegó en un lote y no se guardó aparte: se guarda la consulta (999) junto al rechazo.
		emision.guardar_respuesta(nombre, 400, {**(cuerpo or {}), "estado": "RECHAZADO", "codigoMsg": resp.CODIGO_DUPLICADO,
			"descripcionMsg": "YA EXISTE UN REGISTRO CON ESE VALOR (004 confirmado: el MH no tiene este código)"},
			consulta=True)
		return
	resolver_004(nombre, {"descripcionMsg": "004 por confirmar"})


def ultima_revision():
	valor = frappe.db.get_global(ULTIMA_REVISION)
	return get_datetime(valor) if valor else None


def sin_revision():
	"""True si hay una contingencia abierta y la revisión periódica no corre hace más de 15 minutos (DTE-CONT-12)."""
	ultima = ultima_revision()
	return bool(frappe.db.exists(CT, {"estado": ["in", ABIERTAS]})) and (not ultima or ahora_sv() - ultima > rc.SIN_REVISION)


def _avisar_sin_revision(empresa):
	if sin_revision():
		texto = rc.msg_cont_12(ultima_revision())
		datos.avisar(datos.tecnicos(), "[DTE-CONT-12] La revisión periódica no corre", texto, EMISOR, empresa)
		datos.avisar(datos.administradores(), "[DTE-CONT-12] La revisión periódica no corre", texto, EMISOR, empresa)


def _prueba(empresa, ambiente):
	"""(responde, error): consulta de un código que el MH nunca recibió (CODIGO_DE_PRUEBA)."""
	nit = lectura.solo_digitos(frappe.db.get_value("Company", empresa, "tax_id"))
	http, r, token = emision.llamar_mh(empresa, ambiente, emision.RUTA_CONSULTA,
		{"nitEmisor": nit, "tdte": "01", "codigoGeneracion": rc.CODIGO_DE_PRUEBA})
	if rc.mh_responde(http, r, token):
		return True, None
	return False, "credenciales rechazadas" if token else f"sin respuesta (HTTP {http})" if http else "sin respuesta"


def _probar(nombre):
	"""Prueba de conexión de una contingencia Activa (NCT 13.2.1; RF-131)."""
	c = frappe.db.get_value(CT, nombre, ["empresa", "ambiente", "como", "hasta", "inicio", "ultimo_recordatorio", "avisos"],
		as_dict=True)
	ahora = ahora_sv()
	if ahora - get_datetime(c.inicio) > rc.INFORME_TECNICO:
		_avisar_una_vez(nombre, "informe", "DTE-CONT-02", rc.msg_cont_02(nombre))
	responde, error = _prueba(c.empresa, c.ambiente)
	if responde:  # al primer éxito se repite a los 30 s: un MH que se recupera puede contestar suelto
		time.sleep(rc.REPETIR_PRUEBA)
		responde, error = _prueba(c.empresa, c.ambiente)
	if not responde:
		_intento(nombre, "prueba de conexión", error)
		frappe.db.commit()
		return
	if c.como != "Manual":
		terminar(nombre)
		return
	que = rc.manual_que_hacer(_hora_sv(c.hasta), ahora, True, _hora_sv(c.ultimo_recordatorio))
	if que == rc.TERMINAR and terminar(nombre):
		quien = frappe.db.get_value(CT, nombre, "iniciada_por")
		datos.avisar(sorted(set(datos.administradores()) | ({quien} if quien else set())),
			f"[DTE-CONT-11] Contingencia {nombre} terminada", rc.msg_cont_11(nombre), CT, nombre)
	elif que == rc.RECORDAR:
		_escribir_c(nombre, ultimo_recordatorio=ahora)
		# El aviso se repite cada hora: el asunto lleva la hora para que no lo frene la regla de una vez al día.
		datos.avisar(datos.administradores_y_tecnicos(), f"[DTE-CONT-08] Contingencia {nombre} · {ahora:%d/%m %H:%M}",
			rc.msg_cont_08(nombre), CT, nombre)
	frappe.db.commit()


def _avisos(nombre):
	return set(json.loads(frappe.db.get_value(CT, nombre, "avisos") or "[]"))


def _avisar_una_vez(nombre, clave, codigo, texto, usuarios=None):
	"""Un aviso por plazo y por causa, aunque pasen días."""
	enviados = _avisos(nombre)
	if clave in enviados:
		return
	_escribir_c(nombre, avisos=json.dumps(sorted(enviados | {clave})))
	datos.avisar(usuarios or datos.administradores_y_tecnicos(), f"[{codigo}] Contingencia {nombre}", texto, CT, nombre)


# --- Plazos (MF VIII; NCT 13.2; RF-138) ---


def _eventos(nombre, **filtros):
	return frappe.get_all(DT, filters={"clase": EVENTO, "documento_tipo": CT, "documento": nombre, **filtros},
		fields=["name", "estado", "corregir_hasta", "lotes_hasta", "punto_de_venta"], order_by="creation asc")


def _dtes(nombre, **filtros):
	return frappe.get_all(DT, filters={"contingencia": nombre, "estado": CONTINGENCIA, "clase": ["!=", EVENTO], **filtros},
		pluck="name")


def _plazos(nombre):
	"""Avisos a las 6 horas y detención al vencer: por contingencia para los DTE sin evento sellado, por evento para la
	corrección y los lotes. Nada se envía fuera de plazo; los DTE detenidos llevan la marca «Transmisión detenida»."""
	c = frappe.db.get_value(CT, nombre, ["evento_hasta", "prorroga_hasta"], as_dict=True)
	ahora, prorroga = ahora_sv(), _hora_sv(c.prorroga_hasta)
	plazos = []  # (clave, qué, plazo, DTE afectados)
	# Un evento sellado o rechazado a tiempo tiene su propio plazo (lotes o corrección); el del evento ya no les aplica.
	con_plazo_propio = {e.name for e in _eventos(nombre, estado=["in", (PROCESADO, RECHAZADO)])}
	sin_evento_sellado = [d for d in _dtes(nombre) if frappe.db.get_value(DT, d, "evento") not in con_plazo_propio]
	plazos.append(("evento", "el evento", _hora_sv(c.evento_hasta), sin_evento_sellado))
	for e in _eventos(nombre):
		suyos = _dtes(nombre, evento=e.name)
		if e.estado == RECHAZADO:
			plazos.append((f"corregir-{e.name}", f"el evento corregido {e.name}", _hora_sv(e.corregir_hasta), suyos))
		elif e.estado == PROCESADO:
			plazos.append((f"lotes-{e.name}", f"los lotes del evento {e.name}", _hora_sv(e.lotes_hasta), suyos))
	detenidos = set()
	for clave, que, plazo, afectados in plazos:
		if not afectados or not plazo:
			continue
		if rc.vencido(plazo, ahora, prorroga):
			detenidos.update(afectados)
			_avisar_una_vez(nombre, f"vencido-{clave}", "DTE-CONT-05", rc.msg_cont_05(nombre, que))
		elif rc.toca_aviso(plazo, ahora, prorroga):
			_avisar_una_vez(nombre, f"aviso-{clave}", "DTE-CONT-04", rc.msg_cont_04(nombre, que, max(plazo, prorroga or plazo)))
	for d in _dtes(nombre):
		marca = int(d in detenidos)
		if cint(frappe.db.get_value(DT, d, "transmision_detenida")) != marca:
			escribir(d, transmision_detenida=marca)
	_actualizar_estado(nombre, detenida=bool(detenidos))
	frappe.db.commit()
	return detenidos


def _actualizar_estado(nombre, detenida=None):
	c = frappe.db.get_value(CT, nombre, ["estado", "empresa", "inicio"], as_dict=True)
	if c.estado in (rc.ACTIVA, rc.CERRADA):
		return
	if c.estado == rc.ESPERANDO_INFORME:  # sin informe no sale el evento; el plazo de 24 horas sigue corriendo
		if detenida:
			_escribir_c(nombre, estado=rc.DETENIDA, situacion=rc.situacion_contingencia(rc.DETENIDA, get_datetime(c.inicio)))
			bitacora.anotar("Contingencia detenida", c.empresa, detalle={"contingencia": nombre})
		return
	if not _dtes(nombre):
		eventos = _eventos(nombre)
		rechazados = frappe.db.count(DT, {"contingencia": nombre, "estado": RECHAZADO, "clase": ["!=", EVENTO]})
		_escribir_c(nombre, estado=rc.CERRADA,
			situacion=rc.situacion_contingencia(rc.CERRADA, get_datetime(c.inicio), rechazados=rechazados))
		bitacora.anotar("Contingencia cerrada" if eventos else "Contingencia cerrada sin evento", c.empresa,
			detalle={"contingencia": nombre, "eventos": [e.name for e in eventos]})
		return
	if detenida is None:
		detenida = bool(_dtes(nombre, transmision_detenida=1))
	estado = rc.estado_resumen([e.estado for e in _eventos(nombre)], detenida)
	if estado != c.estado:
		_escribir_c(nombre, estado=estado, situacion=rc.situacion_contingencia(estado, get_datetime(c.inicio)))
		if estado == rc.DETENIDA:
			bitacora.anotar("Contingencia detenida", c.empresa, detalle={"contingencia": nombre})


# --- Regularización ---


def regularizar(nombre):
	"""Consulta previa, eventos, lotes y su consulta, en ese orden. La revisión periódica lo retoma si se interrumpe."""
	c = frappe.db.get_value(CT, nombre, ["estado", "informe_requerido", "informe_fecha"], as_dict=True)
	if c.estado not in (rc.ENVIANDO, rc.EVENTO_RECHAZADO, rc.DETENIDA):
		return
	detenidos = _plazos(nombre)
	if c.informe_requerido and not c.informe_fecha:  # NCT 13.2.1.1: el informe técnico va antes del evento
		return
	if _consulta_previa(nombre):
		_enviar_eventos(nombre, detenidos)
	_enviar_lotes(nombre, detenidos)
	_consultar_lotes(nombre)
	_actualizar_estado(nombre)
	frappe.db.commit()


def _consulta_previa(nombre):
	"""Obligatoria antes del evento (PMH-05). False si alguna consulta no respondió: no se arma el evento todavía."""
	for d in _dtes(nombre, consultar_antes_evento=1, rechazo_004=0, evento=["is", "not set"]):
		salida, http, cuerpo = emision.consultar(d)
		if salida in (resp.PROCESADO, resp.RECHAZADO) or rc.no_lo_tiene(cuerpo):
			aplicar_consulta(d, salida, http, cuerpo)
		else:
			_anotar_error("Consulta en el MH", frappe.db.get_value(CT, nombre, "empresa"), d,
				{"motivo": "consulta previa al evento sin respuesta", "salida": salida, "http": http})
			return False
	return True


def _enviar_eventos(nombre, detenidos):
	for e in _eventos(nombre, estado=TRANSMITIENDO):  # sin respuesta: se reenvía el mismo evento firmado
		if not rc.vencido(_hora_sv(frappe.db.get_value(CT, nombre, "evento_hasta")),
				ahora_sv(), _hora_sv(frappe.db.get_value(CT, nombre, "prorroga_hasta"))):
			escribir(e.name, envios=cint(frappe.db.get_value(DT, e.name, "envios")) + 1, ultimo_envio=now_datetime())
			frappe.db.commit()
			transmitir_evento(e.name)
	pendientes = [d for d in _dtes(nombre, etapa_contingencia=rc.SIN_INFORMAR, evento=["is", "not set"],
		consultar_antes_evento=0, rechazo_004=0) if d not in detenidos]
	if not pendientes:
		return
	filas = frappe.get_all(DT, filters={"name": ["in", pendientes]}, fields=["name", "punto_de_venta", "fecha_emision",
		"hora_emision"])
	grupos = rc.agrupar([(f.punto_de_venta, _emision(f), f.name) for f in filas])
	faltan = set()
	for pdv, codigos in grupos:
		est = frappe.db.get_value("Punto de Venta DTE", pdv, "establecimiento")
		if not frappe.db.get_value("Establecimiento DTE", est, "responsable_nombre"):
			faltan.add(est)
			continue
		crear_evento(nombre, pdv, codigos)
	if faltan:
		datos.avisar(datos.administradores_y_tecnicos(), "[DTE-CONT-09] Establecimientos sin responsable",
			rc.msg_cont_09(sorted(faltan)), CT, nombre)
		frappe.db.commit()


def _emision(f):
	return datetime.datetime.combine(getdate(f.fecha_emision), emision._hora(f.hora_emision))


def _emisor_del_evento(empresa, pdv):
	c = frappe.db.get_value("Company", empresa, ["tax_id", "company_name", "phone_no", "email"], as_dict=True)
	p = frappe.db.get_value("Punto de Venta DTE", pdv, ["codigo_mh", "establecimiento"], as_dict=True)
	e = frappe.db.get_value("Establecimiento DTE", p.establecimiento, ["codigo_mh", "tipo_establecimiento",
		"responsable_nombre", "responsable_tipo_documento", "responsable_documento"], as_dict=True)
	tipo_doc = frappe.db.get_value("Tipo de documento de identificacion MH", e.responsable_tipo_documento, "codigo") or \
		e.responsable_tipo_documento
	tipo_est = frappe.db.get_value("Tipo de establecimiento MH", e.tipo_establecimiento, "codigo") or e.tipo_establecimiento
	return p.establecimiento, {"nit": lectura.solo_digitos(c.tax_id), "nombre": fe.texto(c.company_name),
		"nombreResponsable": fe.texto(e.responsable_nombre), "tipoDocResponsable": tipo_doc,
		"numeroDocResponsable": rc.numero_responsable(e.responsable_documento), "tipoEstablecimiento": tipo_est,
		"codEstableMH": e.codigo_mh, "codPuntoVentaMH": p.codigo_mh, "telefono": fe.texto(c.phone_no),
		"correo": fe.texto(c.email)}


def _armar_evento(nombre, pdv, codigos, codigo):
	c = frappe.db.get_value(CT, nombre, ["empresa", "ambiente", "inicio", "fin", "tipo_contingencia", "motivo"], as_dict=True)
	filas = frappe.get_all(DT, filters={"name": ["in", codigos]}, fields=["name", "tipo_dte", "fecha_emision",
		"hora_emision", "numero_control"])
	filas.sort(key=lambda f: (_emision(f), f.numero_control or ""))
	establecimiento, emisor = _emisor_del_evento(c.empresa, pdv)
	inicio, fin = rc.periodo(get_datetime(c.inicio), get_datetime(c.fin), [_emision(f) for f in filas])
	documento = rc.evento(AMBIENTES[c.ambiente], codigo, ahora_sv(), emisor, [(f.tipo_dte, f.name) for f in filas],
		inicio, fin, _tipo(c.tipo_contingencia), c.motivo)
	problemas = rc.problemas_evento(documento)
	if problemas:
		frappe.throw("DTE-JSON-01: El Evento de Contingencia no pasa el esquema del MH: " + "; ".join(
			f"{r}: {p}" for r, p in problemas[:5]))
	return c, establecimiento, documento


def crear_evento(nombre, pdv, codigos):
	"""Un evento por punto de venta (RF-132), guardado como registro DTE de tipo «Evento de Contingencia» (D2)."""
	codigo = str(uuid.uuid4()).upper()
	try:
		c, establecimiento, documento = _armar_evento(nombre, pdv, codigos, codigo)
		firmado = conexion.firmar(c.empresa, fe.compacto(documento), c.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		frappe.log_error(f"Evento de la contingencia {nombre}", str(e), CT, nombre)
		return None
	ahora = ahora_sv()
	_como_conector(frappe.get_doc({"doctype": DT, "codigo_generacion": codigo, "clase": EVENTO, "estado": TRANSMITIENDO,
		"empresa": c.empresa, "ambiente": c.ambiente, "documento_tipo": CT, "documento": nombre,
		"establecimiento": establecimiento, "punto_de_venta": pdv, "fecha_emision": ahora.date(),
		"hora_emision": ahora.strftime("%H:%M:%S"), "envios": 1, "ultimo_envio": now_datetime(), "copia_externa": None,
		"situacion": "Evento enviado al MH, esperando su respuesta.", "titulo": f"Evento de Contingencia · {nombre} · {pdv}",
		"version_conector": emision.__version__}).insert, ignore_permissions=True)
	h = conservacion.guardar(codigo, f"{codigo}.jws", firmado.encode())
	for d in codigos:
		escribir(d, evento=codigo)
	bitacora.anotar("Evento de contingencia", c.empresa, codigo, detalle={"contingencia": nombre, "punto_de_venta": pdv,
		"dte": codigos, "archivos": {f"{codigo}.jws": h}})
	frappe.db.commit()
	transmitir_evento(codigo)
	return codigo


def transmitir_evento(codigo):
	"""POST /fesv/contingencia (MT 4.4). Se clasifica por estado, no por HTTP. Un evento sin respuesta nunca se consulta,
	nunca inicia una contingencia y nunca se regenera: la revisión lo reenvía."""
	ev = frappe.db.get_value(DT, codigo, ["empresa", "ambiente", "documento", "envios"], as_dict=True)
	nit = lectura.solo_digitos(frappe.db.get_value("Company", ev.empresa, "tax_id"))
	firmado = conservacion.leer(codigo, f"{codigo}.jws").decode()
	http, r, token = emision.llamar_mh(ev.empresa, ev.ambiente, RUTA_EVENTO, {"nit": nit, "documento": firmado})
	salida = rc.clasificar_evento(http, None if token else r)
	ahora = ahora_sv()
	if salida == rc.SIN_RESPUESTA:
		escribir(codigo, situacion="Evento sin respuesta del MH: se reenvía en la próxima revisión.")
		bitacora.anotar("Evento de contingencia", ev.empresa, codigo, "Error", {"http": http,
			"salida": "credenciales" if token else "sin respuesta", "envio": cint(ev.envios)})
		frappe.db.commit()
		return salida
	archivo = f"{codigo}-respuesta.json"
	if conservacion._fila(codigo, archivo):
		conservacion.renombrar_anterior(codigo, archivo, "respuesta")
	hashes = {archivo: conservacion.guardar(codigo, archivo, json.dumps(r, ensure_ascii=False).encode())}
	observaciones = rc.observaciones_evento(r)
	repetido = salida == rc.RECHAZADO and cint(ev.envios) > 1 and rc.ya_lo_tenia(r, codigo)
	if salida == rc.RECIBIDO or repetido:
		procesado = resp.fecha_procesamiento(r.get("fechaHora")) or ahora
		escribir(codigo, estado=PROCESADO, sello=r.get("selloRecibido"), fecha_procesamiento=procesado,
			lotes_hasta=(ahora if repetido else procesado) + rc.PLAZO_LOTES, corregir_hasta=None,
			situacion="Evento recibido por el MH." if not repetido else
				"El MH ya lo tenía; el sello del primer envío no llegó.")
		for d in _dtes(ev.documento, evento=codigo):
			escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
		emision._observaciones(codigo, [(t, None, None) for t in observaciones if repetido])
	else:
		hasta = ahora + rc.PLAZO_CORRECCION
		escribir(codigo, estado=RECHAZADO, corregir_hasta=hasta, situacion=f"Rechazado por el MH: "
			f"{'; '.join(observaciones) if observaciones else 'sin motivo'}"[:140])
		emision._observaciones(codigo, [(t, None, None) for t in observaciones])
		textos = [frappe.utils.escape_html(t) for t in observaciones] or ["sin motivo"]
		datos.avisar(datos.administradores_y_tecnicos(), f"[DTE-CONT-03] Evento {codigo} rechazado",
			rc.msg_cont_03(ev.documento, codigo, textos, hasta), CT, ev.documento)
	bitacora.anotar("Evento de contingencia", ev.empresa, codigo, "Correcto" if salida == rc.RECIBIDO or repetido else
		"Error", {"estado": r.get("estado"), "mensaje": r.get("mensaje"), "sello": r.get("selloRecibido"),
		"repetido": repetido, "archivos": hashes})
	_actualizar_estado(ev.documento)
	frappe.db.commit()
	return salida


# --- Lotes (MT 3.4, 4.2.2 y 4.3.2) ---


def _enviar_lotes(nombre, detenidos):
	if cint(frappe.db.get_value(CT, nombre, "lotes_detenidos")):
		return
	for e in _eventos(nombre, estado=PROCESADO):
		filas = frappe.get_all(DT, filters={"evento": e.name, "estado": CONTINGENCIA, "etapa_contingencia": rc.INFORMADO,
			"rechazo_004": 0}, fields=["name", "fecha_emision", "hora_emision", "numero_control"])
		filas = [f for f in filas if f.name not in detenidos]
		filas.sort(key=lambda f: (_emision(f), f.numero_control or ""))
		for parte in rc.lotes([f.name for f in filas]):
			enviar_lote(nombre, e.name, parte)


def enviar_lote(nombre, evento, codigos):
	c = frappe.db.get_value(CT, nombre, ["empresa", "ambiente"], as_dict=True)
	id_envio = str(uuid.uuid4()).upper()
	documentos = [conservacion.leer(d, emision.jws_vigente(d)).decode() for d in codigos]
	lote = frappe.get_doc({"doctype": LT, "contingencia": nombre, "evento": evento, "estado": "Enviado", "id_envio": id_envio,
		"envio": now_datetime(), "dtes": [{"dte": d, "posicion": i, "resultado": "Pendiente"} for i, d in enumerate(codigos, 1)]})
	_como_conector(lote.insert, ignore_permissions=True)
	for d in codigos:
		escribir(d, etapa_contingencia=rc.EN_LOTE, lote=lote.name, situacion=rc.SITUACION_DTE[rc.EN_LOTE])
	bitacora.anotar("Lote", c.empresa, evento, detalle={"lote": id_envio, "dte": codigos, "envio": True})
	frappe.db.commit()
	nit = lectura.solo_digitos(frappe.db.get_value("Company", c.empresa, "tax_id"))
	http, r, token = emision.llamar_mh(c.empresa, c.ambiente, RUTA_LOTE,
		rc.cuerpo_lote(AMBIENTES[c.ambiente], id_envio, nit, documentos))
	salida, codigo_lote = rc.clasificar_lote(http, None if token else r)
	hashes = {}
	if isinstance(r, dict) and not token:
		archivo = f"lote-{id_envio}-envio.json"
		hashes[archivo] = conservacion.guardar(evento, archivo, json.dumps(r, ensure_ascii=False).encode())
	proxima = now_datetime() + rc.LOTE_PRIMERA_CONSULTA
	if salida == rc.RECIBIDO:
		_escribir_lote(lote.name, estado="Recibido por el MH", codigo_lote=codigo_lote, proxima_consulta=proxima,
			recepcion=resp.fecha_procesamiento(r.get("fhProcesamiento")), respuestas="\n".join(hashes))
	elif salida == rc.RECHAZADO:
		_escribir_lote(lote.name, estado="Rechazado completo", respuestas="\n".join(hashes))
		for d in codigos:
			escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
		_escribir_c(nombre, lotes_detenidos=1)
		motivo = frappe.utils.escape_html(str(r.get("descripcionMsg") or r.get("observaciones") or "sin motivo"))
		texto = rc.msg_cont_10(id_envio, motivo)
		datos.avisar(datos.tecnicos(), f"[DTE-CONT-10] Lote {id_envio} rechazado", texto, CT, nombre)
		datos.avisar(datos.administradores(), f"[DTE-CONT-10] Lote {id_envio} rechazado", texto, CT, nombre)
		bitacora.anotar("Lote rechazado completo", c.empresa, evento, "Error", {"lote": id_envio, "archivos": hashes})
	else:
		_escribir_lote(lote.name, estado="Envío sin respuesta", proxima_consulta=proxima)
	bitacora.anotar("Lote", c.empresa, evento, "Correcto" if salida == rc.RECIBIDO else "Error",
		{"lote": id_envio, "salida": salida, "codigoLote": codigo_lote, "archivos": hashes})
	frappe.db.commit()
	return lote.name


def _escribir_lote(nombre, **valores):
	_como_conector(frappe.db.set_value, LT, nombre, valores, update_modified=True)


def _consultar_lotes(nombre):
	ahora = now_datetime()
	# Un lote que sigue «Enviado» a los 10 minutos: el trabajo se cortó antes de la respuesta (reinicio, despliegue).
	for l in frappe.get_all(LT, filters={"contingencia": nombre, "estado": "Enviado",
			"envio": ["<", ahora - rc.LOTE_ENVIADO_CORTADO]}, pluck="name"):
		_escribir_lote(l, estado="Envío sin respuesta", proxima_consulta=ahora)
	frappe.db.commit()
	for l in frappe.get_all(LT, filters={"contingencia": nombre, "estado": ["in", ("Recibido por el MH",
			"Envío sin respuesta")], "proxima_consulta": ["<=", ahora]}, fields=["name", "estado", "codigo_lote", "evento",
			"envio", "recepcion"]):
		consultar_lote(l.name)


def _resultado(d, r):
	"""Resultado de un DTE en la consulta del lote: guarda como cualquier respuesta (004 incluido)."""
	if frappe.db.get_value(DT, d, "estado") != CONTINGENCIA:
		return
	emision.guardar_respuesta(d, 202, r)


def consultar_lote(lote):
	l = frappe.db.get_value(LT, lote, ["name", "estado", "codigo_lote", "evento", "envio", "contingencia", "id_envio"],
		as_dict=True)
	c = frappe.db.get_value(CT, l.contingencia, ["empresa", "ambiente"], as_dict=True)
	pendientes = frappe.get_all("DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, pluck="dte")
	if l.estado == "Recibido por el MH":
		http, r, token = emision.llamar_mh(c.empresa, c.ambiente, RUTA_CONSULTA_LOTE + l.codigo_lote)
		if isinstance(r, dict) and not token and http and http < 500:
			archivo = f"lote-{l.id_envio}-consulta.json"
			if conservacion._fila(l.evento, archivo):
				conservacion.renombrar_anterior(l.evento, archivo, "anterior")
			h = conservacion.guardar(l.evento, archivo, json.dumps(r, ensure_ascii=False).encode())
			bitacora.anotar("Lote", c.empresa, l.evento, detalle={"lote": l.id_envio, "consulta": True,
				"archivos": {archivo: h}})
			resultados = rc.resultados_lote(r)
			for d in pendientes:
				if d.upper() in resultados:
					_resultado(d, resultados[d.upper()])
			frappe.db.commit()
		sin_resultado = now_datetime() - get_datetime(l.envio) > rc.LOTE_SIN_RESULTADO
	else:
		sin_resultado = True  # envío sin respuesta: se consulta cada DTE
	if sin_resultado:
		for d in frappe.get_all("DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, pluck="dte"):
			if frappe.db.get_value(DT, d, "estado") != CONTINGENCIA:
				continue
			salida, http, cuerpo = emision.consultar(d)
			if salida in (resp.PROCESADO, resp.RECHAZADO):
				aplicar_consulta(d, salida, http, cuerpo)
			elif rc.no_lo_tiene(cuerpo):  # el MH no lo tiene: vuelve a «Informado en evento» y va en un lote nuevo
				escribir(d, etapa_contingencia=rc.INFORMADO, situacion=rc.SITUACION_DTE[rc.INFORMADO])
				_fila_lote(lote, d, "Sin resultado")
	_actualizar_filas(lote)
	frappe.db.commit()


def _fila_lote(lote, d, resultado):
	frappe.db.set_value("DTE de Lote DTE", {"parent": lote, "dte": d}, "resultado", resultado, update_modified=False)


def _actualizar_filas(lote):
	for fila in frappe.get_all("DTE de Lote DTE", filters={"parent": lote, "resultado": "Pendiente"}, fields=["name", "dte"]):
		estado = frappe.db.get_value(DT, fila.dte, "estado")
		if estado in (PROCESADO, RECHAZADO):
			frappe.db.set_value("DTE de Lote DTE", fila.name, "resultado", estado, update_modified=False)
	if frappe.db.exists("DTE de Lote DTE", {"parent": lote, "resultado": "Pendiente"}):
		_escribir_lote(lote, proxima_consulta=now_datetime() + rc.LOTE_CONSULTA_CADA)
	else:
		_escribir_lote(lote, estado="Consultado", proxima_consulta=None)


# --- Botones ---


def _solo_roles(nombre=None, empresa=None):
	"""El rol y, como en iniciar_contingencia, el permiso sobre la empresa (permisos de usuario por empresa)."""
	frappe.only_for(ROLES)
	empresa = empresa or (frappe.db.get_value(CT, nombre, "empresa") if nombre else None)
	if nombre and not empresa:
		frappe.throw("No existe esa contingencia.", frappe.DoesNotExistError)
	if empresa:
		frappe.has_permission(EMISOR, "read", empresa, throw=True)


@frappe.whitelist(methods=["POST"])
def iniciar_contingencia(empresa, tipo, motivo=None, hasta=None):
	"""Contingencia manual: la empresa sabe que no podrá transmitir aunque el conector no lo detecte."""
	_solo_roles()
	frappe.has_permission(EMISOR, "read", empresa, throw=True)
	ambiente = frappe.db.get_value(EMISOR, empresa, "ambiente")
	ahora = ahora_sv()
	hasta = get_datetime(hasta) if hasta else None
	datos.error(rc.error_contingencia_manual(tipo, motivo, hasta, ahora))
	if activa(empresa, ambiente):
		frappe.throw("Ya hay una contingencia Activa para esta empresa y ambiente.")
	return iniciar(empresa, ambiente, ahora, int(tipo), (motivo or "").strip() or None, frappe.session.user, hasta)


@frappe.whitelist(methods=["POST"])
def terminar_contingencia(nombre):
	_solo_roles(nombre)
	if frappe.db.get_value(CT, nombre, ["como", "estado"]) != ("Manual", rc.ACTIVA):
		frappe.throw("Solo se termina a mano una contingencia manual Activa.")
	terminar(nombre, frappe.session.user, "Contingencia terminada a mano")


@frappe.whitelist(methods=["POST"])
def cambiar_hasta(nombre, hasta=None):
	_solo_roles(nombre)
	c = frappe.db.get_value(CT, nombre, ["como", "estado", "empresa", "hasta"], as_dict=True)
	if (c.como, c.estado) != ("Manual", rc.ACTIVA):
		frappe.throw("«Hasta» solo se cambia en una contingencia manual Activa.")
	hasta = get_datetime(hasta) if hasta else None
	if hasta and hasta <= ahora_sv():
		frappe.throw("«Hasta» debe ser posterior a ahora.")
	_escribir_c(nombre, hasta=hasta)
	bitacora.anotar("Cambio de «Hasta»", c.empresa, detalle={"contingencia": nombre, "antes": c.hasta, "despues": hasta})
	frappe.db.commit()


def _adjuntar(url, nombre):
	"""El comprobante subido en el cuadro queda privado y adjunto al registro Contingencia DTE."""
	f = frappe.db.get_value("File", {"file_url": url, "owner": frappe.session.user}, ["name", "is_private",
		"attached_to_doctype", "attached_to_name"], as_dict=True) if url else None
	if not f:
		frappe.throw("Adjunta el comprobante.")
	if not f.is_private or (f.attached_to_doctype and (f.attached_to_doctype, f.attached_to_name) != (CT, nombre)):
		frappe.throw("El comprobante tiene que ser un archivo privado que subiste en este cuadro.")
	archivo = f.name
	_como_conector(frappe.db.set_value, "File", archivo, {"attached_to_doctype": CT, "attached_to_name": nombre})
	return url


@frappe.whitelist(methods=["POST"])
def confirmar_informe(nombre, fecha, comprobante):
	_solo_roles(nombre)
	c = frappe.db.get_value(CT, nombre, ["estado", "empresa", "inicio"], as_dict=True)
	if c.estado != rc.ESPERANDO_INFORME:
		frappe.throw("Esta contingencia no espera el informe técnico.")
	if not fecha:
		frappe.throw("Escribe la fecha de presentación del informe.")
	_escribir_c(nombre, informe_fecha=getdate(fecha), informe_comprobante=_adjuntar(comprobante, nombre),
		estado=rc.ENVIANDO, situacion=rc.situacion_contingencia(rc.ENVIANDO, get_datetime(c.inicio)))
	bitacora.anotar("Informe técnico confirmado", c.empresa, detalle={"contingencia": nombre, "fecha": fecha,
		"comprobante": comprobante})
	frappe.db.commit()
	encolar_regularizacion(nombre)


@frappe.whitelist(methods=["POST"])
def enviar_evento_de_nuevo(evento):
	"""El dato corregido entra en el evento, con el mismo código de generación (NCT 10, PMH-28)."""
	ev = frappe.db.get_value(DT, evento, ["clase", "estado", "documento", "punto_de_venta", "empresa", "corregir_hasta"],
		as_dict=True)
	if not ev:
		frappe.throw("No existe ese evento.", frappe.DoesNotExistError)
	_solo_roles(empresa=ev.empresa)
	if (ev.clase, ev.estado) != (EVENTO, RECHAZADO):
		frappe.throw("Solo se envía de nuevo un Evento de Contingencia rechazado.")
	if rc.vencido(_hora_sv(ev.corregir_hasta), ahora_sv(), _hora_sv(frappe.db.get_value(CT, ev.documento, "prorroga_hasta"))):
		frappe.throw("Venció el plazo para corregir el evento: registre la prórroga del MH primero.")
	for d in _dtes(ev.documento, evento=evento, documento_vigente="Contingencia"):  # se repite la consulta previa
		salida, http, cuerpo = emision.consultar(d)
		if salida in (resp.PROCESADO, resp.RECHAZADO):
			aplicar_consulta(d, salida, http, cuerpo, frappe.session.user)
		elif not rc.no_lo_tiene(cuerpo):
			frappe.throw("El MH no respondió la consulta previa de los DTE del evento. Intenta de nuevo en unos minutos.")
	codigos = _dtes(ev.documento, evento=evento)
	if not codigos:
		_actualizar_estado(ev.documento)
		frappe.db.commit()
		return
	c, _, documento = _armar_evento(ev.documento, ev.punto_de_venta, codigos, evento)
	firmado = conexion.firmar(c.empresa, fe.compacto(documento), c.ambiente)
	conservacion.renombrar_anterior(evento, f"{evento}.jws", "rechazado")
	h = conservacion.guardar(evento, f"{evento}.jws", firmado.encode())
	escribir(evento, estado=TRANSMITIENDO, envios=1, ultimo_envio=now_datetime(), corregir_hasta=ev.corregir_hasta,
		situacion="Evento corregido enviado al MH, esperando su respuesta.")
	bitacora.anotar("Evento de contingencia", ev.empresa, evento, detalle={"corregido": True, "dte": codigos,
		"archivos": {f"{evento}.jws": h}})
	frappe.db.commit()
	transmitir_evento(evento)


@frappe.whitelist(methods=["POST"])
def registrar_prorroga(nombre, fecha, referencia, nuevo_plazo, comprobante):
	_solo_roles(nombre)
	c = frappe.db.get_value(CT, nombre, ["estado", "empresa"], as_dict=True)
	if c.estado != rc.DETENIDA:
		frappe.throw("Solo se registra una prórroga en una contingencia detenida por plazo vencido.")
	nuevo_plazo = get_datetime(nuevo_plazo) if nuevo_plazo else None
	if not (fecha and (referencia or "").strip() and nuevo_plazo):
		frappe.throw("Completa la fecha de la autorización, la referencia, el nuevo plazo y el comprobante.")
	if nuevo_plazo <= ahora_sv():
		frappe.throw("El nuevo plazo debe ser posterior a ahora.")
	doc = frappe.get_doc(CT, nombre)
	fila = doc.append("prorrogas", {"fecha_autorizacion": getdate(fecha), "referencia": referencia.strip(),
		"nuevo_plazo": nuevo_plazo, "comprobante": _adjuntar(comprobante, nombre), "registrada_por": frappe.session.user})
	_como_conector(fila.db_insert)
	sin_informe = cint(doc.informe_requerido) and not doc.informe_fecha
	estado = rc.ESPERANDO_INFORME if sin_informe else rc.ENVIANDO
	_escribir_c(nombre, prorroga_hasta=nuevo_plazo, estado=estado, avisos="[]",
		situacion=rc.situacion_contingencia(estado, get_datetime(doc.inicio)))
	for d in _dtes(nombre, transmision_detenida=1):
		escribir(d, transmision_detenida=0)
	bitacora.anotar("Prórroga registrada", c.empresa, detalle={"contingencia": nombre, "fecha": fecha,
		"referencia": referencia, "nuevo_plazo": nuevo_plazo, "comprobante": comprobante})
	frappe.db.commit()
	encolar_regularizacion(nombre)


@frappe.whitelist(methods=["POST"])
def enviar_lotes_pendientes(nombre):
	_solo_roles(nombre)
	if not cint(frappe.db.get_value(CT, nombre, "lotes_detenidos")):
		frappe.throw("No hay lotes detenidos en esta contingencia.")
	_escribir_c(nombre, lotes_detenidos=0)
	bitacora.anotar("Lote", frappe.db.get_value(CT, nombre, "empresa"), detalle={"contingencia": nombre,
		"reanudado_por": frappe.session.user})
	frappe.db.commit()
	encolar_regularizacion(nombre)


@frappe.whitelist()
def resumen_emisor(empresa):
	"""Para el Emisor DTE: contingencias abiertas (la Activa primero), establecimientos sin responsable y DTE-CONT-12."""
	frappe.has_permission(EMISOR, "read", empresa, throw=True)
	abiertas = frappe.get_all(CT, filters={"empresa": empresa, "estado": ["in", ABIERTAS]}, fields=["name", "estado",
		"inicio", "como", "situacion"], order_by="inicio asc")
	abiertas.sort(key=lambda c: c.estado != rc.ACTIVA)
	return {"abiertas": abiertas, "sin_responsable": sin_responsable(empresa),
		"sin_revision": rc.msg_cont_12(ultima_revision()) if sin_revision() else None,
		"tipos": [_texto_tipo(t) for t in rc.TIPOS]}


@frappe.whitelist()
def resumen_contingencia(nombre):
	"""DTE afectados por estado y eventos con su estado y plazos, para el formulario Contingencia DTE."""
	frappe.has_permission(CT, "read", nombre, throw=True)
	from collections import Counter
	por_estado = Counter(frappe.get_all(DT, filters={"contingencia": nombre, "clase": ["!=", EVENTO]}, pluck="estado"))
	eventos = frappe.get_all(DT, filters={"clase": EVENTO, "documento_tipo": CT, "documento": nombre},
		fields=["name", "estado", "punto_de_venta", "sello", "corregir_hasta", "lotes_hasta", "situacion"],
		order_by="creation asc")
	return {"por_estado": por_estado, "eventos": eventos, "sin_revision": rc.msg_cont_12(ultima_revision())
		if sin_revision() else None}


def informe_de_contingencia(doc):
	"""Formato «Informe de contingencia»: base para el informe al MH, no lo reemplaza."""
	from html import escape

	from markupsafe import Markup

	frappe.only_for(ROLES)
	f = lambda v: rc.fecha(get_datetime(v)) if v else ""  # noqa: E731
	datos_c = [("Empresa", doc.empresa), ("Ambiente", doc.ambiente), ("Inicio", f(doc.inicio)),
		("Fin", f(doc.fin) or "en curso"), ("Tipo de contingencia", doc.tipo_contingencia), ("Motivo", doc.motivo or ""),
		("Cómo empezó", doc.como or "")]
	intentos = [(f(i.hora), f"{i.servicio}: {i.error}") for i in doc.get("intentos")]
	dtes = frappe.get_all(DT, filters={"contingencia": doc.name, "clase": ["!=", EVENTO]},
		fields=["name", "numero_control", "fecha_emision", "estado"], order_by="fecha_emision asc, name asc")

	def tabla(titulo, encabezado, filas):
		th = "".join(f"<th>{escape(h)}</th>" for h in encabezado)
		tr = "".join("<tr>" + "".join(f"<td>{escape(str(c or ''))}</td>" for c in fila) + "</tr>" for fila in filas)
		return f'<h3>{escape(titulo)}</h3><table class="table table-condensed table-bordered"><tr>{th}</tr>{tr}</table>'

	return Markup(f"<h2>Informe de contingencia {escape(doc.name)}</h2>"
		+ tabla("Datos", ("Dato", "Valor"), datos_c)
		+ tabla("Intentos fallidos", ("Hora", "Servicio y error"), intentos)
		+ tabla("DTE afectados", ("Código de generación", "Número de control", "Fecha", "Estado"),
			[(d.name, d.numero_control, d.fecha_emision, d.estado) for d in dtes]))
