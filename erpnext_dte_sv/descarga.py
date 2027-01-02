"""«Archivos del mes» y la prueba del respaldo (ESP-017): arman los ZIP de un período con su índice, los entregan mientras existen, y
leen un mes completo de la copia externa. Solo para quien administra los DTE."""

import errno
import hashlib
import shutil
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import frappe
from frappe import _dict
from frappe.query_builder.functions import Max, Sum
from frappe.utils import add_to_date, get_first_day, get_last_day, getdate, now_datetime
from frappe.utils.background_jobs import is_job_enqueued
from frappe.utils.response import send_private_file

from erpnext_dte_sv import agentes, archivos, bitacora, conexion, conservacion, datos, panel, registro
from erpnext_dte_sv.periodo import Periodo
from erpnext_dte_sv.reglas import archivo as reglas_archivo
from erpnext_dte_sv.reglas import bitacora as bitacora_reglas
from erpnext_dte_sv.reglas import descarga as reglas
from erpnext_dte_sv.reglas import recibidos as reglas_recibidos

DT = reglas.DOCTYPE
ARCHIVO = "DTE Archivo"
CARPETA = "descargas_dte"  # en la carpeta privada del sitio, fuera de lo que lleva su copia de respaldo
HORAS_DEL_TRABAJO = 6
POR_PAGINA = 100
DEL_DTE = (
	"name",
	"clase",
	"tipo_dte",
	"numero_control",
	"fecha_emision",
	"receptor",
	"total_pagar",
	"estado",
	"sello",
)
DEL_RECIBIDO = (
	"name",
	"clase",
	"tipo",
	"numero",
	"codigo",
	"fecha_emision",
	"emisor_nombre",
	"total",
	"moneda",
	"estado",
)
DOCTYPE_DE = {reglas.EMITIDO: archivos.DT, reglas.RECIBIDO: archivos.RECIBIDO}


# --- Pedir ---


@frappe.whitelist()
def meses(empresa, ambiente=None):
	"""[{value, label}] de los meses con DTE o documentos recibidos, del más nuevo al más antiguo: lo que ofrecen los dos cuadros."""
	panel.revisar_acceso(empresa)
	ambiente = ambiente or frappe.db.get_value(panel.EMISOR, empresa, "ambiente")
	fechas = set()
	for doctype in DOCTYPE_DE.values():
		d = frappe.qb.DocType(doctype)
		consulta = frappe.qb.from_(d).select(d.fecha_emision).distinct()
		fechas.update(consulta.where(_de_la_empresa(d, empresa, ambiente)).run(pluck=True))
	primeros = sorted({get_first_day(f) for f in fechas if f}, reverse=True)
	return [{"value": str(m), "label": reglas.periodo(m, m)} for m in primeros]


def _de_la_empresa(t, empresa, ambiente):
	"""La condición sobre un DTE o un documento recibido. Lo que no es un DTE no tiene ambiente y vale en los dos."""
	del_ambiente = t.ambiente == ambiente
	if t.get_table_name() == f"tab{archivos.RECIBIDO}":
		del_ambiente |= t.ambiente.isnull() | (t.ambiente == "")
	return (t.empresa == empresa) & del_ambiente


def _del_periodo(t, p):
	return _de_la_empresa(t, p.empresa, p.ambiente) & t.fecha_emision.between(p.desde, p.hasta)


@frappe.whitelist(methods=["POST"])
def pedir(empresa, desde, hasta, ambiente=None, incluye=reglas.AMBOS):
	"""Pide los archivos de esos meses completos. Devuelve el registro donde queda el resultado."""
	agentes.solo_personas()
	if incluye not in reglas.SENTIDOS:
		frappe.throw("Elige emitidos, recibidos o los dos.")
	p = _meses_completos(empresa, desde, hasta, ambiente, incluye)
	datos.error(reglas.error_de_espacio(_cuanto_ocupan(p, incluye), _libres()))
	return _crear(reglas.ARCHIVOS_DEL_MES, p, incluye, "preparar")


@frappe.whitelist(methods=["POST"])
def repetir(nombre):
	"""«Preparar otra vez»: una descarga nueva del mismo período."""
	agentes.solo_personas()
	d = _leer(nombre)
	return pedir(d.empresa, d.desde, d.hasta, d.ambiente, d.incluye)


