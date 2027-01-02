"""Lo que leen las pantallas de «Administración DTE» (ESP-017): Inicio, Por atender y Estado del conector. Solo las ven el
Administrador DTE y el System Manager, y cada uno solo sus empresas. Nada de aquí escribe ni consulta al MH."""

import json

import erpnext
import frappe
from frappe.utils import get_datetime, getdate, now_datetime

import erpnext_dte_sv
from erpnext_dte_sv import conexion, contingencia, datos, pendientes, respaldo_correo
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.impresion import version_chrome
from erpnext_dte_sv.registro import DT, PENDIENTE, RECHAZADO, TRANSMITIENDO
from erpnext_dte_sv.reglas import descarga
from erpnext_dte_sv.reglas import estado_del_conector as reglas
from erpnext_dte_sv.reglas import pendientes as rp
from erpnext_dte_sv.reglas.carga import HOJAS, IMPORTACION

EMISOR = "Emisor DTE"
BITACORA = "Bitacora DTE"
EN_INICIO = 5
VERIFICACIONES = (
	60  # hay una diaria y una completa por semana: alcanza para encontrar la última de cada clase
)
# En qué se busca un DTE, en orden: gana el primer campo que lo encuentra. El segundo valor, si basta con una parte.
BUSCAR_EN = (
	("name", False),
	("sello", False),
	("numero_control", True),
	("documento", True),
	("receptor", True),
)


def revisar_acceso(empresa):
	"""Detiene a quien no administra los DTE o no puede ver esa empresa."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	frappe.has_permission(EMISOR, "read", empresa, throw=True)


# --- Estado del conector ---


def estado(empresa):
	"""Las filas de «Estado del conector». La fecha del certificado es un campo que ningún rol lee: aquí la ven los dos de la
	sección."""
	revisar_acceso(empresa)
	em = frappe.get_doc(EMISOR, empresa)
	a, ahora = conexion.amb(em.ambiente), ahora_sv()
	vence = em.get(f"certificado_vence_{a}")
	return [
		reglas.conexion(
			em.ambiente, em.get(f"estado_{a}"), _ultima(empresa, "Respuesta del MH"), _abierta(em)
		),
		reglas.certificado(vence and getdate(vence), ahora.date()),
		_cola(em, ahora),
		reglas.revision(contingencia.ultima_revision(), ahora),
		_bitacora(empresa, ahora),
		reglas.copia_en_la_nube(em.copia_nube, em.copias_pendientes, em.copias_error, em.ultima_copia),
		reglas.correo_de_respaldo(
			em.copia_correo, em.correo_respaldo, respaldo_correo.sin_copia(empresa), em.error_correo_respaldo
		),
		_respaldo(em, ahora.date()),
		reglas.versiones(
			erpnext_dte_sv.__version__, frappe.__version__, erpnext.__version__, version_chrome()
		),
	]


def _ultima(empresa, tipo):
	return frappe.db.get_value(BITACORA, {"cadena": empresa, "tipo": tipo}, "fecha", order_by="numero desc")


def _abierta(em):
	return frappe.db.get_value(
		contingencia.CT,
		{"empresa": em.name, "ambiente": em.ambiente, "estado": ["in", contingencia.ABIERTAS]},
		["name", "estado"],
		order_by="creation desc",
	)


def _cola(em, ahora):
	filtros = {"empresa": em.name, "ambiente": em.ambiente}
	cuantos = {
		estado: frappe.db.count(DT, {**filtros, "estado": estado})
		for estado in reglas.EN_COLA
		if estado != RECHAZADO
	}
	cuantos[RECHAZADO] = len(pendientes.rechazados(em.name, em.ambiente))
	desde = frappe.db.get_value(
		DT, {**filtros, "estado": ["in", (PENDIENTE, TRANSMITIENDO)]}, "creation", order_by="creation asc"
	)
	# «creation» lleva la hora del sitio: se compara en ella y se muestra en la de El Salvador.
	return reglas.cola(cuantos, desde and ahora - (now_datetime() - desde), ahora)


def _bitacora(empresa, ahora):
	ultimas = {}
	for linea in frappe.get_all(
		BITACORA,
		filters={"cadena": empresa, "tipo": "Verificación de la bitácora"},
		fields=["fecha", "resultado", "detalle"],
		order_by="numero desc",
		limit=VERIFICACIONES,
	):
		completa = json.loads(linea.detalle)["completa"]
		ultimas.setdefault(completa, (get_datetime(linea.fecha), linea.resultado == "Correcto"))
	return reglas.bitacora(ultimas.get(False), ultimas.get(True), ahora)


def _respaldo(em, hoy):
	filtros = {"empresa": em.name, "ambiente": em.ambiente}
	ultima = frappe.db.get_value(
		descarga.DOCTYPE,
		{**filtros, "clase": descarga.PRUEBA_DEL_RESPALDO},
		["name", "periodo", "estado", "diferencias", "creation as fecha"],
		order_by="creation desc",
		as_dict=True,
	)
	if ultima:
		ultima.fecha = getdate(ultima.fecha)
	return reglas.respaldo(em.copia_nube, ultima, hoy, hay_dte=bool(frappe.db.exists(DT, filtros)))


# --- Inicio y Por atender ---


def _empresas():
	"""Las que la persona puede ver y tienen Emisor DTE."""
	return frappe.get_list(EMISOR, pluck="name", order_by="name")


def _en_pantalla(asunto, ahora):
	texto, color = rp.cuanto_falta(asunto.vence, ahora)
	return {
		**asunto._asdict(),
		"cuando": texto,
		"color": color,
		"vence": asunto.vence and f"{asunto.vence:%d/%m/%Y %H:%M}",
	}


def _de_la_empresa(empresa):
	"""(encabezado de la pantalla, asuntos). Sin empresa, o con una que la persona no puede ver, la primera que sí."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	empresas = _empresas()
	empresa = empresa if empresa in empresas else next(iter(empresas), None)
	revision = contingencia.ultima_revision()
	encabezado = {
		"empresas": empresas,
		"empresa": empresa,
		"revision": revision and f"{revision:%d/%m/%Y %H:%M}",
	}
	if not empresa:
		return encabezado, []
	asuntos, filas = pendientes.asuntos(empresa), estado(empresa)
	encabezado["estado"] = [f._asdict() for f in reglas.en_una_linea(filas)]
	# «Nada pendiente» solo se dice si es verdad: sin asuntos y con el conector sin problemas.
	encabezado["al_dia"] = not asuntos and not any(reglas.hay_problema(f) for f in filas)
	return encabezado, asuntos


