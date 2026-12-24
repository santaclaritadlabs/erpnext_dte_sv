"""Archivos del DTE (NCT 12, RNF-040 a RNF-046) y de la constancia de retención de renta (Código Tributario, art. 147): guardarlos
con su hash, entregarlos solo si no cambiaron y copiarlos a un almacenamiento externo compatible con S3, si la empresa lo eligió."""

import base64
import datetime
import hashlib
import json
import random

import frappe
from frappe.utils import add_days, getdate, now_datetime

from erpnext_dte_sv import bitacora, conexion, datos
from erpnext_dte_sv.reglas import archivo as reglas
from erpnext_dte_sv.reglas import bitacora as bitacora_reglas
from erpnext_dte_sv.reglas import constancia_renta
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.reglas.estados import CONECTOR

DT = "DTE"
CONSTANCIA = "Constancia de retencion de renta"
CON_ARCHIVOS = (DT, CONSTANCIA)
EMISOR = "Emisor DTE"
ESPERA_S3 = 30
METADATO = "sha256"


def sha256(contenido):
	return hashlib.sha256(contenido).hexdigest()


def contenido_firmado(jws):
	"""El JSON que va dentro del documento firmado (la parte central del JWS)."""
	parte = jws.split(".")[1]
	return base64.urlsafe_b64decode(parte + "=" * (-len(parte) % 4))


def _doctype(nombre):
	"""De qué es el archivo: una constancia lleva su serie en el nombre; un DTE, su código de generación."""
	return CONSTANCIA if constancia_renta.es_constancia(nombre) else DT


def _empresa(nombre):
	return frappe.db.get_value(_doctype(nombre), nombre, "empresa")


def _nombres(empresa):
	"""Los DTE y las constancias de la empresa. Una lista vacía haría que «in» no filtre."""
	return [n for dt in CON_ARCHIVOS for n in frappe.get_all(dt, {"empresa": empresa}, pluck="name")] or [""]


def _copia_inicial(empresa):
	opcion = frappe.db.get_value(EMISOR, empresa, "copia_externa")
	return reglas.PENDIENTE if opcion == reglas.S3 else reglas.SIN_COPIA


def guardar(nombre, archivo, contenido):
	"""Archivo privado adjunto al DTE, con su SHA-256 en el registro. Devuelve el hash."""
	h = sha256(contenido)
	empresa = _empresa(nombre)
	frappe.flags.dte_conector = True
	try:
		f = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": archivo,
				"attached_to_doctype": _doctype(nombre),
				"attached_to_name": nombre,
				"is_private": 1,
				"content": contenido,
			}
		)
		f.save(ignore_permissions=True)
		dte = frappe.get_doc(_doctype(nombre), nombre)
		fila = dte.append(
			"archivos",
			{"nombre": archivo, "archivo": f.file_url, "sha256": h, "copia": _copia_inicial(empresa)},
		)
		fila.db_insert()
		dte.db_set("copia_externa", _copia_dte(dte), update_modified=False)
		_poner_descargables(nombre)
	finally:
		frappe.flags.dte_conector = False
	if _copia_inicial(empresa) == reglas.PENDIENTE:
		frappe.db.after_commit.add(lambda: encolar_copia(nombre))
	return h


def _poner_descargables(nombre):
	if _doctype(nombre) == DT:
		archivos = frappe.get_all("DTE Archivo", {"parent": nombre, "parenttype": DT}, pluck="nombre")
		frappe.db.set_value(
			DT, nombre, "descargables", reglas.descargables(nombre, archivos), update_modified=False
		)


def _fila(nombre, archivo):
	return frappe.db.get_value(
		"DTE Archivo",
		{"parent": nombre, "parenttype": _doctype(nombre), "nombre": archivo},
		["name", "archivo", "sha256"],
		as_dict=True,
	)


def existe(nombre, archivo):
	"""Si el DTE tiene guardado un archivo con ese nombre."""
	return bool(_fila(nombre, archivo))


def _leer_disco(url):
	f = frappe.get_doc("File", {"file_url": url})
	contenido = f.get_content()
	return contenido.encode() if isinstance(contenido, str) else contenido


def leer(nombre, archivo):
	"""Contenido guardado, para uso interno del conector (transmitir, armar el Archivo DTE)."""
	fila = _fila(nombre, archivo)
	return _leer_disco(fila.archivo)


