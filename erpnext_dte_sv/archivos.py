"""Archivos del DTE (NCT 12, RNF-040 a RNF-046) y de la constancia de retención de renta (Código Tributario, art. 147): guardarlos
con su hash y entregarlos solo si no cambiaron. Nadie los borra ni los cambia."""

import base64
import hashlib
import json
from contextlib import contextmanager

import frappe
from frappe import _dict

from erpnext_dte_sv import bitacora, datos
from erpnext_dte_sv.reglas import archivo as reglas
from erpnext_dte_sv.reglas import bitacora as bitacora_reglas
from erpnext_dte_sv.reglas import constancia_renta, descarga, recibidos

DT = "DTE"
CONSTANCIA = "Constancia de retencion de renta"
RECIBIDO = recibidos.DOCTYPE
CON_ARCHIVOS = (DT, CONSTANCIA, RECIBIDO)
PROTEGIDOS = (*CON_ARCHIVOS, descarga.DOCTYPE)  # el de una descarga es su índice
EMISOR = "Emisor DTE"


def sha256(contenido):
	return hashlib.sha256(contenido).hexdigest()


@contextmanager
def del_conector():
	"""Lo que se guarda dentro lo escribe el conector, no la persona."""
	antes, frappe.flags.dte_conector = frappe.flags.dte_conector, True
	try:
		yield
	finally:
		frappe.flags.dte_conector = antes


def contenido_firmado(jws):
	"""El JSON que va dentro del documento firmado (la parte central del JWS)."""
	parte = jws.split(".")[1]
	return base64.urlsafe_b64decode(parte + "=" * (-len(parte) % 4))


def doctype_de(nombre):
	"""De qué es el archivo: una constancia y un documento recibido llevan su serie en el nombre; un DTE, su código de generación."""
	if nombre.startswith(recibidos.SERIE):
		return RECIBIDO
	return CONSTANCIA if constancia_renta.es_constancia(nombre) else DT


def empresa_de(nombre):
	return frappe.db.get_value(doctype_de(nombre), nombre, "empresa")


def _opciones_de_copia(empresa):
	campos = ["copia_nube", "copia_correo", "respaldar_contingencia", "respaldar_constancias"]
	return frappe.db.get_value(EMISOR, empresa, campos, as_dict=True) or _dict()


def copia_del_dte(dte):
	"""Cómo va su copia en la nube. El firmado que el MH rechazó no cuenta: no se copia."""
	estados = {f.copia for f in dte.archivos if f"-{reglas.SUFIJO_RECHAZADO}-" not in f.nombre}
	for estado in (reglas.ERROR, reglas.PENDIENTE, reglas.AL_SELLAR, reglas.SIN_COPIA):
		if estado in estados:
			return estado
	return reglas.COPIADO if estados else None


def encolar_copia(nombre=None, empresa=None):
	frappe.enqueue(
		"erpnext_dte_sv.conservacion.copiar",
		queue="long",
		job_id=f"dte-copia-{nombre or empresa}",
		deduplicate=True,
		nombre=nombre,
		empresa=empresa,
	)


def _encolar_copias(nombre, doctype, opciones):
	"""Después de confirmar: un DTE sale del servidor cuando tiene sello o si es de contingencia."""
	if doctype == DT and frappe.db.get_value(DT, nombre, "estado") not in reglas.SE_COPIAN:
		return
	if opciones.copia_nube:
		encolar_copia(nombre)
	if opciones.copia_correo and frappe.db.exists(
		"DTE Archivo", {"parent": nombre, "parenttype": doctype, "correo": reglas.PENDIENTE}
	):
		frappe.enqueue(
			"erpnext_dte_sv.respaldo_correo.enviar",
			queue="default",
			job_id=f"dte-respaldo-{nombre}",
			deduplicate=True,
			nombre=nombre,
		)


def guardar(nombre, archivo, contenido, *, original=None):
	"""Archivo privado adjunto al DTE, con su SHA-256 en el registro. original: cómo se llamaba el que subió la persona. Devuelve el
	hash."""
	h = sha256(contenido)
	doctype, opciones = doctype_de(nombre), _opciones_de_copia(empresa_de(nombre))
	en_la_nube = reglas.AL_SELLAR if doctype == DT else reglas.PENDIENTE
	with del_conector():
		f = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": archivo,
				"attached_to_doctype": doctype,
				"attached_to_name": nombre,
				"is_private": 1,
				"content": contenido,
			}
		)
		f.save(ignore_permissions=True)
		dte = frappe.get_doc(doctype, nombre)
		fila = dte.append(
			"archivos",
			{
				"nombre": archivo,
				"nombre_original": recibidos.nombre_original(original),
				"archivo": f.file_url,
				"sha256": h,
				"copia": en_la_nube if opciones.copia_nube else reglas.SIN_COPIA,
				"correo": reglas.PENDIENTE if reglas.va_por_correo(nombre, archivo, opciones) else None,
			},
		)
		fila.db_insert()
		dte.db_set("copia_externa", copia_del_dte(dte), update_modified=False)
		_poner_descargables(nombre)
	if opciones.copia_nube or opciones.copia_correo:
		frappe.db.after_commit.add(lambda: _encolar_copias(nombre, doctype, opciones))
	return h


