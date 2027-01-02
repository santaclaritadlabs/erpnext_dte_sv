"""Representación gráfica guardada y entrega al receptor (RF-012, RF-013, NCT 11): correo con <código>.json y
<código>.pdf, constancia de envío en la bitácora, impresión, reenvío y regeneración con motivo."""

import json

import frappe
from frappe.utils import get_datetime, now_datetime

from erpnext_dte_sv import agentes, archivos, bitacora, conexion, datos, lectura, representacion
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import (
	CONECTOR,
	CONTINGENCIA,
	DT,
	EVENTO,
	INVALIDACION,
	PROCESADO,
	RECHAZADO,
	VIGENTE_ORIGINAL,
	de_documento,
	encolar_entrega,
	escribir,
	jws_vigente,
)
from erpnext_dte_sv.reglas import acciones
from erpnext_dte_sv.reglas import agentes as reglas_del_agente
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as reglas_rg
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import NOMBRES, SIGLAS
from erpnext_dte_sv.reglas.documento import CORREO, receptor_de
from erpnext_dte_sv.reglas.factura import error_al_cancelar

ENVIADO, ERROR, SIN_CORREO, IMPRESA, PENDIENTE_ENVIO, SIN_RG = (
	"Enviado",
	"Error al enviar",
	"Sin correo",
	"Impresa",
	"Pendiente de envío",
	"Sin representación gráfica",
)


SIN_SELLO = "-sin-sello"


def _sufijo(nombre):
	"""En Contingencia se entregan <código>-sin-sello.json y .pdf (NCT 6.3 y 11.2); con sello, <código>.json y .pdf."""
	return SIN_SELLO if frappe.db.get_value(DT, nombre, "estado") == CONTINGENCIA else ""


@frappe.whitelist()
def leer_json(nombre):
	"""El JSON conservado de un DTE, para quien puede leerlo. Por el MCP, una descarga solo devuelve el nombre y el tamaño del archivo.
	Hace commit."""
	return frappe.parse_json(archivos.para_descargar(nombre, f"{nombre}{_sufijo(nombre)}.json").decode())


def _pdf(nombre, sufijo=""):
	return f"{nombre}{sufijo}.pdf"


def _tiene_pdf(nombre, sufijo=""):
	return archivos.existe(nombre, _pdf(nombre, sufijo))


def _archivo_sin_sello(nombre, empresa):
	"""<código>-sin-sello.json: el JSON firmado vigente con firmaElectronica y selloRecibido null. Hace commit."""
	archivo = f"{nombre}{SIN_SELLO}.json"
	if archivos.existe(nombre, archivo):
		return
	firmado = archivos.leer(nombre, jws_vigente(nombre)).decode()
	contenido = json.dumps(
		resp.archivo_dte(json.loads(archivos.contenido_firmado(firmado)), firmado, None),
		ensure_ascii=False,
		separators=(",", ":"),
	).encode()
	h = archivos.guardar(nombre, archivo, contenido)
	bitacora.anotar("Entrega sin sello", empresa=empresa, dte=nombre, detalle={"archivos": {archivo: h}})
	frappe.db.commit()


def generar_y_entregar(nombre):
	"""Trabajo después del sello (o de emitir en contingencia): genera y guarda la representación gráfica una sola vez
	y la envía por correo. Hace commit."""
	dte = frappe.db.get_value(
		DT,
		nombre,
		["estado", "empresa", "correo_receptor", "estado_entrega", "clase", "recuperado"],
		as_dict=True,
	)
	if not dte or dte.estado not in (PROCESADO, CONTINGENCIA) or dte.clase == EVENTO:
		return
	if not conexion.sitio_autorizado(dte.empresa):  # se retoma cada 5 minutos, por si lo autorizan
		return
	sufijo = SIN_SELLO if dte.estado == CONTINGENCIA else ""
	if sufijo:
		_archivo_sin_sello(nombre, dte.empresa)
	if not _tiene_pdf(nombre, sufijo):
		try:
			contenido = representacion.generar(nombre, archivo=f"{nombre}{sufijo}.json")
		except Exception as e:
			frappe.db.rollback()
			_sin_representacion(dte, nombre, str(e) or type(e).__name__)
			return
		h = archivos.guardar(nombre, _pdf(nombre, sufijo), contenido)
		bitacora.anotar(
			"Representación gráfica",
			empresa=dte.empresa,
			dte=nombre,
			detalle={"archivos": {_pdf(nombre, sufijo): h}, "bytes": len(contenido)}
			| ({"regenerado": True} if dte.recuperado else {}),
		)
		frappe.db.commit()
	if dte.recuperado:  # el cliente ya lo recibió
		return
	if dte.correo_receptor:
		enviar(nombre, dte.correo_receptor)
	else:
		escribir(nombre, estado_entrega=SIN_CORREO)
	frappe.db.commit()


