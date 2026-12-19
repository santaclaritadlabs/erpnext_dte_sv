"""De la factura validada al DTE sellado (ESP-007): revisiones al validar, registro DTE, trabajo de emisión,
transmisión, consulta, corrección de un rechazo y cancelación."""

import datetime
import hashlib
import json
import re
import uuid

import frappe
import requests
from frappe.utils import cint, get_datetime, getdate, now_datetime

from erpnext_dte_sv import __version__, bitacora, conexion, conservacion, datos, lectura
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
from erpnext_dte_sv.reglas import autenticacion as auth
from erpnext_dte_sv.reglas import fe, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, plural
from erpnext_dte_sv.reglas.correlativo import numero_de_control
from erpnext_dte_sv.reglas.proteccion import LlaveNoDisponible

DT = "DTE"
RUTA_RECEPCION = "/fesv/recepciondte"
RUTA_CONSULTA = "/fesv/recepcion/consultadte/"
PENDIENTE, TRANSMITIENDO, PROCESADO, RECHAZADO, DESCARTADO = (
	"Pendiente", "Transmitiendo", "Procesado", "Rechazado", "Descartado")
ESPERA_POR_OMISION = 8
CAMPOS_FACTURA = {"estado": "dte_estado", "situacion": "dte_situacion", "numero_control": "dte_numero_control"}
CODIGO_DE_MUESTRA = "00000000-0000-4000-8000-000000000000"
NUMERO_DE_MUESTRA = "DTE-01-M001P001-000000000000001"


def ahora_sv():
	return bitacora.ahora_sv()


def escribir(nombre, **valores):
	"""Escribe el DTE (y los campos espejo de la factura) como conector."""
	frappe.flags.dte_conector = True
	try:
		frappe.db.set_value(DT, nombre, valores, update_modified=True)
	finally:
		frappe.flags.dte_conector = False
	espejo = {CAMPOS_FACTURA[k]: v for k, v in valores.items() if k in CAMPOS_FACTURA}
	if espejo:
		tipo, doc = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento"])
		frappe.db.set_value(tipo, doc, espejo, update_modified=False)


def sujeta(inv):
	from erpnext_dte_sv.eventos import _aplica

	return _aplica(inv)


# --- Al validar la factura ---


def identificacion_de_muestra(ambiente, fecha, hora):
	return {"ambiente": ambiente, "numeroControl": NUMERO_DE_MUESTRA, "codigoGeneracion": CODIGO_DE_MUESTRA,
		"fecEmi": str(fecha), "horEmi": hora}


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
		frappe.throw("DTE-JSON-01: El DTE no tiene la copia de los datos tomada al validar la factura. Cancela la factura "
			"y corrígela (amend) para que el conector tome una copia nueva.", lectura.FaltaDato, title="Facturación electrónica (MH)")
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
	datos.error(fe.error_pagos(condicion, lectura.total_factura(inv), lectura.saldo(inv), dias,
		lectura.D(inv.get("base_write_off_amount"))))
	# El receptor se revisa antes que el formato: su mensaje dice qué falta en el cliente (DTE-FE-01, DTE-FE-06).
	(receptor, _), agente = lectura.receptor(inv)
	retenido = sum(-lectura.D(t.base_tax_amount) for t in inv.taxes if _es_fila_de_retencion(t))
	datos.error(fe.error_receptor(lectura.total_factura(inv) + retenido, receptor, inv.customer_name))
	datos.error(fe.error_agente_sin_documento(agente, receptor, inv.customer_name))
	ambiente = frappe.db.get_value("Emisor DTE", inv.company, "codigo_ambiente")
	documento, contenido, avisos = armar(inv, identificacion_de_muestra(ambiente, getdate(inv.posting_date), "00:00:00"),
		inv.company, inv.dte_establecimiento, inv.dte_punto_venta)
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
	agente = inv.customer and frappe.db.get_value("Customer", inv.customer, "dte_agente_retencion")
	monto = fe.CERO
	if agente:
		filas = lectura.filas_de_iva(inv)
		if len(filas) == 1:
			resumen = fe.calcular(lectura.lineas(inv, filas[0]), bool(filas[0].included_in_print_rate),
				lectura.D(inv.base_discount_amount), inv.apply_discount_on == "Grand Total",
				lectura.D(inv.additional_discount_percentage))[1]
			monto = fe.retencion(resumen, True)
	actuales = [t for t in inv.taxes if _es_fila_de_retencion(t)]
	if monto and actuales and len(actuales) == 1 and lectura.D(actuales[0].tax_amount) == -monto:
		return
	for t in actuales:
		inv.remove(t)
	if monto:
		cuenta = frappe.db.get_value("Emisor DTE", inv.company, "cuenta_iva_retenido")
		if not cuenta:
			frappe.throw("DTE-JSON-01: El cliente es agente de retención de IVA y falta la «Cuenta de IVA retenido por "
				"clientes» del Emisor DTE. Pide al técnico que la configure.", title="Facturación electrónica (MH)")
		inv.append("taxes", {"charge_type": "Actual", "account_head": cuenta, "description": ROTULO_RETENCION,
			"tax_amount": -monto, "cost_center": inv.get("cost_center") or frappe.get_cached_value("Company",
				inv.company, "cost_center")})
	if monto or actuales:
		inv.calculate_taxes_and_totals()


