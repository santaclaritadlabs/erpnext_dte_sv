"""Reintentos y contingencia (ESP-008): consulta y reenvío del MT 3.3, la contingencia y su registro, la emisión y
regeneración en contingencia, los plazos y la revisión periódica. El evento y los lotes están en regularizacion.py, y
lo que hace una persona desde los formularios, en contingencia_botones.py.

Las reglas puras están en reglas/contingencia.py."""

import json
import time

import frappe
from frappe.utils import cint, get_datetime, get_fullname, now_datetime

from erpnext_dte_sv import (
	bitacora,
	conexion,
	conservacion,
	datos,
	lectura,
	registro,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DE_ORIGEN,
	DT,
	EVENTO,
	PENDIENTE,
	RECHAZADO,
	TRANSMITIENDO,
	escribir,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas import validacion
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible

CT = "Contingencia DTE"
EMISOR = "Emisor DTE"
ULTIMA_REVISION = "erpnext_dte_sv_ultima_revision"
ABIERTAS = (rc.ACTIVA, rc.ESPERANDO_INFORME, rc.ENVIANDO, rc.EVENTO_RECHAZADO, rc.DETENIDA)


def como_conector(fn, *args, **kw):
	frappe.flags.dte_conector = True
	try:
		return fn(*args, **kw)
	finally:
		frappe.flags.dte_conector = False


def escribir_contingencia(nombre, **valores):
	como_conector(frappe.db.set_value, CT, nombre, valores, update_modified=True)


def codigo_del_tipo(texto):
	return int(str(texto).split(" ", 1)[0])


def texto_del_tipo(tipo):
	return f"{int(tipo)} · {rc.TIPOS[int(tipo)]}"


def hora_sv(valor):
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
	return codigo_del_tipo(tipo), motivo


def iniciar(
	empresa,
	ambiente,
	inicio,
	tipo=rc.TIPO_AUTOMATICO,
	motivo=None,
	quien=None,
	hasta=None,
	intento_fallido=None,
):
	"""Inicia la contingencia, o devuelve la Activa si ya hay una: solo una por emisor y ambiente. Hace commit."""
	frappe.db.get_value(EMISOR, empresa, "name", for_update=True)  # una sola a la vez
	existente = activa(empresa, ambiente)
	if existente:
		return existente
	doc = frappe.get_doc(
		{
			"doctype": CT,
			"empresa": empresa,
			"ambiente": ambiente,
			"estado": rc.ACTIVA,
			"como": "Manual" if quien else "Automática",
			"iniciada_por": quien,
			"inicio": inicio,
			"hasta": hasta,
			"tipo_contingencia": texto_del_tipo(tipo),
			"motivo": motivo if int(tipo) == rc.TIPO_OTRO else None,
			"situacion": rc.situacion_contingencia(rc.ACTIVA, inicio, manual=bool(quien)),
			"avisos": "[]",
		}
	)
	if intento_fallido:
		doc.append(
			"intentos",
			{"hora": ahora_sv(), "servicio": intento_fallido[0], "error": intento_fallido[1][:500]},
		)
	como_conector(doc.insert, ignore_permissions=True)
	bitacora.anotar(
		"Contingencia iniciada",
		empresa,
		detalle={
			"contingencia": doc.name,
			"inicio": inicio,
			"tipo": int(tipo),
			"motivo": doc.motivo,
			"como": doc.como,
			"hasta": hasta,
		},
		usuario=quien or registro.CONECTOR,
	)
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[DTE-CONT-01] Contingencia {doc.name}",
		rc.msg_cont_01(doc.name, inicio, tipo, get_fullname(quien) if quien else None),
		CT,
		doc.name,
	)
	frappe.db.commit()
	return doc.name