def _nota(dte):
	"""Texto que el correo agrega en contingencia (ESP-008) o al reemplazar un DTE rechazado en el lote."""
	if dte.estado == CONTINGENCIA:
		return rc.NOTA_SIN_SELLO
	if dte.contingencia:
		vigente_original = dte.documento_vigente == VIGENTE_ORIGINAL and archivos.existe(
			dte.name, f"{dte.name}-contingencia.jws"
		)
		return rc.NOTA_ORIGINAL_VALIDO if vigente_original else rc.nota_con_sello(dte.fecha_emision)
	previo = frappe.db.get_value(
		DT,
		{"dte_nuevo": dte.name, "contingencia": ["is", "set"]},
		["numero_control", "fecha_emision"],
		as_dict=True,
	)
	if previo:
		return (
			f"Este DTE reemplaza al DTE {previo.numero_control} del {previo.fecha_emision:%d/%m/%Y}, que el Ministerio "
			"de Hacienda rechazó."
		)
	return None


def enviar(nombre, correo):
	"""Encola el correo con los archivos guardados, revisados contra la bitácora. La constancia llega después.
	Los adjuntos se llaman siempre <código>.json y <código>.pdf (RF-014); el sufijo solo existe en la conservación."""
	dte = frappe.get_doc(DT, nombre)
	sufijo = _sufijo(nombre)
	adjuntos = [
		{
			"fname": f"{nombre}.json",
			"fcontent": archivos.entregar(nombre, f"{nombre}{sufijo}.json", "correo"),
		},
		{"fname": _pdf(nombre), "fcontent": archivos.entregar(nombre, _pdf(nombre, sufijo), "correo")},
	]
	empresa = frappe.db.get_value("Company", dte.empresa, "company_name")
	archivo = json.loads(adjuntos[0]["fcontent"])
	if dte.clase == INVALIDACION:
		asunto, cuerpo = _correo_de_invalidacion(dte, archivo, empresa)
	else:
		ident = archivo["identificacion"]
		asunto = f"{NOMBRES[dte.tipo_dte]} {dte.numero_control or dte.name} de {empresa}"
		cuerpo = representacion.entorno.get_template("correo_dte.html").render(
			{
				"empresa": empresa,
				"codigo": dte.codigo_generacion,
				"numero": dte.numero_control,
				"fecha": reglas_rg.fecha_dmy(ident["fecEmi"]),
				"total": f"{dte.total_pagar:,.2f}",
				"url": reglas_rg.url_consulta(ident),
				"nota": _nota(dte),
				"sello": not sufijo,
			}
		)
	try:
		cola = encolar_correo(
			dte.empresa, correo, (DT, nombre), subject=asunto, message=cuerpo, attachments=adjuntos
		)
	except CorreoQueNoSaldria as e:  # el DTE sigue Procesado y el aviso dice qué falta
		escribir(nombre, correo_receptor=correo)
		_fallo(frappe._dict(name=nombre, empresa=dte.empresa, correo_receptor=correo), str(e))
		return
	escribir(
		nombre,
		correo_receptor=correo,
		estado_entrega=PENDIENTE_ENVIO,
		correo_cola=cola,
		fecha_entrega=None,
	)


class CorreoQueNoSaldria(Exception):
	"""El correo nunca saldría."""


def _cuenta_de_la_empresa(empresa):
	return frappe.db.get_value("Email Account", {"company": empresa, "enable_outgoing": 1}, "email_id")


def cuenta_interna(empresa):
	"""Desde dónde salen los correos a personas de la empresa: la cuenta predeterminada del sitio o, si no hay, la de la empresa."""
	predeterminada = {"enable_outgoing": 1, "default_outgoing": 1}
	return frappe.db.get_value("Email Account", predeterminada, "email_id") or _cuenta_de_la_empresa(empresa)