@frappe.whitelist()
def retencion_propuesta(doc):
	"""Para el formulario y la pantalla de caja: la misma regla del servidor, sin guardar."""
	inv = frappe.get_doc(frappe.parse_json(doc))
	frappe.has_permission(inv.doctype, "write" if not inv.is_new() else "create", throw=True)
	if not sujeta(inv):
		return 0
	inv.run_method("set_missing_values")
	inv.calculate_taxes_and_totals()
	poner_retencion(inv)
	fila = next((t for t in inv.taxes if _es_fila_de_retencion(t)), None)
	return {"monto": float(-lectura.D(fila.tax_amount)) if fila else 0, "cuenta": fila.account_head if fila else None,
		"rotulo": ROTULO_RETENCION}


def _ajustes(punto_de_venta):
	"""Tamaño y ajustes de impresión del punto de venta, que se copian al DTE."""
	campos = ("impresion_dte", "margen_carta", "ancho_ticket", "letra_ticket", "qr_ticket", "corte_ticket")
	pdv = frappe.db.get_value("Punto de Venta DTE", punto_de_venta, campos, as_dict=True) if punto_de_venta else None
	pdv = pdv or {}
	return {"tamano_rg": pdv.get("impresion_dte") or "Carta", "margen_carta": cint(pdv.get("margen_carta") or 10),
		"ancho_ticket": cint(pdv.get("ancho_ticket") or 72), "letra_ticket": cint(pdv.get("letra_ticket") or 100),
		"qr_ticket": cint(pdv.get("qr_ticket") or 35), "corte_ticket": cint(pdv.get("corte_ticket") or 10)}


def _rechazado_reutilizable(inv, ahora):
	"""El DTE rechazado de la factura anterior, si la corrección puede conservar su código y número."""
	if not inv.amended_from:
		return None, None
	previo = frappe.db.get_value(DT, {"documento_tipo": inv.doctype, "documento": inv.amended_from},
		["name", "estado", "corregir_hasta", "tipo_dte", "establecimiento", "punto_de_venta", "fecha_emision",
			"descripcion_msg", "codigo_msg"], as_dict=True)
	if not previo or previo.estado != RECHAZADO:
		return None, previo
	mismos = (previo.tipo_dte, previo.establecimiento, previo.punto_de_venta) == (
		inv.dte_tipo_dte, inv.dte_establecimiento, inv.dte_punto_venta)
	vigente = previo.corregir_hasta and get_datetime(previo.corregir_hasta) >= ahora
	mismo_ano = getdate(previo.fecha_emision).year == getdate(inv.posting_date).year
	unico = resp.se_puede_reutilizar(previo.codigo_msg, previo.descripcion_msg)
	return (previo if mismos and vigente and mismo_ano and unico else None), previo


