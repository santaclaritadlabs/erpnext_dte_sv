"""Firma y token del MH para las demás partes del conector (ESP-006).

Las partes que transmiten solo usan firmar(), obtener_token() y con_token(). Aquí se aplican, en un solo lugar,
el sitio autorizado, la aceptación del riesgo, la llave externa y el bloqueo por credenciales rechazadas.
"""

import base64
import datetime
import os
import ssl
import time
from zoneinfo import ZoneInfo

import frappe
import requests
from cryptography.hazmat.primitives import serialization
from frappe.utils import (
	cint,
	escape_html,
	format_datetime,
	get_fullname,
	get_system_timezone,
	getdate,
	now_datetime,
	strip_html,
	today,
)
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password
from requests.adapters import HTTPAdapter

from erpnext_dte_sv import __version__, agentes, ambiente_del_sitio, datos, llaves
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import exigir_respuesta
from erpnext_dte_sv.reglas import autenticacion as auth
from erpnext_dte_sv.reglas import firma
from erpnext_dte_sv.reglas import proteccion as prot
from erpnext_dte_sv.reglas.ambiente import error_sin_elegir
from erpnext_dte_sv.reglas.configuracion import EMISOR_03, error_ambiente_sin_credenciales

DT = "Emisor DTE"
AGENTE = f"erpnext_dte_sv/{__version__}"
ESPERA_MH = 30  # segundos
DOCUMENTO_DE_PRUEBA = b'{"prueba":"erpnext_dte_sv"}'
ESTADO_SIN_PROBAR = auth.SIN_PROBAR
CONTRASENA_NUEVA = "contrasena_api_nueva"  # en la tabla cifrada, sin campo, solo mientras se comprueba


class ErrorDTE(frappe.ValidationError):
	"""Error con código estable (DTE-..., en `codigo`): quien llama no reintenta."""


class SinRespuestaMH(frappe.ValidationError):
	"""DTE-MH-02: temporal. Los reintentos y la contingencia los decide la parte que transmite."""


def sufijo(ambiente):
	"""Los campos de credenciales de pruebas son los de ESP-005; los de producción llevan sufijo."""
	return "" if ambiente == "Pruebas" else "_produccion"


def amb(ambiente):
	return "pruebas" if ambiente == "Pruebas" else "produccion"


def _fallar(texto, codigo, exc=ErrorDTE):
	datos.fallar(texto, codigo, exc, "Conexión con el MH")


def identidad_actual():
	return prot.identidad(frappe.local.site, frappe.conf.db_name)


def sitio_autorizado(empresa):
	"""Un sitio sin autorizar puede ser una copia: no envía correos ni usa la nube de la empresa. empresa: vacía si el correo no es de
	ninguna; entonces basta que el sitio esté autorizado para una. Sin Emisor DTE no hay nada que autorizar."""
	emisor = {"name": empresa} if empresa else {}
	autorizado = {**emisor, "sitio_autorizado": identidad_actual()}
	return bool(frappe.db.exists(DT, autorizado) or not frappe.db.exists(DT, emisor))


def exigir_sitio_autorizado(empresa):
	if not sitio_autorizado(empresa):
		_fallar(prot.msg_sitio_01(empresa), prot.SITIO_01)


def texto_usuarios():
	return ", ".join(datos.administradores_y_tecnicos())


# --- Credenciales cifradas ---


def config_servicio(doc, typed=None):
	"""Datos del servicio de llaves en claro: lo escrito en el formulario (typed) o lo guardado."""
	cfg = {}
	for campo in prot.CAMPOS_PROTECCION[2:]:
		valor = (typed or {}).get(campo)
		if valor is None:
			es_contrasena = doc.meta.get_field(campo).fieldtype == "Password"
			valor = doc.get_password(campo, raise_exception=False) if es_contrasena else doc.get(campo)
		cfg[campo] = valor
	return cfg


