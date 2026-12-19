"""Bitácora de solo agregar (RNF-052): una cadena de hash por empresa y otra del sitio.

Las líneas se acumulan durante la transacción y se escriben juntas justo antes de confirmarla
(frappe.db.before_commit): así la cabeza de cada cadena queda bloqueada solo un instante. Si la transacción
se deshace, las líneas también.
"""

import datetime
import json

import frappe

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import bitacora as reglas
from erpnext_dte_sv.reglas.correlativo import ZONA_SV
from erpnext_dte_sv.reglas.estados import CONECTOR

DT = "Bitacora DTE"
CABEZA = "Cabeza Bitacora DTE"
SITIO = "Sitio"
ROLES_VIGILADOS = ("Administrador DTE", "System Manager")


def ahora_sv():
	"""Hora de El Salvador, sin zona, sin importar la del servidor ni la del sitio (RNF-014)."""
	return datetime.datetime.now(ZONA_SV).replace(tzinfo=None)


def _pendientes():
	if not hasattr(frappe.local, "dte_bitacora"):
		frappe.local.dte_bitacora = []
	return frappe.local.dte_bitacora


def anotar(tipo, empresa=None, dte=None, resultado="Correcto", detalle=None, usuario=None):
	"""Agrega una línea a la cadena de la empresa (o a la del sitio si no hay empresa)."""
	if tipo not in reglas.TIPOS:
		raise ValueError(f"Tipo de línea de bitácora sin definir en reglas/bitacora.py: {tipo}")
	pendientes = _pendientes()
	if not pendientes:
		frappe.db.before_commit.add(escribir)
		frappe.db.after_rollback.add(lambda: _pendientes().clear())
	pendientes.append({
		"cadena": empresa or SITIO,
		"fecha": ahora_sv(),
		"usuario": usuario or frappe.session.user,
		"empresa": empresa,
		"dte": dte,
		"tipo": tipo,
		"resultado": resultado,
		"detalle": json.dumps(reglas.sin_secretos(detalle or {}), ensure_ascii=False, sort_keys=True, default=str),
	})


def anotar_aparte(tipo, **kw):
	"""Para un error que deshace la transacción: la línea se escribe después, en una transacción propia. Hace commit."""

	def escribir_aparte():
		anotar(tipo, **kw)
		frappe.db.commit()

	frappe.db.after_rollback.add(escribir_aparte)


def escribir():
	"""Escribe las líneas pendientes en orden de cadena, con la cabeza de cada una bloqueada."""
	pendientes = _pendientes()
	lineas, pendientes[:] = list(pendientes), []
	for cadena in sorted({l["cadena"] for l in lineas}):
		frappe.db.sql(f"insert ignore into `tab{CABEZA}` (name, cadena, numero, hash, verificado_numero, creation, "
			"modified, owner, modified_by) values (%s, %s, 0, %s, 0, now(6), now(6), 'Administrator', 'Administrator')",
			(cadena, cadena, reglas.CEROS))
		numero, anterior = frappe.db.sql(f"select numero, hash from `tab{CABEZA}` where name = %s for update", cadena)[0]
		propias = [l for l in lineas if l["cadena"] == cadena]
		numero, ultimo = reglas.encadenar(propias, numero, anterior)
		for l in propias:
			doc = frappe.get_doc({"doctype": DT, **l})
			doc.name = f"{cadena}-{l['numero']:010d}"
			doc.flags.dte_conector = True
			doc.db_insert()
		frappe.db.sql(f"update `tab{CABEZA}` set numero = %s, hash = %s, modified = now(6) where name = %s",
			(numero, ultimo, cadena))


# --- Verificación ---


PARTE = 5000


def verificar(cadena, completa=False):
	"""Recalcula la cadena, por partes de PARTE líneas: desde la última línea verificada o, si es completa, desde la
	primera. Devuelve el número de la primera línea rota o None."""
	cabeza = frappe.db.get_value(CABEZA, cadena, ["numero", "verificado_numero", "verificado_hash"], as_dict=True)
	if not cabeza:
		return None
	if completa:
		desde, anterior = 0, reglas.CEROS
	else:
		desde, anterior = cabeza.verificado_numero or 0, cabeza.verificado_hash or reglas.CEROS
	numero, ultimo = desde, anterior
	while True:
		lineas = frappe.get_all(DT, filters={"cadena": cadena, "numero": [">", numero]},
			fields=["numero", "hash_anterior", "hash", *reglas.CAMPOS], order_by="numero asc", limit=PARTE)
		rota = reglas.primera_rota(_tipos(lineas), numero, ultimo)
		if rota is not None:
			return rota
		if not lineas:
			break
		numero, ultimo = lineas[-1]["numero"], lineas[-1]["hash"]
	if numero != (cabeza.numero or 0):
		return numero + 1  # faltan líneas al final
	if numero > (cabeza.verificado_numero or 0):
		frappe.db.set_value(CABEZA, cadena, {"verificado_numero": numero, "verificado_hash": ultimo}, update_modified=False)
	return None


