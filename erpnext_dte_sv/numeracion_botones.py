"""Las series en el Emisor DTE, con su punto de partida, y los botones «Detener numeración» y «Reanudar numeración»:
qué DTE tiene la nube y no ERPNext, desde qué número se sigue y la recuperación de los que faltan."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	agentes,
	archivos,
	bitacora,
	conservacion,
	constancia_renta,
	datos,
	originales,
	originales_nube,
	renta_configuracion,
)
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import (
	Serie,
	usado_con_la_otra_numeracion,
)
from erpnext_dte_sv.numeracion import CORRELATIVO
from erpnext_dte_sv.numeracion import detener as detener_serie
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import archivo
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import originales as ro
from erpnext_dte_sv.reglas.bitacora import NUMERACION_REANUDADA
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, CENTRALIZADO, PRODUCCION, PRUEBAS
from erpnext_dte_sv.reglas.constancia_renta import numero_de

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
	"""Lo que dice la nube: ultimo (el mayor número, 0 si no tiene ninguno), faltan (los DTE por recuperar) y sin_nube (por qué no se pudo
	leer, o None). Cada DTE que falta: numero, codigo, clave, firmado, sellado, documento, y local si ERPNext lo tiene todavía sin
	terminar."""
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
	posibles = [
		SimpleNamespace(numero=numero, codigo=codigo, mes=mes, local=locales.get(codigo))
		for numero, mes, codigo in copiados
		if codigo not in locales or reglas.falta_en_erpnext(**_como_esta(locales[codigo]), sellado=True)
	]

	def leer(f):
		meses = f"{nit}/{AMBIENTES[c.ambiente]}/{c.ejercicio}/{f.mes:02d}/"
		return conservacion.firmado_copiado(s3, bucket, meses, f.codigo)

	with ThreadPoolExecutor(LECTURAS_A_LA_VEZ) as hilos:
		for f, (clave, firmado, sellado) in zip(posibles, hilos.map(leer, posibles), strict=True):
			f.clave, f.firmado, f.sellado = clave, firmado, sellado
			f.documento = rd.leer(archivos.contenido_firmado(firmado)) if firmado else None
	faltan = [f for f in posibles if reglas.falta_en_erpnext(**_como_esta(f.local), sellado=f.sellado)]
	return max((numero for numero, _, _ in copiados), default=0), faltan


def _como_esta(local):
	return {c: local and local[c] for c in ("estado", "numero_control")}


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


def _de_la_serie(c):
	"""Los filtros de los DTE que llevan un número de la serie."""
	filtros = {
		"empresa": c.empresa,
		"ambiente": c.ambiente,
		"fecha_emision": ["between", [f"{c.ejercicio}-01-01", f"{c.ejercicio}-12-31"]],
	}
	return filtros | ({"establecimiento": c.establecimiento} if c.establecimiento else {})


def _ultimo_en_erpnext(c):
	"""El mayor entre el de la serie y los de «Subir DTE»."""
	subidos = frappe.get_all(
		DT, {**_de_la_serie(c), "recuperado": 1, "numero_control": ["is", "set"]}, pluck="numero_control"
	)
	return max(c.ultimo_numero, *map(reglas.consecutivo, subidos), 0)


def _ultima_constancia(c):
	"""La última constancia de renta del año en ERPNext: "" si no hay ninguna y None si la empresa no retiene renta."""
	if not renta_configuracion.calcula(c.empresa):
		return None
	ultima = constancia_renta.ultima_del_ano(c.ejercicio)
	return numero_de(c.ejercicio, ultima) if ultima else ""


@frappe.whitelist(methods=["POST"])
def comparar(nombre):
	"""Lo que muestra el cuadro."""
	c = _serie_detenida(nombre)
	nube = _comparar(c)
	en_erpnext = _ultimo_en_erpnext(c)
	return {
		"faltan": [_a_la_vista(f) for f in nube.faltan],
		"en_erpnext": en_erpnext,
		"en_la_nube": nube.ultimo,
		"sin_nube": nube.sin_nube,
		"minimo": max(en_erpnext, nube.ultimo),
		"margen": reglas.MARGEN,
		"constancia": _ultima_constancia(c),
	}


@frappe.whitelist(methods=["POST"])
def reanudar(nombre, ultimo, margen=0, sin_nube=0, perdido=None):
	"""La serie sigue después del último número usado y del margen. Lo que la nube tiene y ERPNext no, se recupera en segundo plano, y los DTE sin
	terminar no salen hasta que el MH diga si los tiene. sin_nube: el cuadro ya mostró que la nube no se pudo leer. perdido: lo que se sabe del
	respaldo restaurado, {restaurado, hora_respaldo, hora_dano, constancia}: si se restauró uno, sus horas, y la última constancia de renta usada.
	Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	perdido = frappe.parse_json(perdido) or {}
	restaurado = None if perdido.get("restaurado") in (None, "") else bool(cint(perdido["restaurado"]))
	respaldo, dano = (
		get_datetime(perdido[c]) if restaurado and perdido.get(c) else None
		for c in ("hora_respaldo", "hora_dano")
	)
	datos.error(reglas.error_horas(restaurado, respaldo, dano, now_datetime()))
	# Sin horas quedan las de la restauración anterior: la serie se pudo detener por un 004.
	horas = {"hora_respaldo": respaldo, "hora_dano": dano} if dano else {}
	nube = _comparar(_serie_detenida(nombre))
	if nube.sin_nube and not cint(sin_nube):
		frappe.throw(nube.sin_nube)
	frappe.db.commit()  # lo que sigue lee la base como está ahora, no como estaba antes de leer la copia externa
	# Primero los DTE y después la serie, en el mismo orden que la emisión: al revés se bloquearían entre sí.
	originales.por_comprobar(_de_la_serie(_serie_detenida(nombre)))
	originales.por_comprobar({"name": ["in", [f.codigo for f in nube.faltan if f.local] or [""]]})
	c = _serie_detenida(nombre, bloquear=True)
	ultimo, margen = cint(ultimo), cint(margen)
	datos.error(reglas.error_al_reanudar(ultimo, max(_ultimo_en_erpnext(c), nube.ultimo), margen))
	if perdido.get("constancia"):
		constancia_renta.continuar_desde(perdido["constancia"], c.ejercicio)
	desde = ultimo + margen
	frappe.db.set_value(
		CORRELATIVO,
		nombre,
		{
			"ultimo_numero": desde,
			"reanudada_desde": desde,
			"ultimo_encontrado": ultimo,
			"margen": margen,
			"detenida": 0,
			**horas,
		},
	)
	dias = conservacion.anotar_dias_perdidos(c.empresa, respaldo, dano) if horas else None
	bitacora.anotar(
		NUMERACION_REANUDADA,
		c.empresa,
		detalle={
			"correlativo": nombre,
			"ultimo_numero": [c.ultimo_numero, desde],
			"ultimo_encontrado": ultimo,
			"margen": margen,
			"se_restauro_un_respaldo": restaurado,
			"dias_con_otra_bitacora_en_la_nube": dias,
			"ultima_constancia": perdido.get("constancia"),
			**{campo: str(hora) for campo, hora in horas.items()},
			"en_la_nube": nube.sin_nube or nube.ultimo,
			"por_recuperar": [[f.numero, f.codigo] for f in nube.faltan],
		},
	)
	frappe.get_doc(CORRELATIVO, nombre).add_comment(
		"Info",
		frappe.render_template(
			"erpnext_dte_sv/plantillas/numeracion_reanudada.html",
			{"ultimo": ultimo, "margen": margen, "faltan": [_a_la_vista(f) for f in nube.faltan]},
		),
	)
	frappe.db.commit()
	frappe.enqueue(
		"erpnext_dte_sv.numeracion_botones.recuperar",
		queue="long",
		job_id=f"dte-recuperar-{nombre}",
		nombre=nombre,
		desde=c.reanudada_desde,
		sin_nube=bool(nube.sin_nube),
	)


