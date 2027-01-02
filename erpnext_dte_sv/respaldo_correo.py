"""Copia por correo de los DTE (ESP-021): un mensaje por documento al buzón de respaldo de la empresa, aparte del que recibe el
cliente. Ningún fallo detiene una venta: se reintenta cada hora."""

import frappe
from frappe.utils import add_to_date, now_datetime

from erpnext_dte_sv import agentes, archivos, bitacora, conexion, datos, entrega
from erpnext_dte_sv.registro import DT, INVALIDACION
from erpnext_dte_sv.reglas import archivo as reglas
from erpnext_dte_sv.reglas.bitacora import CORREO_DE_RESPALDO
from erpnext_dte_sv.reglas.documento import CORREO
from erpnext_dte_sv.reglas.estados import CONECTOR

EMISOR = "Emisor DTE"
ARCHIVO = "DTE Archivo"
SIN_COPIAR = (reglas.PENDIENTE, reglas.ERROR)
MINUTOS_PARA_EL_PDF = 10  # lo que el reintento espera al PDF o al primer envío antes de mandar el JSON solo

HORAS_EN_LA_COLA = 1  # un correo sin salir en ese tiempo está detenido


def enviar(nombre, *, esperar_pdf=True):
	"""Envía lo que le falta a un DTE, un evento o una constancia. Hace commit."""
	em = frappe.get_doc(EMISOR, archivos.empresa_de(nombre))
	if not em.copia_correo or not conexion.sitio_autorizado(em.name):
		return
	if archivos.doctype_de(nombre) == DT and (
		frappe.db.get_value(DT, nombre, "estado") not in reglas.SE_COPIAN
	):  # de contingencia, y el MH lo rechazó antes de que saliera
		frappe.db.set_value(
			ARCHIVO,
			{"parent": nombre, "parenttype": DT, "correo": ["in", SIN_COPIAR]},
			"correo",
			None,
			update_modified=False,
		)
		frappe.db.commit()
		return
	for f in frappe.get_all(
		ARCHIVO,
		filters={
			"parent": nombre,
			"parenttype": ["in", archivos.CON_ARCHIVOS],
			"correo": ["in", SIN_COPIAR],
		},
		fields=["name", "parent", "nombre"],
		order_by="creation asc",
	):
		pdf = f.nombre.removesuffix(".json") + ".pdf"
		con_pdf = bool(em.respaldar_pdf) and f.nombre.endswith(".json")  # una constancia ya es un PDF
		hay_pdf = con_pdf and archivos.existe(nombre, pdf)
		if con_pdf and not hay_pdf and esperar_pdf:
			continue  # al guardarse el PDF se vuelve a llamar
		try:
			cola = _encolar(em, f, [f.nombre, pdf] if hay_pdf else [f.nombre])
		except Exception as e:  # queda a la vista en el emisor y se reintenta cada hora
			frappe.db.rollback()
			_fallo(em, f, str(e) or type(e).__name__)
			continue
		_escribir(f.name, correo=reglas.EN_COLA, correo_cola=cola)
		frappe.db.commit()


def _encolar(em, f, adjuntos):
	que_es, con_sello = _documento(f)
	cuerpo = f"Copia de respaldo de {em.name}. Guarde este mensaje: no es una entrega al cliente."
	with agentes.enviando_un_dte():
		return entrega.encolar_correo(
			em.empresa,
			em.correo_respaldo,
			(archivos.doctype_de(f.parent), f.parent),
			interno=True,
			subject=reglas.asunto_del_respaldo(que_es, con_sello=con_sello),
			message=cuerpo,
			attachments=[
				{"fname": a, "fcontent": archivos.entregar(f.parent, a, "respaldar")} for a in adjuntos
			],
		)


def _documento(f):
	"""(cómo se llama en el asunto, si tiene sello)."""
	if archivos.doctype_de(f.parent) != DT:
		return f"Constancia de retención de renta {f.parent}", True
	dte = frappe.db.get_value(
		DT, f.parent, ["clase", "numero_control", "dte_invalidado.numero_control as invalidado"], as_dict=True
	)
	con_sello = not f.nombre.endswith(f"{entrega.SIN_SELLO}.json")
	if dte.clase == INVALIDACION:
		return f"Invalidación de {dte.invalidado or f.parent}", con_sello
	return dte.numero_control or f"{dte.clase} {f.parent}", con_sello


def _escribir(fila, **valores):
	frappe.db.set_value(ARCHIVO, fila, valores, update_modified=False)


def _anotar(empresa, f, resultado, detalle):
	dte = f.parent if archivos.doctype_de(f.parent) == DT else None
	bitacora.anotar(
		CORREO_DE_RESPALDO,
		empresa,
		dte,
		resultado,
		{"documento": f.parent, "archivo": f.nombre, **detalle},
		CONECTOR,
	)