@frappe.whitelist(methods=["POST"])
def probar_respaldo(empresa, mes):
	"""Pide leer ese mes completo de la copia externa, en el ambiente en uso."""
	agentes.solo_personas()
	p = _meses_completos(empresa, mes, mes)
	if not frappe.db.get_value(panel.EMISOR, empresa, "copia_nube"):
		frappe.throw("La empresa no tiene copia en la nube.")
	conexion.exigir_sitio_autorizado(empresa)
	return _crear(reglas.PRUEBA_DEL_RESPALDO, p, reglas.AMBOS, "probar")


def _meses_completos(empresa, desde, hasta, ambiente=None, incluye=reglas.AMBOS):
	p = Periodo(
		{
			"empresa": empresa,
			"desde": get_first_day(desde),
			"hasta": get_last_day(hasta),
			"ambiente": ambiente,
		}
	)
	if not any(_hay(DOCTYPE_DE[sentido], p) for sentido in reglas.SENTIDOS[incluye]):
		frappe.throw("Ese período no tiene documentos.")
	return p


def _hay(doctype, p):
	t = frappe.qb.DocType(doctype)
	return bool(frappe.qb.from_(t).select(t.name).where(_del_periodo(t, p)).limit(1).run())


def _crear(clase, p, incluye, metodo):
	"""El registro, y su trabajo en segundo plano. Si ese período ya se está preparando, el que está en proceso."""
	campos = {
		"clase": clase,
		"empresa": p.empresa,
		"ambiente": p.ambiente,
		"desde": p.desde,
		"hasta": p.hasta,
		"incluye": incluye,
		"estado": reglas.EN_PROCESO,
	}
	if en_proceso := frappe.db.get_value(DT, campos):
		return en_proceso
	with archivos.del_conector():
		titulo = reglas.periodo(p.desde, p.hasta)
		d = frappe.get_doc({"doctype": DT, **campos, "periodo": titulo, "pedida_el": now_datetime()})
		d.insert(ignore_permissions=True)
	frappe.enqueue(
		f"erpnext_dte_sv.descarga.{metodo}",
		queue="long",
		timeout=HORAS_DEL_TRABAJO * 3600,
		job_id=_trabajo_de(d.name),
		enqueue_after_commit=True,
		nombre=d.name,
	)
	return d.name


def _trabajo_de(nombre):
	return f"dte-descarga-{nombre}"


def _cuanto_ocupan(p, incluye):
	"""Los bytes de los archivos del período. Comprimidos ocupan menos."""
	total = 0
	for sentido in reglas.SENTIDOS[incluye]:
		doctype = DOCTYPE_DE[sentido]
		d, f = frappe.qb.DocType(doctype), frappe.qb.DocType("File")
		uno = (
			frappe.qb.from_(d)
			.join(f)
			.on((f.attached_to_doctype == doctype) & (f.attached_to_name == d.name))
			.select(Max(f.file_size).as_("bytes"))
			.where(_del_periodo(d, p))
			.groupby(d.name, f.file_url)
		)
		total += int(frappe.qb.from_(uno).select(Sum(uno.bytes)).run()[0][0] or 0)
	return total


def _libres():
	return shutil.disk_usage(frappe.get_site_path("private")).free


def _carpeta(nombre):
	return Path(frappe.get_site_path("private", CARPETA, nombre))


# --- Los dos trabajos ---


@contextmanager
def _trabajo(nombre, explicar):
	"""El registro que se está preparando, o None si ya terminó. Un error lo deja «Interrumpida», borra lo que iba y se lo dice a quien
	lo pidió: deshace la transacción y hace commit. explicar(error): el motivo, en palabras."""
	d = frappe.get_doc(DT, nombre)
	try:
		yield d if d.estado == reglas.EN_PROCESO else None
	except Exception as e:
		frappe.db.rollback()
		_interrumpir(d, explicar(e))
		frappe.db.commit()
		raise


def _interrumpir(d, motivo):
	shutil.rmtree(_carpeta(d.name), ignore_errors=True)
	d.db_set({"estado": reglas.INTERRUMPIDA, "motivo": motivo, "terminada_el": now_datetime()})
	datos.notificar(
		d.owner,
		reglas.asunto(d.clase, d.periodo, reglas.INTERRUMPIDA),
		reglas.msg_interrumpida(d.clase, d.periodo, motivo),
		DT,
		d.name,
	)