def tiene_cuenta_de_correo(empresa):
	"""Si hay desde dónde enviar: una cuenta de salida de la empresa o la predeterminada del sitio."""
	return bool(cuenta_interna(empresa))


def encolar_correo(empresa, correo, referencia, *, interno=False, **mensaje):
	"""Pone en la cola un correo sobre un registro (doctype, nombre) y devuelve el nombre del correo en la cola. Sale por la cuenta de la
	empresa; si es interno, por la predeterminada."""
	if not conexion.sitio_autorizado(empresa):
		raise CorreoQueNoSaldria("este sitio no está autorizado para emitir")
	if not tiene_cuenta_de_correo(empresa):
		raise CorreoQueNoSaldria(
			"el sitio no tiene una cuenta de correo saliente (Email Account) para la empresa ni una por omisión"
		)
	cola = frappe.sendmail(
		recipients=[correo],
		sender=cuenta_interna(empresa) if interno else _cuenta_de_la_empresa(empresa),
		reference_doctype=referencia[0],
		reference_name=referencia[1],
		add_unsubscribe_link=0,
		now=False,
		**mensaje,
	)
	if not cola:  # Frappe no crea el correo a quien está dado de baja, ni avisa
		raise CorreoQueNoSaldria(
			f"{correo} está dado de baja de los correos de este sitio (Email Unsubscribe)"
		)
	return cola.name


def resultado_del_correo(cola):
	"""{fecha, message_id} si el correo de la cola salió, {error} si falló, o None si sigue en la cola."""
	fila = frappe.db.get_value(
		"Email Queue", cola, ["status", "message_id", "error", "modified"], as_dict=True
	)
	if not fila:
		return frappe._dict(error="La cola de correo ya no tiene el mensaje.")
	if fila.status == "Sent":
		return frappe._dict(fecha=fila.modified, message_id=fila.message_id)
	if fila.status == "Error":
		texto = (fila.error or "").strip()
		return frappe._dict(error=texto.splitlines()[-1] if texto else "Error del servidor de correo")
	return None


def _correo_de_invalidacion(dte, archivo, empresa):
	"""(asunto, cuerpo) del correo que avisa al receptor que su DTE ya no vale (ESP-009, «Con el sello»)."""
	doc = archivo["documento"]
	numero = doc["numeroControl"] or doc["codigoGeneracion"]
	b = dte.dte_reemplazo and frappe.db.get_value(
		DT,
		dte.dte_reemplazo,
		["numero_control", "fecha_emision", "documento_tipo", "documento"],
		as_dict=True,
	)
	a = frappe.db.get_value(DT, dte.dte_invalidado, ["documento_tipo", "documento"], as_dict=True)
	# El mismo cliente de ERPNext (su código, no el nombre): al cliente no se le muestra la factura de otro.
	mismo_cliente = b and datos.codigo_de_contraparte(b) == datos.codigo_de_contraparte(a)
	reemplazo = (b.numero_control, str(b.fecha_emision)) if mismo_cliente else None
	cuerpo = representacion.entorno.get_template("correo_invalidacion.html").render(
		{
			"empresa": empresa,
			"texto": ri.correo(numero, doc["fecEmi"], reemplazo),
			"codigo": dte.name,
			"sello": bool(archivo.get("selloRecibido")),
			"url": reglas_rg.url_consulta(
				{
					"ambiente": archivo["identificacion"]["ambiente"],
					"codigoGeneracion": doc["codigoGeneracion"],
					"fecEmi": doc["fecEmi"],
				}
			),
		}
	)
	return f"Invalidación del DTE {numero} de {empresa}", cuerpo