def renombrar_anterior(nombre, archivo, sufijo):
	"""Conserva el archivo con otro nombre (<código>-rechazado-1.jws, -anterior-1.pdf…); nunca lo borra."""
	fila = _fila(nombre, archivo)
	if not fila:
		return
	base, _, ext = archivo.rpartition(".")
	base = base.removesuffix("-respuesta") if sufijo == "respuesta" else base
	n = 1
	while _fila(nombre, f"{base}-{sufijo}-{n}.{ext}"):
		n += 1
	nuevo = f"{base}-{sufijo}-{n}.{ext}"
	frappe.db.set_value("DTE Archivo", fila.name, "nombre", nuevo, update_modified=False)
	frappe.db.set_value(
		"File",
		{"file_url": fila.archivo, "attached_to_name": nombre},
		"file_name",
		nuevo,
		update_modified=False,
	)
	_poner_descargables(nombre)


def guardar_conservando_el_anterior(nombre, archivo, contenido, sufijo):
	"""Guarda el archivo; si ya había uno con ese nombre, el anterior se conserva con el sufijo. Devuelve el hash."""
	renombrar_anterior(nombre, archivo, sufijo)
	return guardar(nombre, archivo, contenido)


def _en_la_bitacora(nombre):
	"""Con qué se encuentran sus líneas: el campo «DTE» solo enlaza un DTE."""
	if _doctype(nombre) == DT:
		return {"dte": nombre}
	return {"empresa": _empresa(nombre), "tipo": bitacora_reglas.CONSTANCIA_DE_RENTA}


def hash_en_bitacora(nombre, archivo):
	"""El hash con que la bitácora encadenada registró el archivo: el de la última línea que lo trae."""
	filtros = _en_la_bitacora(nombre)
	# El JSON de una invalidación se anota en la línea «DTE invalidado», que es del DTE que invalida.
	if "dte" in filtros and (invalidado := frappe.db.get_value(DT, nombre, "dte_invalidado")):
		filtros["dte"] = ["in", (nombre, invalidado)]
	lineas = frappe.get_all(
		"Bitacora DTE",
		filters={**filtros, "detalle": ["like", f"%{archivo}%"]},
		fields=["detalle"],
		order_by="numero desc",
	)
	for l in lineas:
		archivos = json.loads(l.detalle or "{}").get("archivos") or {}
		# La línea del correo enviado solo trae la lista de nombres: el hash está en una anterior.
		if isinstance(archivos, dict) and archivo in archivos:
			return archivos[archivo]
	return None


def entregar(nombre, archivo, como="imprimir"):
	"""Contenido de un archivo para imprimirlo, descargarlo, adjuntarlo o copiarlo afuera, solo si su hash coincide
	con el de la bitácora (DTE-ARCH-03). Si no coincide, no se entrega, se avisa y se anota. Hace commit."""
	fila = _fila(nombre, archivo)
	if not fila:
		frappe.throw(f"{reglas.de_quien(nombre)} no tiene el archivo {archivo}.")
	contenido = _leer_disco(fila.archivo)
	registrado = hash_en_bitacora(nombre, archivo) or fila.sha256
	if sha256(contenido) == registrado:
		return contenido
	empresa = _empresa(nombre)
	texto = reglas.msg_arch_03(archivo, nombre)

	def avisar():
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-ARCH-03] Archivo alterado: {nombre}",
			texto,
			_doctype(nombre),
			nombre,
		)

	frappe.db.after_rollback.add(lambda: (avisar(), frappe.db.commit()))
	bitacora.anotar_aparte(
		**({"tipo": "Entrega"} | _en_la_bitacora(nombre) | {"empresa": empresa}),
		resultado="Error",
		detalle={"archivo": archivo, "accion": como, "motivo": "hash distinto del registrado"},
	)
	frappe.throw(texto, title="Archivo alterado")


@frappe.whitelist()
def descargar(nombre, archivo):
	"""Descarga de un archivo para quien puede leer su DTE o su constancia, con la revisión del hash. Queda en la
	bitácora con quién la hizo. Hace commit."""
	frappe.has_permission(_doctype(nombre), "read", nombre, throw=True)
	contenido = entregar(nombre, archivo, "descargar")
	bitacora.anotar(
		**({"tipo": bitacora_reglas.DESCARGA} | _en_la_bitacora(nombre) | {"empresa": _empresa(nombre)}),
		detalle={"archivo": archivo, "accion": "descargar"},
	)
	frappe.db.commit()
	frappe.local.response.filename = archivo
	frappe.local.response.filecontent = contenido
	frappe.local.response.type = "download"