def llave_de_datos(doc, cfg=None):
	"""La llave de la primera capa según la protección elegida; None con «Ninguna»."""
	if doc.proteccion == prot.NINGUNA:
		return None
	if doc.proteccion == prot.VARIABLE:
		return prot.llave_de_variable(os.environ.get(prot.VARIABLE_DE_ENTORNO), doc.huella_llave, doc.empresa)
	if not doc.llave_de_datos_cifrada:
		raise prot.LlaveNoDisponible(
			prot.LLAVE_03, prot.msg_llave_03(doc.proteccion, doc.empresa, "falta la llave de datos cifrada")
		)
	return llaves.descifrar(
		doc.proteccion, cfg or config_servicio(doc), doc.empresa, doc.llave_de_datos_cifrada
	)


def leer(nombre, campo, llave, empresa):
	valor = get_decrypted_password(DT, nombre, campo, raise_exception=False)
	return prot.descifrar(llave, valor, empresa) if valor else None


def guardar(nombre, campo, valor, llave):
	set_encrypted_password(DT, nombre, prot.cifrar(llave, valor), campo)


def borrar_token(nombre, ambiente):
	remove_encrypted_password(DT, nombre, f"token_{amb(ambiente)}")
	frappe.db.set_value(DT, nombre, f"token_vence_{amb(ambiente)}", None, update_modified=False)


def borrar_credenciales(nombre, ambiente):
	"""La contraseña de la API, el certificado, la contraseña de su llave y el token de ese ambiente."""
	s, a = sufijo(ambiente), amb(ambiente)
	for campo in ("contrasena_api", "contrasena_llave", "certificado"):
		remove_encrypted_password(DT, nombre, campo + s)
	borrar_token(nombre, ambiente)
	valores = {
		"contrasena_api" + s: None,
		"contrasena_llave" + s: None,
		"certificado_cargado" + s: None,
		f"certificado_vence_{a}": None,
		f"aviso_vencimiento_{a}": None,
		f"bloqueo_{a}": None,
		f"codigo_bloqueo_{a}": None,
		f"estado_{a}": ESTADO_SIN_PROBAR,
	}
	frappe.db.set_value(DT, nombre, valores, update_modified=False)


# --- Estado y avisos ---


def _registrar(
	nombre, ambiente, estado, aviso=None, destinatarios=datos.administradores_y_tecnicos, **valores
):
	"""Escribe el estado de la conexión y avisa una vez por cada cambio de estado. Si la transacción de quien
	llama se deshace, se vuelve a escribir y se confirma: el estado y el aviso no se pierden. Hace commit."""

	def aplicar():
		campo = f"estado_{amb(ambiente)}"
		anterior = frappe.db.get_value(DT, nombre, campo)
		frappe.db.set_value(DT, nombre, {campo: estado, **valores}, update_modified=False)
		if aviso and anterior != estado:
			datos.avisar(destinatarios(), aviso, aviso, DT, nombre)

	def tras_deshacer():
		aplicar()
		frappe.db.commit()

	aplicar()
	frappe.db.after_rollback.add(tras_deshacer)


def _ahora_texto():
	return format_datetime(now_datetime(), "dd/MM/yyyy HH:mm")


# --- Antes de firmar o de pedir un token ---


def _completas(doc, ambiente):
	s = sufijo(ambiente)
	if not all(doc.get(c + s) for c in ("contrasena_api", "contrasena_llave", "certificado_cargado")):
		_fallar(error_ambiente_sin_credenciales(ambiente), EMISOR_03)


def _sitio(doc, ambiente):
	if doc.sitio_autorizado != identidad_actual():
		aviso = prot.aviso_sitio_no_autorizado(frappe.local.site, doc.empresa)
		_registrar(doc.name, ambiente, "Sitio no autorizado", aviso)
		_fallar(prot.msg_sitio_01(doc.empresa), prot.SITIO_01)


def _riesgo(doc, ambiente):
	if doc.proteccion == prot.NINGUNA and not doc.acepto_riesgo:
		_registrar(doc.name, ambiente, "Riesgo sin aceptar", prot.MSG_LLAVE_02)
		_fallar(prot.MSG_LLAVE_02, prot.LLAVE_02)