def anotar_error(tipo, empresa, dte, detalle):
	"""Un error que se repite en cada revisión (credenciales rechazadas, MH sin responder) se anota al empezar, no cada
	5 minutos: si la última línea del DTE ya es ese mismo error, no se agrega otra. Hace commit."""
	ultima = frappe.get_all(
		"Bitacora DTE", filters={"dte": dte}, fields=["tipo", "resultado"], order_by="numero desc", limit=1
	)
	if ultima and (ultima[0].tipo, ultima[0].resultado) == (tipo, "Error"):
		return
	bitacora.anotar(tipo, empresa, dte, "Error", detalle)
	frappe.db.commit()


def _intento(nombre, servicio, error):
	doc = frappe.get_doc(CT, nombre)
	fila = doc.append(
		"intentos", {"hora": ahora_sv(), "servicio": servicio, "error": (error or "sin respuesta")[:500]}
	)
	como_conector(fila.db_insert)


def terminar(nombre, usuario=registro.CONECTOR, tipo_linea="Contingencia terminada"):
	"""Registra el fin bajo el mismo bloqueo que la emisión: desde aquí ninguna venta se emite en contingencia. Hace commit."""
	c = frappe.db.get_value(
		CT,
		{"name": nombre, "estado": rc.ACTIVA},
		["name", "empresa", "inicio"],
		as_dict=True,
		for_update=True,
	)
	if not c:
		return False
	fin = ahora_sv()
	informe = rc.necesita_informe(get_datetime(c.inicio), fin)
	estado = rc.ESPERANDO_INFORME if informe else rc.ENVIANDO
	escribir_contingencia(
		nombre,
		fin=fin,
		estado=estado,
		evento_hasta=fin + rc.PLAZO_EVENTO,
		informe_requerido=int(informe),
		situacion=rc.situacion_contingencia(estado, get_datetime(c.inicio)),
	)
	bitacora.anotar(tipo_linea, c.empresa, detalle={"contingencia": nombre, "fin": fin}, usuario=usuario)
	frappe.db.commit()
	encolar_regularizacion(nombre)
	registro.revisar_invalidaciones()  # empiezan a correr las 24 horas para las que esperaban (NCT 9, cuadro 5)
	return True


def encolar_regularizacion(nombre):
	# Cola short: tiene su propio worker en producción; en long esperaría detrás de las copias y de la verificación de la
	# bitácora (hasta 1 h), y en default frenaría la emisión.
	frappe.enqueue(
		"erpnext_dte_sv.regularizacion.regularizar",
		queue="short",
		job_id=f"dte-regularizar-{nombre}",
		deduplicate=True,
		timeout=rc.TIEMPO_DEL_TRABAJO,
		nombre=nombre,
	)


# --- Reintentos (MT 3.3) ---


def _primer_envio(nombre):
	"""Hora del primer envío del DTE, de la bitácora: el inicio de una contingencia automática."""
	fechas = frappe.get_all(
		"Bitacora DTE",
		filters={"dte": nombre, "tipo": "Transmisión"},
		pluck="fecha",
		order_by="numero asc",
		limit=1,
	)
	return get_datetime(fechas[0]) if fechas else ahora_sv()