def _tipos(lineas):
	"""La fecha vuelve de la base de datos como datetime; se escribió con el mismo valor."""
	return [{**l, "fecha": l["fecha"]} for l in lineas]


def verificar_todo(empresa, usuario=None, completa=False):
	"""Cadena de la empresa y del sitio. Anota la verificación y avisa DTE-BIT-01 si algo no coincide."""
	resultado = {}
	for cadena in (empresa, SITIO):
		rota = verificar(cadena, completa)
		resultado[cadena] = rota
		if rota:
			texto = reglas.msg_bit_01(cadena, rota)
			datos.avisar(datos.tecnicos(), texto, texto, "Emisor DTE", empresa)
			datos.avisar(datos.administradores(), texto, texto, "Emisor DTE", empresa)
	from erpnext_dte_sv import conservacion

	try:
		distintas = conservacion.comparar_bitacora(empresa, completa)  # avisa DTE-ARCH-02 por cada día distinto
	except Exception:
		frappe.log_error(f"Bitácora de {empresa}: no se pudo comparar con la copia externa")
		distintas = []  # sin acceso a la copia externa: también lo informa la copia de cada hora
	if distintas:
		resultado["copia_externa"] = distintas
	anotar("Verificación de la bitácora", empresa, resultado="Error" if any(resultado.values()) else "Correcto",
		detalle={"primera_linea_rota": resultado, "completa": completa}, usuario=usuario)
	return resultado


def ultima_del_dia(cadena, dia):
	"""(número, hash) de la última línea de la cadena en ese día (hora de El Salvador)."""
	fila = frappe.db.sql(f"select numero, hash from `tab{DT}` where cadena = %s and date(fecha) <= %s "
		"order by numero desc limit 1", (cadena, dia))
	return fila[0] if fila else (0, reglas.CEROS)


@frappe.whitelist(methods=["POST"])
def verificar_bitacora(empresa):
	"""Revisión completa en segundo plano; avisa a quien la pidió al terminar."""
	frappe.only_for(("System Manager", datos.ROL))
	frappe.enqueue("erpnext_dte_sv.bitacora.verificar_y_avisar", queue="long", timeout=3600,
		job_id=f"dte-verificar-{empresa}", deduplicate=True, empresa=empresa, usuario=frappe.session.user)
	return "La revisión completa de la bitácora corre en segundo plano. Te avisamos al terminar."


def verificar_y_avisar(empresa, usuario):
	"""Verificación completa pedida con el botón: anota el resultado y lo envía por correo a quien la pidió. Hace commit."""
	resultado = verificar_todo(empresa, usuario=usuario, completa=True)
	frappe.db.commit()
	rotas = [f"{c}: desde la línea {n}" for c, n in resultado.items() if n and c != "copia_externa"]
	rotas += [f"copia externa distinta: {', '.join(resultado['copia_externa'])}"] if resultado.get("copia_externa") else []
	texto = reglas.msg_verificacion(empresa, rotas)
	datos.avisar([usuario], f"Verificación de la bitácora de {empresa} ({ahora_sv():%d/%m/%Y %H:%M})", texto,
		"Emisor DTE", empresa)
	frappe.db.commit()


@frappe.whitelist()
def hash_del_dia(empresa, dia):
	frappe.only_for(("System Manager", datos.ROL))
	return {c: ultima_del_dia(c, dia) for c in (empresa, SITIO)}


def verificacion_diaria():
	"""Cada día: verifica las líneas nuevas de cada emisor activo. Hace commit por emisor."""
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		verificar_todo(empresa, usuario=CONECTOR)
		frappe.db.commit()
		_avisar_si_falta_completa(empresa)


def _avisar_si_falta_completa(empresa):
	"""Si la semanal se corta (tiempo máximo, worker caído), nadie lo vería: queda solo en el registro de errores. Hace commit."""
	ultima = frappe.db.get_value(DT, {"cadena": empresa, "tipo": "Verificación de la bitácora",
		"detalle": ["like", '%"completa": true%']}, "fecha", order_by="numero desc")
	primera = frappe.db.get_value(DT, {"cadena": empresa}, "fecha", order_by="numero asc")
	if reglas.falta_completa(ultima, primera, ahora_sv()):
		texto = reglas.msg_bit_03(empresa, ultima)
		datos.avisar(datos.tecnicos(), "[DTE-BIT-03] Bitácora sin verificación completa", texto, "Emisor DTE", empresa)
		datos.avisar(datos.administradores(), "[DTE-BIT-03] Bitácora sin verificación completa", texto, "Emisor DTE",
			empresa)
		frappe.db.commit()


def verificacion_semanal():
	"""La cadena completa: detecta una línea cambiada después de su primera verificación. El programador la corre en la
	cola default con 300 s; cada empresa va a su propio trabajo en la cola long, como la revisión pedida a mano."""
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		frappe.enqueue("erpnext_dte_sv.bitacora.verificacion_completa", queue="long", timeout=3600,
			job_id=f"dte-verificar-semanal-{empresa}", deduplicate=True, empresa=empresa)


