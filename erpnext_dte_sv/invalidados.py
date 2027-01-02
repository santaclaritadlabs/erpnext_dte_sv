"""Los DTE que se invalidaron y ERPNext perdió su invalidación al restaurar un respaldo (ESP-022). El MH contesta que un DTE invalidado está
sellado, así que se sabe por el archivo del evento o por su consulta pública, que revisa el técnico."""

import frappe
from frappe import _dict

from erpnext_dte_sv import agentes, archivos, bitacora, datos
from erpnext_dte_sv.invalidacion_base import es_correccion, leer_dte, leer_evento
from erpnext_dte_sv.invalidacion_envio import cancelar_la_del_dte, pasar_al_reemplazo
from erpnext_dte_sv.numeracion import hubo_restauracion, serie_detenida
from erpnext_dte_sv.registro import (
	DE_ORIGEN,
	DT,
	INVALIDACION,
	INVALIDADO,
	PROCESADO,
	RECHAZADO,
	encolar_entrega,
	escribir,
)
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import originales as reglas
from erpnext_dte_sv.reglas.bitacora import DTE_RECUPERADO

# --- Con el archivo del evento ---


def error_al_subir(archivo, ev, empresa):
	"""Por qué el archivo de un evento no se acepta en «Subir DTE», o None."""
	dte = frappe.db.get_value(DT, ev.invalidado, ["recuperado", "creation"], as_dict=True)
	# Si el DTE todavía no está, basta que se haya restaurado un respaldo alguna vez.
	perdido = hubo_restauracion(empresa, dte.creation if dte else "1900-01-01") or bool(
		dte and dte.recuperado
	)
	jws = f"{ev.codigo}.jws"
	return reglas.error_de_la_invalidacion(
		archivo,
		es_tecnico=datos.TECNICO in frappe.get_roles(),
		tras_restaurar=perdido or serie_detenida(empresa),
		rechazada=frappe.db.get_value(DT, ev.codigo, "estado") == RECHAZADO
		and archivos.existe(ev.codigo, jws)
		and archivos.leer(ev.codigo, jws) == ev.jws.encode(),
	)


def guardar(ev, empresa, clave=None):
	"""Guarda el evento que el MH ya recibió e invalida su DTE, si ya está en ERPNext. ev: una Invalidacion, revisada. clave: dónde está en la
	nube. Devuelve la situación. Hace commit."""
	estado = frappe.db.get_value(DT, ev.codigo, "estado", for_update=True)
	situacion = reglas.YA_ESTABA
	if estado != PROCESADO:
		_registrar(ev, empresa, clave, existe=bool(estado))
		situacion = reglas.RECUPERADO
	frappe.db.commit()
	aplicar(ev.invalidado)
	return situacion


def _registrar(ev, empresa, clave, *, existe):
	dte, motivo = ev.documento["documento"], ev.documento["motivo"]
	valores = {
		"estado": PROCESADO,
		"sello": ev.sello,
		"recuperado": 1,
		"motivo_espera": None,
		"corregir_hasta": None,
		"fecha_emision": ev.fecha,
		"hora_emision": ev.hora,
		"validado_por": frappe.session.user,
		"situacion": ri.situacion(PROCESADO, fecha=ev.fecha) if ev.sello else ri.SIN_SELLO,
		"motivo_invalidacion": str(motivo["tipoAnulacion"]),
		"descripcion_invalidacion": motivo.get("motivoAnulacion"),
		"dte_reemplazo": dte.get("codigoGeneracionR"),
		**_persona("solicita", motivo, "Solicita"),
		**_persona("realiza", motivo, "Responsable"),
	}
	if existe:
		escribir(ev.codigo, **valores)
	else:
		with archivos.del_conector():
			doc = frappe.get_doc(
				{
					"doctype": DT,
					"codigo_generacion": ev.codigo,
					"clase": INVALIDACION,
					"empresa": empresa,
					"ambiente": ev.ambiente,
					"documento_tipo": DT,
					"documento": ev.invalidado,
					"dte_invalidado": ev.invalidado,
					"receptor": dte.get("nombre"),
					"correo_receptor": dte.get("correo"),
					"titulo": f"Invalidación · {ev.numero or ev.invalidado} · {dte.get('nombre')}"[:140],
					"envios": 1,
					"copia_externa": None,
					**valores,
				}
			)
			# El DTE que invalida y el que lo reemplaza pueden recuperarse después.
			doc.insert(ignore_permissions=True, ignore_links=True)
	guardados = {}
	for archivo, contenido in ((f"{ev.codigo}.jws", ev.jws.encode()), (f"{ev.codigo}.json", ev.contenido)):
		if not archivos.existe(ev.codigo, archivo) or archivos.leer(ev.codigo, archivo) != contenido:
			archivos.guardar_conservando_el_anterior(ev.codigo, archivo, contenido, "anterior")
		guardados[archivo] = archivos.sha256(contenido)
	bitacora.anotar(
		DTE_RECUPERADO,
		empresa,
		ev.codigo,
		detalle={
			"invalida": ev.invalidado,
			"origen": "nube" if clave else "archivo subido",
			"archivos": guardados,
		},
	)


