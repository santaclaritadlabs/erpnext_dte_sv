"""Del registro DTE Pendiente al DTE sellado (ESP-007): trabajo de emisión, transmisión, consulta, revisión periódica y
cancelación. Lo que pasa al validar la factura está en emision_validar.py."""

import datetime
import time

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	agentes,
	archivos,
	asuetos,
	bitacora,
	conexion,
	contingencia,
	datos,
	numeracion,
	relacionados,
	transmision,
	turnos,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.emision_validar import avisar_cambio_de_mes, crear, desde_copia, identificacion_de_muestra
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
	del_documento_firmado,
	destinatarios_con_quien_valido,
	dia_de_validacion,
	encolar_emision,
	entrega_que_corrige,
	escribir,
	hora,
)
from erpnext_dte_sv.reglas import cle, correccion, factura, notas, tipos
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import relacionados as rr
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.ambiente import DEL_SITIO
from erpnext_dte_sv.reglas.archivo import SUFIJO_RECHAZADO
from erpnext_dte_sv.reglas.configuracion import (
	AMBIENTES,
	LIQUIDACION,
	SIN_NUMERO_DE_CONTROL,
	en_corto,
)
from erpnext_dte_sv.reglas.correlativo import (
	MH_LO_TIENE_Y_ESTA_DETENIDA,
	NO_SE_ENVIA,
	NUM_01,
	NUM_04,
	SITUACION_DETENIDA,
	SITUACION_POR_COMPROBAR,
	SITUACION_SIN_ORIGINAL,
	numero_de_control,
)
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible
from erpnext_dte_sv.transmision import consultar, transmitir

# --- Cancelar ---