def reintentar(nombre):
	"""Trabajo de reintentos: pausa de 10 s y consulta; si el MH no lo tiene, reenvía el mismo archivo firmado, hasta tres
	envíos en total; si aun así no hay respuesta, pasa a contingencia. Hace commit."""
	for _ in range(2 * rc.MAX_ENVIOS):  # tope de vueltas: cada vuelta consulta y, como mucho, reenvía una vez
		dte = frappe.db.get_value(
			DT,
			nombre,
			["estado", "empresa", "ambiente", "tipo_dte", "envios", "rechazo_004", "clase"],
			as_dict=True,
		)
		if not dte or dte.estado != TRANSMITIENDO or dte.rechazo_004 or dte.clase not in DE_ORIGEN:
			return
		# ESP-008 1.1, DTE en vuelo: si otro DTE ya inició la contingencia, este pasa directo, sin pausa ni consulta; la
		# consulta previa al evento detecta si el MH selló el original.
		if dte.tipo_dte in rc.ADMITEN and activa(dte.empresa, dte.ambiente):
			_a_contingencia(nombre)
			return
		time.sleep(rc.PAUSA)
		salida, http, cuerpo = transmision.consultar(nombre)
		paso = rc.siguiente_paso(salida, cint(dte.envios))
		if paso == rc.GUARDAR:
			transmision.guardar_resultado(nombre, salida, cuerpo, de_consulta=True)
			return
		bitacora.anotar(
			"Consulta en el MH",
			dte.empresa,
			nombre,
			"Error",
			{
				"http": http,
				"salida": salida,
				"codigoMsg": cuerpo.get("codigoMsg") if isinstance(cuerpo, dict) else None,
				"envios": cint(dte.envios),
			},
		)
		frappe.db.commit()
		if (
			paso == rc.DETENER
		):  # credenciales: el aviso es de ESP-006; la revisión lo retoma cuando estén corregidas
			return
		if paso == rc.CONTINGENCIA:
			_a_contingencia(nombre)
			return
		envios = cint(dte.envios) + 1
		escribir(nombre, envios=envios, ultimo_envio=now_datetime())
		bitacora.anotar("Reenvío", dte.empresa, nombre, detalle={"envio": envios})
		frappe.db.commit()
		http, cuerpo, token = transmision.enviar(nombre)
		if resp.clasificar(http, cuerpo, token)[0] in (resp.PROCESADO, resp.RECHAZADO):
			transmision.guardar_respuesta(nombre, http, cuerpo)
			return
		bitacora.anotar(
			"Respuesta del MH",
			dte.empresa,
			nombre,
			"Error",
			{"http": http, "envio": envios, "salida": "token" if token else "sin respuesta"},
		)
		frappe.db.commit()
		if token:
			return


def reanudar(nombre):
	"""El DTE que esperaba el servicio sin contingencia vuelve a los reintentos: consulta primero, porque puede que el MH ya lo
	tenga, y si no, reenvía el mismo archivo firmado. Hace commit."""
	escribir(
		nombre,
		estado=TRANSMITIENDO,
		envios=1,
		ultimo_envio=now_datetime(),
		situacion="Sin respuesta del MH: el conector lo consulta y lo reenvía solo.",
		motivo_espera=None,
	)
	frappe.db.commit()
	transmision.encolar_reintentos(nombre)


