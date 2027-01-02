"""Copia externa de los archivos y de la bitácora a un almacenamiento compatible con S3, si la empresa la eligió, y la
verificación diaria de los dos lados (RNF-042 a RNF-045)."""

import base64
import datetime
import json
import random

import frappe
from frappe.utils import add_days, getdate, now_datetime

from erpnext_dte_sv import agentes, archivos, bitacora, conexion, datos, numeracion
from erpnext_dte_sv.reglas import archivo as reglas
from erpnext_dte_sv.reglas import correlativo
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.reglas.cre import CODIGO_DE_GENERACION
from erpnext_dte_sv.reglas.estados import CONECTOR

EMISOR = "Emisor DTE"
ESPERA_S3 = 30
METADATO = "sha256"


def _nombres(empresa):
	"""Los DTE, las constancias y los documentos recibidos de la empresa. Una lista vacía haría que «in» no filtre."""
	return [
		n for dt in archivos.CON_ARCHIVOS for n in frappe.get_all(dt, {"empresa": empresa}, pluck="name")
	] or [""]


def cliente(empresa, typed=None):
	import boto3
	from botocore.config import Config

	conexion.exigir_sitio_autorizado(empresa)
	em = frappe.get_doc(EMISOR, empresa)
	typed = typed or {}
	secreto = typed.get("s3_secreto") or conexion.leer(
		empresa, "s3_secreto", conexion.llave_de_datos(em), empresa
	)
	return boto3.client(
		"s3",
		endpoint_url=typed.get("s3_endpoint", em.s3_endpoint) or None,
		region_name=typed.get("s3_region", em.s3_region) or None,
		aws_access_key_id=typed.get("s3_id", em.s3_id),
		aws_secret_access_key=secreto,
		config=Config(connect_timeout=ESPERA_S3, read_timeout=ESPERA_S3, retries={"max_attempts": 1}),
	), (typed.get("s3_bucket", em.s3_bucket))


def codigo_error(e):
	from botocore.exceptions import (
		ClientError,
		ConnectTimeoutError,
		EndpointConnectionError,
		ReadTimeoutError,
	)

	if isinstance(e, ClientError):
		return e.response.get("Error", {}).get("Code") or "Error"
	if isinstance(e, (ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)):
		return "Tiempo"
	return type(e).__name__


def _hash_del_objeto(s3, bucket, clave):
	from botocore.exceptions import ClientError

	try:
		cabeza = s3.head_object(Bucket=bucket, Key=clave)
	except ClientError as e:
		if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
			return None
		raise
	return (cabeza.get("Metadata") or {}).get(METADATO, "")


def leer_copia(s3, bucket, clave):
	"""El archivo que guarda la copia externa, o None si no está."""
	try:
		return s3.get_object(Bucket=bucket, Key=clave)["Body"].read()
	except s3.exceptions.NoSuchKey:
		return None


def subir(s3, bucket, clave, contenido, h):
	"""Sube solo si el objeto no existe; si existe con el mismo hash, ya está copiado; si es distinto, no lo toca."""
	accion = reglas.comparar_objeto(h, _hash_del_objeto(s3, bucket, clave))
	if accion == "subir":
		s3.put_object(
			Bucket=bucket,
			Key=clave,
			Body=contenido,
			Metadata={METADATO: h},
			ChecksumSHA256=base64.b64encode(bytes.fromhex(h)).decode(),
		)
		return reglas.COPIADO
	return accion


def marcar_los_que_se_copian(nombres):
	"""Los archivos que esperaban el sello pasan a Pendiente si su DTE ya lo tiene o se emitió en contingencia."""
	esperan = frappe.get_all(
		"DTE Archivo",
		filters={"parenttype": archivos.DT, "parent": ["in", nombres], "copia": reglas.AL_SELLAR},
		pluck="parent",
		distinct=True,
	)
	for dte in frappe.get_all(
		archivos.DT, {"name": ["in", esperan or [""]], "estado": ["in", reglas.SE_COPIAN]}, pluck="name"
	):
		frappe.db.set_value(
			"DTE Archivo",
			{"parent": dte, "parenttype": archivos.DT, "copia": reglas.AL_SELLAR},
			"copia",
			reglas.PENDIENTE,
			update_modified=False,
		)
		frappe.db.set_value(archivos.DT, dte, "copia_externa", reglas.PENDIENTE, update_modified=False)


