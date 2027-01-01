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
from erpnext_dte_sv.reglas.agentes import ROL as ROL_DE_AGENTE
from erpnext_dte_sv.reglas.correlativo import ZONA_SV

DT = "Bitacora DTE"
CABEZA = "Cabeza Bitacora DTE"
SITIO = "Sitio"
ROLES_VIGILADOS = (*datos.ROLES_DE_GESTION, ROL_DE_AGENTE)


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
	pendientes.append(
		{
			"cadena": empresa or SITIO,
			"fecha": ahora_sv(),
			"usuario": usuario or frappe.session.user,
			"empresa": empresa,
			"dte": dte,
			"tipo": tipo,
			"resultado": resultado,
			"detalle": json.dumps(
				reglas.sin_secretos(detalle or {}), ensure_ascii=False, sort_keys=True, default=str
			),
		}
	)


def olvidar():
	"""Quita las líneas sin escribir de algo que se deshizo hasta un punto de guardado, donde Frappe no avisa."""
	_pendientes().clear()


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
		frappe.db.sql(
			f"insert ignore into `tab{CABEZA}` (name, cadena, numero, hash, verificado_numero, creation, "
			"modified, owner, modified_by) values (%s, %s, 0, %s, 0, now(6), now(6), 'Administrator', 'Administrator')",
			(cadena, cadena, reglas.CEROS),
		)
		numero, anterior = frappe.db.sql(
			f"select numero, hash from `tab{CABEZA}` where name = %s for update", cadena
		)[0]
		propias = [l for l in lineas if l["cadena"] == cadena]
		numero, ultimo = reglas.encadenar(propias, numero, anterior)
		for l in propias:
			doc = frappe.get_doc({"doctype": DT, **l})
			doc.name = f"{cadena}-{l['numero']:010d}"
			doc.flags.dte_conector = True
			doc.db_insert()
		frappe.db.sql(
			f"update `tab{CABEZA}` set numero = %s, hash = %s, modified = now(6) where name = %s",
			(numero, ultimo, cadena),
		)


# --- Verificación ---


PARTE = 5000


def verificar(cadena, completa=False):
	"""Recalcula la cadena, por partes de PARTE líneas: desde la última línea verificada o, si es completa, desde la
	primera. Devuelve el número de la primera línea rota o None."""
	cabeza = frappe.db.get_value(
		CABEZA, cadena, ["numero", "verificado_numero", "verificado_hash"], as_dict=True
	)
	if not cabeza:
		return None
	if completa:
		desde, anterior = 0, reglas.CEROS
	else:
		desde, anterior = cabeza.verificado_numero or 0, cabeza.verificado_hash or reglas.CEROS
	numero, ultimo = desde, anterior
	while True:
		lineas = frappe.get_all(
			DT,
			filters={"cadena": cadena, "numero": [">", numero]},
			fields=["numero", "hash_anterior", "hash", *reglas.CAMPOS],
			order_by="numero asc",
			limit=PARTE,
		)
		rota = reglas.primera_rota(_tipos(lineas), numero, ultimo)
		if rota is not None:
			return rota
		if not lineas:
			break
		numero, ultimo = lineas[-1]["numero"], lineas[-1]["hash"]
	if numero != (cabeza.numero or 0):
		return numero + 1  # faltan líneas al final
	if numero > (cabeza.verificado_numero or 0):
		frappe.db.set_value(
			CABEZA, cadena, {"verificado_numero": numero, "verificado_hash": ultimo}, update_modified=False
		)
	return None


def _tipos(lineas):
	"""La fecha vuelve de la base de datos como datetime; se escribió con el mismo valor."""
	return [{**l, "fecha": l["fecha"]} for l in lineas]


def ultima_del_dia(cadena, dia):
	"""(número, hash) de la última línea de la cadena en ese día (hora de El Salvador)."""
	fila = frappe.db.sql(
		f"select numero, hash from `tab{DT}` where cadena = %s and date(fecha) <= %s "
		"order by numero desc limit 1",
		(cadena, dia),
	)
	return fila[0] if fila else (0, reglas.CEROS)


@frappe.whitelist()
def hash_del_dia(empresa, dia):
	frappe.only_for(datos.ROLES_DE_GESTION)
	return {c: ultima_del_dia(c, dia) for c in (empresa, SITIO)}


# --- Lo que se anota sin que lo pida el trabajo de emisión ---

CONFIGURACION = ("Emisor DTE", "Establecimiento DTE", "Punto de Venta DTE", "Correlativo DTE")
OCULTOS = {
	"Emisor DTE": {
		"activo_desde",
		"sitio_autorizado",
		"riesgo_aceptado",
		"huella_llave",
		"llave_de_datos_cifrada",
		"copias_pendientes",
		"copias_error",
		"ultima_copia",
		"ultimo_error",
		"archivo_probado",
		"fallos_correo_respaldo",
		"error_correo_respaldo",
		"correo_probado",
		"resumen_enviado",
		"verificar_dia",
		"bloqueo_10_anos",
		"riesgo_copia_aceptado",
		"confirmar_cambio",
		"bitacora_externa",
		*(
			f"{c}_{a}"
			for a in ("pruebas", "produccion")
			for c in (
				"estado",
				"token_vence",
				"bloqueo",
				"codigo_bloqueo",
				"certificado_vence",
				"aviso_vencimiento",
			)
		),
	},
}
RESPONSABLES = "responsables_invalidacion"
CAMPOS_EMPRESA = (
	"tax_id",
	"company_name",
	"dte_nrc",
	"dte_actividad_economica",
	"dte_nombre_comercial",
	"phone_no",
	"email",
)