def antes_de_cancelar(inv):
	for dte in _los_dte(inv):
		datos.error(factura.error_al_cancelar(dte.estado, en_corto(inv.doctype), dte.motivo_espera))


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
		_descartar(inv, dte.name, f"Descartado: la {en_corto(inv.doctype)} se canceló antes de transmitir.")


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
	**{espera: f"{espera}. Saldrá sola." for espera in rr.ESPERAS.values()},
	NUM_01: SITUACION_DETENIDA,
	rc.SIN_CONTINGENCIA: f"{rc.SIN_CONTINGENCIA}. Saldrá solo cuando el MH vuelva.",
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
	if codigo in (rd.JSON_01, factura.FUERA_DE_TOLERANCIA, rr.SIN_SELLO, *DEL_SITIO, *ORIGINAL_RECHAZADO):
		situacion = f"En espera: {frappe.utils.strip_html(texto)}"[:500]
	else:
		situacion = _situacion_de_espera(codigo)
	escribir(nombre, estado=PENDIENTE, situacion=situacion, motivo_espera=codigo)
	if avisar_a and anterior != codigo:
		asunto = f"[{codigo}] DTE {nombre}"
		datos.avisar(avisar_a, asunto, texto, DT, nombre)
		if codigo == factura.FUERA_DE_TOLERANCIA:
			turnos.avisar_no_aceptada(nombre, codigo, rechazada=False)
	elif codigo in DEL_SITIO and anterior != codigo:
		# Un solo aviso por empresa: la causa es la misma para todos sus DTE.
		datos.avisar(datos.administradores_y_tecnicos(), f"[{codigo}] {empresa}", texto, nombre=empresa)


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
			"motivo_espera",
		],
		as_dict=True,
	)
	if not dte or dte.estado != PENDIENTE or dte.motivo_espera in NO_SE_ENVIA:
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
	admite contingencia, la inicia con el primer intento como inicio (ESP-008) y devuelve None. Si no, el error, con
	SIN_CONTINGENCIA como su código. Hace commit."""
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
					e.codigo = rc.SIN_CONTINGENCIA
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
	_revisar_relacionados(nombre, dte, cont)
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
		archivos.renombrar_anterior(nombre, jws, SUFIJO_RECHAZADO)
	h = archivos.guardar(nombre, jws, firmado.encode())
	comunes = del_documento_firmado(dte, numero, documento)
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
	if not _a_tiempo(dte, emision, ahora_sv()):
		corrige = entrega_que_corrige(nombre)
		raise _Espera(
			correccion.msg_fuera_de_tolerancia(emision, corrige)
			if corrige
			else rd.msg_fecha_02(emision, en_corto(dte.documento_tipo)),
			factura.FUERA_DE_TOLERANCIA,
			destinatarios_con_quien_valido(nombre),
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


def _revisar_relacionados(nombre, dte, cont):
	"""Una factura espera el sello de las notas de remisión de sus entregas, y una nota, el de las facturas de su entrega. En
	contingencia, como en _revisar_original."""
	falta = relacionados.sin_sello(dte.documento_validado)
	if not falta:
		return
	if falta["espera"] == notas.NO_HABRA_SELLO:
		raise _Espera(
			rr.msg_sin_sello(falta["documento_tipo"], falta["documento"], falta["estado"]),
			rr.SIN_SELLO,
			destinatarios_con_quien_valido(nombre),
		)
	if not cont:
		motivo = rr.ESPERAS[falta["tipo_dte"]]
		raise _Espera(motivo, motivo)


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
		try:
			n = numeracion.asignar(dte)
		except frappe.ValidationError as e:
			raise _Espera(str(e), _codigo(e))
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
	corrige = entrega_que_corrige(nombre)
	nuevo = crear(inv, ahora_sv(), copia=dte.documento_validado, principal=not corrige)
	escribir(nombre, dte_nuevo=nuevo)
	avisar_cambio_de_mes(inv, nuevo)
	if corrige:  # la entrega sigue con la nota anterior hasta que se invalide
		for evento in frappe.get_all(
			DT, filters={"dte_reemplazo": nombre, "estado": PENDIENTE}, pluck="name"
		):
			escribir(evento, dte_reemplazo=nuevo)
	else:
		frappe.db.set_value(
			inv.doctype, inv.name, {"dte": nuevo, "dte_codigo_generacion": nuevo}, update_modified=False
		)
	for segundo in frappe.get_all(DT, filters={"espera_a": nombre, "estado": PENDIENTE}, pluck="name"):
		escribir(segundo, espera_a=nuevo)
	frappe.db.after_commit.add(lambda: encolar_emision(nuevo))


# --- Botones ---


@frappe.whitelist(methods=["POST"])
def emitir_ahora(nombre):
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	dte = frappe.db.get_value(DT, nombre, ["estado", "motivo_espera", "documento_tipo"], as_dict=True)
	if dte.estado != PENDIENTE:
		frappe.throw("Solo un DTE Pendiente se emite con este botón.")
	if dte.motivo_espera in NO_SE_ENVIA:
		frappe.throw(SITUACION_SIN_ORIGINAL if dte.motivo_espera == NUM_04 else SITUACION_POR_COMPROBAR)
	if dte.motivo_espera == factura.FUERA_DE_TOLERANCIA:
		frappe.throw(
			f"Este DTE salió de la tolerancia de fecha: cancela la {en_corto(dte.documento_tipo)} y emítela de nuevo con la fecha "
			"de hoy."
		)
	encolar_emision(nombre)


@frappe.whitelist(methods=["POST"])
def consultar_en_el_mh(nombre):
	"""RF-019: una sola consulta por código de generación; nunca reenvía ni inicia una contingencia. Si el MH lo tiene,
	guarda el sello o el rechazo; en Contingencia, con las reglas de la consulta previa y del resultado del lote. Hace commit."""
	agentes.solo_personas()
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
	estado = frappe.db.get_value(DT, nombre, "estado")
	if salida == resp.PROCESADO and estado == dte.estado:
		return {"estado": estado, "texto": MH_LO_TIENE_Y_ESTA_DETENIDA}
	return {"estado": estado}


# --- Revisión periódica ---


def _a_tiempo(dte, emision, ahora):
	"""Si todavía se puede transmitir con esa fecha. Un comprobante de liquidación admite además la del último día del mes pasado
	(ESP-014, «Fin de mes»). dte: tipo_dte y empresa."""
	return rd.dentro_de_tolerancia(emision, ahora) or (
		dte.tipo_dte == LIQUIDACION
		and emision.date() == cle.fecha_atrasada(ahora.date(), asuetos.del_emisor(dte.empresa))
	)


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
		if d.motivo_espera in (factura.FUERA_DE_TOLERANCIA, *NO_SE_ENVIA):
			continue
		emision = datetime.datetime.combine(dia_de_validacion(d), hora(d.hora_emision))
		if not _a_tiempo(d, emision, ahora):
			_esperar(
				d.name,
				d.empresa,
				rd.msg_fecha_02(emision, en_corto(d.documento_tipo)),
				factura.FUERA_DE_TOLERANCIA,
				destinatarios_con_quien_valido(d.name),
			)
			frappe.db.commit()
			continue
		encolar_emision(d.name)