def copiar(nombre=None, empresa=None):
	"""Copia los archivos Pendientes o en Error de un DTE (o de todos los DTE de la empresa), del más antiguo al
	más nuevo, y la bitácora de cada día. Un fallo del archivo nunca detiene la emisión. Hace commit."""
	if nombre:
		empresa = archivos.empresa_de(nombre)
	if not (frappe.db.get_value(EMISOR, empresa, "copia_nube") and conexion.sitio_autorizado(empresa)):
		return
	nit = datos.nit(empresa)
	nombres = [nombre] if nombre else _nombres(empresa)
	marcar_los_que_se_copian(nombres)
	filtros = {
		"parenttype": ["in", archivos.CON_ARCHIVOS],
		"parent": ["in", nombres],
		"copia": ["in", [reglas.PENDIENTE, reglas.ERROR]],
	}
	filas = frappe.get_all(
		"DTE Archivo",
		filters=filtros,
		fields=["name", "parent", "nombre", "sha256", "copia", "intentos_desde", "clave"],
		order_by="creation asc",
	)
	copiados = fallidos = 0
	try:
		s3, bucket = cliente(empresa)
	except Exception as e:
		_error_general(empresa, codigo_error(e), str(e))
		return
	ultimo_error = None
	for f in filas:
		resultado, clave, error = _copiar_archivo(s3, bucket, nit, f, empresa)
		ultimo_error = error or ultimo_error
		valores = {"copia": resultado}
		if resultado == reglas.COPIADO:
			valores.update(copia_fecha=now_datetime(), copia_error=None, intentos_desde=None, clave=clave)
			copiados += 1
		else:
			valores.update(
				copia_error=reglas.explicar_error(ultimo_error[0], bucket) + f" ({ultimo_error[0]})",
				intentos_desde=f.intentos_desde or now_datetime(),
			)
			fallidos += 1
		frappe.db.set_value("DTE Archivo", f.name, valores, update_modified=False)
		dt = archivos.doctype_de(f.parent)
		frappe.db.set_value(
			dt,
			f.parent,
			"copia_externa",
			archivos.copia_del_dte(frappe.get_doc(dt, f.parent)),
			update_modified=False,
		)
		frappe.db.commit()
	copiar_bitacora(empresa, s3, bucket, nit)
	if filas:
		bitacora.anotar(
			"Copia externa",
			empresa,
			nombre if nombre and archivos.doctype_de(nombre) == archivos.DT else None,
			"Correcto" if not fallidos else "Error",
			{"copiados": copiados, "fallidos": fallidos, "almacenamiento": bucket},
			CONECTOR,
		)
	contadores(
		empresa, ultimo_error and reglas.explicar_error(ultimo_error[0], bucket) + f" ({ultimo_error[0]})"
	)
	frappe.db.commit()


def _copiar_archivo(s3, bucket, nit, f, empresa):
	"""Sube un archivo: (resultado, clave usada, (código, texto) del error o None). Deshace la transacción si falla."""
	clave = f.clave or clave_de(nit, f.parent, f.nombre)
	try:
		contenido = archivos.entregar(f.parent, f.nombre, "copiar")
		resultado = subir(s3, bucket, clave, contenido, f.sha256)
		n = 2
		while resultado == "distinto" and (
			_clave_de_otro_archivo(f.parent, f.name, clave) or _de_antes_del_dano(f)
		):
			# El nombre lo ocupa en la copia un archivo anterior del mismo DTE que después se renombró, o uno que el sitio perdió.
			clave = _con_numero(clave_de(nit, f.parent, f.nombre), n)
			resultado, n = subir(s3, bucket, clave, contenido, f.sha256), n + 1
		if resultado == reglas.COPIADO and f.nombre == f"{f.parent}.jws":
			_copiar_numero(s3, bucket, nit, f.parent)
		if resultado == reglas.COPIADO and f.nombre == f"{f.parent}.json":
			_marcar_invalidado(s3, bucket, nit, f.parent, clave)
	except Exception as e:
		frappe.db.rollback()
		return reglas.ERROR, clave, (codigo_error(e), str(e)[:300])
	if resultado == "distinto":
		_avisar_arch_02(empresa, f.parent, f.nombre)
		return (
			reglas.ERROR,
			clave,
			("Distinto", "El almacenamiento tiene un archivo distinto con el mismo nombre."),
		)
	return resultado, clave, None