def _valores(doc):
	valores = {}
	for df in doc.meta.fields:
		if df.fieldtype in ("Section Break", "Column Break", "Tab Break", "HTML", "Button"):
			continue
		if df.fieldtype == "Table":
			valores[df.fieldname] = [
				{
					k: v
					for k, v in r.as_dict().items()
					if k not in frappe.model.default_fields
					and k not in ("parentfield", "parenttype", "idx", "doctype")
				}
				for r in doc.get(df.fieldname) or []
			]
		elif df.fieldtype == "Password":
			valores[df.fieldname] = (
				"cambiada" if doc.get(df.fieldname) and not set(doc.get(df.fieldname)) <= {"*"} else None
			)
		else:
			valores[df.fieldname] = doc.get(df.fieldname)
	return valores


def empresa_de(doc):
	return {
		"Emisor DTE": doc.get("empresa"),
		"Establecimiento DTE": doc.get("emisor"),
		"Punto de Venta DTE": doc.get("empresa"),
		"Correlativo DTE": doc.get("empresa"),
	}.get(doc.doctype) or doc.get("company")


def configuracion_guardada(doc, method=None):
	"""Una línea por guardado con cada campo cambiado (no los que escribe el conector)."""
	antes = doc.get_doc_before_save()
	cambios = reglas.cambios(_valores(antes) if antes else {}, _valores(doc), OCULTOS.get(doc.doctype, ()))
	cambios = {k: (["cambiada", "cambiada"] if v[1] == "cambiada" else v) for k, v in cambios.items()}
	if RESPONSABLES in cambios:
		anotar(
			"Cambio en responsables de invalidación",
			empresa_de(doc),
			detalle={
				"documento": [doc.doctype, doc.name],
				"cambios": {RESPONSABLES: cambios.pop(RESPONSABLES)},
			},
		)
	if cambios:
		anotar(
			"Cambio de configuración",
			empresa_de(doc),
			detalle={
				"documento": [doc.doctype, doc.name],
				"accion": "crear" if not antes else "cambiar",
				"cambios": cambios,
			},
		)


def configuracion_borrada(doc, method=None):
	anotar(
		"Cambio de configuración",
		empresa_de(doc),
		detalle={"documento": [doc.doctype, doc.name], "accion": "borrar"},
	)


def empresa_guardada(doc, method=None):
	if not frappe.db.exists("Emisor DTE", doc.name):
		return
	antes = doc.get_doc_before_save()
	viejo = {c: antes.get(c) for c in CAMPOS_EMPRESA} if antes else {}
	cambios = reglas.cambios(viejo, {c: doc.get(c) for c in CAMPOS_EMPRESA})
	if cambios:
		anotar(
			"Cambio de configuración",
			doc.name,
			detalle={"documento": ["Company", doc.name], "cambios": cambios},
		)


def maestro_guardado(doc, method=None):
	"""Códigos del MH de una unidad, un modo de pago o una cuenta de impuesto, el tipo de factura de caja y el cliente de un almacén."""
	campos = {
		"UOM": ("dte_unidad_medida",),
		"Mode of Payment": ("dte_forma_pago",),
		"Account": ("dte_tributo", "dte_concepto_exportacion", "dte_cargo_sin_impuesto"),
		"POS Settings": ("invoice_type",),
		"Warehouse": ("dte_cliente", "dte_titulo"),
	}[doc.doctype]
	antes = doc.get_doc_before_save()
	cambios = {
		campo: [antes.get(campo) if antes else None, doc.get(campo)]
		for campo in campos
		if not antes or (antes.get(campo) or None) != (doc.get(campo) or None)
	}
	if not cambios:
		return
	anotar(
		"Cambio de configuración",
		doc.get("company"),
		detalle={
			"documento": [doc.doctype, doc.name],
			"cambios": cambios,
		},
	)


def roles_del_usuario(doc, method=None):
	"""Rol asignado o retirado: Administrador DTE, System Manager y Agente DTE, en la cadena del sitio."""
	antes = doc.get_doc_before_save()
	asignados, retirados = reglas.roles_cambiados(
		[r.role for r in (antes.roles if antes else [])], [r.role for r in doc.roles], ROLES_VIGILADOS
	)
	for tipo, roles in (("Rol asignado", asignados), ("Rol retirado", retirados)):
		for rol in roles:
			anotar(tipo, detalle={"rol": rol, "usuario": doc.name, "por": frappe.session.user})


def instalacion(anterior, nueva):
	if anterior != nueva:
		anotar("Instalación del conector", detalle={"version_anterior": anterior, "version_nueva": nueva})
