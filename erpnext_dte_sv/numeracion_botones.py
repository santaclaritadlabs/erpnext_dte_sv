"""Las series en el Emisor DTE, con su punto de partida, y los botones «Detener numeración» y «Reanudar numeración»:
qué DTE tiene la nube y no ERPNext, y desde qué número se sigue."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import frappe
from frappe.utils import cint, getdate, now_datetime

from erpnext_dte_sv import agentes, archivos, bitacora, conservacion, datos
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import (
	Serie,
	usado_con_la_otra_numeracion,
)
from erpnext_dte_sv.numeracion import CORRELATIVO
from erpnext_dte_sv.numeracion import detener as detener_serie
from erpnext_dte_sv.registro import (
	DT,
	PENDIENTE,
	TRANSMITIENDO,
	del_documento_firmado,
	encolar_emision,
	escribir,
)
from erpnext_dte_sv.reglas import archivo
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.bitacora import NUMERACION_REANUDADA
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, CENTRALIZADO, PRODUCCION, PRUEBAS
from erpnext_dte_sv.transmision import encolar_reintentos

LECTURAS_A_LA_VEZ = 16


@frappe.whitelist()
def series(empresa, numeracion):
	"""Las series del año con esa forma de numerar: ambiente, establecimiento, último número usado, y si el punto de partida
	se corrige y la numeración se detiene."""
	existe = frappe.db.exists("Emisor DTE", empresa)
	frappe.has_permission("Emisor DTE", "read", empresa if existe else None, throw=True)
	ano = reglas.ejercicio(getdate())
	establecimientos = [("", "", 1)]
	if numeracion != CENTRALIZADO:
		establecimientos = frappe.get_all(
			"Establecimiento DTE",
			{"emisor": empresa},
			["name", "codigo_mh", "activo"],
			order_by="codigo_mh",
			as_list=True,
		)
	es_tecnico = datos.TECNICO in frappe.get_roles() and not agentes.es_agente()
	puede = frappe.has_permission(CORRELATIVO, "write") and not agentes.es_agente()
	filas = []
	for ambiente in (PRODUCCION, PRUEBAS):
		for establecimiento, codigo_mh, activo in establecimientos:
			nombre = reglas.nombre_de_la_serie(establecimiento or empresa, ano, ambiente)
			serie = frappe.db.get_value(CORRELATIVO, nombre, ["ultimo_numero", "en_uso", "detenida"])
			if not (activo or serie):
				continue
			ultimo, en_uso, detenida = serie or (0, 0, 0)
			previo = usado_con_la_otra_numeracion(Serie(nombre, empresa, establecimiento, ano, ambiente))
			a_la_vista, se_corrige = reglas.serie_a_la_vista(ultimo, en_uso, previo)
			filas.append(
				{
					"nombre": nombre,
					"ambiente": ambiente,
					"establecimiento": establecimiento,
					"codigo_mh": codigo_mh,
					"ultimo": a_la_vista,
					"detenida": detenida,
					"se_corrige": bool(puede and se_corrige),
					"se_detiene": es_tecnico and not detenida,
				}
			)
	return filas


@frappe.whitelist()
def primeros_numeros(empresa, numeracion):
	"""Lo que muestra el cuadro que confirma el paso a Producción."""
	return [
		reglas.texto_primer_numero(s["codigo_mh"], s["ultimo"])
		for s in series(empresa, numeracion)
		if s["ambiente"] == PRODUCCION
	]


@frappe.whitelist(methods=["POST"])
def fijar_punto_de_partida(empresa, establecimiento, ambiente, ultimo):
	"""Guarda el Correlativo DTE del año con sus mismas validaciones y permisos."""
	agentes.solo_personas()
	serie = {
		"empresa": empresa,
		"establecimiento": establecimiento or None,
		"ejercicio": reglas.ejercicio(getdate()),
		"ambiente": ambiente,
	}
	nombre = reglas.nombre_de_la_serie(establecimiento or empresa, serie["ejercicio"], ambiente)
	existe = frappe.db.exists(CORRELATIVO, nombre)
	doc = frappe.get_doc(CORRELATIVO, nombre) if existe else frappe.get_doc({"doctype": CORRELATIVO, **serie})
	doc.ultimo_numero = cint(ultimo)
	doc.save()


@frappe.whitelist(methods=["POST"])
def detener(empresa, establecimiento, ambiente, ejercicio=None):
	"""No sale ningún DTE de la serie hasta reanudarla. Un respaldo del año anterior no tiene la serie de este: la crea."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	frappe.has_permission("Emisor DTE", "read", empresa, throw=True)
	if ambiente not in AMBIENTES:
		frappe.throw("Elige el ambiente de la serie.")
	establecimiento = establecimiento or ""
	datos.error(
		reglas.error_alcance(frappe.db.get_value("Emisor DTE", empresa, "numeracion"), establecimiento)
	)
	if establecimiento:
		duena = frappe.db.get_value("Establecimiento DTE", establecimiento, "emisor")
		datos.error(reglas.error_establecimiento_ajeno(establecimiento, duena, empresa))
	actual = reglas.ejercicio(getdate())
	ejercicio = cint(ejercicio) or actual
	nombre = reglas.nombre_de_la_serie(establecimiento or empresa, ejercicio, ambiente)
	if ejercicio != actual and not frappe.db.exists(CORRELATIVO, nombre):
		frappe.throw(f"La empresa no tiene una serie de {ejercicio}.")
	detener_serie(Serie(nombre, empresa, establecimiento, ejercicio, ambiente), frappe.session.user)