def carpeta_de_numeros(nit, ambiente, ejercicio, establecimiento):
	"""establecimiento: el de la serie, vacío si la empresa usa una sola."""
	codigo = establecimiento and frappe.db.get_value("Establecimiento DTE", establecimiento, "codigo_mh")
	return reglas.ruta_numeros(nit, AMBIENTES[ambiente], ejercicio, codigo)


def _copiar_numero(s3, bucket, nit, nombre):
	"""Deja en la copia el número que usó el DTE: con él se nota que un respaldo restaurado quedó atrás."""
	dte = frappe.db.get_value(
		archivos.DT,
		nombre,
		["empresa", "establecimiento", "ambiente", "fecha_emision", "numero_control"],
		as_dict=True,
	)
	if not dte.numero_control:  # un evento de retorno no lleva número
		return
	numeracion = frappe.db.get_value(EMISOR, dte.empresa, "numeracion")
	establecimiento = correlativo.establecimiento_de_la_serie(numeracion, dte.establecimiento)
	fecha = getdate(dte.fecha_emision)
	carpeta = carpeta_de_numeros(nit, dte.ambiente, fecha.year, establecimiento)
	numero = correlativo.consecutivo(dte.numero_control)
	subir(
		s3,
		bucket,
		carpeta + reglas.nombre_del_numero(numero, fecha.month, nombre),
		b"",
		archivos.sha256(b""),
	)


def _marcar_invalidado(s3, bucket, nit, nombre, clave):
	"""Con el evento de invalidación sellado, deja en la copia una marca con el código del DTE que invalidó."""
	evento = frappe.db.get_value(archivos.DT, nombre, ["dte_invalidado", "ambiente"], as_dict=True)
	if evento and evento.dte_invalidado:
		marca = reglas.ruta_invalidado(nit, AMBIENTES[evento.ambiente], evento.dte_invalidado)
		subir(s3, bucket, marca, clave.encode(), archivos.sha256(clave.encode()))


def numeros_copiados(s3, bucket, carpeta, despues_de):
	"""[(número, mes, código)] de la serie en la copia externa, desde el siguiente a ese número."""
	paginas = s3.get_paginator("list_objects_v2").paginate(
		Bucket=bucket, Prefix=carpeta, StartAfter=f"{carpeta}{despues_de + 1:015d}"
	)
	leidos = (
		reglas.leer_numero(o["Key"].removeprefix(carpeta)) for p in paginas for o in p.get("Contents", [])
	)
	return [n for n in leidos if n]


def codigos_copiados(s3, bucket, carpeta, extension=""):
	"""Los códigos de generación que dan nombre a los archivos de la carpeta con esa extensión."""
	paginas = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=carpeta)
	nombres = (o["Key"].removeprefix(carpeta) for p in paginas for o in p.get("Contents", []))
	codigos = (n.removesuffix(extension) for n in nombres if n.endswith(extension))
	return [c for c in codigos if CODIGO_DE_GENERACION.fullmatch(c)]


def firmado_copiado(s3, bucket, carpeta, codigo):
	"""(ruta, documento firmado, si tiene sello) del DTE en la copia externa: el que selló el MH o, sin sello, el último.
	(None, None, False) si no está. No usa la base de datos: se llama desde varios hilos."""
	objetos = s3.list_objects_v2(Bucket=bucket, Prefix=f"{carpeta}{codigo}").get("Contents", [])
	claves = [(o["Key"], o["LastModified"]) for o in objetos]
	archivo_dte = f"{carpeta}{codigo}.json"
	sellado = None
	if any(clave == archivo_dte for clave, _ in claves):
		sellado = json.loads(leer_copia(s3, bucket, archivo_dte))["firmaElectronica"]
	for clave in reglas.firmado_vigente(codigo, claves):
		firmado = leer_copia(s3, bucket, clave).decode()
		if sellado in (None, firmado):
			return clave, firmado, bool(sellado)
	return None, None, bool(sellado)