def revisar_constancias():
	"""Cada 5 minutos: lee en la cola de correo el estado de los correos de DTE y deja la constancia en la bitácora,
	porque Frappe cambia ese estado sin avisar y borra la cola antigua. Hace commit."""
	for d in frappe.get_all(
		DT,
		filters={"estado_entrega": PENDIENTE_ENVIO, "correo_cola": ["is", "set"]},
		fields=["name", "empresa", "correo_cola", "correo_receptor"],
	):
		correo = resultado_del_correo(d.correo_cola)
		if correo and correo.error:
			_fallo(d, correo.error)
		elif correo:
			escribir(d.name, estado_entrega=ENVIADO, fecha_entrega=correo.fecha)
			bitacora.anotar(
				_linea_de_entrega(d.name),
				empresa=d.empresa,
				dte=d.name,
				usuario="Administrator",
				detalle={
					"medio": "correo",
					"destinatario": d.correo_receptor,
					"fecha": str(correo.fecha),
					"message_id": correo.message_id,
					"archivos": [f"{d.name}.json", _pdf(d.name)],
				},
			)
		frappe.db.commit()


def _sin_representacion(dte, nombre, motivo):
	"""El PDF no se pudo generar: queda a la vista, se anota y se avisa una vez; la revisión de cada 5 minutos reintenta. Hace commit."""
	escribir(nombre, estado_entrega=SIN_RG)
	bitacora.anotar(
		"Representación gráfica",
		empresa=dte.empresa,
		dte=nombre,
		resultado="Error",
		usuario=CONECTOR,
		detalle={"error": motivo[:500]},
	)
	if dte.estado_entrega != SIN_RG:
		texto = reglas_rg.msg_rg_01(nombre, motivo)
		datos.avisar(
			datos.administradores_y_tecnicos(), f"[DTE-RG-01] DTE {nombre} sin PDF", texto, DT, nombre
		)
	frappe.db.commit()


def reintentar_representaciones():
	"""Cada 5 minutos: los DTE Procesado o Contingencia sin PDF (falló Chrome o no se pudo encolar la entrega)."""
	limite = frappe.utils.add_to_date(now_datetime(), minutes=-2)
	for nombre in frappe.get_all(
		DT,
		filters={
			"estado": ["in", (PROCESADO, CONTINGENCIA)],
			"modified": ["<", limite],
			"clase": ["!=", EVENTO],
		},
		or_filters=[["estado_entrega", "is", "not set"], ["estado_entrega", "=", SIN_RG]],
		pluck="name",
	):
		if not _tiene_pdf(nombre, _sufijo(nombre)):
			encolar_entrega(nombre)


def _linea_de_entrega(nombre):
	"""El tipo de línea de la bitácora: la entrega de un Evento de Invalidación tiene el suyo."""
	return (
		"Entrega de la invalidación"
		if frappe.db.get_value(DT, nombre, "clase") == INVALIDACION
		else "Entrega"
	)


def _fallo(d, motivo):
	escribir(d.name, estado_entrega=ERROR, fecha_entrega=now_datetime())
	bitacora.anotar(
		_linea_de_entrega(d.name),
		empresa=d.empresa,
		dte=d.name,
		resultado="Error",
		usuario="Administrator",
		detalle={"medio": "correo", "destinatario": d.correo_receptor, "error": motivo[:500]},
	)
	texto = reglas_rg.msg_ent_01(d.name, d.correo_receptor, motivo)
	usuarios = set(datos.administradores())
	quien = frappe.db.get_value(DT, d.name, "validado_por")
	if quien and frappe.db.get_value("User", quien, "enabled") and quien not in ("Administrator", "Guest"):
		usuarios.add(quien)
	datos.avisar(sorted(usuarios), f"[DTE-ENT-01] DTE {d.name} sin entregar", texto, DT, d.name)


# --- Botones ---


def _procesado(nombre, contingencia=False):
	estados = (PROCESADO, CONTINGENCIA) if contingencia else (PROCESADO,)
	if frappe.db.get_value(DT, nombre, "estado") not in estados:
		frappe.throw(
			"Solo un DTE Procesado (o emitido en contingencia) tiene representación gráfica para entregar."
		)


def respuesta_archivo(nombre, contenido, archivo):
	frappe.local.response.filename = archivo
	frappe.local.response.filecontent = contenido
	frappe.local.response.type = "pdf"


