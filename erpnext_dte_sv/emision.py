"""Del registro DTE Pendiente al DTE sellado (ESP-007): trabajo de emisión, transmisión, consulta, revisión periódica y
cancelación. Lo que pasa al validar la factura está en emision_validar.py."""

import datetime
import time

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	__version__,
	bitacora,
	conexion,
	conservacion,
	contingencia,
	datos,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
from erpnext_dte_sv.emision_validar import crear, desde_copia, identificacion_de_muestra
from erpnext_dte_sv.registro import (
	CONECTOR,
	CONTINGENCIA,
	DE_ORIGEN,
	DESCARTADO,
	DT,
	INVALIDADO,
	PENDIENTE,
	RECHAZADO,
	TRANSMITIENDO,
	VIGENTE_ORIGINAL,
	admite_contingencia,
	de_documento,
	destinatarios_con_quien_valido,
	dia_de_validacion,
	encolar_emision,
	escribir,
	hora,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import factura, notas, tipos
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, SIN_NUMERO_DE_CONTROL, titulo
from erpnext_dte_sv.reglas.correlativo import numero_de_control
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible
from erpnext_dte_sv.transmision import consultar, transmitir

# --- Cancelar ---


def antes_de_cancelar(inv):
	for dte in _los_dte(inv):
		datos.error(factura.error_al_cancelar(dte.estado))


def _los_dte(inv):
	return de_documento(inv.doctype, inv.name) if inv.get("dte") else []


def al_cancelar(inv):
	for dte in _los_dte(inv):
		_al_cancelar(inv, dte)


def _al_cancelar(inv, dte):
	if dte.estado == INVALIDADO and dte.factura_sin_cancelar:  # la cancelaron a mano después del sello
		escribir(dte.name, factura_sin_cancelar=0)
		bitacora.anotar(
			"Factura cancelada por invalidación", inv.company, dte.name, detalle={"factura": inv.name}
		)
		return
	if dte.espera_a and dte.estado in (PENDIENTE, RECHAZADO):
		# El segundo DTE de un documento no se corrige con el mismo código: la corrección arma otro.
		_descartar(inv, dte.name, "Descartado: el documento se canceló y el MH no llegó a sellarlo.")
		return
	if dte.estado != PENDIENTE:
		return
	if dte.envios:  # una corrección de un rechazado
		situacion = (
			f"Rechazado por el MH. Se puede corregir hasta el {get_datetime(dte.corregir_hasta):%d/%m/%Y %H:%M}."
			if dte.corregir_hasta
			else "Rechazado por el MH."
		)
		escribir(dte.name, estado=RECHAZADO, situacion=situacion, motivo_espera=None)
	else:
		_descartar(inv, dte.name, "Descartado: la factura se canceló antes de transmitir.")


def _descartar(inv, nombre, situacion):
	escribir(nombre, estado=DESCARTADO, situacion=situacion, motivo_espera=None)
	bitacora.anotar(
		"Descarte", inv.company, nombre, detalle={"factura": inv.name, "motivo": "factura cancelada"}
	)


# --- Trabajo de emisión ---


SIN_CODIGO = "DTE-ERROR"


def _codigo(error):
	"""El código DTE- que lleva el error como valor (R18); un error sin código queda como DTE-ERROR."""
	return getattr(error, "codigo", None) or SIN_CODIGO


SITUACIONES = {
	"DTE-SITIO-01": "En espera: este sitio no está autorizado para emitir.",
	"DTE-MH-02": "En espera: el MH no respondió al pedir el permiso de transmisión (token).",
	"DTE-LLAVE-01": "En espera: la llave externa que protege las credenciales no está disponible.",
	"DTE-LLAVE-02": "En espera: falta aceptar el riesgo de guardar las credenciales sin protección adicional.",
	"DTE-LLAVE-03": "En espera: la llave externa que protege las credenciales no está disponible.",
	notas.ESPERA_ORIGINAL: f"{notas.ESPERA_ORIGINAL}. Saldrá solo.",
}


ORIGINAL_RECHAZADO = tuple(reglas.ORIGINAL_RECHAZADO for reglas in tipos.DE_AJUSTE.values())


def _situacion_de_espera(codigo):
	if codigo in SITUACIONES:
		return SITUACIONES[codigo]
	if codigo.startswith(("DTE-MH-", "DTE-CERT-", "DTE-EMISOR-")):
		return f"En espera: problema con las credenciales del MH ({codigo}). Ya se avisó a {conexion.texto_usuarios()}."
	return f"En espera: {codigo}."


def _esperar(nombre, empresa, texto, codigo, avisar_a=None):
	"""Queda Pendiente con el código de la causa en «Motivo de espera»; avisa una vez por causa."""
	anterior = frappe.db.get_value(DT, nombre, "motivo_espera")
	if codigo in (rd.JSON_01, factura.FUERA_DE_TOLERANCIA, *ORIGINAL_RECHAZADO):
		situacion = f"En espera: {frappe.utils.strip_html(texto)}"[:500]
	else:
		situacion = _situacion_de_espera(codigo)
	escribir(nombre, estado=PENDIENTE, situacion=situacion, motivo_espera=codigo)
	if avisar_a and anterior != codigo:
		asunto = f"[{codigo}] DTE {nombre}"
		datos.avisar(avisar_a, asunto, texto, DT, nombre)


def emitir(nombre):
	"""Pasos 1 a 11 del trabajo de emisión. Un solo trabajo por DTE a la vez (RNF-007). Hace commit."""
	dte = frappe.db.get_value(
		DT,
		nombre,
		[
			"estado",
			"empresa",
			"ambiente",
			"validado_por",
			"tipo_dte",
			"fecha_emision",
			"documento_tipo",
			"documento",
		],
		as_dict=True,
	)
	if not dte or dte.estado != PENDIENTE:
		return
	usuario = dte.validado_por or CONECTOR
	# 1 y 2. Sitio autorizado y token: pedirlo puede confirmar la transacción, por eso va antes de tocar el DTE.
	# En contingencia no se pide el token (ESP-008): firmar no lo necesita.
	if not (admite_contingencia(dte) and contingencia.activa(dte.empresa, dte.ambiente)):
		error = _pedir_token(dte, nombre)
		if error:
			frappe.db.rollback()
			_esperar(nombre, dte.empresa, str(error), _codigo(error))
			frappe.db.commit()
			return
	try:
		en_contingencia = _armar_firmar_y_guardar(nombre, usuario)
	except _Espera as e:
		frappe.db.rollback()
		_esperar(nombre, dte.empresa, e.texto, e.codigo, e.avisar_a)
		if e.anotar:
			bitacora.anotar(
				e.anotar, dte.empresa, nombre, "Error", {"mensaje": frappe.utils.strip_html(e.texto)}, usuario
			)
		frappe.db.commit()
		return
	except _Fin:
		frappe.db.commit()
		return
	if en_contingencia:
		contingencia.despues_de_emitir(nombre)
		return
	transmitir(nombre, usuario)


def _pedir_token(dte, nombre):
	"""None si hay token. Sin respuesta del MH, tres intentos con pausa de 10 s; si siguen sin respuesta y el tipo
	admite contingencia, la inicia con el primer intento como inicio (ESP-008) y devuelve None. Si no, el error. Hace commit."""
	inicio = ahora_sv()
	for intento in range(1, rc.INTENTOS_TOKEN + 1):
		try:
			conexion.obtener_token(dte.empresa, dte.ambiente)
			return None
		except conexion.SinRespuestaMH as e:
			bitacora.anotar(
				"Consulta en el MH",
				dte.empresa,
				nombre,
				"Error",
				{"servicio": "autenticación", "intento": intento, "error": "sin respuesta"},
			)
			frappe.db.commit()
			if intento == rc.INTENTOS_TOKEN:
				if not admite_contingencia(dte):
					return e
				contingencia.iniciar(
					dte.empresa, dte.ambiente, inicio, intento_fallido=("autenticación", str(e))
				)
				return None
			time.sleep(rc.PAUSA)
		except (frappe.ValidationError, LlaveNoDisponible) as e:
			return e


class _Espera(Exception):
	def __init__(self, texto, codigo, avisar_a=None, anotar=None):
		super().__init__(texto)
		self.texto, self.codigo, self.avisar_a, self.anotar = texto, codigo, avisar_a, anotar


class _Fin(Exception):
	pass


def _armar_firmar_y_guardar(nombre, usuario):
	"""Devuelve True si el DTE se emitió en contingencia. Hace commit."""
	# 3. Bloqueo del DTE.
	dte = frappe.db.get_value(
		DT,
		nombre,
		[
			"estado",
			"empresa",
			"ambiente",
			"documento_tipo",
			"documento",
			"numero_control",
			"receptor",
			"fecha_emision",
			"hora_emision",
			"corregir_hasta",
			"establecimiento",
			"punto_de_venta",
			"envios",
			"tipo_dte",
			"documento_validado",
			"documento_original",
			"espera_a",
		],
		as_dict=True,
		for_update=True,
	)
	if dte.estado != PENDIENTE:
		raise _Fin
	# Y la contingencia, con el mismo bloqueo que usa quien la termina: si terminó mientras esto esperaba, camino normal.
	cont = admite_contingencia(dte) and contingencia.activa(dte.empresa, dte.ambiente, bloquear=True)
	_revisar(nombre, dte, usuario)
	_revisar_original(nombre, dte, cont)
	numero, documento, contenido = _armar(nombre, dte, cont)
	# 7. Firma.
	try:
		firmado = conexion.firmar(dte.empresa, contenido, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		raise _Espera(str(e), _codigo(e), None, "Firma")
	# 8. Guardar y confirmar.
	jws = f"{nombre}.jws"
	envios = cint(dte.envios)
	if envios:  # corrección: el firmado rechazado se conserva con otro nombre
		conservacion.renombrar_anterior(nombre, jws, "rechazado")
	h = conservacion.guardar(nombre, jws, firmado.encode())
	resumen = documento["resumen"]
	# El retorno lleva el receptor de la factura, que puede no tener nombre: queda el del cliente.
	receptor = rd.receptor_de(documento)["nombre"] or dte.receptor
	comunes = dict(
		numero_control=numero,
		total_pagar=rd.total(resumen),
		receptor=receptor,
		version_conector=__version__,
		motivo_espera=None,
		titulo=titulo(dte.tipo_dte, numero, receptor),
	)
	bitacora.anotar(
		"Firma",
		dte.empresa,
		nombre,
		detalle={"numero_control": numero, "archivos": {jws: h}},
		usuario=usuario,
	)
	if cont:
		escribir(
			nombre,
			estado=CONTINGENCIA,
			etapa_contingencia=rc.SIN_INFORMAR,
			contingencia=cont,
			situacion=rc.SITUACION_DTE[rc.SIN_INFORMAR],
			documento_vigente=VIGENTE_ORIGINAL,
			**comunes,
		)
		bitacora.anotar(
			"Emisión en contingencia", dte.empresa, nombre, detalle={"contingencia": cont}, usuario=usuario
		)
		frappe.db.commit()
		return True
	escribir(
		nombre,
		estado=TRANSMITIENDO,
		envios=envios + 1,
		ultimo_envio=now_datetime(),
		situacion="Enviado al MH, esperando su respuesta.",
		**comunes,
	)
	bitacora.anotar("Transmisión", dte.empresa, nombre, detalle={"envio": envios + 1}, usuario=usuario)
	frappe.db.commit()
	return False


def _revisar(nombre, dte, usuario):
	"""Descarte por cierre de caja y pasos 4 y 6: corta con _Fin o _Espera el DTE que ya no se debe transmitir."""
	if _en_consolidacion(dte):
		escribir(nombre, estado=DESCARTADO, situacion="Descartado: la venta quedó en el cierre de caja.")
		bitacora.anotar(
			"Descarte",
			dte.empresa,
			nombre,
			detalle={"motivo": "factura en un registro de consolidación"},
			usuario=usuario,
		)
		raise _Fin
	# 4. Fecha.
	emision = datetime.datetime.combine(dia_de_validacion(dte), hora(dte.hora_emision))
	if not rd.dentro_de_tolerancia(emision, ahora_sv()):
		raise _Espera(
			rd.msg_fecha_02(emision), factura.FUERA_DE_TOLERANCIA, destinatarios_con_quien_valido(nombre)
		)
	inv = frappe.get_doc(dte.documento_tipo, dte.documento)
	# 6 (primero la decisión): una corrección vencida no se transmite con el código y número viejos.
	if dte.envios and dte.corregir_hasta and get_datetime(dte.corregir_hasta) < ahora_sv():
		_corregida_vencida(nombre, inv, dte)
		raise _Fin


def _revisar_original(nombre, dte, cont):
	"""Una nota o un retorno espera el sello del DTE que ajusta, y el segundo DTE de un documento, el del primero. En contingencia
	se firman como los demás, y esperan antes del lote."""
	if dte.espera_a:
		espera = notas.espera(frappe.db.get_value(DT, dte.espera_a, "estado"))
		# Si el primero se rechazó, la compra se corrige o se cancela, y este se descarta con ella.
		if espera == notas.NO_HABRA_SELLO or (espera and not cont):
			raise _Espera(notas.ESPERA_ORIGINAL, notas.ESPERA_ORIGINAL)
	if not dte.documento_original:
		return
	original = frappe.db.get_value(
		DT, dte.documento_original, ["estado", "documento", "tipo_dte"], as_dict=True
	)
	espera = notas.espera(original.estado)
	if espera == notas.NO_HABRA_SELLO:
		reglas = tipos.DE_AJUSTE[original.tipo_dte]
		raise _Espera(
			reglas.msg_original_rechazado(dte.documento, original.documento, original.estado),
			reglas.ORIGINAL_RECHAZADO,
			datos.administradores(),
		)
	if espera and not cont:
		raise _Espera(espera, espera)


def _armar(nombre, dte, cont):
	"""Paso 5: (número de control, documento, contenido por firmar). Toma el número siguiente si el DTE no tiene; un
	retorno no lleva número."""
	codigo_amb = AMBIENTES[dte.ambiente]
	# 5. Armado y validación desde la copia tomada al validar la factura, con el número que corresponda.
	try:
		desde_copia(
			dte.documento_validado,
			identificacion_de_muestra(
				dte.tipo_dte,
				codigo_amb,
				str(getdate(dte.fecha_emision)),
				hora(dte.hora_emision).strftime("%H:%M:%S"),
			),
		)
	except frappe.ValidationError as e:
		raise _Espera(str(e), _codigo(e), destinatarios_con_quien_valido(nombre))
	numero = dte.numero_control
	con_numero = dte.tipo_dte not in SIN_NUMERO_DE_CONTROL
	if con_numero and not numero:
		n = siguiente_numero(dte.empresa, dte.establecimiento, getdate(dte.fecha_emision))
		est = frappe.db.get_value("Establecimiento DTE", dte.establecimiento, "codigo_mh")
		pdv = frappe.db.get_value("Punto de Venta DTE", dte.punto_de_venta, "codigo_mh")
		numero = numero_de_control(dte.tipo_dte, est, pdv, n)
	ident = {
		"ambiente": codigo_amb,
		**({"numeroControl": numero} if con_numero else {}),
		"codigoGeneracion": nombre,
		"fecEmi": str(getdate(dte.fecha_emision)),
		"horEmi": hora(dte.hora_emision).strftime("%H:%M:%S"),
	}
	if cont:
		tipo, motivo = contingencia.tipo_y_motivo(cont)
		ident.update(rc.campos(tipo, motivo))
	try:
		documento, contenido = desde_copia(dte.documento_validado, ident)
	except frappe.ValidationError as e:
		raise _Espera(str(e), _codigo(e), destinatarios_con_quien_valido(nombre))
	return numero, documento, contenido


def _en_consolidacion(dte):
	"""Segunda revisión de la factura consolidada del cierre de caja (ESP-005), por si se creó sin is_consolidated."""
	if dte.documento_tipo != "Sales Invoice":
		return False
	return bool(frappe.db.exists("POS Invoice Merge Log", {"consolidated_invoice": dte.documento}))


def _corregida_vencida(nombre, inv, dte):
	"""El rechazo corregido llegó al trabajo después de «Corregir hasta»: vuelve a Rechazado y se emite uno nuevo."""
	escribir(
		nombre,
		estado=RECHAZADO,
		situacion="Rechazado por el MH. El plazo para corregirlo con el mismo código venció.",
		corregir_hasta=None,
	)
	nuevo = crear(inv, ahora_sv(), copia=dte.documento_validado)
	escribir(nombre, dte_nuevo=nuevo)
	frappe.db.set_value(
		inv.doctype, inv.name, {"dte": nuevo, "dte_codigo_generacion": nuevo}, update_modified=False
	)
	for segundo in frappe.get_all(DT, filters={"espera_a": nombre, "estado": PENDIENTE}, pluck="name"):
		escribir(segundo, espera_a=nuevo)
	frappe.db.after_commit.add(lambda: encolar_emision(nuevo))


# --- Botones ---


@frappe.whitelist(methods=["POST"])
def emitir_ahora(nombre):
	frappe.only_for(datos.ROLES_DE_GESTION)
	if frappe.db.get_value(DT, nombre, "estado") != PENDIENTE:
		frappe.throw("Solo un DTE Pendiente se emite con este botón.")
	if frappe.db.get_value(DT, nombre, "motivo_espera") == factura.FUERA_DE_TOLERANCIA:
		frappe.throw(
			"Este DTE salió de la tolerancia de fecha: cancela la factura y emítela de nuevo con la fecha de hoy."
		)
	encolar_emision(nombre)


@frappe.whitelist(methods=["POST"])
def consultar_en_el_mh(nombre):
	"""RF-019: una sola consulta por código de generación; nunca reenvía ni inicia una contingencia. Si el MH lo tiene,
	guarda el sello o el rechazo; en Contingencia, con las reglas de la consulta previa y del resultado del lote. Hace commit."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa"], as_dict=True)
	if dte.estado not in (TRANSMITIENDO, CONTINGENCIA):
		frappe.throw("Solo se consulta un DTE en Transmitiendo o en Contingencia.")
	salida, http, cuerpo = consultar(nombre)
	if salida in (resp.SIN_RESPUESTA, resp.TOKEN):
		bitacora.anotar(
			"Consulta en el MH",
			dte.empresa,
			nombre,
			"Error",
			{
				"http": http,
				"salida": salida,
				"codigoMsg": cuerpo.get("codigoMsg") if isinstance(cuerpo, dict) else None,
			},
		)
		if dte.estado == CONTINGENCIA and rc.no_lo_tiene(cuerpo):
			transmision.aplicar_consulta(nombre, salida, http, cuerpo, frappe.session.user)
		frappe.db.commit()
		sigue = (
			"Sigue en Contingencia: se informará al MH con el evento y el lote."
			if dte.estado == CONTINGENCIA
			else "Sigue en Transmitiendo: el conector lo consulta y lo reenvía solo."
		)
		return {"estado": dte.estado, "texto": f"El MH no tiene este DTE o no respondió. {sigue}"}
	transmision.aplicar_consulta(nombre, salida, http, cuerpo, frappe.session.user)
	return {"estado": frappe.db.get_value(DT, nombre, "estado")}


# --- Revisión periódica ---


def revisar_pendientes():
	"""Cada 5 minutos: los Pendientes fuera de tolerancia pasan a DTE-FECHA-02; los demás se encolan. Hace commit."""
	ahora = ahora_sv()
	for d in frappe.get_all(
		DT,
		filters={"estado": PENDIENTE, "clase": ["in", DE_ORIGEN]},
		fields=[
			"name",
			"empresa",
			"hora_emision",
			"motivo_espera",
			"tipo_dte",
			"fecha_emision",
			"documento_tipo",
			"documento",
		],
	):
		if d.motivo_espera == factura.FUERA_DE_TOLERANCIA:
			continue
		emision = datetime.datetime.combine(dia_de_validacion(d), hora(d.hora_emision))
		if not rd.dentro_de_tolerancia(emision, ahora):
			_esperar(
				d.name,
				d.empresa,
				rd.msg_fecha_02(emision),
				factura.FUERA_DE_TOLERANCIA,
				destinatarios_con_quien_valido(d.name),
			)
			frappe.db.commit()
			continue
		encolar_emision(d.name)


# --- Cierre de caja ---


def revisar_cierre_de_caja(doc, method=None):
	"""DTE-CAJA-05: al validar el cierre, ninguna venta con el DTE rechazado o fuera de fecha; aviso si alguna espera."""
	if not datos.emisor_activo(doc.company):
		return
	ventas = [("POS Invoice", r.pos_invoice) for r in doc.get("pos_invoices") or [] if r.get("pos_invoice")]
	ventas += [
		("Sales Invoice", r.sales_invoice) for r in doc.get("sales_invoices") or [] if r.get("sales_invoice")
	]
	bloquean, esperan = [], []
	for tipo, venta in ventas:
		dte = frappe.db.get_value(
			DT,
			{"documento_tipo": tipo, "documento": venta},
			["estado", "motivo_espera", "descripcion_msg"],
			as_dict=True,
			order_by="creation desc",
		)
		if not dte:
			continue
		enlace = f'<a href="/app/{frappe.scrub(tipo).replace("_", "-")}/{venta}">{venta}</a>'
		efecto = factura.en_el_cierre_de_caja(dte.estado, dte.motivo_espera)
		if efecto == factura.BLOQUEA_EL_CIERRE and dte.estado == RECHAZADO:
			bloquean.append(
				f"{enlace} (Rechazado: {frappe.utils.escape_html(dte.descripcion_msg or 'ver el DTE')})"
			)
		elif efecto == factura.BLOQUEA_EL_CIERRE:
			bloquean.append(f"{enlace} (Pendiente, fuera de fecha)")
		elif efecto == factura.ESPERA_AL_MH:
			esperan.append(enlace)
	if bloquean:
		frappe.throw(factura.msg_caja_05(bloquean), title="Cierre de caja")
	if esperan:
		datos.aviso(
			f"Estas ventas todavía esperan la respuesta del MH (algunas pueden estar en contingencia, con el DTE ya "
			f"entregado sin sello): {', '.join(esperan)}. Se resolverán solas; si alguna termina rechazada, habrá que cancelar "
			"el cierre para corregirla."
		)