def clave_de(nit, nombre, archivo):
	doctype = archivos.doctype_de(nombre)
	dte = frappe.db.get_value(doctype, nombre, ["ambiente", "fecha_emision"], as_dict=True)
	ruta = reglas.ruta_recibido if doctype == archivos.RECIBIDO else reglas.ruta
	return ruta(nit, AMBIENTES.get(dte.ambiente), getdate(dte.fecha_emision), archivo)


def _con_numero(clave, n):
	"""<código>.jws → <código>-2.jws"""
	base, _, ext = clave.rpartition(".")
	return f"{base}-{n}.{ext}"


def _clave_de_otro_archivo(nombre, fila, clave):
	return frappe.db.exists("DTE Archivo", {"parent": nombre, "name": ["!=", fila], "clave": clave})


def _de_antes_del_dano(f):
	"""Si el archivo distinto de la copia es el que había antes de restaurar un respaldo: el PDF de un documento recibido o de una
	constancia lleva un número que se repite, y el PDF y la respuesta del MH de un DTE recuperado se generan otra vez. Un JSON nunca cambia."""
	if archivos.doctype_de(f.parent) != archivos.DT:
		return f.nombre.endswith(".pdf")
	return f.nombre != f"{f.parent}.json" and frappe.db.get_value(archivos.DT, f.parent, "recuperado")


def _error_general(empresa, codigo, detalle):
	"""Deja a la vista en el Emisor DTE un error que impide toda la copia. Hace commit."""
	contadores(
		empresa,
		f"{reglas.explicar_error(codigo, frappe.db.get_value(EMISOR, empresa, 's3_bucket'))} ({codigo})",
	)
	frappe.db.commit()


def contadores(empresa, error=None):
	"""Copias pendientes, en error, última copia y último error, a la vista en el Emisor DTE."""
	base = {"parenttype": ["in", archivos.CON_ARCHIVOS], "parent": ["in", _nombres(empresa)]}
	valores = {
		"copias_pendientes": frappe.db.count("DTE Archivo", {**base, "copia": reglas.PENDIENTE}),
		"copias_error": frappe.db.count("DTE Archivo", {**base, "copia": reglas.ERROR}),
		"ultima_copia": next(
			iter(
				frappe.get_all(
					"DTE Archivo",
					filters={**base, "copia": reglas.COPIADO},
					pluck="copia_fecha",
					order_by="copia_fecha desc",
					limit=1,
				)
			),
			None,
		),
	}
	if error:
		valores["ultimo_error"] = f"{now_datetime():%d/%m/%Y %H:%M}: {error}"
	elif not valores["copias_error"]:
		valores["ultimo_error"] = None
	frappe.db.set_value(EMISOR, empresa, valores, update_modified=False)


def _bitacora_externa(empresa):
	return json.loads(frappe.db.get_value(EMISOR, empresa, "bitacora_externa") or "{}")


def anotar_dias_perdidos(empresa, respaldo, dano):
	"""Los días cuya bitácora perdió el sitio: su copia en la nube no coincide y no es una alteración (DTE-ARCH-02)."""
	estado = _bitacora_externa(empresa)
	dias = [str(respaldo.date()), str(dano.date())]
	estado["perdidos"] = [*(d for d in estado.get("perdidos", ()) if d != dias), dias]
	frappe.db.set_value(EMISOR, empresa, "bitacora_externa", json.dumps(estado), update_modified=False)
	return dias


def _contenido_bitacora(cadena, dia, de_sitio):
	lineas = frappe.get_all(
		"Bitacora DTE",
		filters={"cadena": cadena, "fecha": ["between", [dia, dia]]},
		fields=[
			"numero",
			"hash_anterior",
			"hash",
			"cadena",
			"fecha",
			"usuario",
			"empresa",
			"dte",
			"tipo",
			"resultado",
			"detalle",
		],
		order_by="numero asc",
	)
	if de_sitio:  # la del sitio no lleva datos de clientes
		lineas = [{k: v for k, v in l.items() if k != "dte"} for l in lineas]
	return "".join(
		json.dumps(l, ensure_ascii=False, default=str, sort_keys=True) + "\n" for l in lineas
	).encode()