@frappe.whitelist()
def por_atender(empresa=None):
	"""Todos los asuntos, para la pantalla «Por atender»."""
	encabezado, asuntos = _de_la_empresa(empresa)
	ahora = ahora_sv()
	return {
		**encabezado,
		"asuntos": [_en_pantalla(a, ahora) for a in asuntos],
		"cargas": list(HOJAS) if frappe.has_permission(IMPORTACION, "create") else [],
	}


@frappe.whitelist()
def inicio(empresa=None):
	"""Lo que muestra «Inicio»: el estado en una línea y los primeros asuntos."""
	encabezado, asuntos = _de_la_empresa(empresa)
	if not encabezado["empresa"]:
		return encabezado
	ahora = ahora_sv()
	visibles = rp.por_vencer(asuntos, ahora)
	return {
		**encabezado,
		"asuntos": [_en_pantalla(a, ahora) for a in visibles[:EN_INICIO]],
		"total": len(asuntos),
		"con_fecha": any(a.vence and a.vence >= ahora for a in asuntos),
	}


@frappe.whitelist()
def buscar(empresa, texto):
	"""Busca un DTE por código de generación, sello, número de control, documento o cliente, en todos los períodos. Devuelve
	{dte} si hay uno solo, o los {filtros} de la lista con todos; vacío si no hay."""
	revisar_acceso(empresa)
	texto = (texto or "").strip()
	if not texto:
		return {}
	for campo, por_partes in BUSCAR_EN:
		valor = ["like", f"%{texto}%"] if por_partes else texto
		filtros = {"empresa": empresa, campo: valor}
		if encontrados := frappe.get_list(DT, filters=filtros, pluck="name", limit=2, order_by=None):
			return {"dte": encontrados[0]} if len(encontrados) == 1 else {"filtros": filtros}
	return {}