def _persona(campo, motivo, quien):
	codigo = motivo.get(f"tipDoc{quien}")
	return {
		f"{campo}_nombre": motivo.get(f"nombre{quien}"),
		f"{campo}_tipo": frappe.db.get_value(
			"Tipo de documento de identificacion MH", {"codigo": codigo}, "name"
		),
		f"{campo}_numero": motivo.get(f"numDoc{quien}"),
	}


def aplicar(nombre):
	"""El DTE pasa a Invalidado si su evento ya se recuperó, y se cancela la factura que siga validada. No hace nada si falta uno de los dos.
	Hace commit."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "invalidado_por"], as_dict=True, for_update=True)
	evento = frappe.db.get_value(
		DT, {"clase": INVALIDACION, "dte_invalidado": nombre, "estado": PROCESADO, "recuperado": 1}, "name"
	)
	if not dte or not evento or dte.estado not in (PROCESADO, INVALIDADO) or dte.invalidado_por:
		frappe.db.commit()
		return
	ev = leer_evento(evento)
	_enlazar_el_reemplazo(ev)
	escribir(
		nombre,
		estado=INVALIDADO,
		invalidado_por=evento,
		invalidado_fuera=0,
		situacion=f"DTE invalidado el {ev.fecha_emision:%d/%m/%Y} (evento {evento[:8]}…).",
	)
	bitacora.anotar(
		"DTE invalidado",
		ev.empresa,
		nombre,
		detalle={"evento": evento, "recuperado": True},
		usuario="Conector",
	)
	pasar_al_reemplazo(ev)
	frappe.db.commit()
	a = leer_dte(nombre)
	if a.documento and not es_correccion(ev, a):
		cancelar_la_del_dte(a, ev)
	encolar_entrega(evento)


def _enlazar_el_reemplazo(ev):
	"""La factura del DTE que lo reemplaza, si ERPNext todavía la tiene."""
	b = ev.dte_reemplazo and leer_dte(ev.dte_reemplazo)
	if b and b.documento:
		ev.reemplazo_tipo, ev.factura_reemplazo = b.documento_tipo, b.documento
		escribir(ev.name, reemplazo_tipo=b.documento_tipo, factura_reemplazo=b.documento)


# --- A mano, según la consulta pública ---


def se_marca(nombre):
	"""Si «Marcar como invalidado» aplica a ese DTE y a quien lo ve."""
	d = frappe.db.get_value(
		DT, nombre, ["estado", "clase", "empresa", "recuperado", "creation"], as_dict=True
	)
	return reglas.se_marca_invalidado(
		sellado=d.estado == PROCESADO and d.clase in DE_ORIGEN,
		es_tecnico=datos.TECNICO in frappe.get_roles() and not agentes.es_agente(),
		restaurado=bool(d.recuperado) or hubo_restauracion(d.empresa, d.creation),
	)


@frappe.whitelist(methods=["POST"])
def marcar(nombre):
	"""«Marcar como invalidado»: el técnico vio en la consulta pública del MH que el DTE se invalidó. Queda quién y cuándo, y se cancela la factura
	que siga validada. Hace commit."""
	agentes.solo_personas()
	frappe.only_for(datos.TECNICO)
	frappe.has_permission(DT, "read", nombre, throw=True)
	frappe.db.get_value(DT, nombre, "estado", for_update=True)
	if not se_marca(nombre):
		frappe.throw("Este DTE no se puede marcar como invalidado.")
	escribir(nombre, estado=INVALIDADO, invalidado_fuera=1, situacion=reglas.SEGUN_LA_CONSULTA)
	a = leer_dte(nombre)
	bitacora.anotar(
		"DTE invalidado fuera del conector", a.empresa, nombre, detalle={"segun": "consulta pública del MH"}
	)
	frappe.db.commit()
	if a.documento:
		quien = _dict(validado_por=frappe.session.user, factura_reemplazo=None, name=None)
		cancelar_la_del_dte(a, quien)