def _avisar_bitacora_distinta(empresa, clave):
	texto = reglas.msg_arch_02_bitacora(clave)
	datos.avisar(datos.administradores_y_tecnicos(), f"[DTE-ARCH-02] {clave}", texto, EMISOR, empresa)


def copiar_bitacora(empresa, s3, bucket, nit, hasta=None):
	"""La cadena de la empresa y la del sitio, una vez por día cerrado: solo los días que faltan copiar."""
	# Quizá se restauró un respaldo: al reanudar se sabe qué días se perdieron.
	if numeracion.serie_detenida(empresa):
		return
	ayer = hasta or (bitacora.ahora_sv() - datetime.timedelta(days=1)).date()
	estado = _bitacora_externa(empresa)
	for cadena, de_sitio in ((empresa, False), (bitacora.SITIO, True)):
		clave_estado = "sitio" if de_sitio else "empresa"
		hecho = (estado.get(clave_estado) or {}).get("copiada")
		if hecho:
			dia = add_days(getdate(hecho), 1)
		else:
			primera = frappe.get_all(
				"Bitacora DTE", filters={"cadena": cadena}, pluck="fecha", order_by="numero asc", limit=1
			)
			if not primera:
				continue
			dia = getdate(primera[0])
		while dia <= ayer:
			contenido = _contenido_bitacora(cadena, dia, de_sitio)
			if contenido:
				clave = reglas.ruta_bitacora(nit, dia, de_sitio)
				try:
					resultado = subir(s3, bucket, clave, contenido, archivos.sha256(contenido))
				except Exception:
					frappe.log_error(f"Bitácora de {empresa}: no se pudo copiar {clave}")
					break  # se reintenta en la próxima copia
				if resultado == "distinto" and not reglas.es_dia_perdido(dia, estado.get("perdidos", ())):
					_avisar_bitacora_distinta(empresa, clave)
			estado.setdefault(clave_estado, {})["copiada"] = str(dia)
			dia = add_days(dia, 1)
	frappe.db.set_value(EMISOR, empresa, "bitacora_externa", json.dumps(estado), update_modified=False)


def comparar_bitacora(empresa, completa=False):
	"""Compara con su copia externa los días copiados que todavía no se compararon (o todos, si es completa).
	Devuelve las claves distintas."""
	if (
		not frappe.db.get_value(EMISOR, empresa, "copia_nube")
		or not conexion.sitio_autorizado(empresa)
		or numeracion.serie_detenida(empresa)
	):
		return []
	estado = _bitacora_externa(empresa)
	nit = datos.nit(empresa)
	s3, bucket = cliente(empresa)
	distintas = []
	for cadena, de_sitio in ((empresa, False), (bitacora.SITIO, True)):
		e = estado.get("sitio" if de_sitio else "empresa") or {}
		if not e.get("copiada"):
			continue
		if e.get("comparada") and not completa:
			dia = add_days(getdate(e["comparada"]), 1)
		else:
			primera = frappe.get_all(
				"Bitacora DTE", filters={"cadena": cadena}, pluck="fecha", order_by="numero asc", limit=1
			)
			dia = getdate(primera[0])
		while dia <= getdate(e["copiada"]):
			perdido = reglas.es_dia_perdido(dia, estado.get("perdidos", ()))
			contenido = None if perdido else _contenido_bitacora(cadena, dia, de_sitio)
			if contenido:
				clave = reglas.ruta_bitacora(nit, dia, de_sitio)
				if _hash_del_objeto(s3, bucket, clave) != archivos.sha256(contenido):
					distintas.append(clave)
					_avisar_bitacora_distinta(empresa, clave)
			e["comparada"] = str(dia)
			dia = add_days(dia, 1)
	frappe.db.set_value(EMISOR, empresa, "bitacora_externa", json.dumps(estado), update_modified=False)
	return distintas


def _avisar_arch_02(empresa, nombre, archivo):
	texto = reglas.msg_arch_02(archivo, nombre)
	datos.avisar(
		datos.administradores_y_tecnicos(),
		f"[DTE-ARCH-02] {archivo}",
		texto,
		archivos.doctype_de(nombre),
		nombre,
	)