def _poner_descargables(nombre):
	doctype = doctype_de(nombre)
	if doctype == CONSTANCIA:
		return
	guardados = frappe.get_all("DTE Archivo", {"parent": nombre, "parenttype": doctype}, pluck="nombre")
	base = (doctype == RECIBIDO and frappe.db.get_value(RECIBIDO, nombre, "codigo")) or nombre
	frappe.db.set_value(
		doctype, nombre, "descargables", reglas.descargables(base, guardados), update_modified=False
	)


def _fila(nombre, archivo):
	return frappe.db.get_value(
		"DTE Archivo",
		{"parent": nombre, "parenttype": doctype_de(nombre), "nombre": archivo},
		["name", "archivo", "sha256", "copia"],
		as_dict=True,
	)


def existe(nombre, archivo):
	"""Si el DTE tiene guardado un archivo con ese nombre."""
	return bool(_fila(nombre, archivo))


def leer_disco(url):
	with open(frappe.get_doc("File", {"file_url": url}).get_full_path(), "rb") as f:
		return f.read()


def leer(nombre, archivo):
	"""Contenido guardado, para uso interno del conector (transmitir, armar el Archivo DTE)."""
	fila = _fila(nombre, archivo)
	return leer_disco(fila.archivo)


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
	valores = {"nombre": nuevo}
	if sufijo == reglas.SUFIJO_RECHAZADO and fila.copia == reglas.AL_SELLAR:
		valores["copia"] = reglas.SIN_COPIA
	frappe.db.set_value("DTE Archivo", fila.name, valores, update_modified=False)
	frappe.db.set_value(
		"File",
		{"file_url": fila.archivo, "attached_to_name": nombre},
		"file_name",
		nuevo,
		update_modified=False,
	)
	_poner_descargables(nombre)


def guardar_conservando_el_anterior(nombre, archivo, contenido, sufijo, *, original=None):
	"""Guarda el archivo; si ya había uno con ese nombre, el anterior se conserva con el sufijo. Devuelve el hash."""
	renombrar_anterior(nombre, archivo, sufijo)
	return guardar(nombre, archivo, contenido, original=original)


def _en_la_bitacora(nombre):
	"""Con qué se encuentran sus líneas: el campo «DTE» solo enlaza un DTE."""
	doctype = doctype_de(nombre)
	if doctype == DT:
		return {"dte": nombre}
	tipos = {CONSTANCIA: bitacora_reglas.CONSTANCIA_DE_RENTA, RECIBIDO: bitacora_reglas.DOCUMENTO_RECIBIDO}
	return {"empresa": empresa_de(nombre), "tipo": tipos[doctype]}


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
	contenido = leer_disco(fila.archivo)
	registrado = hash_en_bitacora(nombre, archivo) or fila.sha256
	if sha256(contenido) == registrado:
		return contenido
	empresa = empresa_de(nombre)
	texto = reglas.msg_arch_03(archivo, nombre)

	def avisar():
		datos.avisar(
			datos.administradores_y_tecnicos(),
			f"[DTE-ARCH-03] Archivo alterado: {nombre}",
			texto,
			doctype_de(nombre),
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
	contenido = para_descargar(nombre, archivo)
	frappe.local.response.filename = archivo
	frappe.local.response.filecontent = contenido
	frappe.local.response.type = "download"


def para_descargar(nombre, archivo):
	"""El contenido, con las revisiones y la anotación de una descarga. Hace commit."""
	frappe.has_permission(doctype_de(nombre), "read", nombre, throw=True)
	contenido = entregar(nombre, archivo, "descargar")
	bitacora.anotar(
		**({"tipo": bitacora_reglas.DESCARGA} | _en_la_bitacora(nombre) | {"empresa": empresa_de(nombre)}),
		detalle={"archivo": archivo, "accion": "descargar"},
	)
	frappe.db.commit()
	return contenido


# --- Archivos del DTE inalterables (RNF-041, RNF-053) ---


def proteger_archivo(doc, method=None):
	"""Nadie borra, hace público, renombra ni quita de su registro el archivo de un DTE, de una constancia, de un documento recibido o de
	una descarga."""
	if frappe.flags.dte_conector:
		return
	antes = doc.get_doc_before_save() if method != "on_trash" else doc
	if antes and antes.attached_to_doctype in PROTEGIDOS:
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
				"Los archivos de un DTE, de una constancia o de un documento recibido no se borran ni se cambian: se conservan 10 años tal como se guardaron.",
				frappe.PermissionError,
			)


def bloquear_descarga_directa():
	"""Un archivo del DTE no se baja por su dirección directa (/private/files/…), que no revisa el hash: se entrega con
	«Imprimir DTE», «Reenviar DTE por correo» o archivos.descargar, que lo comparan con la bitácora (DTE-ARCH-03)."""
	from urllib.parse import unquote

	ruta = getattr(getattr(frappe.local, "request", None), "path", "") or ""
	# La dirección directa y los métodos que entregan un archivo por su file_url (download_file).
	pedidas = [ruta] if ruta.startswith("/private/files/") else []
	pedidas += [u.split("?")[0] for u in [(frappe.form_dict or {}).get("file_url")] if isinstance(u, str)]
	pedidas = [unquote(u) for u in pedidas if "/private/files/" in u]
	if pedidas and frappe.db.exists(
		"File", {"file_url": ["in", pedidas], "attached_to_doctype": ["in", PROTEGIDOS]}
	):
		frappe.throw(
			"Los archivos de un DTE, de una constancia o de un documento recibido se descargan desde su registro o su documento, que revisan que no hayan cambiado.",
			frappe.PermissionError,
		)