def al_validar(inv):
	"""on_submit: crea el DTE Pendiente (o reutiliza el rechazado en una corrección) y encola su emisión."""
	ahora = ahora_sv()
	reutilizable, previo = _rechazado_reutilizable(inv, ahora)
	if reutilizable:
		nombre = reutilizable.name
		anteriores = frappe.db.get_value(DT, nombre, "facturas_anteriores") or ""
		escribir(nombre, estado=PENDIENTE, documento=inv.name, facturas_anteriores=(anteriores + "\n" + inv.amended_from).strip(),
			fecha_emision=getdate(inv.posting_date), hora_emision=ahora.strftime("%H:%M:%S"), validado_por=frappe.session.user,
			situacion="Corrección pendiente de transmitir.", motivo_espera=None, documento_validado=_copia(inv),
			correo_receptor=inv.get("contact_email"), receptor=inv.customer_name)
		bitacora.anotar("Corrección", inv.company, nombre, detalle={"factura": inv.name, "anterior": inv.amended_from})
	else:
		nombre = crear(inv, ahora)
		if previo and previo.estado == RECHAZADO:
			escribir(previo.name, dte_nuevo=nombre)
			datos.aviso(f"El plazo para corregir con el mismo código venció el {get_datetime(previo.corregir_hasta):%d/%m/%Y %H:%M}"
				"; se emite un DTE nuevo." if previo.corregir_hasta and get_datetime(previo.corregir_hasta) < ahora else
				"No se puede conservar el código del DTE rechazado; se emite un DTE nuevo.")
	frappe.db.set_value(inv.doctype, inv.name, {"dte": nombre, "dte_codigo_generacion": nombre}, update_modified=False)
	frappe.db.after_commit.add(lambda: encolar(nombre))


def _copia(inv):
	copia = inv.flags.dte_documento_validado
	if not copia:
		frappe.throw("DTE-JSON-01: No se tomó la copia de los datos del DTE al validar la factura.", lectura.FaltaDato)
	return copia


def crear(inv, ahora, documento=None, copia=None):
	"""Registro DTE nuevo, Pendiente, con un código de generación nuevo (RF-002)."""
	codigo = str(uuid.uuid4()).upper()
	copia = copia or _copia(inv)
	emisor = frappe.db.get_value("Emisor DTE", inv.company, ["ambiente"], as_dict=True)
	frappe.flags.dte_conector = True
	try:
		frappe.get_doc({
			"doctype": DT, "codigo_generacion": codigo, "estado": PENDIENTE, "empresa": inv.company,
			"tipo_dte": inv.dte_tipo_dte, "ambiente": emisor.ambiente, "documento_tipo": inv.doctype,
			"documento": documento or inv.name, "receptor": inv.customer_name, "total_pagar": lectura.total_factura(inv),
			"fecha_emision": getdate(inv.posting_date), "hora_emision": ahora.strftime("%H:%M:%S"),
			"establecimiento": inv.dte_establecimiento, "punto_de_venta": inv.dte_punto_venta,
			"validado_por": frappe.session.user, "correo_receptor": inv.get("contact_email"), "envios": 0,
			"copia_externa": None, "situacion": "Pendiente de transmitir.",
			"titulo": f"FE · Pendiente · {inv.customer_name}", "documento_validado": copia, **_ajustes(inv.dte_punto_venta),
		}).insert(ignore_permissions=True)
	finally:
		frappe.flags.dte_conector = False
	frappe.db.set_value(inv.doctype, inv.name, {"dte_estado": PENDIENTE, "dte_situacion": "Pendiente de transmitir."},
		update_modified=False)
	bitacora.anotar("Generación", inv.company, codigo, detalle={"factura": [inv.doctype, inv.name],
		"copia_sha256": hashlib.sha256(copia.encode()).hexdigest()})
	return codigo


def encolar(nombre):
	frappe.enqueue("erpnext_dte_sv.emision.emitir", queue="default", job_id=f"dte-emitir-{nombre}", deduplicate=True,
		timeout=300, nombre=nombre)


# --- Cancelar ---


def antes_de_cancelar(inv):
	estado = inv.get("dte") and frappe.db.get_value(DT, inv.dte, "estado")
	if estado == TRANSMITIENDO:
		frappe.throw("DTE-ORIGEN-01: El DTE de esta factura se envió al MH y todavía no hay respuesta. Espera la respuesta o "
			"pide a un administrador DTE que lo consulte en el MH.")
	if estado == PROCESADO:
		frappe.throw("DTE-ORIGEN-02: Esta factura tiene un DTE con sello del MH. No se cancela: se invalida.")