def _serie_detenida(nombre, *, bloquear=False):
	"""La serie, después de revisar el rol y el permiso sobre la empresa."""
	frappe.only_for(datos.TECNICO)
	c = frappe.db.get_value(
		CORRELATIVO,
		nombre,
		[
			"name",
			"empresa",
			"establecimiento",
			"ejercicio",
			"ambiente",
			"ultimo_numero",
			"detenida",
			"reanudada_desde",
		],
		as_dict=True,
		for_update=bloquear,
	)
	if not c:
		frappe.throw("No existe ese correlativo.", frappe.DoesNotExistError)
	frappe.has_permission("Emisor DTE", "read", c.empresa, throw=True)
	if not c.detenida:
		frappe.throw("La numeración ya se reanudó.")
	return c


def _comparar(c):
	"""Lo que dice la nube: ultimo (el mayor número, 0 si no tiene ninguno), faltan (los DTE que ERPNext no tiene) y sin_nube (por qué
	no se pudo leer, o None). Cada DTE que falta: numero, codigo, clave, firmado, sellado, documento, y local si ERPNext lo tiene todavía sin
	emitir."""
	if not frappe.db.get_value("Emisor DTE", c.empresa, "copia_nube"):
		return SimpleNamespace(ultimo=0, faltan=[], sin_nube=reglas.SIN_NUBE)
	try:
		ultimo, faltan = _leer_nube(c)
	except Exception as e:
		codigo = conservacion.codigo_error(e)
		motivo = f"{archivo.explicar_error(codigo, frappe.db.get_value('Emisor DTE', c.empresa, 's3_bucket'))} ({codigo})"
		frappe.log_error(f"Numeración de {c.empresa}: no se pudo leer la nube")
		return SimpleNamespace(ultimo=0, faltan=[], sin_nube=reglas.msg_nube_sin_respuesta(motivo))
	return SimpleNamespace(ultimo=ultimo, faltan=faltan, sin_nube=None)


def _leer_nube(c):
	s3, bucket = conservacion.cliente(c.empresa)
	nit = datos.nit(c.empresa)
	carpeta = conservacion.carpeta_de_numeros(nit, c.ambiente, c.ejercicio, c.establecimiento)
	copiados = conservacion.numeros_copiados(s3, bucket, carpeta, c.reanudada_desde)
	locales = {
		d.name: d
		for d in frappe.get_all(
			DT, {"empresa": c.empresa}, ["name", "estado", "numero_control", "documento_tipo", "documento"]
		)
	}
	faltan = [
		SimpleNamespace(numero=numero, codigo=codigo, mes=mes, local=locales.get(codigo))
		for numero, mes, codigo in copiados
		if codigo not in locales or reglas.sin_emitir(locales[codigo].estado, locales[codigo].numero_control)
	]

	def leer(f):
		meses = f"{nit}/{AMBIENTES[c.ambiente]}/{c.ejercicio}/{f.mes:02d}/"
		return conservacion.firmado_copiado(s3, bucket, meses, f.codigo)

	with ThreadPoolExecutor(LECTURAS_A_LA_VEZ) as hilos:
		for f, (clave, firmado, sellado) in zip(faltan, hilos.map(leer, faltan), strict=True):
			f.clave, f.firmado, f.sellado = clave, firmado, sellado
			f.documento = rd.leer(archivos.contenido_firmado(firmado)) if firmado else None
	return max((numero for numero, _, _ in copiados), default=0), faltan