def _a_contingencia(nombre):
	"""Tres envíos sin respuesta: inicia la contingencia y regenera el DTE; el que no la admite espera en Pendiente. Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "ambiente", "tipo_dte"], as_dict=True)
	if dte.tipo_dte not in rc.ADMITEN:
		escribir(nombre, estado=PENDIENTE, situacion=rc.SIN_SERVICIO, motivo_espera=rc.SIN_SERVICIO)
		frappe.db.commit()
		return
	cont = iniciar(
		dte.empresa,
		dte.ambiente,
		_primer_envio(nombre),
		intento_fallido=(
			"recepción y consulta",
			f"DTE {nombre}: sin respuesta después de {rc.MAX_ENVIOS} envíos",
		),
	)
	regenerar(nombre, cont)


def regenerar(nombre, cont):
	"""RNF-023: una sola vez, desde el documento firmado original, cambiando solo los cuatro campos de contingencia.
	El original se conserva: puede que el MH sí lo haya recibido. Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente"], as_dict=True, for_update=True)
	if dte.estado != TRANSMITIENDO or conservacion.existe(nombre, f"{nombre}-contingencia.jws"):
		return
	tipo, motivo = tipo_y_motivo(cont)
	original = conservacion.leer(nombre, f"{nombre}.jws").decode()
	contenido = rd.compacto(rc.regenerado(rd.leer(conservacion.contenido_firmado(original)), tipo, motivo))
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:  # no debería pasar: solo cambian cuatro campos del esquema; queda a la vista y en el registro de errores
		frappe.log_error(
			f"DTE {nombre}: el regenerado no pasa la validación", validacion.mensaje(problemas), DT, nombre
		)
		return
	try:
		firmado = conexion.firmar(dte.empresa, contenido, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		escribir(
			nombre,
			situacion=f"Sin respuesta del MH y sin poder firmar en contingencia: {frappe.utils.strip_html(str(e))}"[
				:140
			],
		)
		frappe.db.commit()
		return
	h = conservacion.guardar(nombre, f"{nombre}-contingencia.jws", firmado.encode())
	escribir(
		nombre,
		estado=CONTINGENCIA,
		etapa_contingencia=rc.SIN_INFORMAR,
		contingencia=cont,
		consultar_antes_evento=1,
		documento_vigente=registro.VIGENTE_CONTINGENCIA,
		situacion=rc.SITUACION_DTE[rc.SIN_INFORMAR],
	)
	bitacora.anotar(
		"Regeneración en contingencia",
		dte.empresa,
		nombre,
		detalle={"contingencia": cont, "archivos": {f"{nombre}-contingencia.jws": h}},
	)
	frappe.db.commit()
	despues_de_emitir(nombre)


def despues_de_emitir(nombre):
	"""Entrega sin sello, aviso a la pantalla de caja y aviso si la revisión periódica no corre (DTE-CONT-12)."""
	registro.encolar_entrega(nombre)
	tipo, doc, usuario, empresa = frappe.db.get_value(
		DT, nombre, ["documento_tipo", "documento", "validado_por", "empresa"]
	)
	frappe.publish_realtime(
		"dte_contingencia", {"dte": nombre, "factura": doc, "doctype": tipo}, user=usuario
	)
	_avisar_sin_revision(empresa)


# --- Rechazo por repetido (004) y respuesta de una consulta ---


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
		datos.avisar(
			datos.administradores_y_tecnicos(), "[DTE-CONT-09] Establecimientos sin responsable", texto
		)


# --- Revisión periódica ---


def revisar():
	"""Cada 5 minutos (entre 4 y 8 por el programador de Frappe): envíos interrumpidos, 004 por confirmar, prueba de
	conexión, plazos y regularización de cada contingencia abierta. Hace commit."""
	frappe.db.set_global(ULTIMA_REVISION, str(ahora_sv()))
	frappe.db.commit()
	limite = now_datetime() - rc.INTERRUMPIDO
	for nombre in frappe.get_all(
		DT,
		filters={
			"estado": TRANSMITIENDO,
			"clase": ["in", DE_ORIGEN],
			"rechazo_004": 0,
			"ultimo_envio": ["<", limite],
		},
		pluck="name",
	):
		transmision.encolar_reintentos(nombre)
	for nombre in frappe.get_all(
		DT, filters={"rechazo_004": 1, "estado": ["in", (TRANSMITIENDO, CONTINGENCIA)]}, pluck="name"
	):
		_confirmar_004(nombre)
	for c in frappe.get_all(CT, filters={"estado": ["in", ABIERTAS]}, pluck="name"):
		try:
			if frappe.db.get_value(CT, c, "estado") == rc.ACTIVA:
				_probar(c)
			else:
				plazos(c)
				encolar_regularizacion(c)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(f"Revisión de la contingencia {c}", reference_doctype=CT, reference_name=c)


def _confirmar_004(nombre):
	salida, _, cuerpo = transmision.consultar(nombre)
	decision = rc.decision_004(salida, cuerpo)
	if decision == rc.POR_CONFIRMAR_004:
		return
	escribir(nombre, rechazo_004=0)
	if decision == rc.REAL_004:
		r = (
			json.loads(conservacion.leer(nombre, f"{nombre}-respuesta.json"))
			if conservacion.existe(nombre, f"{nombre}-respuesta.json")
			else None
		)
		if r and str(r.get("codigoMsg")) == resp.CODIGO_DUPLICADO:
			transmision.guardar_resultado(nombre, resp.RECHAZADO, r, de_consulta=True)
			return
		# El 004 llegó en un lote y no se guardó aparte: se guarda la consulta (999) junto al rechazo.
		transmision.guardar_resultado(
			nombre,
			resp.RECHAZADO,
			{
				**(cuerpo or {}),
				"estado": "RECHAZADO",
				"codigoMsg": resp.CODIGO_DUPLICADO,
				"descripcionMsg": "YA EXISTE UN REGISTRO CON ESE VALOR (004 confirmado: el MH no tiene este código)",
			},
			de_consulta=True,
		)
		return
	transmision.resolver_004(nombre, {"descripcionMsg": "004 por confirmar"})


def ultima_revision():
	valor = frappe.db.get_global(ULTIMA_REVISION)
	return get_datetime(valor) if valor else None


def sin_revision():
	"""True si hay una contingencia abierta y la revisión periódica no corre hace más de 15 minutos (DTE-CONT-12)."""
	ultima = ultima_revision()
	return bool(frappe.db.exists(CT, {"estado": ["in", ABIERTAS]})) and (
		not ultima or ahora_sv() - ultima > rc.SIN_REVISION
	)


def _avisar_sin_revision(empresa):
	if sin_revision():
		texto = rc.msg_cont_12(ultima_revision())
		datos.avisar(
			datos.administradores_y_tecnicos(),
			"[DTE-CONT-12] La revisión periódica no corre",
			texto,
			EMISOR,
			empresa,
		)


def _prueba(empresa, ambiente):
	"""(responde, error): consulta de un código que el MH nunca recibió (CODIGO_DE_PRUEBA)."""
	nit = datos.nit(empresa)
	http, r, token = conexion.llamar_mh(
		empresa,
		ambiente,
		transmision.RUTA_CONSULTA,
		{"nitEmisor": nit, "tdte": "01", "codigoGeneracion": rc.CODIGO_DE_PRUEBA},
	)
	if rc.mh_responde(http, r, token):
		return True, None
	return (
		False,
		"credenciales rechazadas" if token else f"sin respuesta (HTTP {http})" if http else "sin respuesta",
	)


def _probar(nombre):
	"""Prueba de conexión de una contingencia Activa (NCT 13.2.1; RF-131). Hace commit."""
	c = frappe.db.get_value(
		CT,
		nombre,
		["empresa", "ambiente", "como", "hasta", "inicio", "ultimo_recordatorio", "avisos"],
		as_dict=True,
	)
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
	que = rc.manual_que_hacer(hora_sv(c.hasta), ahora, True, hora_sv(c.ultimo_recordatorio))
	if que == rc.TERMINAR and terminar(nombre):
		quien = frappe.db.get_value(CT, nombre, "iniciada_por")
		datos.avisar(
			sorted(set(datos.administradores()) | ({quien} if quien else set())),
			f"[DTE-CONT-11] Contingencia {nombre} terminada",
			rc.msg_cont_11(nombre),
			CT,
			nombre,
		)
	elif que == rc.RECORDAR:
		escribir_contingencia(nombre, ultimo_recordatorio=ahora)
		# El aviso se repite cada hora: el asunto lleva la hora para que no lo frene la regla de una vez al día.
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-CONT-08] Contingencia {nombre} · {ahora:%d/%m %H:%M}",
			rc.msg_cont_08(nombre),
			CT,
			nombre,
		)
	frappe.db.commit()