def recuperar(nombre, desde, *, sin_nube):
	"""Después de reanudar: guarda los DTE de la nube que ERPNext no tiene y le pregunta al MH por los que quedaron sin terminar. desde: el
	número hasta el que la nube ya se había comparado. Hace commit."""
	campos = ["name", "empresa", "establecimiento", "ejercicio", "ambiente", "hora_respaldo", "hora_dano"]
	c = frappe.db.get_value(CORRELATIVO, nombre, campos, as_dict=True)
	c.reanudada_desde = desde
	nube = SimpleNamespace(faltan=[], sin_nube=None) if sin_nube else _comparar(c)
	cuantos, sin_recuperar = Counter(), []
	for i, f in enumerate(nube.faltan, 1):
		frappe.publish_progress(
			100 * i / len(nube.faltan), title="Recuperando DTE", description=f"{i} de {len(nube.faltan)}"
		)
		situacion = _de_la_nube(f, c.empresa)
		cuantos[situacion] += 1
		if situacion == ro.NO_SE_GUARDO:
			sin_recuperar.append(str(f.numero))
	invalidaciones = []
	if not (sin_nube or nube.sin_nube):
		retornos, invalidaciones, fallidos = originales_nube.recuperar(
			c.empresa, c.ambiente, c.hora_respaldo, c.hora_dano
		)
		cuantos.update(retornos)
		sin_recuperar += fallidos
	originales.revisar_por_comprobar()
	if sin_recuperar or cuantos or ro.RECUPERADO in invalidaciones or nube.sin_nube:
		datos.avisar(
			[frappe.session.user],
			f"Recuperación de DTE: {nombre}",
			nube.sin_nube
			or ro.msg_resumen(
				cuantos[ro.RECUPERADO],
				cuantos[ro.POR_COMPROBAR],
				sin_recuperar,
				invalidaciones=invalidaciones.count(ro.RECUPERADO),
			),
			CORRELATIVO,
			nombre,
		)
	frappe.db.commit()


def _de_la_nube(f, empresa):
	"""Qué pasó con un DTE de la nube. Uno que falla no detiene a los demás. Hace commit."""
	if not f.firmado:
		return ro.NO_SE_GUARDO
	try:
		return originales.recuperar(ro.de_firmado(f.firmado), empresa, f.clave)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(f"DTE {f.codigo}: no se pudo recuperar de la nube")
		frappe.db.commit()
		return ro.NO_SE_GUARDO