def al_cancelar(inv):
	if not inv.get("dte"):
		return
	dte = frappe.db.get_value(DT, inv.dte, ["estado", "numero_control", "corregir_hasta"], as_dict=True)
	if dte.estado != PENDIENTE:
		return
	if dte.numero_control:
		situacion = (f"Rechazado por el MH. Se puede corregir hasta el {get_datetime(dte.corregir_hasta):%d/%m/%Y %H:%M}."
			if dte.corregir_hasta else "Rechazado por el MH.")
		escribir(inv.dte, estado=RECHAZADO, situacion=situacion, motivo_espera=None)
	else:
		escribir(inv.dte, estado=DESCARTADO, situacion="Descartado: la factura se canceló antes de transmitir.",
			motivo_espera=None)
		bitacora.anotar("Descarte", inv.company, inv.dte, detalle={"factura": inv.name, "motivo": "factura cancelada"})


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
		return f"En espera: problema con las credenciales del MH ({codigo}). Ya se avisó a {conexion._texto_usuarios()}."
	return f"En espera: {codigo}."


def _esperar(nombre, empresa, texto, avisar_a=None):
	"""Queda Pendiente; avisa una vez por causa."""
	codigo = _codigo(texto)
	anterior = frappe.db.get_value(DT, nombre, "motivo_espera")
	if codigo in ("DTE-JSON-01", "DTE-FECHA-02"):
		situacion = f"En espera: {frappe.utils.strip_html(texto)}"[:500]
	else:
		situacion = _situacion_de_espera(codigo)
	escribir(nombre, estado=PENDIENTE, situacion=situacion, motivo_espera=codigo)
	if avisar_a and anterior != codigo:
		asunto = f"[{codigo}] DTE {nombre}"
		datos.avisar(avisar_a, asunto, texto, DT, nombre)


def _destinatarios_con_quien_valido(nombre):
	usuario = frappe.db.get_value(DT, nombre, "validado_por")
	activos = set(datos.administradores_y_tecnicos())
	if usuario and frappe.db.get_value("User", usuario, "enabled") and usuario not in ("Administrator", "Guest"):
		activos.add(usuario)
	return sorted(activos)


def emitir(nombre):
	"""Pasos 1 a 11 del trabajo de emisión. Un solo trabajo por DTE a la vez (RNF-007)."""
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente", "validado_por"], as_dict=True)
	if not dte or dte.estado != PENDIENTE:
		return
	usuario = dte.validado_por or "Conector"
	# 1 y 2. Sitio autorizado y token: pedirlo puede confirmar la transacción, por eso va antes de tocar el DTE.
	try:
		conexion.obtener_token(dte.empresa, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible) as e:
		frappe.db.rollback()
		_esperar(nombre, dte.empresa, str(e))
		frappe.db.commit()
		return
	try:
		_armar_firmar_y_guardar(nombre, usuario)
	except _Espera as e:
		frappe.db.rollback()
		_esperar(nombre, dte.empresa, e.texto, e.avisar_a)
		if e.anotar:
			bitacora.anotar(e.anotar, dte.empresa, nombre, "Error", {"mensaje": frappe.utils.strip_html(e.texto)}, usuario)
		frappe.db.commit()
		return
	except _Fin:
		frappe.db.commit()
		return
	transmitir(nombre, usuario)


class _Espera(Exception):
	def __init__(self, texto, avisar_a=None, anotar=None):
		super().__init__(texto)
		self.texto, self.avisar_a, self.anotar = texto, avisar_a, anotar


class _Fin(Exception):
	pass