def _avisos(nombre):
	return set(json.loads(frappe.db.get_value(CT, nombre, "avisos") or "[]"))


def _avisar_una_vez(nombre, clave, codigo, texto, usuarios=None):
	"""Un aviso por plazo y por causa, aunque pasen días."""
	enviados = _avisos(nombre)
	if clave in enviados:
		return
	escribir_contingencia(nombre, avisos=json.dumps(sorted(enviados | {clave})))
	datos.avisar(
		usuarios or datos.administradores_y_tecnicos(), f"[{codigo}] Contingencia {nombre}", texto, CT, nombre
	)


# --- Plazos (MF VIII; NCT 13.2; RF-138) ---


def eventos_de(nombre, **filtros):
	return frappe.get_all(
		DT,
		filters={"clase": EVENTO, "documento_tipo": CT, "documento": nombre, **filtros},
		fields=["name", "estado", "corregir_hasta", "lotes_hasta", "punto_de_venta"],
		order_by="creation asc",
	)


def dtes_de(nombre, **filtros):
	return frappe.get_all(
		DT,
		filters={"contingencia": nombre, "estado": CONTINGENCIA, "clase": ["in", DE_ORIGEN], **filtros},
		pluck="name",
	)


def plazos(nombre):
	"""Avisos a las 6 horas y detención al vencer: por contingencia para los DTE sin evento sellado, por evento para la
	corrección y los lotes. Nada se envía fuera de plazo; los DTE detenidos llevan la marca «Transmisión detenida». Hace commit."""
	c = frappe.db.get_value(CT, nombre, ["evento_hasta", "prorroga_hasta"], as_dict=True)
	ahora, prorroga = ahora_sv(), hora_sv(c.prorroga_hasta)
	eventos = [
		(e.name, e.estado, hora_sv(e.corregir_hasta), hora_sv(e.lotes_hasta)) for e in eventos_de(nombre)
	]
	evento_de = {d: frappe.db.get_value(DT, d, "evento") for d in dtes_de(nombre)}
	detenidos = set()
	for clave, que, plazo, afectados in rc.plazos(hora_sv(c.evento_hasta), eventos, evento_de):
		if not afectados or not plazo:
			continue
		if rc.vencido(plazo, ahora, prorroga):
			detenidos.update(afectados)
			_avisar_una_vez(nombre, f"vencido-{clave}", "DTE-CONT-05", rc.msg_cont_05(nombre, que))
		elif rc.toca_aviso(plazo, ahora, prorroga):
			_avisar_una_vez(
				nombre,
				f"aviso-{clave}",
				"DTE-CONT-04",
				rc.msg_cont_04(nombre, que, max(plazo, prorroga or plazo)),
			)
	for d in dtes_de(nombre):
		marca = int(d in detenidos)
		if cint(frappe.db.get_value(DT, d, "transmision_detenida")) != marca:
			escribir(d, transmision_detenida=marca)
	actualizar_estado(nombre, detenida=bool(detenidos))
	frappe.db.commit()
	return detenidos