@frappe.whitelist()
def imprimir(nombre):
	"""PDF guardado del DTE, sin generarlo de nuevo. Sin correo de entrega, la anota como «Impresa». Hace commit."""
	agentes.solo_personas()
	_puede_entregar(nombre)
	_procesado(nombre, contingencia=True)
	sufijo = _sufijo(nombre)
	contenido = archivos.entregar(nombre, _pdf(nombre, sufijo), "imprimir")
	dte = frappe.db.get_value(DT, nombre, ["empresa", "correo_receptor"], as_dict=True)
	if not dte.correo_receptor:
		escribir(nombre, estado_entrega=IMPRESA, fecha_entrega=now_datetime())
	bitacora.anotar(
		_linea_de_entrega(nombre),
		empresa=dte.empresa,
		dte=nombre,
		detalle={"medio": "impresión", "archivo": _pdf(nombre, sufijo)},
	)
	frappe.db.commit()
	respuesta_archivo(nombre, contenido, _pdf(nombre))


def puede_leer_factura(nombre):
	tipo, doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"]) or (None, None)
	return bool(tipo) and frappe.has_permission(tipo, "read", doc)


def _puede_entregar(nombre):
	"""Imprimir y reenviar: quien puede leer la factura (el cajero), aunque no pueda abrir el registro DTE."""
	if not (frappe.has_permission(DT, "read", nombre) or puede_leer_factura(nombre)):
		frappe.throw("No puedes leer la factura de este DTE.", frappe.PermissionError)


def tiene_pdf_para_entregar(nombre, estado):
	"""Si ya existe el PDF que imprimir y reenviar entregan (se genera en segundo plano después del sello)."""
	return _tiene_pdf(nombre, SIN_SELLO if estado == CONTINGENCIA else "")


def _acciones(dte):
	es_administrador = bool(set(datos.ROLES_DE_GESTION) & set(frappe.get_roles()))
	con_pdf = tiene_pdf_para_entregar(dte.name, dte.estado)
	if dte.clase == INVALIDACION:
		a = (
			frappe.db.get_value(
				DT,
				dte.dte_invalidado,
				["documento_tipo", "documento", "transmitir_invalidacion_hasta"],
				as_dict=True,
			)
			or frappe._dict()
		)  # todavía no se recuperó el DTE que invalida
		hasta = a.transmitir_invalidacion_hasta
		return acciones.de_la_invalidacion(
			dte.estado,
			{
				"es_administrador": es_administrador,
				"puede_cancelar": bool(a.documento)
				and frappe.has_permission(a.documento_tipo, "cancel", a.documento),
				"en_plazo": not hasta or ahora_sv() <= get_datetime(hasta),
				"con_correo": bool(dte.get("correo_receptor")),
				"con_pdf": con_pdf,
				"se_descarta": base.se_descarta(base.leer_evento(dte.name), a),
			},
		)
	aplican = acciones.del_dte(
		dte.estado,
		dte.motivo_espera,
		es_evento=dte.clase == EVENTO,
		es_administrador=es_administrador,
		con_pdf=con_pdf,
	)
	return [a for a in aplican if a == acciones.REENVIAR] if agentes.es_agente() else aplican


@frappe.whitelist()
def del_documento(doctype, name):
	"""Los DTE de una factura, el principal primero, con las acciones que aplican a cada uno, para quien puede leer la factura
	(pantalla de la factura y punto de venta)."""
	frappe.has_permission(doctype, "read", name, throw=True)
	dtes = de_documento(doctype, name)
	for dte in dtes:
		dte.acciones = _acciones(dte)
		dte.se_cancela = not error_al_cancelar(dte.estado, motivo_espera=dte.motivo_espera)
		if dte.estado == RECHAZADO:
			dte.aviso_caja = rcj.msg_no_aceptada(name, rechazada=True)
		dte.tipo, dte.sigla = NOMBRES[dte.tipo_dte], SIGLAS[dte.tipo_dte]
	return dtes


@frappe.whitelist()
def acciones_del_dte(nombre):
	"""Las acciones que aplican a un registro DTE, para su formulario."""
	frappe.has_permission(DT, "read", nombre, throw=True)
	return _acciones(
		frappe.db.get_value(
			DT,
			nombre,
			["name", "estado", "motivo_espera", "clase", "correo_receptor", "dte_invalidado"],
			as_dict=True,
		)
	)