def _armar_firmar_y_guardar(nombre, usuario):
	# 3. Bloqueo del DTE.
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente", "documento_tipo", "documento", "numero_control",
		"fecha_emision", "hora_emision", "corregir_hasta", "establecimiento", "punto_de_venta", "envios", "tipo_dte",
		"documento_validado"],
		as_dict=True, for_update=True)
	if dte.estado != PENDIENTE:
		raise _Fin
	if _en_consolidacion(dte):
		escribir(nombre, estado=DESCARTADO, situacion="Descartado: la venta quedó en el cierre de caja.")
		bitacora.anotar("Descarte", dte.empresa, nombre, detalle={"motivo": "factura en un registro de consolidación"},
			usuario=usuario)
		raise _Fin
	# 4. Fecha.
	emision = datetime.datetime.combine(getdate(dte.fecha_emision), _hora(dte.hora_emision))
	if not fe.dentro_de_tolerancia(emision, ahora_sv()):
		raise _Espera(fe.msg_fecha_02(emision), _destinatarios_con_quien_valido(nombre))
	inv = frappe.get_doc(dte.documento_tipo, dte.documento)
	# 6 (primero la decisión): una corrección vencida no se transmite con el código y número viejos.
	if dte.numero_control and dte.corregir_hasta and get_datetime(dte.corregir_hasta) < ahora_sv():
		_corregida_vencida(nombre, inv, dte)
		raise _Fin
	codigo_amb = AMBIENTES[dte.ambiente]
	# 5. Armado y validación desde la copia tomada al validar la factura, con el número que corresponda.
	try:
		desde_copia(dte.documento_validado, identificacion_de_muestra(codigo_amb, str(getdate(dte.fecha_emision)),
			_hora(dte.hora_emision).strftime("%H:%M:%S")))
	except frappe.ValidationError as e:
		raise _Espera(str(e), _destinatarios_con_quien_valido(nombre))
	numero = dte.numero_control
	if not numero:
		n = siguiente_numero(dte.empresa, dte.establecimiento, getdate(dte.fecha_emision))
		est = frappe.db.get_value("Establecimiento DTE", dte.establecimiento, "codigo_mh")
		pdv = frappe.db.get_value("Punto de Venta DTE", dte.punto_de_venta, "codigo_mh")
		numero = numero_de_control(dte.tipo_dte, est, pdv, n)
	ident = {"ambiente": codigo_amb, "numeroControl": numero, "codigoGeneracion": nombre,
		"fecEmi": str(getdate(dte.fecha_emision)), "horEmi": _hora(dte.hora_emision).strftime("%H:%M:%S")}
	try:
		documento, contenido = desde_copia(dte.documento_validado, ident)
	except frappe.ValidationError as e:
		raise _Espera(str(e), _destinatarios_con_quien_valido(nombre))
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
	escribir(nombre, estado=TRANSMITIENDO, numero_control=numero, total_pagar=resumen["totalPagar"],
		receptor=documento["receptor"]["nombre"], envios=envios + 1, ultimo_envio=now_datetime(), version_conector=__version__,
		situacion="Enviado al MH, esperando su respuesta.", motivo_espera=None,
		titulo=f"FE · {numero} · {documento['receptor']['nombre']}"[:140])
	bitacora.anotar("Firma", dte.empresa, nombre, detalle={"numero_control": numero, "archivos": {jws: h}}, usuario=usuario)
	bitacora.anotar("Transmisión", dte.empresa, nombre, detalle={"envio": envios + 1}, usuario=usuario)
	frappe.db.commit()


def _hora(valor):
	if isinstance(valor, datetime.timedelta):
		return (datetime.datetime.min + valor).time()
	if isinstance(valor, datetime.time):
		return valor
	return datetime.datetime.strptime(str(valor).split(".")[0], "%H:%M:%S").time()


def _en_consolidacion(dte):
	"""Segunda revisión de la factura consolidada del cierre de caja (ESP-005), por si se creó sin is_consolidated."""
	if dte.documento_tipo != "Sales Invoice":
		return False
	return bool(frappe.db.exists("POS Invoice Merge Log", {"consolidated_invoice": dte.documento}))


def _corregida_vencida(nombre, inv, dte):
	"""El rechazo corregido llegó al trabajo después de «Corregir hasta»: vuelve a Rechazado y se emite uno nuevo."""
	escribir(nombre, estado=RECHAZADO, situacion="Rechazado por el MH. El plazo para corregirlo con el mismo código venció.",
		corregir_hasta=None)
	nuevo = crear(inv, ahora_sv(), copia=dte.documento_validado)
	escribir(nombre, dte_nuevo=nuevo)
	frappe.db.set_value(inv.doctype, inv.name, {"dte": nuevo, "dte_codigo_generacion": nuevo}, update_modified=False)
	frappe.db.after_commit.add(lambda: encolar(nuevo))


# --- Transmisión ---


def _sesion():
	sesion = requests.Session()
	sesion.mount("https://", conexion._TLS12())
	return sesion