def _por_que(error):
	sin_espacio = isinstance(error, OSError) and error.errno == errno.ENOSPC
	return reglas.SIN_ESPACIO_LIBRE if sin_espacio else reglas.CORTADA


def preparar(nombre):
	"""Arma los ZIP y el índice de la descarga. Hace commit al terminar cada ZIP, para que el registro diga cuántos documentos lleva,
	y al final."""
	with _trabajo(nombre, _por_que) as d:
		if not d:
			return
		documentos = _documentos(d)
		carpeta = _carpeta(d.name)
		carpeta.mkdir(parents=True, exist_ok=True)
		rutas = [carpeta / z for z in reglas.nombres_de_los_zip(d.desde, d.hasta, len(documentos))]
		filas, diferencias = [], []
		for n, ruta in enumerate(rutas):
			parte = documentos[n * reglas.DOCUMENTOS_POR_ZIP : (n + 1) * reglas.DOCUMENTOS_POR_ZIP]
			_llenar(ruta, parte, filas, diferencias)
			d.db_set("cantidad", len({f["registro"] for f in filas}))
			frappe.db.commit()
		indice = reglas.indice(filas)
		for ruta in rutas:
			with zipfile.ZipFile(ruta, "a", zipfile.ZIP_DEFLATED) as z:
				z.writestr(reglas.INDICE, indice)
		_terminar_descarga(d, rutas, indice, filas, diferencias)
		frappe.db.commit()


def _documentos(d):
	"""Los DTE del período y después los documentos recibidos, todos con los campos que usan el ZIP y su índice. base: con qué empieza
	el nombre de sus archivos; principal: el que no puede faltar, o None."""
	de = {reglas.EMITIDO: (DEL_DTE, _emitido), reglas.RECIBIDO: (DEL_RECIBIDO, _recibido)}
	return [
		_dict(fila, sentido=sentido)
		for sentido in reglas.SENTIDOS[d.incluye]
		for fila in map(de[sentido][1], _leidos(DOCTYPE_DE[sentido], de[sentido][0], d))
	]


def _leidos(doctype, campos, p):
	t = frappe.qb.DocType(doctype)
	consulta = frappe.qb.from_(t).select(*(t[c] for c in campos)).where(_del_periodo(t, p))
	return consulta.orderby(t.fecha_emision, t.name).run(as_dict=True)


def _emitido(d):
	principal = reglas.archivo_principal(d.name, evento_de_contingencia=d.clase == registro.EVENTO)
	return {
		"registro": d.name,
		"base": d.name,
		"carpeta": reglas.EMITIDOS,
		"principal": principal if d.sello else None,
		"tipo": reglas.tipo(d.clase, d.tipo_dte),
		"numero_control": d.numero_control,
		"codigo": d.name,
		"fecha": d.fecha_emision,
		"persona": d.receptor,
		"total": d.total_pagar,
		"moneda": "USD",
		"estado": d.estado,
	}


def _recibido(r):
	es_dte = r.clase not in reglas_recibidos.SIN_DTE
	return {
		"registro": r.name,
		"base": r.codigo or r.name,
		"carpeta": reglas.RECIBIDOS if es_dte else reglas.SIN_DTE,
		"principal": f"{r.codigo}.json" if es_dte else f"{r.name}.pdf",
		"tipo": r.tipo,
		"numero_control": r.numero,
		"codigo": r.codigo,
		"fecha": r.fecha_emision,
		"persona": r.emisor_nombre,
		"total": r.total,
		"moneda": r.moneda,
		"estado": r.estado,
	}


def _archivos_de(nombres):
	"""{registro: {archivo: su fila}} de esos DTE, documentos recibidos y constancias."""
	por_registro = defaultdict(dict)
	for f in frappe.get_all(
		ARCHIVO,
		filters={"parenttype": ["in", archivos.CON_ARCHIVOS], "parent": ["in", nombres or [""]]},
		fields=["parent", "nombre", "archivo", "sha256", "clave", "copia"],
	):
		por_registro[f.parent][f.nombre] = f
	return por_registro


