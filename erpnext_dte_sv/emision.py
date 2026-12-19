"""De la factura validada al DTE sellado (ESP-007): revisiones al validar, registro DTE, trabajo de emisión,
transmisión, consulta, corrección de un rechazo y cancelación."""

import datetime
import hashlib
import re
import time
import uuid

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import (
	__version__,
	bitacora,
	conexion,
	conservacion,
	contingencia,
	datos,
	lectura,
	transmision,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
from erpnext_dte_sv.registro import (
	CONECTOR,
	CONTINGENCIA,
	DESCARTADO,
	DT,
	PENDIENTE,
	RECHAZADO,
	TRANSMITIENDO,
	VIGENTE_ORIGINAL,
	destinatarios_con_quien_valido,
	escribir,
	hora,
)
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import factura, fe, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, plural
from erpnext_dte_sv.reglas.correlativo import numero_de_control
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible
from erpnext_dte_sv.transmision import consultar, transmitir

CODIGO_DE_MUESTRA = "00000000-0000-4000-8000-000000000000"
NUMERO_DE_MUESTRA = "DTE-01-M001P001-000000000000001"


# --- Al validar la factura ---


def identificacion_de_muestra(ambiente, fecha, hora):
	return {
		"ambiente": ambiente,
		"numeroControl": NUMERO_DE_MUESTRA,
		"codigoGeneracion": CODIGO_DE_MUESTRA,
		"fecEmi": str(fecha),
		"horEmi": hora,
	}


def armar(inv, identificacion, empresa, establecimiento, punto_de_venta):
	"""(documento, bytes, avisos). Lanza con DTE-JSON-01 si falta un dato o no pasa la validación local."""
	d, avisos = lectura.datos(inv, identificacion, empresa, establecimiento, punto_de_venta)
	documento = fe.armar(d)
	contenido = fe.compacto(documento)
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:
		frappe.throw(validacion.mensaje(problemas), lectura.FaltaDato, title="Facturación electrónica (MH)")
	datos.error(fe.error_cuadre(documento["resumen"]["totalPagar"], lectura.total_factura(inv)))
	return documento, contenido, avisos


def desde_copia(copia, ident):
	"""(documento, bytes) desde la copia tomada al validar la factura, con la identificación de la emisión."""
	if not copia:
		frappe.throw(fe.SIN_COPIA_AL_EMITIR, lectura.FaltaDato, title="Facturación electrónica (MH)")
	documento = fe.leer(copia)
	documento["identificacion"].update(ident)
	contenido = fe.compacto(documento)
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:
		frappe.throw(validacion.mensaje(problemas), lectura.FaltaDato, title="Facturación electrónica (MH)")
	return documento, contenido


def antes_de_validar(inv):
	"""Revisiones de ESP-007 en la misma petición del submit, después de las de ESP-005."""
	datos.error(fe.error_tipo(inv.dte_tipo_dte, plural(inv.dte_tipo_dte)), "Facturación electrónica (MH)")
	hoy = ahora_sv().date()
	datos.error(fe.error_fecha(getdate(inv.posting_date), hoy))
	moneda = frappe.get_cached_value("Company", inv.company, "default_currency")
	datos.error(fe.error_moneda(inv.company, moneda))
	# Los pagos se revisan antes del formato: su mensaje dice qué corregir en la factura (DTE-FE-04 a 08).
	condicion = lectura.codigo_de_condicion(inv)
	dias = fe.dias_de_plazo(getdate(inv.posting_date), lectura.vencimiento(inv))
	datos.error(
		fe.error_pagos(
			condicion,
			lectura.total_factura(inv),
			lectura.saldo(inv),
			dias,
			lectura.D(inv.get("base_write_off_amount")),
		)
	)
	# El receptor se revisa antes que el formato: su mensaje dice qué falta en el cliente (DTE-FE-01, DTE-FE-06).
	(receptor, _), agente = lectura.receptor(inv)
	retenido = sum(-lectura.D(t.base_tax_amount) for t in inv.taxes if _es_fila_de_retencion(t))
	datos.error(fe.error_receptor(lectura.total_factura(inv) + retenido, receptor, inv.customer_name))
	datos.error(fe.error_agente_sin_documento(agente, receptor, inv.customer_name))
	ambiente = frappe.db.get_value("Emisor DTE", inv.company, "codigo_ambiente")
	documento, contenido, avisos = armar(
		inv,
		identificacion_de_muestra(ambiente, getdate(inv.posting_date), "00:00:00"),
		inv.company,
		inv.dte_establecimiento,
		inv.dte_punto_venta,
	)
	# La copia con que se firmará el DTE: después no se vuelve a leer la empresa, el cliente ni el artículo.
	inv.flags.dte_documento_validado = contenido.decode()
	r = documento["resumen"]
	datos.error(fe.error_receptor(r["montoTotalOperacion"], documento["receptor"], inv.customer_name))
	for aviso in avisos:
		datos.aviso(aviso)


ROTULO_RETENCION = "Retención IVA 1 % (art. 162 CT)"


def _es_fila_de_retencion(t):
	return t.charge_type == "Actual" and t.description == ROTULO_RETENCION


def poner_retencion(inv):
	"""Fila de retención del 1 % (RF-031): la pone, cambia o quita el conector al guardar, con la misma regla pura
	del JSON, y ERPNext recalcula los totales con la fila ya puesta. No se toca en una factura ya registrada; sí en una
	que llega validada en un solo paso por la API (nueva con docstatus 1)."""
	if inv.docstatus != 0 and not (inv.docstatus == 1 and inv.is_new()):
		return
	if not inv.get("taxes"):
		# Factura creada por la API sin impuestos: carga la plantilla, como hace el formulario.
		inv.set_taxes()
		if inv.get("taxes"):
			inv.calculate_taxes_and_totals()
	monto = _retencion_calculada(inv)
	actuales = [t for t in inv.taxes if _es_fila_de_retencion(t)]
	if monto and actuales and len(actuales) == 1 and lectura.D(actuales[0].tax_amount) == -monto:
		return
	for t in actuales:
		inv.remove(t)
	if monto:
		cuenta = frappe.db.get_value("Emisor DTE", inv.company, "cuenta_iva_retenido")
		if not cuenta:
			frappe.throw(fe.SIN_CUENTA_DE_RETENCION, title="Facturación electrónica (MH)")
		inv.append(
			"taxes",
			{
				"charge_type": "Actual",
				"account_head": cuenta,
				"description": ROTULO_RETENCION,
				"tax_amount": -monto,
				"cost_center": inv.get("cost_center")
				or frappe.get_cached_value("Company", inv.company, "cost_center"),
			},
		)
	if monto or actuales:
		inv.calculate_taxes_and_totals()


def _retencion_calculada(inv):
	"""Monto de la retención del 1 % que le toca a la factura; cero si el cliente no es agente de retención."""
	if not (inv.customer and frappe.db.get_value("Customer", inv.customer, "dte_agente_retencion")):
		return fe.CERO
	filas = lectura.filas_de_iva(inv)
	if len(filas) != 1:
		return fe.CERO
	resumen = fe.calcular(
		lectura.lineas(inv, filas[0]),
		bool(filas[0].included_in_print_rate),
		lectura.D(inv.base_discount_amount),
		inv.apply_discount_on == "Grand Total",
		lectura.D(inv.additional_discount_percentage),
	)[1]
	return fe.retencion(resumen, True)


@frappe.whitelist()
def retencion_propuesta(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	if not datos.aplica(inv):
		return 0
	inv.run_method("set_missing_values")
	inv.calculate_taxes_and_totals()
	poner_retencion(inv)
	fila = next((t for t in inv.taxes if _es_fila_de_retencion(t)), None)
	return {
		"monto": float(-lectura.D(fila.tax_amount)) if fila else 0,
		"cuenta": fila.account_head if fila else None,
		"rotulo": ROTULO_RETENCION,
	}


def _ajustes(punto_de_venta):
	"""Tamaño y ajustes de impresión del punto de venta, que se copian al DTE."""
	campos = ("impresion_dte", "margen_carta", "ancho_ticket", "letra_ticket", "qr_ticket", "corte_ticket")
	pdv = (
		frappe.db.get_value("Punto de Venta DTE", punto_de_venta, campos, as_dict=True)
		if punto_de_venta
		else None
	)
	pdv = pdv or {}
	return {
		"tamano_rg": pdv.get("impresion_dte") or "Carta",
		"margen_carta": cint(pdv.get("margen_carta") or 10),
		"ancho_ticket": cint(pdv.get("ancho_ticket") or 72),
		"letra_ticket": cint(pdv.get("letra_ticket") or 100),
		"qr_ticket": cint(pdv.get("qr_ticket") or 35),
		"corte_ticket": cint(pdv.get("corte_ticket") or 10),
	}


def _rechazado_reutilizable(inv, ahora):
	"""El DTE rechazado de la factura anterior, si la corrección puede conservar su código y número."""
	if not inv.amended_from:
		return None, None
	previo = frappe.db.get_value(
		DT,
		{"documento_tipo": inv.doctype, "documento": inv.amended_from},
		[
			"name",
			"estado",
			"corregir_hasta",
			"tipo_dte",
			"establecimiento",
			"punto_de_venta",
			"fecha_emision",
			"descripcion_msg",
			"codigo_msg",
		],
		as_dict=True,
	)
	if not previo or previo.estado != RECHAZADO:
		return None, previo
	rechazado = {
		**previo,
		"ano": getdate(previo.fecha_emision).year,
		"corregir_hasta": previo.corregir_hasta and get_datetime(previo.corregir_hasta),
	}
	correccion = {
		"tipo_dte": inv.dte_tipo_dte,
		"establecimiento": inv.dte_establecimiento,
		"punto_de_venta": inv.dte_punto_venta,
		"ano": getdate(inv.posting_date).year,
	}
	return (previo if resp.conserva_codigo(rechazado, correccion, ahora) else None), previo


def al_validar(inv):
	"""on_submit: crea el DTE Pendiente (o reutiliza el rechazado en una corrección) y encola su emisión."""
	ahora = ahora_sv()
	reutilizable, previo = _rechazado_reutilizable(inv, ahora)
	if reutilizable:
		nombre = reutilizable.name
		anteriores = frappe.db.get_value(DT, nombre, "facturas_anteriores") or ""
		escribir(
			nombre,
			estado=PENDIENTE,
			documento=inv.name,
			facturas_anteriores=(anteriores + "\n" + inv.amended_from).strip(),
			fecha_emision=getdate(inv.posting_date),
			hora_emision=ahora.strftime("%H:%M:%S"),
			validado_por=frappe.session.user,
			situacion="Corrección pendiente de transmitir.",
			motivo_espera=None,
			documento_validado=_copia(inv),
			correo_receptor=inv.get("contact_email"),
			receptor=inv.customer_name,
		)
		bitacora.anotar(
			"Corrección", inv.company, nombre, detalle={"factura": inv.name, "anterior": inv.amended_from}
		)
	else:
		nombre = crear(inv, ahora)
		if previo and previo.estado == RECHAZADO:
			escribir(previo.name, dte_nuevo=nombre)
			datos.aviso(
				f"El plazo para corregir con el mismo código venció el {get_datetime(previo.corregir_hasta):%d/%m/%Y %H:%M}"
				"; se emite un DTE nuevo."
				if previo.corregir_hasta and get_datetime(previo.corregir_hasta) < ahora
				else "No se puede conservar el código del DTE rechazado; se emite un DTE nuevo."
			)
	frappe.db.set_value(
		inv.doctype, inv.name, {"dte": nombre, "dte_codigo_generacion": nombre}, update_modified=False
	)
	frappe.db.after_commit.add(lambda: encolar(nombre))


def _copia(inv):
	copia = inv.flags.dte_documento_validado
	if not copia:
		frappe.throw(fe.SIN_COPIA_AL_VALIDAR, lectura.FaltaDato)
	return copia


def crear(inv, ahora, documento=None, copia=None):
	"""Registro DTE nuevo, Pendiente, con un código de generación nuevo (RF-002)."""
	codigo = str(uuid.uuid4()).upper()
	copia = copia or _copia(inv)
	emisor = frappe.db.get_value("Emisor DTE", inv.company, ["ambiente"], as_dict=True)
	frappe.flags.dte_conector = True
	try:
		frappe.get_doc(
			{
				"doctype": DT,
				"codigo_generacion": codigo,
				"estado": PENDIENTE,
				"empresa": inv.company,
				"tipo_dte": inv.dte_tipo_dte,
				"ambiente": emisor.ambiente,
				"documento_tipo": inv.doctype,
				"documento": documento or inv.name,
				"receptor": inv.customer_name,
				"total_pagar": lectura.total_factura(inv),
				"fecha_emision": getdate(inv.posting_date),
				"hora_emision": ahora.strftime("%H:%M:%S"),
				"establecimiento": inv.dte_establecimiento,
				"punto_de_venta": inv.dte_punto_venta,
				"validado_por": frappe.session.user,
				"correo_receptor": inv.get("contact_email"),
				"envios": 0,
				"copia_externa": None,
				"situacion": "Pendiente de transmitir.",
				"titulo": f"FE · Pendiente · {inv.customer_name}",
				"documento_validado": copia,
				**_ajustes(inv.dte_punto_venta),
			}
		).insert(ignore_permissions=True)
	finally:
		frappe.flags.dte_conector = False
	frappe.db.set_value(
		inv.doctype,
		inv.name,
		{"dte_estado": PENDIENTE, "dte_situacion": "Pendiente de transmitir."},
		update_modified=False,
	)
	bitacora.anotar(
		"Generación",
		inv.company,
		codigo,
		detalle={
			"factura": [inv.doctype, inv.name],
			"copia_sha256": hashlib.sha256(copia.encode()).hexdigest(),
		},
	)
	return codigo


def encolar(nombre):
	frappe.enqueue(
		"erpnext_dte_sv.emision.emitir",
		queue="default",
		job_id=f"dte-emitir-{nombre}",
		deduplicate=True,
		timeout=resp.TIEMPO_DE_EMISION,
		nombre=nombre,
	)


# --- Cancelar ---


def antes_de_cancelar(inv):
	estado = inv.get("dte") and frappe.db.get_value(DT, inv.dte, "estado")
	error = factura.error_al_cancelar(estado)
	if error:
		frappe.throw(error)


def al_cancelar(inv):
	if not inv.get("dte"):
		return
	dte = frappe.db.get_value(DT, inv.dte, ["estado", "numero_control", "corregir_hasta"], as_dict=True)
	if dte.estado != PENDIENTE:
		return
	if dte.numero_control:
		situacion = (
			f"Rechazado por el MH. Se puede corregir hasta el {get_datetime(dte.corregir_hasta):%d/%m/%Y %H:%M}."
			if dte.corregir_hasta
			else "Rechazado por el MH."
		)
		escribir(inv.dte, estado=RECHAZADO, situacion=situacion, motivo_espera=None)
	else:
		escribir(
			inv.dte,
			estado=DESCARTADO,
			situacion="Descartado: la factura se canceló antes de transmitir.",
			motivo_espera=None,
		)
		bitacora.anotar(
			"Descarte", inv.company, inv.dte, detalle={"factura": inv.name, "motivo": "factura cancelada"}
		)


# --- Trabajo de emisión ---


def _codigo(texto):
	m = re.search(r"DTE-[A-Z]+-\d+", texto or "")
	return m.group(0) if m else "DTE-ERROR"


SITUACIONES = {
	"DTE-SITIO-01": "En espera: este sitio no está autorizado para emitir.",
	"DTE-MH-02": "En espera: el MH no respondió al pedir el permiso de transmisión (token).",
	"DTE-LLAVE-01": "En espera: la llave externa que protege las credenciales no está disponible.",
	"DTE-LLAVE-02": "En espera: falta aceptar el riesgo de guardar las credenciales sin protección adicional.",
	"DTE-LLAVE-03": "En espera: la llave externa que protege las credenciales no está disponible.",
}


def _situacion_de_espera(codigo):
	if codigo in SITUACIONES:
		return SITUACIONES[codigo]
	if codigo.startswith(("DTE-MH-", "DTE-CERT-", "DTE-EMISOR-")):
		return f"En espera: problema con las credenciales del MH ({codigo}). Ya se avisó a {conexion.texto_usuarios()}."
	return f"En espera: {codigo}."


def _esperar(nombre, empresa, texto, avisar_a=None):
	"""Queda Pendiente; avisa una vez por causa."""
	codigo = _codigo(texto)
	anterior = frappe.db.get_value(DT, nombre, "motivo_espera")
	if codigo in ("DTE-JSON-01", factura.FUERA_DE_TOLERANCIA):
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
		DT, nombre, ["estado", "empresa", "ambiente", "validado_por", "tipo_dte"], as_dict=True
	)
	if not dte or dte.estado != PENDIENTE:
		return
	usuario = dte.validado_por or CONECTOR
	# 1 y 2. Sitio autorizado y token: pedirlo puede confirmar la transacción, por eso va antes de tocar el DTE.
	# En contingencia no se pide el token (ESP-008): firmar no lo necesita.
	if not (dte.tipo_dte in rc.ADMITEN and contingencia.activa(dte.empresa, dte.ambiente)):
		error = _pedir_token(dte, nombre)
		if error:
			frappe.db.rollback()
			_esperar(nombre, dte.empresa, error)
			frappe.db.commit()
			return
	try:
		en_contingencia = _armar_firmar_y_guardar(nombre, usuario)
	except _Espera as e:
		frappe.db.rollback()
		_esperar(nombre, dte.empresa, e.texto, e.avisar_a)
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
	admite contingencia, la inicia con el primer intento como inicio (ESP-008) y devuelve None. Si no, el texto del error. Hace commit."""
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
				if dte.tipo_dte not in rc.ADMITEN:
					return str(e)
				contingencia.iniciar(
					dte.empresa, dte.ambiente, inicio, intento_fallido=("autenticación", str(e))
				)
				return None
			time.sleep(rc.PAUSA)
		except (frappe.ValidationError, LlaveNoDisponible) as e:
			return str(e)


class _Espera(Exception):
	def __init__(self, texto, avisar_a=None, anotar=None):
		super().__init__(texto)
		self.texto, self.avisar_a, self.anotar = texto, avisar_a, anotar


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
			"fecha_emision",
			"hora_emision",
			"corregir_hasta",
			"establecimiento",
			"punto_de_venta",
			"envios",
			"tipo_dte",
			"documento_validado",
		],
		as_dict=True,
		for_update=True,
	)
	if dte.estado != PENDIENTE:
		raise _Fin
	# Y la contingencia, con el mismo bloqueo que usa quien la termina: si terminó mientras esto esperaba, camino normal.
	cont = dte.tipo_dte in rc.ADMITEN and contingencia.activa(dte.empresa, dte.ambiente, bloquear=True)
	_revisar(nombre, dte, usuario)
	numero, documento, contenido = _armar(nombre, dte, cont)
	# 7. Firma.
	try:
		firmado = conexion.firmar(dte.empresa, contenido, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		raise _Espera(str(e), None, "Firma")
	# 8. Guardar y confirmar.
	jws = f"{nombre}.jws"
	envios = cint(dte.envios)
	if envios and dte.numero_control:  # corrección: el firmado rechazado se conserva con otro nombre
		conservacion.renombrar_anterior(nombre, jws, "rechazado")
	h = conservacion.guardar(nombre, jws, firmado.encode())
	resumen = documento["resumen"]
	comunes = dict(
		numero_control=numero,
		total_pagar=resumen["totalPagar"],
		receptor=documento["receptor"]["nombre"],
		version_conector=__version__,
		motivo_espera=None,
		titulo=f"FE · {numero} · {documento['receptor']['nombre']}"[:140],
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
	emision = datetime.datetime.combine(getdate(dte.fecha_emision), hora(dte.hora_emision))
	if not fe.dentro_de_tolerancia(emision, ahora_sv()):
		raise _Espera(fe.msg_fecha_02(emision), destinatarios_con_quien_valido(nombre))
	inv = frappe.get_doc(dte.documento_tipo, dte.documento)
	# 6 (primero la decisión): una corrección vencida no se transmite con el código y número viejos.
	if dte.numero_control and dte.corregir_hasta and get_datetime(dte.corregir_hasta) < ahora_sv():
		_corregida_vencida(nombre, inv, dte)
		raise _Fin


def _armar(nombre, dte, cont):
	"""Paso 5: (número de control, documento, contenido por firmar). Toma el número siguiente si el DTE no tiene."""
	codigo_amb = AMBIENTES[dte.ambiente]
	# 5. Armado y validación desde la copia tomada al validar la factura, con el número que corresponda.
	try:
		desde_copia(
			dte.documento_validado,
			identificacion_de_muestra(
				codigo_amb, str(getdate(dte.fecha_emision)), hora(dte.hora_emision).strftime("%H:%M:%S")
			),
		)
	except frappe.ValidationError as e:
		raise _Espera(str(e), destinatarios_con_quien_valido(nombre))
	numero = dte.numero_control
	if not numero:
		n = siguiente_numero(dte.empresa, dte.establecimiento, getdate(dte.fecha_emision))
		est = frappe.db.get_value("Establecimiento DTE", dte.establecimiento, "codigo_mh")
		pdv = frappe.db.get_value("Punto de Venta DTE", dte.punto_de_venta, "codigo_mh")
		numero = numero_de_control(dte.tipo_dte, est, pdv, n)
	ident = {
		"ambiente": codigo_amb,
		"numeroControl": numero,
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
		raise _Espera(str(e), destinatarios_con_quien_valido(nombre))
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
	frappe.db.after_commit.add(lambda: encolar(nuevo))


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
	encolar(nombre)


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
		filters={"estado": PENDIENTE},
		fields=["name", "empresa", "fecha_emision", "hora_emision", "motivo_espera"],
	):
		if d.motivo_espera == factura.FUERA_DE_TOLERANCIA:
			continue
		emision = datetime.datetime.combine(getdate(d.fecha_emision), hora(d.hora_emision))
		if not fe.dentro_de_tolerancia(emision, ahora):
			_esperar(d.name, d.empresa, fe.msg_fecha_02(emision), destinatarios_con_quien_valido(d.name))
			frappe.db.commit()
			continue
		encolar(d.name)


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