def _a_la_vista(f):
	fila = {"numero": f.numero, "codigo": f.codigo, "sellado": f.sellado}
	if f.local:
		fila |= {"documento_tipo": f.local.documento_tipo, "documento": f.local.documento}
	if f.documento:
		ident = f.documento["identificacion"]
		fila |= {
			"numero_control": ident["numeroControl"],
			"fecha": ident["fecEmi"],
			"receptor": rd.receptor_de(f.documento)["nombre"],
			"total": float(rd.total(f.documento["resumen"])),
		}
	return fila


@frappe.whitelist(methods=["POST"])
def comparar(nombre):
	"""Lo que muestra el cuadro."""
	c = _serie_detenida(nombre)
	nube = _comparar(c)
	return {
		"faltan": [_a_la_vista(f) for f in nube.faltan],
		"en_erpnext": c.ultimo_numero,
		"en_la_nube": nube.ultimo,
		"sin_nube": nube.sin_nube,
		"minimo": max(c.ultimo_numero, nube.ultimo),
	}


@frappe.whitelist(methods=["POST"])
def reanudar(nombre, ultimo, sin_nube=0):
	"""sin_nube: el cuadro ya mostró que la nube no se pudo leer. La serie sigue después de ese número y salen los DTE que esperaban. Un DTE que en ERPNext seguía sin emitir toma el
	documento firmado que ya se envió, en vez de firmarse otra vez con otro número. Hace commit."""
	agentes.solo_personas()
	nube = _comparar(_serie_detenida(nombre))
	if nube.sin_nube and not cint(sin_nube):
		frappe.throw(nube.sin_nube)
	por_recuperar = [f for f in nube.faltan if f.local]
	for f in por_recuperar:
		if not f.firmado:
			frappe.throw(reglas.msg_sin_firmado(f.numero, f.codigo, f.local.documento))
	frappe.db.commit()  # lo que sigue lee la base como está ahora, no como estaba antes de leer la copia externa
	# Primero los DTE y después la serie, en el mismo orden que la emisión: al revés se bloquearían entre sí.
	for f in por_recuperar:
		frappe.db.get_value(DT, f.codigo, "name", for_update=True)
	c = _serie_detenida(nombre, bloquear=True)
	ultimo = cint(ultimo)
	datos.error(reglas.error_al_reanudar(ultimo, max(c.ultimo_numero, nube.ultimo)))
	for f in por_recuperar:
		_recuperar(f)
	frappe.db.set_value(
		CORRELATIVO, nombre, {"ultimo_numero": ultimo, "reanudada_desde": ultimo, "detenida": 0}
	)
	bitacora.anotar(
		NUMERACION_REANUDADA,
		c.empresa,
		detalle={
			"correlativo": nombre,
			"ultimo_numero": [c.ultimo_numero, ultimo],
			"en_la_nube": nube.sin_nube or nube.ultimo,
			"faltan": [[f.numero, f.codigo] for f in nube.faltan if not f.local],
			"recuperados": [f.codigo for f in por_recuperar],
		},
	)
	frappe.get_doc(CORRELATIVO, nombre).add_comment(
		"Info",
		frappe.render_template(
			"erpnext_dte_sv/plantillas/numeracion_reanudada.html",
			{"ultimo": ultimo, "faltan": [_a_la_vista(f) for f in nube.faltan if not f.local]},
		),
	)
	frappe.db.commit()
	for codigo in frappe.get_all(
		DT,
		{"empresa": c.empresa, "ambiente": c.ambiente, "estado": PENDIENTE, "motivo_espera": reglas.NUM_01},
		pluck="name",
	):
		encolar_emision(codigo)


def _recuperar(f):
	"""El DTE salió después del respaldo: guarda el mismo documento firmado y lo consulta en el MH."""
	dte = frappe.db.get_value(
		DT,
		f.codigo,
		["empresa", "tipo_dte", "receptor", "estado", "numero_control"],
		as_dict=True,
		for_update=True,
	)
	if not reglas.sin_emitir(dte.estado, dte.numero_control):
		return
	jws = f"{f.codigo}.jws"
	archivos.guardar(f.codigo, jws, f.firmado.encode())
	frappe.db.set_value(
		"DTE Archivo", {"parent": f.codigo, "nombre": jws}, "clave", f.clave, update_modified=False
	)
	escribir(
		f.codigo,
		estado=TRANSMITIENDO,
		envios=1,
		ultimo_envio=now_datetime(),
		situacion="Ya se había enviado al MH: el conector lo consulta.",
		**del_documento_firmado(dte, f.documento["identificacion"]["numeroControl"], f.documento),
	)
	frappe.db.after_commit.add(lambda: encolar_reintentos(f.codigo))