# --- Archivos del DTE inalterables (RNF-041, RNF-053) ---


def proteger_archivo(doc, method=None):
	"""Nadie borra, hace público, renombra ni quita de su DTE un archivo adjunto a un DTE."""
	if frappe.flags.dte_conector:
		return
	antes = doc.get_doc_before_save() if method != "on_trash" else doc
	if antes and antes.attached_to_doctype in CON_ARCHIVOS:
		if method == "on_trash" or any(
			antes.get(c) != doc.get(c)
			for c in (
				"is_private",
				"file_name",
				"file_url",
				"attached_to_doctype",
				"attached_to_name",
				"attached_to_field",
			)
		):
			frappe.throw(
				"Los archivos de un DTE o de una constancia no se borran ni se cambian: se conservan 10 años tal como se guardaron.",
				frappe.PermissionError,
			)


def bloquear_descarga_directa():
	"""Un archivo del DTE no se baja por su dirección directa (/private/files/…), que no revisa el hash: se entrega con
	«Imprimir DTE», «Reenviar DTE por correo» o conservacion.descargar, que lo comparan con la bitácora (DTE-ARCH-03)."""
	from urllib.parse import unquote

	ruta = getattr(getattr(frappe.local, "request", None), "path", "") or ""
	# La dirección directa y los métodos que entregan un archivo por su file_url (download_file).
	pedidas = [ruta] if ruta.startswith("/private/files/") else []
	pedidas += [u.split("?")[0] for u in [(frappe.form_dict or {}).get("file_url")] if isinstance(u, str)]
	pedidas = [unquote(u) for u in pedidas if "/private/files/" in u]
	if pedidas and frappe.db.exists(
		"File", {"file_url": ["in", pedidas], "attached_to_doctype": ["in", CON_ARCHIVOS]}
	):
		frappe.throw(
			"Los archivos de un DTE o de una constancia se descargan desde su registro o su documento, que revisan que no hayan cambiado.",
			frappe.PermissionError,
		)


# --- Copia externa ---


def _copia_dte(dte):
	estados = {f.copia for f in dte.archivos}
	for estado in (reglas.ERROR, reglas.PENDIENTE, reglas.SIN_COPIA):
		if estado in estados:
			return estado
	return reglas.COPIADO if estados else None


def cliente(empresa, typed=None):
	import boto3
	from botocore.config import Config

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


def _codigo_error(e):
	from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError

	if isinstance(e, ClientError):
		return e.response.get("Error", {}).get("Code") or "Error"
	if isinstance(e, (EndpointConnectionError, ReadTimeoutError)):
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


def encolar_copia(nombre=None, empresa=None):
	frappe.enqueue(
		"erpnext_dte_sv.conservacion.copiar",
		queue="long",
		job_id=f"dte-copia-{nombre or empresa}",
		deduplicate=True,
		nombre=nombre,
		empresa=empresa,
	)