def _fallo(em, f, error):
	"""Hace commit."""
	_escribir(f.name, correo=reglas.ERROR, correo_cola=None)
	explicacion = reglas.explicar_error_de_correo(error)
	frappe.db.sql(
		"update `tabEmisor DTE` set fallos_correo_respaldo = fallos_correo_respaldo + 1, error_correo_respaldo = %s where name = %s",
		(f"{now_datetime():%d/%m/%Y %H:%M}: {explicacion}", em.name),
	)
	_anotar(em.name, f, "Error", {"error": error[:500]})
	if frappe.db.get_value(EMISOR, em.name, "fallos_correo_respaldo") >= reglas.FALLOS_PARA_AVISAR:
		datos.avisar(
			datos.tecnicos(),
			"[DTE-ARCH-04] Correo de respaldo detenido",
			reglas.msg_arch_04(sin_copia(em.name), em.name, explicacion),
			EMISOR,
			em.name,
		)
	frappe.db.commit()


def _filas(filtros):
	return frappe.get_all(
		ARCHIVO,
		filters={"parenttype": ["in", archivos.CON_ARCHIVOS], **filtros},
		fields=["name", "parent", "nombre", "correo_cola"],
		order_by="creation asc",
	)


def sin_copia(empresa):
	"""Cuántos documentos de la empresa no salieron hacia el correo de respaldo: los que fallaron y los detenidos en la cola."""
	filas = [*_filas({"correo": reglas.ERROR}), *_detenidos()]
	return len({f.parent for f in filas if archivos.empresa_de(f.parent) == empresa})


def detenidos_en_la_cola(empresa):
	"""Si ERPNext lleva más de una hora sin enviar algún correo de respaldo de la empresa."""
	return any(archivos.empresa_de(f.parent) == empresa for f in _detenidos())


def _detenidos():
	en_cola = _filas({"correo": reglas.EN_COLA})
	viejos = frappe.get_all(
		"Email Queue",
		{
			"name": ["in", [f.correo_cola for f in en_cola] or [""]],
			"status": ["not in", ("Sent", "Error")],
			"creation": ["<", add_to_date(now_datetime(), hours=-HORAS_EN_LA_COLA)],
		},
		pluck="name",
	)
	return [f for f in en_cola if f.correo_cola in viejos]


def revisar():
	"""Cada 5 minutos: lee en la cola si los correos de respaldo salieron. Hace commit."""
	for f in _filas({"correo": reglas.EN_COLA}):
		correo = entrega.resultado_del_correo(f.correo_cola)
		if not correo:
			continue
		em = frappe.get_doc(EMISOR, archivos.empresa_de(f.parent))
		if correo.error:
			_fallo(em, f, correo.error)
			continue
		_escribir(f.name, correo=reglas.ENVIADO)
		frappe.db.set_value(
			EMISOR,
			em.name,
			{"fallos_correo_respaldo": 0, "error_correo_respaldo": None},
			update_modified=False,
		)
		_anotar(em.name, f, "Correcto", {"fecha": str(correo.fecha), "message_id": correo.message_id})
		frappe.db.commit()


def reintentar():
	"""Cada hora: lo que falló o no llegó a enviarse. Mientras el correo no funcione, prueba con uno solo. Hace commit."""
	limite = add_to_date(now_datetime(), minutes=-MINUTOS_PARA_EL_PDF)
	por_empresa = {}
	for f in _filas({"correo": ["in", SIN_COPIAR], "creation": ["<", limite]}):
		por_empresa.setdefault(archivos.empresa_de(f.parent), {})[f.parent] = None
	for empresa, nombres in por_empresa.items():
		detenido = frappe.db.get_value(EMISOR, empresa, "fallos_correo_respaldo") >= reglas.FALLOS_PARA_AVISAR
		for nombre in list(nombres)[: 1 if detenido else None]:
			enviar(nombre, esperar_pdf=False)


@frappe.whitelist(methods=["POST"])
def probar(empresa, correo):
	"""Envía en el momento un mensaje de prueba a esa dirección. Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	correo = (correo or "").strip()
	if not CORREO.match(correo):
		frappe.throw("Escribe la dirección del buzón de respaldo.")
	try:
		cola = entrega.encolar_correo(
			empresa,
			correo,
			(EMISOR, empresa),
			interno=True,
			subject=reglas.asunto_del_respaldo(f"prueba de {empresa}", con_sello=True),
			message="Este buzón recibirá la copia de respaldo de los DTE.",
		)
		frappe.get_doc("Email Queue", cola).send()
		resultado = entrega.resultado_del_correo(cola)
	except Exception as e:  # se le muestra a quien prueba
		return {"ok": False, "texto": f"{reglas.explicar_error_de_correo(str(e))} ({str(e)[:200]})"}
	if not resultado:
		return {
			"ok": False,
			"texto": "El correo quedó en la cola: este sitio tiene detenido el envío de correos.",
		}
	if resultado.error:
		return {
			"ok": False,
			"texto": f"{reglas.explicar_error_de_correo(resultado.error)} ({resultado.error[:200]})",
		}
	frappe.db.set_value(EMISOR, empresa, "correo_probado", correo, update_modified=False)
	return {
		"ok": True,
		"texto": f"El servidor de correo aceptó el mensaje para {correo}. Ábralo en el buzón.",
	}