@frappe.whitelist(methods=["POST"])
def copiar_pendientes_ahora(empresa):
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	if not frappe.db.get_value(EMISOR, empresa, "copia_nube"):
		frappe.throw("La empresa no tiene copia en la nube.")
	conexion.exigir_sitio_autorizado(empresa)
	from frappe.utils.background_jobs import is_job_enqueued

	if is_job_enqueued(f"dte-copia-{empresa}"):
		return "Ya se están copiando los pendientes."
	archivos.encolar_copia(empresa=empresa)
	return "Se encoló la copia de los pendientes."


def reintentar_copias():
	"""Cada hora: reintenta lo pendiente o en error; a las 24 horas en error, DTE-ARCH-01. Hace commit."""
	limite = now_datetime() - reglas.AVISO_ARCH_01
	autorizados = {"copia_nube": 1, "sitio_autorizado": conexion.identidad_actual()}
	for empresa in frappe.get_all(EMISOR, filters=autorizados, pluck="name"):
		copiar(empresa=empresa)
		viejos = frappe.db.count(
			"DTE Archivo",
			{"parent": ["in", _nombres(empresa)], "copia": reglas.ERROR, "intentos_desde": ["<", limite]},
		)
		if viejos:
			texto = reglas.msg_arch_01(viejos, empresa)
			datos.avisar(
				datos.administradores_y_tecnicos(),
				"[DTE-ARCH-01] Copia externa detenida",
				texto,
				EMISOR,
				empresa,
			)
			frappe.db.commit()


def cambio_de_opcion(empresa, antes, despues, almacenamiento_cambiado):
	"""antes y despues: si la empresa copia en la nube. Al empezar, o al cambiar de almacenamiento, se copia todo lo que se copia; al
	dejarla, todo queda «Sin copia externa»."""
	if not (antes or despues) or (antes and despues and not almacenamiento_cambiado):
		return 0
	nombres = _nombres(empresa)
	if nombres == [""]:
		return 0
	for dt in archivos.CON_ARCHIVOS:
		nuevo = reglas.SIN_COPIA
		if despues:
			nuevo = reglas.AL_SELLAR if dt == archivos.DT else reglas.PENDIENTE
		frappe.db.sql(
			"update `tabDTE Archivo` set copia = if(nombre like %s, %s, %s), copia_error = null, intentos_desde = null "
			"where parenttype = %s and parent in %s",
			(f"%-{reglas.SUFIJO_RECHAZADO}-%", reglas.SIN_COPIA, nuevo, dt, nombres),
		)
		frappe.db.sql(f"update `tab{dt}` set copia_externa = %s where name in %s", (nuevo, nombres))
	if despues:
		marcar_los_que_se_copian(nombres)
		frappe.db.after_commit.add(lambda: archivos.encolar_copia(empresa=empresa))
	return len(nombres)


# --- Probar archivo y comprobar el bloqueo ---


@frappe.whitelist(methods=["POST"])
def probar_archivo(empresa, typed=None):
	"""Escribe, lee, compara y lista un objeto de prueba; después intenta comprobar el bloqueo de 10 años."""
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	conexion.exigir_sitio_autorizado(empresa)
	typed = json.loads(typed) if isinstance(typed, str) else (typed or {})
	if datos.TECNICO not in frappe.get_roles():
		typed = {}
	typed = {k: v for k, v in typed.items() if v and not (k == "s3_secreto" and set(v) <= {"*"})}
	nit = datos.nit(empresa)
	clave = f"{nit}/prueba/{now_datetime():%Y%m%d%H%M%S}.txt"
	contenido = f"Prueba del archivo de conservación {now_datetime().isoformat()}".encode()
	try:
		s3, bucket = cliente(empresa, typed)
		s3.put_object(
			Bucket=bucket, Key=clave, Body=contenido, Metadata={METADATO: archivos.sha256(contenido)}
		)
		leido = s3.get_object(Bucket=bucket, Key=clave)["Body"].read()
		s3.list_objects_v2(Bucket=bucket, Prefix=clave, MaxKeys=1)  # la numeración se compara con una lista
		if leido != contenido:
			return {"ok": False, "texto": "El objeto de prueba se leyó distinto de como se escribió."}
	except Exception as e:
		codigo = codigo_error(e)
		return {
			"ok": False,
			"texto": f"{reglas.explicar_error(codigo, typed.get('s3_bucket') or '')} ({codigo})",
		}
	bloqueo = comprobar_bloqueo(s3, bucket, clave)
	frappe.db.set_value(
		EMISOR,
		empresa,
		{
			"bloqueo_10_anos": f"{bloqueo} (prueba del {now_datetime():%d/%m/%Y})",
			"archivo_probado": f"{typed.get('s3_endpoint') or frappe.db.get_value(EMISOR, empresa, 's3_endpoint') or ''}|{bucket or ''}|"
			f"{now_datetime()}",
		},
		update_modified=False,
	)
	return {
		"ok": True,
		"texto": f"Archivo correcto: se escribió, leyó y comparó un objeto de prueba. {bloqueo}",
	}