def _post(url, cuerpo, token, espera):
	"""(código HTTP, JSON o None). (None, None) si no hubo respuesta."""
	try:
		r = _sesion().post(url, json=cuerpo, headers={"Authorization": token, "User-Agent": conexion.AGENTE,
			"Content-Type": "application/json"}, timeout=espera)
	except requests.RequestException:
		return None, None
	try:
		return r.status_code, r.json()
	except ValueError:
		return r.status_code, None


def _espera(empresa):
	return cint(frappe.db.get_value("Emisor DTE", empresa, "espera_mh")) or ESPERA_POR_OMISION


def transmitir(nombre, usuario="Conector"):
	"""Pasos 9 a 11. El DTE ya está en Transmitiendo y confirmado."""
	dte = frappe.db.get_value(DT, nombre, ["empresa", "ambiente", "tipo_dte", "envios"], as_dict=True)
	firmado = conservacion.leer(nombre, f"{nombre}.jws").decode()
	cuerpo = resp.cuerpo_recepcion(AMBIENTES[dte.ambiente], cint(dte.envios), dte.tipo_dte, firmado, nombre)
	url = auth.URLS[dte.ambiente] + RUTA_RECEPCION

	def llamada(token):
		http, cuerpo_r = _post(url, cuerpo, token, _espera(dte.empresa))
		codigo = str((cuerpo_r or {}).get("codigoMsg") or "") if isinstance(cuerpo_r, dict) else ""
		return http, codigo, cuerpo_r

	try:
		http, codigo, cuerpo_r = conexion.con_token(dte.empresa, llamada, dte.ambiente)
	except (frappe.ValidationError, LlaveNoDisponible):
		http, codigo, cuerpo_r = 401, "", None
	token_rechazado = auth.es_error_de_token(http, codigo)
	guardar_respuesta(nombre, http, cuerpo_r, token_rechazado, usuario)


def guardar_respuesta(nombre, http, cuerpo, token_rechazado=False, usuario="Conector", consulta=False):
	"""Paso 10: clasifica por estado y sello, guarda y avisa. Devuelve la salida."""
	salida, r = resp.clasificar(http, cuerpo, token_rechazado)
	dte = frappe.db.get_value(DT, nombre, ["empresa", "estado"], as_dict=True)
	if salida in (resp.SIN_RESPUESTA, resp.TOKEN):
		if consulta:
			return salida
		situacion = ("Sin confirmar: el MH no aceptó el token." if salida == resp.TOKEN else
			"Sin confirmar: el MH no respondió. Se puede consultar en el MH.")
		escribir(nombre, situacion=situacion)
		bitacora.anotar("Respuesta del MH", dte.empresa, nombre, "Error", {"http": http, "salida": salida}, usuario)
		texto = (f"DTE-TX-01: El DTE {nombre} se envió al MH y no hubo respuesta clara ({situacion}). Pulse «Consultar DTE en "
			"el MH» en el DTE para saber si lo recibió.")
		datos.avisar(datos.administradores_y_tecnicos(), f"[DTE-TX-01] DTE {nombre} sin confirmar", texto, DT, nombre)
		frappe.db.commit()
		return salida

	archivo = f"{nombre}-respuesta.json"
	if consulta or frappe.db.exists("File", {"attached_to_doctype": DT, "attached_to_name": nombre, "file_name": archivo}):
		conservacion.renombrar_anterior(nombre, archivo, "respuesta")
	contenido = json.dumps(r, ensure_ascii=False).encode()
	hashes = {archivo: conservacion.guardar(nombre, archivo, contenido)}
	procesado = resp.fecha_procesamiento(r.get("fhProcesamiento"))
	filas = resp.observaciones(r, validacion.etiqueta)
	_observaciones(nombre, filas)
	comunes = {"codigo_msg": r.get("codigoMsg"), "descripcion_msg": r.get("descripcionMsg"),
		"clasifica_msg": r.get("clasificaMsg"), "fecha_procesamiento": procesado}
	if salida == resp.PROCESADO:
		firmado = conservacion.leer(nombre, f"{nombre}.jws").decode()
		archivo_dte = json.dumps(resp.archivo_dte(json.loads(conservacion.contenido_firmado(firmado)), firmado,
			r["selloRecibido"]), ensure_ascii=False, separators=(",", ":")).encode()
		hashes[f"{nombre}.json"] = conservacion.guardar(nombre, f"{nombre}.json", archivo_dte)
		con_obs = " con observaciones" if filas and r.get("codigoMsg") == "002" else ""
		escribir(nombre, estado=PROCESADO, sello=r["selloRecibido"], corregir_hasta=None,
			situacion=f"Procesado: el MH lo selló{con_obs}.", **comunes)
		desfase = resp.reloj_desfasado(procesado, ahora_sv())
		if desfase:
			texto = resp.msg_hora_01(desfase)
			datos.avisar(datos.tecnicos(), "[DTE-HORA-01] Reloj del servidor desfasado", texto, "Emisor DTE", dte.empresa)
			datos.avisar(datos.administradores(), "[DTE-HORA-01] Reloj del servidor desfasado", texto, "Emisor DTE",
				dte.empresa)
	else:
		hasta = resp.corregir_hasta(procesado or ahora_sv())
		escribir(nombre, estado=RECHAZADO, corregir_hasta=hasta, situacion=resp.situacion_rechazo(filas[0] if filas else None,
			hasta), **comunes)
		motivo = "<br>".join(f"{t} — {c or ''} {e}" for t, c, e in filas)
		texto = (f"DTE-TX-02: El MH rechazó el DTE {nombre}. Motivo: {motivo}<br>Se puede corregir (cancelar, corregir y "
			f"validar) hasta el {hasta:%d/%m/%Y %H:%M}.")
		datos.avisar(_destinatarios_con_quien_valido(nombre), f"[DTE-TX-02] DTE {nombre} rechazado", texto, DT, nombre)
	bitacora.anotar("Consulta" if consulta else "Respuesta del MH", dte.empresa, nombre,
		"Correcto" if salida == resp.PROCESADO else "Error",
		{"estado": r.get("estado"), "codigoMsg": r.get("codigoMsg"), "descripcionMsg": r.get("descripcionMsg"),
			"sello": r.get("selloRecibido"), "archivos": hashes}, usuario)
	frappe.db.commit()
	if salida == resp.PROCESADO:
		despues_del_sello(nombre)
	return salida


