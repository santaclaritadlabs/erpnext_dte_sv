"""Recuperar el JSON original de un DTE que ERPNext perdió (ESP-022): «Subir DTE», los de la nube y los que quedan «Por comprobar»
porque el MH no contestó. Un sello se guarda solo junto al archivo que lo recibió."""

import frappe
from frappe.utils import cstr, getdate

from erpnext_dte_sv import (
	agentes,
	archivos,
	bitacora,
	conexion,
	datos,
	emision_validar,
	invalidados,
	numeracion,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONTINGENCIA,
	DE_ORIGEN,
	DESCARTADO,
	DOCUMENTO,
	DT,
	EVENTO_DE_RETORNO,
	PENDIENTE,
	TRANSMITIENDO,
	VIGENTE_ORIGINAL,
	del_documento_firmado,
	destinatarios_con_quien_valido,
	encolar_emision,
	escribir,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import originales as reglas
from erpnext_dte_sv.reglas import recuperacion as rr
from erpnext_dte_sv.reglas.archivo import SUFIJO_RECHAZADO
from erpnext_dte_sv.reglas.bitacora import DTE_RECUPERADO
from erpnext_dte_sv.reglas.configuracion import RETORNO, titulo
from erpnext_dte_sv.reglas.correlativo import NUM_04, NUM_05, SITUACION_POR_COMPROBAR
from erpnext_dte_sv.reglas.formatos import solo_digitos

EN_CAMINO = (PENDIENTE, TRANSMITIENDO, CONTINGENCIA)


# --- «Subir DTE» ---


@frappe.whitelist(methods=["POST"])
def subir():
	"""Un archivo de «Subir DTE», que entrega el cargador de archivos de Frappe. Devuelve archivo, situacion, texto y dte. Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	archivo = cstr(frappe.local.uploaded_filename)
	situacion, texto, dte = _subir(archivo, frappe.local.uploaded_file or b"")
	return {"archivo": archivo, "situacion": situacion, "texto": texto, "dte": dte}


def _subir(archivo, contenido):
	if invalidacion := reglas.leer_invalidacion(contenido):
		return _subir_invalidacion(archivo, invalidacion)
	original, error = reglas.leer(archivo, contenido)
	if error:
		return reglas.NO_SE_GUARDO, error, None
	empresa = _empresa_de(original)
	error = _error_de_origen(archivo, empresa, original)
	if error:
		return reglas.NO_SE_GUARDO, error, None
	situacion = recuperar(original, empresa)
	if situacion == reglas.NO_SE_GUARDO:
		return situacion, _por_que_no(original), None
	return situacion, original.nombre, original.codigo


def _subir_invalidacion(archivo, ev):
	empresa = frappe.db.get_value(DT, ev.invalidado, "empresa") or next(iter(_empresas(ev.nit)), None)
	error = (
		_error_de_origen(archivo, empresa, ev)
		or (None if ev.sello else reglas.error_sin_sello(archivo))
		or invalidados.error_al_subir(archivo, ev, empresa)
	)
	if error:
		return reglas.NO_SE_GUARDO, error, None
	return invalidados.guardar(ev, empresa), ev.nombre, ev.codigo


def _error_de_origen(archivo, empresa, o):
	"""Por qué el archivo no es de un documento que la empresa firmó en el ambiente que usa. o: un Original o una Invalidacion."""
	if not empresa or solo_digitos(o.nit) != datos.nit(empresa):
		return reglas.error_de_empresa(archivo, o.nit)
	frappe.has_permission("Emisor DTE", "read", empresa, throw=True)
	suyo = frappe.db.get_value("Emisor DTE", empresa, "ambiente")
	error = reglas.error_de_ambiente(archivo, empresa, o.ambiente, suyo)
	if not error and not conexion.lo_firmo(empresa, suyo, o.jws):
		error = reglas.error_de_firma(archivo, empresa)
	return error


def _empresas(nit):
	"""Las que emiten DTE con ese NIT."""
	nit = solo_digitos(nit)
	return [e for e in frappe.get_all("Emisor DTE", pluck="name") if datos.nit(e) == nit]


def _empresa_de(original):
	"""La empresa de ese NIT que emite DTE. Si son varias, la que tiene el punto de venta del DTE."""
	suyas = _empresas(original.nit)
	return next((e for e in suyas if _punto_de_venta(original, e)[1]), suyas[0] if suyas else None)


def _punto_de_venta(original, empresa):
	"""(establecimiento, punto de venta) del DTE, estén activos o no; None el que ya no está."""
	est = frappe.db.get_value(
		"Establecimiento DTE", {"emisor": empresa, "codigo_mh": original.establecimiento}
	)
	pdv = est and frappe.db.get_value(
		"Punto de Venta DTE", {"establecimiento": est, "codigo_mh": original.punto_de_venta}
	)
	return est, pdv


def _por_que_no(original):
	if frappe.db.get_value(DT, {"name": original.codigo, "estado": ["in", EN_CAMINO]}, "documento"):
		return reglas.msg_lo_envia_erpnext(original.nombre)
	return _no_vale(original.nombre, original.fecha)


def _no_vale(numero, fecha):
	return reglas.msg_no_vale(numero, getdate(fecha), ahora_sv().date())


def _avisar_al_contador(empresa, numero, fecha):
	"""Facturar hoy una venta de otro mes que ya se declaró declara dos veces su IVA."""
	if not reglas.de_otro_mes(getdate(fecha), ahora_sv().date()):
		return
	usuarios = [*datos.contadores(), *datos.administradores()]
	asunto = f"[{reglas.NUM_06}] Revisar si ya se declaró: {numero}"
	datos.avisar(usuarios, asunto, _no_vale(numero, fecha), "Emisor DTE", empresa)


# --- Guardarlo ---


def recuperar(original, empresa, clave=None):
	"""Le pregunta al MH por el DTE y, si lo tiene sellado, lo guarda con su sello. Si el MH no contesta, lo guarda «Por comprobar»; si no lo
	tiene, no guarda nada. Tampoco toca el que ERPNext todavía envía. clave: dónde está el documento firmado en la nube. Devuelve la situación.
	Hace commit."""
	if frappe.db.get_value(DT, original.codigo, "estado") in reglas.FINALES:
		return reglas.YA_ESTABA
	if clave and _error_de_origen(clave, empresa, original):
		return reglas.NO_SE_GUARDO
	# Antes de bloquear el registro: pedir el token confirma la transacción.
	salida, _, r = transmision.consultar_codigo(original.codigo, empresa, original.ambiente, original.tipo)
	respuesta = reglas.respuesta(salida, r)
	estado, factura = frappe.db.get_value(DT, original.codigo, ["estado", "documento"], for_update=True) or (
		None,
		None,
	)
	if estado in reglas.FINALES:
		return reglas.YA_ESTABA
	if reglas.lo_envia_erpnext(respuesta=respuesta, estado=estado, con_factura=bool(factura)):
		frappe.db.commit()
		return reglas.NO_SE_GUARDO
	if respuesta == reglas.NO_VALE:
		_avisar_al_contador(empresa, original.nombre, original.fecha)
		frappe.db.commit()
		return reglas.NO_SE_GUARDO
	_guardar(original, empresa, clave)
	numeracion.detener_si_va_atrasada(original.codigo)
	if respuesta == reglas.SIN_RESPUESTA:
		frappe.db.commit()
		return reglas.POR_COMPROBAR
	_sellar(original.codigo, salida, r)
	return reglas.RECUPERADO


def _guardar(o, empresa, clave):
	"""El registro DTE con su documento firmado original, todavía sin sello. Si ERPNext tenía otro archivo de ese DTE, lo conserva con otro
	nombre."""
	estado = {"estado": PENDIENTE, "recuperado": 1, "situacion": SITUACION_POR_COMPROBAR, "envios": 1}
	if frappe.db.exists(DT, o.codigo):
		escribir(
			o.codigo,
			**estado,
			documento_vigente=VIGENTE_ORIGINAL,
			etapa_contingencia=None,
			transmision_detenida=0,
			rechazo_004=0,
			consultar_antes_evento=0,
			corregir_hasta=None,
		)
	else:
		_insertar(o, empresa, estado)
	dte = frappe.db.get_value(DT, o.codigo, ["tipo_dte", "receptor"], as_dict=True)
	escribir(o.codigo, **del_documento_firmado(dte, o.numero, o.documento) | {"motivo_espera": NUM_05})
	jws = f"{o.codigo}.jws"
	if not archivos.existe(o.codigo, jws) or archivos.leer(o.codigo, jws) != o.jws.encode():
		archivos.guardar_conservando_el_anterior(o.codigo, jws, o.jws.encode(), SUFIJO_RECHAZADO)
	if clave:
		filtro = {"parent": o.codigo, "nombre": jws}
		frappe.db.set_value("DTE Archivo", filtro, "clave", clave, update_modified=False)
	bitacora.anotar(
		DTE_RECUPERADO,
		empresa,
		o.codigo,
		detalle={
			"numero_control": o.numero,
			"origen": "nube" if clave else "archivo subido",
			"archivos": {jws: archivos.sha256(o.jws.encode())},
		},
	)


def _insertar(o, empresa, estado):
	if o.numero:
		numeracion.fijar_ambiente(o.ambiente)
	est, pdv = _punto_de_venta(o, empresa)
	receptor = rd.receptor_de(o.documento)
	with archivos.del_conector():
		frappe.get_doc(
			{
				"doctype": DT,
				"clase": EVENTO_DE_RETORNO if o.tipo == RETORNO else DOCUMENTO,
				"codigo_generacion": o.codigo,
				"empresa": empresa,
				"ambiente": o.ambiente,
				"tipo_dte": o.tipo,
				"receptor": receptor.get("nombre"),
				"correo_receptor": receptor.get("correo"),
				"titulo": titulo(o.tipo, PENDIENTE, receptor.get("nombre")),
				"copia_externa": None,
				**estado,
				**_del_original(o, est, pdv),
				**emision_validar.ajustes_de_impresion(pdv),
			}
		).insert(ignore_permissions=True)


def _del_original(o, est, pdv):
	"""Los campos que en un DTE nuevo salen de la factura."""
	ajustado = reglas.relacionado(o.documento)
	return {
		"documento_validado": o.contenido,
		"fecha_emision": o.fecha,
		"hora_emision": o.hora,
		"establecimiento": est,
		"punto_de_venta": pdv,
		"documento_original": ajustado if ajustado and frappe.db.exists(DT, ajustado) else None,
	}


def _sellar(codigo, salida, r):
	"""Guarda el sello junto al documento firmado original. Hace commit."""
	o = reglas.de_firmado(archivos.leer(codigo, f"{codigo}.jws").decode())
	empresa = frappe.db.get_value(DT, codigo, "empresa")
	_soltar_la_distinta(o)
	est, pdv = _punto_de_venta(o, empresa)
	escribir(codigo, motivo_espera=None, **_del_original(o, est, pdv))
	transmision.guardar_resultado(codigo, salida, r, frappe.session.user, de_consulta=True)
	invalidados.aplicar(codigo)


def _soltar_la_distinta(o):
	"""La factura que el respaldo sí tiene se queda con el DTE solo si dice lo mismo: pudo cambiar después del respaldo."""
	local = frappe.db.get_value(
		DT,
		o.codigo,
		[
			"documento_tipo",
			"documento",
			"documento_validado",
			"fecha_emision",
			"empresa",
			"facturas_anteriores",
		],
		as_dict=True,
	)
	if not local.documento:
		return
	diferencia = rr.error_distinto(
		o.nombre,
		rr.lo_que_dice(rd.leer(local.documento_validado), local.fecha_emision),
		rr.lo_que_dice(o.documento, o.fecha),
	)
	if not diferencia:
		return
	tipo, nombre = local.documento_tipo, local.documento
	anteriores = "\n".join(t for t in (local.facturas_anteriores, nombre) if t)
	escribir(o.codigo, documento_tipo=None, documento=None, facturas_anteriores=anteriores)
	if frappe.db.get_value(tipo, nombre, "dte") == o.codigo:
		vacios = dict.fromkeys(rr.DEL_DTE)
		frappe.db.set_value(tipo, nombre, vacios, update_modified=False)
	texto = reglas.msg_distinta(nombre, diferencia)
	frappe.get_doc(tipo, nombre).add_comment("Comment", texto)
	datos.avisar(
		destinatarios_con_quien_valido(o.codigo), f"[{rr.NUM_03}] Cancela {nombre}", texto, tipo, nombre
	)
	bitacora.anotar(
		"Documento de origen cambiado",
		local.empresa,
		o.codigo,
		detalle={"factura": None, "anterior": nombre, "diferencia": diferencia},
	)


# --- «Por comprobar» ---


def por_comprobar(filtros):
	"""Retiene los DTE sin terminar que cumplen los filtros: nada se envía ni se sella hasta que el MH diga si los tiene. Los que ya van en un
	lote no: el MH contesta por ese archivo. No confirma la transacción."""
	for d in frappe.get_all(
		DT,
		filters={
			**filtros,
			"clase": ["in", DE_ORIGEN],
			"estado": ["in", EN_CAMINO],
			"lote": ["is", "not set"],
		},
		fields=["name", "motivo_espera"],
	):
		if d.motivo_espera != NUM_04:
			escribir(d.name, motivo_espera=NUM_05, situacion=SITUACION_POR_COMPROBAR)


def revisar_por_comprobar():
	"""Cada 5 minutos, y al reanudar una numeración: le pregunta al MH por los DTE «Por comprobar». Hace commit."""
	sin_servicio = set()
	for d in frappe.get_all(
		DT,
		filters={"motivo_espera": NUM_05, "estado": ["in", EN_CAMINO]},
		fields=["name", "empresa", "ambiente"],
		order_by="creation",
	):
		if (d.empresa, d.ambiente) in sin_servicio:
			continue
		salida, http, r = transmision.consultar(d.name)
		respuesta = reglas.respuesta(salida, r)
		if respuesta == reglas.SIN_RESPUESTA:
			if http is None:
				sin_servicio.add((d.empresa, d.ambiente))
			continue
		_comprobado(d.name, respuesta, salida, r)
		frappe.db.commit()


def _comprobado(nombre, respuesta, salida, r):
	"""Lo que sigue cuando el MH ya contestó. Hace commit si lo tiene sellado."""
	campos = [
		"estado",
		"empresa",
		"motivo_espera",
		"recuperado",
		"documento",
		"numero_control",
		"fecha_emision",
		"etapa_contingencia",
		"consultar_antes_evento",
		"creation",
	]
	dte = frappe.db.get_value(DT, nombre, campos, as_dict=True, for_update=True)
	if dte.motivo_espera != NUM_05:
		return
	if respuesta == reglas.SELLADO:
		if dte.recuperado:
			_sellar(nombre, salida, r)
		elif reglas.sello_del_enviado(
			estado=dte.estado,
			consultar_antes_evento=dte.consultar_antes_evento,
			restaurado=numeracion.hubo_restauracion(dte.empresa, dte.creation),
		):
			_aplicar(nombre, dte, salida, r)
		else:
			transmision.sin_original(nombre, r)
		return
	if dte.estado == PENDIENTE:  # con fecha de otro mes ya no sale: la venta se factura de nuevo
		_avisar_al_contador(dte.empresa, dte.numero_control or nombre, dte.fecha_emision)
	if not dte.documento:
		texto = _no_vale(dte.numero_control or nombre, dte.fecha_emision)
		escribir(nombre, estado=DESCARTADO, motivo_espera=None, situacion=texto)
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[{reglas.NUM_06}] DTE sin sello: {nombre}",
			texto,
			DT,
			nombre,
		)
	else:
		_seguir(nombre, dte)


def _aplicar(nombre, dte, salida, r):
	"""La respuesta que se perdió: el DTE se sella como si nunca se hubiera retenido. Con la serie detenida otra vez, espera."""
	if numeracion.detenida(nombre):
		return
	escribir(nombre, motivo_espera=None)
	transmision.aplicar_consulta(nombre, salida, None, r)


def _seguir(nombre, dte):
	"""El MH no lo tiene: el DTE sigue como antes de retenerlo."""
	situacion = {
		PENDIENTE: "Pendiente de transmitir.",
		TRANSMITIENDO: "Enviado al MH, esperando su respuesta.",
		CONTINGENCIA: rc.SITUACION_DTE.get(dte.etapa_contingencia),
	}[dte.estado]
	escribir(nombre, motivo_espera=None, recuperado=0, situacion=situacion)
	if dte.estado == PENDIENTE:
		encolar_emision(nombre)
	elif dte.estado == TRANSMITIENDO:
		transmision.encolar_reintentos(nombre)