def _llave(doc, ambiente):
	try:
		return llave_de_datos(doc)
	except prot.LlaveNoDisponible as e:
		_registrar(doc.name, ambiente, "Llave externa no disponible", str(e))
		_fallar(str(e), e.codigo)


def _preparar(doc, ambiente):
	_sitio(doc, ambiente)
	_riesgo(doc, ambiente)
	return _llave(doc, ambiente)


def _certificado(doc, ambiente, llave):
	"""El certificado vuelve a validarse antes de cada firma (DTE-CERT-02 a 05). Devuelve (cert, llave privada)."""
	_completas(doc, ambiente)
	s = sufijo(ambiente)
	contenido = base64.b64decode(leer(doc.name, "certificado" + s, llave, doc.empresa) or "")
	contrasena = leer(doc.name, "contrasena_llave" + s, llave, doc.empresa)
	cert = None
	try:
		cert = firma.leer(contenido)
		nit = frappe.db.get_value("Company", doc.empresa, "tax_id")
		return cert, firma.validar(cert, doc.empresa, nit, contrasena, time.time())
	except firma.ErrorDeCertificado as e:
		if cert and time.time() > cert.fin:
			_registrar(doc.name, ambiente, f"Certificado vencido el {firma.fecha(cert.fin)}")
		_fallar(str(e), e.codigo)


# --- Lo que usan las demás partes ---


def firmar(empresa, contenido, ambiente=None):
	"""JWS compacto de los bytes exactos del JSON (json.dumps(..., ensure_ascii=False, separators=(",", ":"))
	codificado en UTF-8). Lanza ErrorDTE con el código si algo impide firmar."""
	doc = frappe.get_doc(DT, empresa)
	ambiente = ambiente or doc.ambiente
	codigo, texto = ambiente_del_sitio.impedimento(ambiente)
	if codigo:
		_fallar(texto, codigo)
	llave = _preparar(doc, ambiente)
	return firma.firmar(_certificado(doc, ambiente, llave)[1], contenido)


def lo_firmo(empresa, ambiente, jws):
	"""True si el documento lo firmó el certificado cargado de la empresa, aunque ya esté vencido."""
	doc = frappe.get_doc(DT, empresa)
	llave = _preparar(doc, ambiente)
	_completas(doc, ambiente)
	contenido = base64.b64decode(leer(doc.name, "certificado" + sufijo(ambiente), llave, doc.empresa) or "")
	return firma.verificar(firma.llave(firma.leer(contenido)).public_key(), jws)


def obtener_token(empresa, ambiente=None):
	"""Token vigente del MH, guardado o nuevo. Si pide uno al MH, confirma la transacción (para liberar el
	candado y que los demás trabajadores usen el mismo token): llámese antes de escribir otros datos."""
	doc = frappe.get_doc(DT, empresa)
	ambiente = ambiente or doc.ambiente
	return _token(doc, ambiente, _preparar(doc, ambiente))


def con_token(empresa, llamada, ambiente=None):
	"""llamada(token) -> (http, código del MH, resultado). Si el MH responde que el token no sirve
	(códigos 107 y 108 o HTTP 401), se descarta y se pide uno nuevo una sola vez. Hace commit."""
	for intento in (1, 2):
		http, codigo, resultado = llamada(obtener_token(empresa, ambiente))
		if intento == 2 or not auth.es_error_de_token(http, codigo):
			return http, codigo, resultado
		borrar_token(empresa, ambiente or frappe.db.get_value(DT, empresa, "ambiente"))
		frappe.db.commit()


def _vence(nombre, ambiente):
	vence = frappe.db.get_value(DT, nombre, f"token_vence_{amb(ambiente)}")
	return vence and vence.replace(tzinfo=ZoneInfo(get_system_timezone())).timestamp()


def _token_guardado(doc, ambiente, llave):
	if auth.vigente(_vence(doc.name, ambiente), time.time()):
		return leer(doc.name, f"token_{amb(ambiente)}", llave, doc.empresa)
	return None