def comprobar_bloqueo(s3, bucket, clave):
	"""De mejor esfuerzo: retención del objeto de prueba; si no la trae, la regla del contenedor."""
	hoy = datetime.date.today()
	try:
		cabeza = s3.head_object(Bucket=bucket, Key=clave)
		modo, hasta = cabeza.get("ObjectLockMode"), cabeza.get("ObjectLockRetainUntilDate")
		if modo and hasta:
			return reglas.texto_bloqueo(modo, getdate(hasta), hoy)
	except Exception:
		frappe.log_error(
			f"Archivo externo: no se pudo leer la retención de {clave}"
		)  # sigue con la regla del contenedor
	try:
		regla = (
			s3.get_object_lock_configuration(Bucket=bucket)["ObjectLockConfiguration"]
			.get("Rule", {})
			.get("DefaultRetention", {})
		)
		hasta = reglas.hasta_por_regla(regla.get("Days"), regla.get("Years"), hoy)
		return reglas.texto_bloqueo(regla.get("Mode") or "", hasta, hoy)
	except Exception as e:
		if codigo_error(e) == "ObjectLockConfigurationNotFoundError":
			return reglas.texto_bloqueo("", None, hoy)
		return reglas.texto_bloqueo(None, None, hoy)


# --- Verificación diaria ---


def verificacion_diaria():
	"""Recalcula el hash de los archivos que no se verificaron en 30 días y lee una muestra de los copiados. Hace commit."""
	limite = add_days(now_datetime(), -30)
	filas = frappe.get_all(
		"DTE Archivo",
		filters={"parenttype": ["in", archivos.CON_ARCHIVOS]},
		or_filters=[["verificado", "is", "not set"], ["verificado", "<", limite]],
		fields=["name", "parent", "nombre", "archivo", "sha256", "copia"],
		limit=5000,
	)
	for f in filas:
		empresa = archivos.empresa_de(f.parent)
		try:
			bien = archivos.sha256(archivos.leer_disco(f.archivo)) == (
				archivos.hash_en_bitacora(f.parent, f.nombre) or f.sha256
			)
		except Exception:
			bien = False
		if not bien:
			_avisar_arch_02(empresa, f.parent, f.nombre)
		frappe.db.set_value("DTE Archivo", f.name, "verificado", now_datetime(), update_modified=False)
	_muestra_copiada()
	frappe.db.commit()


def _muestra_copiada(tamano=20):
	filtros = {"parenttype": ["in", archivos.CON_ARCHIVOS], "copia": reglas.COPIADO}
	total = frappe.db.count("DTE Archivo", filtros)
	for inicio in random.sample(range(total), min(tamano, total)):
		f = frappe.get_all(
			"DTE Archivo",
			filters=filtros,
			fields=["parent", "nombre", "sha256", "clave"],
			order_by="name asc",
			limit_start=inicio,
			limit=1,
		)[0]
		empresa = archivos.empresa_de(f.parent)
		if not (frappe.db.get_value(EMISOR, empresa, "copia_nube") and conexion.sitio_autorizado(empresa)):
			continue
		try:
			s3, bucket = cliente(empresa)
			nit = datos.nit(empresa)
			clave = f.clave or clave_de(nit, f.parent, f.nombre)
			if archivos.sha256(s3.get_object(Bucket=bucket, Key=clave)["Body"].read()) != f.sha256:
				_avisar_arch_02(empresa, f.parent, f.nombre)
		except Exception:
			frappe.log_error(
				f"{f.parent}: no se pudo leer {f.nombre} de la copia externa"
			)  # la copia de cada hora avisa si no hay acceso