@frappe.whitelist(methods=["POST"])
def reenviar(nombre, correo=None):
	"""Envía otra vez los mismos archivos guardados al correo de la factura o a otro que escribe la persona. Un agente, solo al que
	está en el JSON emitido."""
	_puede_entregar(nombre)
	dte = frappe.db.get_value(DT, nombre, ["correo_receptor"], as_dict=True)
	_procesado(nombre, contingencia=True)
	if agentes.es_agente():
		emitido = receptor_de(lectura.firmado_vigente(nombre)).get("correo")
		datos.error(reglas_del_agente.error_de_reenvio(correo, emitido))
		correo = emitido
	correo = (correo or dte.correo_receptor or "").strip()
	if not CORREO.match(correo):
		frappe.throw("Escribe un correo válido para reenviar el DTE.")
	with agentes.enviando_un_dte():
		enviar(nombre, correo)
	return correo


@frappe.whitelist(methods=["POST"])
def regenerar(nombre, motivo):
	"""NCT 11.3.1: corrige un error de la representación gráfica. Conserva la anterior como <código>-anterior-N.pdf. Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	_procesado(nombre)
	motivo = (motivo or "").strip()
	if not motivo:
		frappe.throw("Escribe el motivo: queda en la bitácora.")
	anterior = archivos.entregar(nombre, _pdf(nombre), "regenerar") if _tiene_pdf(nombre) else None
	# Con los ajustes actuales del punto de venta, para poder corregir un ticket que salió cortado (NCT 11.3.1).
	dte = frappe.db.get_value(
		DT, nombre, ["empresa", "punto_de_venta", "tamano_rg", *representacion.AJUSTES], as_dict=True
	)
	ajustes_antes = representacion.ajustes_de(dte)
	ajustes = (
		representacion.ajustes_del_punto_de_venta(dte.punto_de_venta) if dte.punto_de_venta else ajustes_antes
	)
	contenido = representacion.generar(nombre, ajustes)
	if anterior is not None:
		archivos.renombrar_anterior(nombre, _pdf(nombre), "anterior")
	h = archivos.guardar(nombre, _pdf(nombre), contenido)
	if ajustes != ajustes_antes:
		escribir(nombre, **ajustes)
	bitacora.anotar(
		"Representación gráfica",
		empresa=dte.empresa,
		dte=nombre,
		detalle={
			"motivo": motivo,
			"hash_anterior": anterior and archivos.sha256(anterior),
			"archivos": {_pdf(nombre): h},
			"ajustes_anteriores": ajustes_antes,
			"ajustes": ajustes,
		},
	)
	if anterior is None:
		frappe.db.commit()
		generar_y_entregar(nombre)  # primera representación: también se entrega


def _ajustes_cambiaron(nombre):
	dte = frappe.db.get_value(
		DT, nombre, ["punto_de_venta", "tamano_rg", *representacion.AJUSTES], as_dict=True
	)
	if not dte.punto_de_venta:
		return False
	return representacion.ajustes_de(dte) != representacion.ajustes_del_punto_de_venta(dte.punto_de_venta)


@frappe.whitelist()
def ajustes_cambiaron(nombre):
	frappe.has_permission(DT, "read", nombre, throw=True)
	return _ajustes_cambiaron(nombre)


@frappe.whitelist()
def copia_con_ajustes_actuales(nombre):
	"""Solo para imprimir: mismo contenido con los ajustes actuales del punto de venta. No se guarda ni se envía. Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	_procesado(nombre)
	if not _ajustes_cambiaron(nombre):
		frappe.throw("Los ajustes del punto de venta son los mismos del DTE: usa «Imprimir DTE».")
	pdv = frappe.db.get_value(DT, nombre, "punto_de_venta")
	ajustes = representacion.ajustes_del_punto_de_venta(pdv)
	contenido = representacion.generar(nombre, ajustes)
	bitacora.anotar(
		"Copia de impresión",
		empresa=frappe.db.get_value(DT, nombre, "empresa"),
		dte=nombre,
		detalle={"ajustes": ajustes, "hash_copia": archivos.sha256(contenido)},
	)
	frappe.db.commit()
	respuesta_archivo(nombre, contenido, f"{nombre}-copia.pdf")


@frappe.whitelist()
def pagina_de_prueba(punto_de_venta):
	frappe.only_for(datos.ROLES_DE_GESTION)
	respuesta_archivo(None, representacion.pagina_de_prueba(punto_de_venta), "pagina-de-prueba.pdf")