def _observaciones(nombre, filas):
	frappe.flags.dte_conector = True
	try:
		doc = frappe.get_doc(DT, nombre)
		doc.set("observaciones", [{"texto": t[:1000], "campo": c, "explicacion": e} for t, c, e in filas])
		for fila in doc.observaciones:
			fila.db_insert()
		frappe.db.delete("DTE Observacion", {"parent": nombre, "name": ["not in", [f.name for f in doc.observaciones] or [""]]})
	finally:
		frappe.flags.dte_conector = False


def despues_del_sello(nombre):
	"""Paso 11: representación gráfica y entrega, y copia externa, en trabajos aparte."""
	try:
		frappe.enqueue("erpnext_dte_sv.entrega.generar_y_entregar", queue="default", job_id=f"dte-entrega-{nombre}",
			deduplicate=True, nombre=nombre)
	except Exception:
		frappe.log_error(f"DTE {nombre}: no se pudo encolar la entrega")  # la retoma entrega.reintentar_representaciones
	tipo, doc, usuario = frappe.db.get_value(DT, nombre, ["documento_tipo", "documento", "validado_por"])
	frappe.publish_realtime("dte_sellado", {"dte": nombre, "factura": doc, "doctype": tipo}, user=usuario)


# --- Botones ---


@frappe.whitelist(methods=["POST"])
def emitir_ahora(nombre):
	frappe.only_for(("System Manager", datos.ROL))
	if frappe.db.get_value(DT, nombre, "estado") != PENDIENTE:
		frappe.throw("Solo un DTE Pendiente se emite con este botón.")
	if frappe.db.get_value(DT, nombre, "motivo_espera") == "DTE-FECHA-02":
		frappe.throw("Este DTE salió de la tolerancia de fecha: cancela la factura y emítela de nuevo con la fecha de hoy.")
	encolar(nombre)