def actualizar_estado(nombre, detenida=None):
	c = frappe.db.get_value(CT, nombre, ["estado", "empresa", "inicio"], as_dict=True)
	if c.estado in (rc.ACTIVA, rc.CERRADA):
		return
	if (
		c.estado == rc.ESPERANDO_INFORME
	):  # sin informe no sale el evento; el plazo de 24 horas sigue corriendo
		if detenida:
			escribir_contingencia(
				nombre,
				estado=rc.DETENIDA,
				situacion=rc.situacion_contingencia(rc.DETENIDA, get_datetime(c.inicio)),
			)
			bitacora.anotar("Contingencia detenida", c.empresa, detalle={"contingencia": nombre})
		return
	if not dtes_de(nombre):
		eventos = eventos_de(nombre)
		rechazados = frappe.db.count(
			DT, {"contingencia": nombre, "estado": RECHAZADO, "clase": ["in", DE_ORIGEN]}
		)
		escribir_contingencia(
			nombre,
			estado=rc.CERRADA,
			situacion=rc.situacion_contingencia(rc.CERRADA, get_datetime(c.inicio), rechazados=rechazados),
		)
		bitacora.anotar(
			"Contingencia cerrada" if eventos else "Contingencia cerrada sin evento",
			c.empresa,
			detalle={"contingencia": nombre, "eventos": [e.name for e in eventos]},
		)
		return
	if detenida is None:
		detenida = bool(dtes_de(nombre, transmision_detenida=1))
	estado = rc.estado_resumen([e.estado for e in eventos_de(nombre)], detenida)
	if estado != c.estado:
		escribir_contingencia(
			nombre, estado=estado, situacion=rc.situacion_contingencia(estado, get_datetime(c.inicio))
		)
		if estado == rc.DETENIDA:
			bitacora.anotar("Contingencia detenida", c.empresa, detalle={"contingencia": nombre})