def verificacion_completa(empresa):
	"""Verificación completa de un emisor, para la tarea semanal. Hace commit."""
	verificar_todo(empresa, usuario=CONECTOR, completa=True)
	frappe.db.commit()


# --- Lo que se anota sin que lo pida el trabajo de emisión ---

CONFIGURACION = ("Emisor DTE", "Establecimiento DTE", "Punto de Venta DTE", "Correlativo DTE")
OCULTOS = {
	"Emisor DTE": {"sitio_autorizado", "riesgo_aceptado", "huella_llave", "llave_de_datos_cifrada", "copias_pendientes",
		"copias_error", "ultima_copia", "ultimo_error", "archivo_probado", "resumen_enviado", "verificar_dia",
		"bloqueo_10_anos", "riesgo_copia_aceptado", "confirmar_cambio", "bitacora_externa",
		*(f"{c}_{a}" for a in ("pruebas", "produccion") for c in ("estado", "token_vence", "bloqueo", "certificado_vence",
			"aviso_vencimiento"))},
}
CAMPOS_EMPRESA = ("tax_id", "company_name", "dte_nrc", "dte_actividad_economica", "dte_nombre_comercial", "phone_no", "email")


def _valores(doc):
	valores = {}
	for df in doc.meta.fields:
		if df.fieldtype in ("Section Break", "Column Break", "Tab Break", "HTML", "Button"):
			continue
		if df.fieldtype == "Table":
			valores[df.fieldname] = [{k: v for k, v in r.as_dict().items() if k not in frappe.model.default_fields
				and k not in ("parentfield", "parenttype", "idx", "doctype")} for r in doc.get(df.fieldname) or []]
		elif df.fieldtype == "Password":
			valores[df.fieldname] = "cambiada" if doc.get(df.fieldname) and not set(doc.get(df.fieldname)) <= {"*"} else None
		else:
			valores[df.fieldname] = doc.get(df.fieldname)
	return valores


def empresa_de(doc):
	return {"Emisor DTE": doc.get("empresa"), "Establecimiento DTE": doc.get("emisor"), "Punto de Venta DTE":
		doc.get("empresa"), "Correlativo DTE": doc.get("empresa")}.get(doc.doctype) or doc.get("company")


def configuracion_guardada(doc, method=None):
	"""Una línea por guardado con cada campo cambiado (no los que escribe el conector)."""
	antes = doc.get_doc_before_save()
	cambios = reglas.cambios(_valores(antes) if antes else {}, _valores(doc), OCULTOS.get(doc.doctype, ()))
	cambios = {k: (["cambiada", "cambiada"] if v[1] == "cambiada" else v) for k, v in cambios.items()}
	if cambios:
		anotar("Cambio de configuración", empresa_de(doc), detalle={"documento": [doc.doctype, doc.name],
			"accion": "crear" if not antes else "cambiar", "cambios": cambios})


def configuracion_borrada(doc, method=None):
	anotar("Cambio de configuración", empresa_de(doc), detalle={"documento": [doc.doctype, doc.name], "accion": "borrar"})


def empresa_guardada(doc, method=None):
	if not frappe.db.exists("Emisor DTE", doc.name):
		return
	antes = doc.get_doc_before_save()
	viejo = {c: antes.get(c) for c in CAMPOS_EMPRESA} if antes else {}
	cambios = reglas.cambios(viejo, {c: doc.get(c) for c in CAMPOS_EMPRESA})
	if cambios:
		anotar("Cambio de configuración", doc.name, detalle={"documento": ["Company", doc.name], "cambios": cambios})


def maestro_guardado(doc, method=None):
	"""Códigos del MH de una unidad, un modo de pago o una cuenta de impuesto, y el tipo de factura de caja."""
	campo = {"UOM": "dte_unidad_medida", "Mode of Payment": "dte_forma_pago", "Account": "dte_tributo",
		"POS Settings": "invoice_type"}[doc.doctype]
	antes = doc.get_doc_before_save()
	if antes and (antes.get(campo) or None) == (doc.get(campo) or None):
		return
	anotar("Cambio de configuración", doc.get("company"), detalle={"documento": [doc.doctype, doc.name],
		"cambios": {campo: [antes.get(campo) if antes else None, doc.get(campo)]}})


def roles_del_usuario(doc, method=None):
	"""Rol asignado o retirado: Administrador DTE y System Manager, en la cadena del sitio."""
	antes = doc.get_doc_before_save()
	asignados, retirados = reglas.roles_cambiados(
		[r.role for r in (antes.roles if antes else [])], [r.role for r in doc.roles], ROLES_VIGILADOS)
	for tipo, roles in (("Rol asignado", asignados), ("Rol retirado", retirados)):
		for rol in roles:
			anotar(tipo, detalle={"rol": rol, "usuario": doc.name, "por": frappe.session.user})


def instalacion(anterior, nueva):
	if anterior != nueva:
		anotar("Instalación del conector", detalle={"version_anterior": anterior, "version_nueva": nueva})