@frappe.whitelist(methods=["POST"])
def consultar_en_el_mh(nombre):
	"""RF-019: consulta por código de generación. Si el MH lo tiene, guarda el sello o el rechazo."""
	frappe.only_for(("System Manager", datos.ROL))
	dte = frappe.db.get_value(DT, nombre, ["estado", "empresa", "ambiente", "tipo_dte"], as_dict=True)
	if dte.estado != TRANSMITIENDO:
		frappe.throw("Solo se consulta un DTE en Transmitiendo.")
	nit = lectura.solo_digitos(frappe.db.get_value("Company", dte.empresa, "tax_id"))
	url = auth.URLS[dte.ambiente] + RUTA_CONSULTA

	def llamada(token):
		http, cuerpo = _post(url, {"nitEmisor": nit, "tdte": dte.tipo_dte, "codigoGeneracion": nombre}, token,
			_espera(dte.empresa))
		return http, str((cuerpo or {}).get("codigoMsg") or "") if isinstance(cuerpo, dict) else "", cuerpo

	http, codigo, cuerpo = conexion.con_token(dte.empresa, llamada, dte.ambiente)
	salida = guardar_respuesta(nombre, http, cuerpo, auth.es_error_de_token(http, codigo), frappe.session.user, consulta=True)
	if salida in (resp.SIN_RESPUESTA, resp.TOKEN):
		bitacora.anotar("Consulta", dte.empresa, nombre, "Error", {"http": http, "codigoMsg": codigo})
		frappe.db.commit()
		return {"estado": TRANSMITIENDO, "texto": "El MH no tiene este DTE o no respondió. Sigue en Transmitiendo: el "
			"reenvío llega con la parte de reintentos."}
	return {"estado": frappe.db.get_value(DT, nombre, "estado")}


# --- Revisión periódica ---


def revisar_pendientes():
	"""Cada 5 minutos: los Pendientes fuera de tolerancia pasan a DTE-FECHA-02; los demás se encolan."""
	ahora = ahora_sv()
	for d in frappe.get_all(DT, filters={"estado": PENDIENTE}, fields=["name", "empresa", "fecha_emision", "hora_emision",
		"motivo_espera"]):
		if d.motivo_espera == "DTE-FECHA-02":
			continue
		emision = datetime.datetime.combine(getdate(d.fecha_emision), _hora(d.hora_emision))
		if not fe.dentro_de_tolerancia(emision, ahora):
			_esperar(d.name, d.empresa, fe.msg_fecha_02(emision), _destinatarios_con_quien_valido(d.name))
			frappe.db.commit()
			continue
		encolar(d.name)


# --- Cierre de caja ---


def revisar_cierre_de_caja(doc, method=None):
	"""DTE-CAJA-05: al validar el cierre, ninguna venta con el DTE rechazado o fuera de fecha; aviso si alguna espera."""
	if not datos.emisor_activo(doc.company):
		return
	ventas = [("POS Invoice", r.pos_invoice) for r in doc.get("pos_invoices") or [] if r.get("pos_invoice")]
	ventas += [("Sales Invoice", r.sales_invoice) for r in doc.get("sales_invoices") or [] if r.get("sales_invoice")]
	bloquean, esperan = [], []
	for tipo, factura in ventas:
		dte = frappe.db.get_value(DT, {"documento_tipo": tipo, "documento": factura},
			["estado", "motivo_espera", "descripcion_msg"], as_dict=True, order_by="creation desc")
		if not dte:
			continue
		enlace = f'<a href="/app/{frappe.scrub(tipo).replace("_", "-")}/{factura}">{factura}</a>'
		if dte.estado == RECHAZADO:
			bloquean.append(f"{enlace} (Rechazado: {frappe.utils.escape_html(dte.descripcion_msg or 'ver el DTE')})")
		elif dte.estado == PENDIENTE and dte.motivo_espera == "DTE-FECHA-02":
			bloquean.append(f"{enlace} (Pendiente, fuera de fecha)")
		elif dte.estado in (PENDIENTE, TRANSMITIENDO):
			esperan.append(enlace)
	if bloquean:
		frappe.throw("DTE-CAJA-05: No se puede cerrar la caja: estas ventas tienen el DTE rechazado o sin emitir: "
			f"{', '.join(bloquean)}. Corrige cada una (cancelar y corregir) o, si está fuera de fecha, cancélala y vuelve a "
			"registrarla. Después cierra la caja.", title="Cierre de caja")
	if esperan:
		datos.aviso(f"Estas ventas todavía esperan la respuesta del MH: {', '.join(esperan)}. Se resolverán solas; si "
			"alguna termina rechazada, habrá que cancelar el cierre para corregirla.")