def _guardar_token(doc, ambiente, llave, token):
	"""Guarda el token nuevo y su vencimiento, y levanta el bloqueo. Hace commit."""
	a = amb(ambiente)
	vence = auth.vencimiento(token, int(time.time()))
	local = datetime.datetime.fromtimestamp(vence, ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	guardar(doc.name, f"token_{a}", token, llave)
	estado = f"{auth.CONECTADO}: token vigente hasta {format_datetime(local, 'dd/MM/yyyy HH:mm')}"
	frappe.db.set_value(
		DT,
		doc.name,
		{
			f"token_vence_{a}": local,
			f"bloqueo_{a}": None,
			f"codigo_bloqueo_{a}": None,
			f"estado_{a}": estado,
		},
		update_modified=False,
	)
	frappe.db.commit()


def _token(doc, ambiente, llave, nuevo=False):
	"""Token vigente del emisor: el guardado o, si falta o venció, uno nuevo pedido al MH. Hace commit antes de tomar el candado y al guardar el resultado."""
	a = amb(ambiente)
	if not nuevo:
		token = _token_guardado(doc, ambiente, llave)
		if token:
			return token
	_completas(doc, ambiente)
	# Candado por emisor: un solo trabajador se autentica; los demás esperan y usan su token (RNF-073).
	# Se confirma antes para que, tras el candado, la lectura vea el token que otro trabajador acaba de guardar.
	frappe.db.commit()
	frappe.db.get_value(DT, doc.name, "name", for_update=True)
	if not nuevo:
		token = _token_guardado(doc, ambiente, llave)
		if token:
			return token
		bloqueo, codigo = frappe.db.get_value(DT, doc.name, [f"bloqueo_{a}", f"codigo_bloqueo_{a}"])
		if bloqueo:  # RNF-017: no se vuelve a intentar hasta que una persona actúe
			frappe.db.commit()
			_fallar(bloqueo, codigo)
	usuario = datos.nit(doc.empresa)
	http, cuerpo = _pedir(
		ambiente, usuario, leer(doc.name, "contrasena_api" + sufijo(ambiente), llave, doc.empresa)
	)
	salida, token, codigo, mensaje = auth.clasificar(http, cuerpo)
	mensaje = escape_html(mensaje)  # el texto del MH va a avisos y errores, que muestran HTML
	fecha = _ahora_texto()

	if salida == auth.TOKEN:
		_guardar_token(doc, ambiente, llave, token)
		return token
	if salida == auth.SIN_RESPUESTA:
		if not frappe.db.get_value(DT, doc.name, f"bloqueo_{a}"):  # no tapar «Credenciales rechazadas»
			_registrar(doc.name, ambiente, f"Sin respuesta del MH el {fecha}")
		frappe.db.commit()
		_fallar(auth.mensaje_sin_respuesta(doc.empresa), auth.MH_02, SinRespuestaMH)
	if salida == auth.PETICION_INVALIDA:
		texto = auth.mensaje_peticion_invalida(codigo, mensaje)
		_registrar(
			doc.name,
			ambiente,
			f"Petición rechazada por el MH el {fecha}: error del conector (DTE-MH-05)",
			texto,
		)
		frappe.db.commit()
		_fallar(texto, auth.MH_05)
	codigo_dte = auth.codigo_de_rechazo(http, codigo, cuerpo.get("status"))
	texto = auth.mensaje_de_rechazo(
		codigo_dte,
		doc.empresa,
		ambiente,
		fecha,
		mensaje,
		texto_usuarios(),
	)
	borrar_token(doc.name, ambiente)  # el bloqueo vale también contra un token guardado
	# El estado es un campo de 140 caracteres; el mensaje completo va en el bloqueo y en el aviso.
	estado = f"Credenciales rechazadas el {fecha}: {mensaje[:90]}"[:140]
	_registrar(
		doc.name, ambiente, estado, texto, **{f"bloqueo_{a}": texto, f"codigo_bloqueo_{a}": codigo_dte}
	)
	frappe.db.commit()
	_fallar(texto, codigo_dte)


class _TLS12(HTTPAdapter):
	"""TLS 1.2 o superior, con la verificación de certificados de siempre (RNF-010)."""

	def init_poolmanager(self, *args, **kwargs):
		contexto = ssl.create_default_context()
		contexto.minimum_version = ssl.TLSVersion.TLSv1_2
		kwargs["ssl_context"] = contexto
		return super().init_poolmanager(*args, **kwargs)


def _pedir(ambiente, usuario, contrasena):
	"""(código HTTP, JSON). (None, None) si no hubo respuesta. Nunca registra la petición: lleva la contraseña."""
	sesion = requests.Session()
	sesion.mount("https://", _TLS12())
	try:
		r = sesion.post(
			auth.url(ambiente),
			data={"user": usuario, "pwd": contrasena or ""},
			headers={"User-Agent": AGENTE},
			timeout=ESPERA_MH,
		)
	except requests.RequestException:
		return None, None
	try:
		return r.status_code, r.json()
	except ValueError:
		return r.status_code, None


# --- Botones del Emisor DTE ---


def _revisar_acceso(empresa, ambiente, permiso):
	frappe.only_for(datos.ROLES_DE_GESTION)
	frappe.has_permission(DT, permiso, empresa, throw=True)
	if ambiente not in auth.URLS:
		frappe.throw("Elige Pruebas o Producción.")
	datos.error(ambiente_del_sitio.impedimento(ambiente)[1])


@frappe.whitelist(methods=["POST"])
def probar_conexion(empresa, ambiente):
	"""Corre en segundo plano (RNF-004); el resultado llega al formulario por realtime."""
	agentes.solo_personas()
	_revisar_acceso(empresa, ambiente, "read")
	frappe.enqueue(
		_probar_y_publicar, queue="short", empresa=empresa, ambiente=ambiente, usuario=frappe.session.user
	)


def _probar_y_publicar(empresa, ambiente, usuario):
	pasos = probar(empresa, ambiente)
	frappe.publish_realtime(
		"dte_prueba_conexion", {"empresa": empresa, "ambiente": ambiente, "pasos": pasos}, user=usuario
	)


def probar(empresa, ambiente):
	"""Los pasos en orden; para en el primero que falla. No transmite ningún documento."""
	doc = frappe.get_doc(DT, empresa)
	pasos, valores = [], {}

	def certificado():
		valores["cert"], valores["privada"] = _certificado(doc, ambiente, valores["llave"])

	def firma_de_prueba():
		publica = (
			serialization.load_der_public_key(valores["cert"].llave_publica)
			if valores["cert"].llave_publica
			else valores["privada"].public_key()
		)
		if not firma.verificar(publica, firma.firmar(valores["privada"], DOCUMENTO_DE_PRUEBA)):
			_fallar(firma.MSG_CERT_03, firma.CERT_03)

	for nombre, paso in (
		("Sitio autorizado", lambda: _sitio(doc, ambiente)),
		(f"Credenciales de {ambiente.lower()} completas", lambda: _completas(doc, ambiente)),
		("Aceptación del riesgo", lambda: _riesgo(doc, ambiente)),
		("Llave externa", lambda: valores.update(llave=_llave(doc, ambiente))),
		("Certificado", certificado),
		("Firma de un documento de prueba", firma_de_prueba),
		("Autenticación con el MH", lambda: _token(doc, ambiente, valores["llave"], nuevo=True)),
	):
		try:
			paso()
			pasos.append({"paso": nombre, "ok": True})
		except (frappe.ValidationError, prot.LlaveNoDisponible) as e:
			pasos.append({"paso": nombre, "ok": False, "texto": strip_html(str(e))})
			break
	return pasos


@frappe.whitelist(methods=["POST"])
def cambiar_contrasena_api(empresa, ambiente, password):
	"""Comprueba la contraseña nueva con el MH y la guarda solo si la acepta. Corre en segundo plano (RNF-004); mientras tanto
	la contraseña espera cifrada, nunca en la cola. El parámetro se llama password para que Frappe lo oculte en sus registros."""
	agentes.solo_personas()
	_revisar_acceso(empresa, ambiente, "write")
	if not password:
		frappe.throw("Escribe la contraseña nueva.")
	guardar(
		empresa, CONTRASENA_NUEVA + sufijo(ambiente), password, _llave(frappe.get_doc(DT, empresa), ambiente)
	)
	frappe.enqueue(
		_comprobar_y_publicar,
		queue="short",
		enqueue_after_commit=True,
		empresa=empresa,
		ambiente=ambiente,
		usuario=frappe.session.user,
	)


def _comprobar_y_publicar(empresa, ambiente, usuario):
	resultado, texto = comprobar_contrasena_nueva(empresa, ambiente)
	frappe.publish_realtime(
		"dte_contrasena_api",
		{"empresa": empresa, "ambiente": ambiente, "resultado": resultado, "texto": texto},
		user=usuario,
	)


def comprobar_contrasena_nueva(empresa, ambiente):
	"""(resultado, texto para la persona). Un solo intento ante el MH; si no se guarda, la anterior y su estado quedan como
	estaban. Hace commit."""
	try:
		return _comprobar(empresa, ambiente)
	except (frappe.ValidationError, prot.LlaveNoDisponible) as e:
		frappe.db.rollback()
		return auth.NO_GUARDADA, strip_html(str(e))
	finally:
		remove_encrypted_password(DT, empresa, CONTRASENA_NUEVA + sufijo(ambiente))
		frappe.db.commit()


def _comprobar(empresa, ambiente):
	llave = _preparar(frappe.get_doc(DT, empresa), ambiente)
	nueva = leer(empresa, CONTRASENA_NUEVA + sufijo(ambiente), llave, empresa)
	if not nueva:  # otro cambio la usó: sin contraseña no se gasta un intento ante el MH
		return auth.NO_GUARDADA, auth.MSG_CAMBIO_SIMULTANEO
	http, cuerpo = _pedir(ambiente, datos.nit(empresa), nueva)
	salida, token, codigo, mensaje = auth.clasificar(http, cuerpo)
	if salida == auth.RECHAZADAS:
		codigo_dte = auth.codigo_de_rechazo(http, codigo, cuerpo.get("status"))
		return auth.NO_GUARDADA, auth.mensaje_no_guardada(codigo_dte, ambiente, mensaje)
	if salida != auth.TOKEN:
		return auth.SIN_COMPROBAR, auth.MSG_SIN_COMPROBAR
	# Por el mismo camino que el formulario: validaciones, cifrado, permisos y bitácora.
	doc = frappe.get_doc(DT, empresa)
	doc.set("contrasena_api" + sufijo(ambiente), nueva)
	doc.save()
	_guardar_token(doc, ambiente, llave, token)
	return auth.GUARDADA, None


@frappe.whitelist(methods=["POST"])
def autorizar_sitio(empresa):
	"""Solo el técnico (System Manager): anota este sitio, borra los tokens y avisa a los administradores DTE."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	doc = frappe.get_doc(DT, empresa)
	datos.error(error_sin_elegir(doc.empresa, doc.ambiente))
	exigir_respuesta(doc.empresa, doc.numeracion, doc.ambiente)
	valores = {"sitio_autorizado": identidad_actual()}
	for ambiente in auth.URLS:
		borrar_token(doc.name, ambiente)
		if not doc.get(f"bloqueo_{amb(ambiente)}"):
			valores[f"estado_{amb(ambiente)}"] = ESTADO_SIN_PROBAR
	frappe.db.set_value(DT, doc.name, valores, update_modified=False)
	texto = prot.aviso_sitio_autorizado(get_fullname(), frappe.local.site, doc.empresa, doc.ambiente)
	datos.avisar(datos.administradores(), texto, texto, DT, doc.name)


@frappe.whitelist(methods=["POST"])
def descartar_credenciales(empresa):
	"""Solo el técnico, y solo si la llave con que se cifraron se perdió para siempre (DTE-LLAVE-04): borra
	contraseña de la API, certificado y contraseña de la llave de los dos ambientes, y avisa a los dos roles."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	doc = frappe.get_doc(DT, empresa)
	for ambiente in auth.URLS:
		borrar_credenciales(doc.name, ambiente)
	texto = prot.aviso_credenciales_descartadas(get_fullname(), doc.empresa)
	doc.add_comment("Info", texto)
	datos.avisar(datos.administradores_y_tecnicos(), texto, texto, DT, doc.name)


@frappe.whitelist()
def get_password(doctype, name, fieldname="password"):
	"""Sustituye a frappe.client.get_password: nadie lee las credenciales del Emisor DTE (RF-018)."""
	if doctype == DT:
		raise frappe.PermissionError("Las credenciales del MH no se pueden leer, con ningún rol.")
	return frappe.client.get_password(doctype, name, fieldname)


# --- Aviso de vencimiento del certificado (RF-172) ---


def revisar_certificados():
	"""Trabajo diario: avisa a los 30, 15, 7 y 1 días, una vez en cada umbral, y al vencer."""
	for doc in frappe.get_all(DT, filters={"activo": 1}, pluck="name"):
		em = frappe.db.get_value(
			DT,
			doc,
			[
				"name",
				"ambiente",
				"certificado_vence_pruebas",
				"certificado_vence_produccion",
				"aviso_vencimiento_pruebas",
				"aviso_vencimiento_produccion",
			],
			as_dict=True,
		)
		a = amb(em.ambiente)
		vence = em.get(f"certificado_vence_{a}")
		if not vence:
			continue
		umbral = firma.umbral_de_aviso(
			(getdate(vence) - getdate(today())).days, em.get(f"aviso_vencimiento_{a}")
		)
		if not umbral:
			continue
		frappe.db.set_value(DT, em.name, f"aviso_vencimiento_{a}", umbral, update_modified=False)
		texto = firma.aviso_de_vencimiento(em.name, getdate(vence), getdate(today()))
		datos.avisar(datos.administradores_y_tecnicos(), texto, texto, DT, em.name)


# --- Servicios del MH con el token del emisor ---


ESPERA_POR_OMISION = 8  # segundos; también es la mínima
ESPERA_MAXIMA = 60


def _sesion():
	sesion = requests.Session()
	sesion.mount("https://", _TLS12())
	return sesion


def _post(url, cuerpo, token, espera):
	"""(código HTTP, JSON o None). (None, None) si no hubo respuesta."""
	try:
		r = _sesion().post(
			url,
			json=cuerpo,
			headers={"Authorization": token, "User-Agent": AGENTE, "Content-Type": "application/json"},
			timeout=espera,
		)
	except requests.RequestException:
		return None, None
	try:
		return r.status_code, r.json()
	except ValueError:
		return r.status_code, None


def _espera(empresa):
	return cint(frappe.db.get_value("Emisor DTE", empresa, "espera_mh")) or ESPERA_POR_OMISION


def _get(url, token, espera):
	"""(código HTTP, JSON o None). (None, None) si no hubo respuesta."""
	try:
		r = _sesion().get(
			url,
			headers={"Authorization": token, "User-Agent": AGENTE, "Content-Type": "application/json"},
			timeout=espera,
		)
	except requests.RequestException:
		return None, None
	try:
		return r.status_code, r.json()
	except ValueError:
		return r.status_code, None


def llamar_mh(empresa, ambiente, ruta, cuerpo=None):
	"""(http, JSON, token_rechazado) de un servicio del MH con el token del emisor: POST con cuerpo, GET sin él.
	Sin respuesta al pedir el token = sin respuesta (None, None, False); credenciales rechazadas, llave o sitio = token
	rechazado (el aviso lo envía ESP-006)."""
	url = auth.URLS[ambiente] + ruta

	def llamada(token):
		http, r = (
			_post(url, cuerpo, token, _espera(empresa))
			if cuerpo is not None
			else _get(url, token, _espera(empresa))
		)
		return http, str(r.get("codigoMsg") or "") if isinstance(r, dict) else "", r

	try:
		http, codigo, r = con_token(empresa, llamada, ambiente)
	except SinRespuestaMH:
		return None, None, False
	except frappe.ValidationError, prot.LlaveNoDisponible:
		return 401, None, True
	return http, r, auth.es_error_de_token(http, codigo)