def _llenar(ruta, documentos, filas, diferencias):
	"""Escribe un ZIP con los archivos de esos documentos que coinciden con la bitácora y agrega sus líneas a filas; los demás, a
	diferencias. Uno del que no va ningún archivo lleva también su línea, para que el índice los tenga todos."""
	guardados = _archivos_de([d.registro for d in documentos])
	with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
		for d in documentos:
			diferencias.extend(_el_que_falta(d, guardados[d.registro]))
			antes = len(filas)
			for nombre in reglas.en_orden(d.base, guardados[d.registro]):
				f = guardados[d.registro][nombre]
				contenido = _en_el_servidor(f.archivo)
				if motivo := _que_tiene(f, contenido):
					diferencias.append({"documento": d.registro, "archivo": nombre, "motivo": motivo})
					continue
				destino = reglas.ruta(d.carpeta, d.fecha, nombre)
				z.writestr(destino, contenido)
				filas.append(_linea(d, destino, archivos.sha256(contenido)))
			if len(filas) == antes:
				filas.append(_linea(d, "", ""))


def _el_que_falta(d, guardados):
	"""La diferencia de un documento que perdió el registro de su archivo principal, o nada."""
	if not d.principal or d.principal in guardados:
		return []
	return [{"documento": d.registro, "archivo": d.principal, "motivo": reglas.FALTA}]


def _en_el_servidor(url):
	try:
		return archivos.leer_disco(url)
	except OSError, frappe.DoesNotExistError:
		return None


def _que_tiene(f, contenido):
	"""Por qué ese archivo no vale, o None si coincide con la bitácora."""
	if contenido is None:
		return reglas.FALTA
	registrado = archivos.hash_en_bitacora(f.parent, f.nombre) or f.sha256
	return None if archivos.sha256(contenido) == registrado else reglas.NO_COINCIDE


def _linea(d, destino, h):
	# Un Evento de Contingencia o de Invalidación no tiene número de control ni total.
	con_total = bool(d.total or d.numero_control)
	return {
		**{c: d[c] for c in ("sentido", "tipo", "numero_control", "codigo", "persona", "estado", "registro")},
		"fecha": f"{d.fecha:%d/%m/%Y}",
		"total": f"{d.total or 0:.2f}" if con_total else "",
		"moneda": d.moneda if con_total else "",
		"archivo": destino,
		"sha256": h,
	}


def _terminar_descarga(d, rutas, indice, filas, diferencias):
	se_borra_el = add_to_date(now_datetime(), hours=reglas.HORAS_DEL_ZIP)
	hashes = {ruta.name: _sha256(ruta) for ruta in rutas}
	for ruta in rutas:
		d.append(
			"zips",
			{
				"nombre": ruta.name,
				"tamano": ruta.stat().st_size,
				"sha256": hashes[ruta.name],
				"se_borra_el": se_borra_el,
			},
		)
	for tipo, emitidos, recibidos in reglas.resumen(filas):
		d.append("resumen", {"tipo": tipo, "emitidos": emitidos, "recibidos": recibidos})
	d.con_zip, d.indice = 1, _guardar_indice(d, indice)
	hashes[reglas.INDICE] = archivos.sha256(indice)
	_terminar(d, bitacora_reglas.DESCARGA_DE_UN_PERIODO, diferencias, hashes)
	lista = reglas.msg_lista(d.periodo, d.cantidad, len(rutas), se_borra_el)
	datos.notificar(d.owner, reglas.asunto(d.clase, d.periodo, d.estado), lista, DT, d.name)


def _guardar_indice(d, contenido):
	with archivos.del_conector():
		f = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{d.name}-{reglas.INDICE}",
				"attached_to_doctype": DT,
				"attached_to_name": d.name,
				"is_private": 1,
				"content": contenido,
			}
		)
		f.flags.skip_file_size_check = (
			True  # un año con muchos DTE pasa del límite de lo que sube una persona
		)
		return f.insert(ignore_permissions=True).file_url