def copiar(nombre=None, empresa=None):
	"""Copia los archivos Pendientes o en Error de un DTE (o de todos los DTE de la empresa), del más antiguo al
	más nuevo, y la bitácora de cada día. Un fallo del archivo nunca detiene la emisión. Hace commit."""
	if nombre:
		empresa = _empresa(nombre)
	if frappe.db.get_value(EMISOR, empresa, "copia_externa") != reglas.S3:
		return
	nit = datos.nit(empresa)
	filtros = {
		"parenttype": ["in", CON_ARCHIVOS],
		"parent": ["in", [nombre] if nombre else _nombres(empresa)],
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
		_error_general(empresa, _codigo_error(e), str(e))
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
		dt = _doctype(f.parent)
		frappe.db.set_value(
			dt, f.parent, "copia_externa", _copia_dte(frappe.get_doc(dt, f.parent)), update_modified=False
		)
		frappe.db.commit()
	copiar_bitacora(empresa, s3, bucket, nit)
	if filas:
		bitacora.anotar(
			"Copia externa",
			empresa,
			nombre if nombre and _doctype(nombre) == DT else None,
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
	clave = f.clave or _clave(nit, f.parent, f.nombre)
	try:
		contenido = entregar(f.parent, f.nombre, "copiar")
		resultado = subir(s3, bucket, clave, contenido, f.sha256)
		n = 2
		while resultado == "distinto" and _clave_de_otro_archivo(f.parent, f.name, clave):
			# El nombre lo ocupa en la copia un archivo anterior del mismo DTE que después se renombró.
			clave = _con_numero(_clave(nit, f.parent, f.nombre), n)
			resultado, n = subir(s3, bucket, clave, contenido, f.sha256), n + 1
	except Exception as e:
		frappe.db.rollback()
		return reglas.ERROR, clave, (_codigo_error(e), str(e)[:300])
	if resultado == "distinto":
		_avisar_arch_02(empresa, f.parent, f.nombre)
		return (
			reglas.ERROR,
			clave,
			("Distinto", "El almacenamiento tiene un archivo distinto con el mismo nombre."),
		)
	return resultado, clave, None


def _clave(nit, nombre, archivo):
	dte = frappe.db.get_value(_doctype(nombre), nombre, ["ambiente", "fecha_emision"], as_dict=True)
	return reglas.ruta(nit, AMBIENTES[dte.ambiente], getdate(dte.fecha_emision), archivo)


def _con_numero(clave, n):
	"""<código>.jws → <código>-2.jws"""
	base, _, ext = clave.rpartition(".")
	return f"{base}-{n}.{ext}"


def _clave_de_otro_archivo(nombre, fila, clave):
	return frappe.db.exists("DTE Archivo", {"parent": nombre, "name": ["!=", fila], "clave": clave})


def _error_general(empresa, codigo, detalle):
	"""Deja a la vista en el Emisor DTE un error que impide toda la copia. Hace commit."""
	contadores(
		empresa,
		f"{reglas.explicar_error(codigo, frappe.db.get_value(EMISOR, empresa, 's3_bucket'))} ({codigo})",
	)
	frappe.db.commit()


def contadores(empresa, error=None):
	"""Copias pendientes, en error, última copia y último error, a la vista en el Emisor DTE."""
	base = {"parenttype": ["in", CON_ARCHIVOS], "parent": ["in", _nombres(empresa)]}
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
					resultado = subir(s3, bucket, clave, contenido, sha256(contenido))
				except Exception:
					frappe.log_error(f"Bitácora de {empresa}: no se pudo copiar {clave}")
					break  # se reintenta en la próxima copia
				if resultado == "distinto":
					_avisar_bitacora_distinta(empresa, clave)
			estado.setdefault(clave_estado, {})["copiada"] = str(dia)
			dia = add_days(dia, 1)
	frappe.db.set_value(EMISOR, empresa, "bitacora_externa", json.dumps(estado), update_modified=False)


def comparar_bitacora(empresa, completa=False):
	"""Compara con su copia externa los días copiados que todavía no se compararon (o todos, si es completa).
	Devuelve las claves distintas."""
	if frappe.db.get_value(EMISOR, empresa, "copia_externa") != reglas.S3:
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
			contenido = _contenido_bitacora(cadena, dia, de_sitio)
			if contenido:
				clave = reglas.ruta_bitacora(nit, dia, de_sitio)
				if _hash_del_objeto(s3, bucket, clave) != sha256(contenido):
					distintas.append(clave)
					_avisar_bitacora_distinta(empresa, clave)
			e["comparada"] = str(dia)
			dia = add_days(dia, 1)
	frappe.db.set_value(EMISOR, empresa, "bitacora_externa", json.dumps(estado), update_modified=False)
	return distintas


def _avisar_arch_02(empresa, nombre, archivo):
	texto = reglas.msg_arch_02(archivo, nombre)
	datos.avisar(
		datos.administradores_y_tecnicos(), f"[DTE-ARCH-02] {archivo}", texto, _doctype(nombre), nombre
	)


@frappe.whitelist(methods=["POST"])
def copiar_pendientes_ahora(empresa):
	frappe.only_for(datos.TECNICO)
	if frappe.db.get_value(EMISOR, empresa, "copia_externa") != reglas.S3:
		frappe.throw("La empresa no tiene copia externa.")
	from frappe.utils.background_jobs import is_job_enqueued

	if is_job_enqueued(f"dte-copia-{empresa}"):
		return "Ya se están copiando los pendientes."
	encolar_copia(empresa=empresa)
	return "Se encoló la copia de los pendientes."


def reintentar_copias():
	"""Cada hora: reintenta lo pendiente o en error; a las 24 horas en error, DTE-ARCH-01. Hace commit."""
	limite = now_datetime() - reglas.AVISO_ARCH_01
	for empresa in frappe.get_all(EMISOR, filters={"copia_externa": reglas.S3}, pluck="name"):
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
	"""Sin → S3 y cambio de almacenamiento: todo a Pendiente. S3 → Sin: todo a «Sin copia externa»."""
	nombres = _nombres(empresa)
	if nombres == [""]:
		return 0
	if despues == reglas.S3 and (antes != reglas.S3 or almacenamiento_cambiado):
		nuevo = reglas.PENDIENTE
	elif despues != reglas.S3 and antes == reglas.S3:
		nuevo = reglas.SIN_COPIA
	else:
		return 0
	frappe.db.sql(
		"update `tabDTE Archivo` set copia = %s, copia_error = null, intentos_desde = null "
		"where parenttype in %s and parent in %s",
		(nuevo, CON_ARCHIVOS, nombres),
	)
	for dt in CON_ARCHIVOS:
		frappe.db.sql(f"update `tab{dt}` set copia_externa = %s where name in %s", (nuevo, nombres))
	if nuevo == reglas.PENDIENTE:
		frappe.db.after_commit.add(lambda: encolar_copia(empresa=empresa))
	return len(nombres)


# --- Probar archivo y comprobar el bloqueo ---


@frappe.whitelist(methods=["POST"])
def probar_archivo(empresa, typed=None):
	"""Escribe, lee y compara un objeto de prueba; después intenta comprobar el bloqueo de 10 años."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	typed = json.loads(typed) if isinstance(typed, str) else (typed or {})
	if datos.TECNICO not in frappe.get_roles():
		typed = {}
	typed = {k: v for k, v in typed.items() if v and not (k == "s3_secreto" and set(v) <= {"*"})}
	nit = datos.nit(empresa)
	clave = f"{nit}/prueba/{now_datetime():%Y%m%d%H%M%S}.txt"
	contenido = f"Prueba del archivo de conservación {now_datetime().isoformat()}".encode()
	try:
		s3, bucket = cliente(empresa, typed)
		s3.put_object(Bucket=bucket, Key=clave, Body=contenido, Metadata={METADATO: sha256(contenido)})
		leido = s3.get_object(Bucket=bucket, Key=clave)["Body"].read()
		if leido != contenido:
			return {"ok": False, "texto": "El objeto de prueba se leyó distinto de como se escribió."}
	except Exception as e:
		codigo = _codigo_error(e)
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
		if _codigo_error(e) == "ObjectLockConfigurationNotFoundError":
			return reglas.texto_bloqueo("", None, hoy)
		return reglas.texto_bloqueo(None, None, hoy)


# --- Verificación diaria ---


def verificacion_diaria():
	"""Recalcula el hash de los archivos que no se verificaron en 30 días y lee una muestra de los copiados. Hace commit."""
	limite = add_days(now_datetime(), -30)
	filas = frappe.get_all(
		"DTE Archivo",
		filters={"parenttype": ["in", CON_ARCHIVOS]},
		or_filters=[["verificado", "is", "not set"], ["verificado", "<", limite]],
		fields=["name", "parent", "nombre", "archivo", "sha256", "copia"],
		limit=5000,
	)
	for f in filas:
		empresa = _empresa(f.parent)
		try:
			bien = sha256(_leer_disco(f.archivo)) == (hash_en_bitacora(f.parent, f.nombre) or f.sha256)
		except Exception:
			bien = False
		if not bien:
			_avisar_arch_02(empresa, f.parent, f.nombre)
		frappe.db.set_value("DTE Archivo", f.name, "verificado", now_datetime(), update_modified=False)
	_muestra_copiada()
	frappe.db.commit()


def _muestra_copiada(tamano=20):
	filtros = {"parenttype": ["in", CON_ARCHIVOS], "copia": reglas.COPIADO}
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
		empresa = _empresa(f.parent)
		if frappe.db.get_value(EMISOR, empresa, "copia_externa") != reglas.S3:
			continue
		try:
			s3, bucket = cliente(empresa)
			nit = datos.nit(empresa)
			clave = f.clave or _clave(nit, f.parent, f.nombre)
			if sha256(s3.get_object(Bucket=bucket, Key=clave)["Body"].read()) != f.sha256:
				_avisar_arch_02(empresa, f.parent, f.nombre)
		except Exception:
			frappe.log_error(
				f"{f.parent}: no se pudo leer {f.nombre} de la copia externa"
			)  # la copia de cada hora avisa si no hay acceso