def _terminar(d, linea, diferencias, hashes=None):
	"""Guarda el resultado, lo anota en la bitácora y, si hubo diferencias, avisa a quien puede corregirlas."""
	motivos = [x["motivo"] for x in diferencias]
	d.estado, d.diferencias, d.terminada_el = reglas.resultado(motivos), len(motivos), now_datetime()
	for x in diferencias[: reglas.MAX_DIFERENCIAS]:
		d.append("lista_de_diferencias", x)
	with archivos.del_conector():
		d.save(ignore_permissions=True)
	bitacora.anotar(
		linea,
		d.empresa,
		resultado="Error" if motivos else "Correcto",
		detalle={
			"descarga": d.name,
			"periodo": d.periodo,
			"ambiente": d.ambiente,
			"cantidad": d.cantidad,
			"diferencias": len(motivos),
			**({"archivos": hashes} if hashes else {}),
		},
		usuario=d.owner,
	)
	if motivos:
		asunto = reglas.asunto(d.clase, d.periodo, d.estado)
		texto = reglas.msg_diferencias(d.clase, d.periodo, motivos)
		datos.avisar([d.owner, *datos.administradores_y_tecnicos()], asunto, texto, DT, d.name)


def _sha256(ruta):
	with open(ruta, "rb") as f:
		return hashlib.file_digest(f, "sha256").hexdigest()


def probar(nombre):
	"""Lee de la copia externa cada archivo de ese mes y lo compara con la bitácora. Hace commit al final."""
	bucket = ""

	def explicar(e):
		return reglas_archivo.explicar_error(conservacion.codigo_error(e), bucket)

	with _trabajo(nombre, explicar) as d:
		if not d:
			return
		s3, bucket = conservacion.cliente(d.empresa)
		nit, diferencias, cuantos = datos.nit(d.empresa), [], 0
		documentos = _documentos(d)
		constancias = [c.name for c in _leidos(archivos.CONSTANCIA, ("name",), d)]
		registros = [*(x.registro for x in documentos), *constancias]
		conservacion.marcar_los_que_se_copian(registros or [""])
		por_registro = _archivos_de(registros)
		for x in documentos:
			diferencias.extend(_el_que_falta(x, por_registro.get(x.registro, {})))
		for nombre_, guardados in por_registro.items():
			for archivo, f in guardados.items():
				if f.copia in (reglas_archivo.AL_SELLAR, reglas_archivo.SIN_COPIA):  # rechazado o sin sello
					continue
				clave = f.clave or conservacion.clave_de(nit, nombre_, archivo)
				if motivo := _que_tiene(f, conservacion.leer_copia(s3, bucket, clave)):
					diferencias.append({"documento": nombre_, "archivo": archivo, "motivo": motivo})
				cuantos += 1
		d.cantidad = cuantos
		_terminar(d, bitacora_reglas.PRUEBA_DEL_RESPALDO, diferencias)
		if not diferencias:
			texto = reglas.msg_diferencias(d.clase, d.periodo, [])
			datos.notificar(d.owner, reglas.asunto(d.clase, d.periodo, d.estado), texto, DT, d.name)
		frappe.db.commit()


# --- El detalle y las entregas ---


def _leer(nombre):
	frappe.only_for(datos.ROLES_DE_GESTION)
	frappe.has_permission(DT, "read", nombre, throw=True)
	return frappe.get_doc(DT, nombre)


def _disponible(z):
	return not z.borrado and now_datetime() < z.se_borra_el


@frappe.whitelist()
def detalle(nombre, buscar=None, tipo=None, sentido=None, pagina=0):
	"""Lo que muestra una descarga: sus ZIP, cuántos documentos hay de cada tipo y una página de la lista, leída del índice."""
	d = _leer(nombre)
	filas = reglas.buscar(reglas.documentos(_indice(d)), buscar, tipo, sentido) if d.indice else []
	inicio = int(pagina) * POR_PAGINA
	return {
		"zips": [{**z.as_dict(), "disponible": _disponible(z)} for z in d.zips],
		"repetir": d.estado != reglas.EN_PROCESO and not any(_disponible(z) for z in d.zips),
		"resumen": [
			{"tipo": r.tipo, **{s: r.get(f"{s.lower()}s") for s in reglas.SENTIDOS[d.incluye]}}
			for r in d.resumen
		],
		"total": len(filas),
		"filas": filas[inicio : inicio + POR_PAGINA],
		"por_pagina": POR_PAGINA,
	}


def _indice(d):
	"""El índice guardado, solo si no cambió."""
	contenido = _en_el_servidor(d.indice)
	if contenido is None or archivos.sha256(contenido) != _hash_registrado(d, reglas.INDICE):
		_alterado(d, reglas.INDICE)
	return contenido


def _hash_registrado(d, archivo):
	detalle_ = frappe.db.get_value(
		"Bitacora DTE",
		{
			"empresa": d.empresa,
			"tipo": bitacora_reglas.DESCARGA_DE_UN_PERIODO,
			"detalle": ["like", f'%"descarga": "{d.name}"%'],
		},
		"detalle",
	)
	return frappe.parse_json(detalle_ or "{}").get("archivos", {}).get(archivo)


def _alterado(d, archivo):
	frappe.throw(reglas.msg_alterado(archivo, d.periodo), title="Archivo alterado")


def _anotar_entrega(d, archivo):
	"""Deja en la bitácora quién lo bajó. Hace commit."""
	bitacora.anotar(bitacora_reglas.DESCARGA, d.empresa, detalle={"descarga": d.name, "archivo": archivo})
	frappe.db.commit()


@frappe.whitelist()
def bajar_indice(nombre):
	"""El CSV guardado, el mismo que iba en el ZIP. Queda en la bitácora quién lo bajó. Hace commit."""
	d = _leer(nombre)
	contenido = _indice(d)
	_anotar_entrega(d, reglas.INDICE)
	frappe.local.response.filename = f"{Path(d.zips[0].nombre).stem}-{reglas.INDICE}"
	frappe.local.response.filecontent = contenido
	frappe.local.response.type = "download"


@frappe.whitelist()
def bajar_zip(nombre, archivo):
	"""Un ZIP mientras no se ha borrado, si es el que se anotó en la bitácora. Queda en ella quién lo bajó. Hace commit."""
	d = _leer(nombre)
	fila = next((z for z in d.zips if z.nombre == archivo), None)
	if not fila or not _disponible(fila):
		frappe.throw("Ese ZIP ya se borró. Prepara la descarga otra vez.")
	ruta = _carpeta(d.name) / fila.nombre
	if not ruta.exists() or _sha256(ruta) != _hash_registrado(d, archivo):
		_alterado(d, archivo)
	_anotar_entrega(d, archivo)
	respuesta = send_private_file(f"{CARPETA}/{d.name}/{archivo}")
	respuesta.headers["Content-Disposition"] = f'attachment; filename="{archivo}"'
	respuesta.headers["Cache-Control"] = "no-store"
	return respuesta


# --- Cada hora ---


def limpiar():
	"""Borra los ZIP que cumplieron su plazo y da por interrumpido el trabajo que se cortó. Hace commit."""
	ahora = now_datetime()
	vencidos = frappe.get_all(
		"ZIP de Descarga DTE",
		filters={"borrado": 0, "se_borra_el": ["<=", ahora], "parenttype": DT},
		pluck="parent",
	)
	for nombre in set(vencidos):  # los de una descarga vencen juntos
		shutil.rmtree(_carpeta(nombre), ignore_errors=True)
		if _carpeta(nombre).exists():
			frappe.log_error(f"No se pudieron borrar los ZIP de la descarga {nombre}")
			continue
		frappe.db.set_value("ZIP de Descarga DTE", {"parent": nombre}, "borrado", 1, update_modified=False)
		frappe.db.set_value(DT, nombre, "con_zip", 0, update_modified=False)
	frappe.db.commit()
	hace_poco = add_to_date(ahora, minutes=-5)
	for nombre in frappe.get_all(
		DT, filters={"estado": reglas.EN_PROCESO, "creation": ["<", hace_poco]}, pluck="name"
	):
		if not is_job_enqueued(_trabajo_de(nombre)):
			_interrumpir(frappe.get_doc(DT, nombre), reglas.CORTADA)
			frappe.db.commit()


# --- Inicio ---


def pedida(p):
	"""Cuándo se pidió la última descarga completa de ese período que terminó o va en camino, o None."""
	creada = frappe.db.get_value(
		DT,
		{
			"clase": reglas.ARCHIVOS_DEL_MES,
			"empresa": p.empresa,
			"ambiente": p.ambiente,
			"desde": ["<=", p.desde],
			"hasta": [">=", p.hasta],
			"incluye": reglas.AMBOS,
			"estado": ["!=", reglas.INTERRUMPIDA],
		},
		"creation",
		order_by="creation desc",
	)
	return creada and getdate(creada)
