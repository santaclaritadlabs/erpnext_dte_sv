"""Lo que pasa al validar el documento de origen (ESP-007): revisiones, armado del DTE desde ERPNext o desde la copia
tomada al validar, y su registro DTE, nuevo o el rechazado que se corrige."""

import hashlib
import uuid

import frappe
from frappe.utils import cint, get_datetime, getdate

from erpnext_dte_sv import bitacora, datos, lectura, retencion, turnos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DESCARTADO, DT, PENDIENTE, RECHAZADO, encolar_emision, escribir
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import fe, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import plural

CODIGO_DE_MUESTRA = "00000000-0000-4000-8000-000000000000"
NUMERO_DE_MUESTRA = "DTE-01-M001P001-000000000000001"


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
	contenido = rd.compacto(documento)
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:
		frappe.throw(validacion.mensaje(problemas), lectura.FaltaDato, title="Facturación electrónica (MH)")
	datos.error(rd.error_cuadre(documento["resumen"]["totalPagar"], lectura.total_factura(inv)))
	return documento, contenido, avisos


def desde_copia(copia, ident):
	"""(documento, bytes) desde la copia tomada al validar la factura, con la identificación de la emisión."""
	if not copia:
		datos.fallar(rd.SIN_COPIA_AL_EMITIR, rd.JSON_01, lectura.FaltaDato, "Facturación electrónica (MH)")
	documento = rd.leer(copia)
	documento["identificacion"].update(ident)
	contenido = rd.compacto(documento)
	problemas = validacion.revisar(contenido, lectura.catalogos())
	if problemas:
		datos.fallar(
			validacion.mensaje(problemas), rd.JSON_01, lectura.FaltaDato, "Facturación electrónica (MH)"
		)
	return documento, contenido


def _fecha_del_dte(inv):
	"""La de la factura. El reemplazo de una venta de caja lleva la fecha del turno de esa venta, que pudo abrir ayer, para
	entrar en su cierre; su DTE se genera hoy."""
	return (
		ahora_sv().date()
		if inv.get("dte_reemplaza_a") and turnos.es_de_caja(inv)
		else getdate(inv.posting_date)
	)


def antes_de_validar(inv):
	"""Revisiones de ESP-007 en la misma petición del submit, después de las de ESP-005."""
	datos.error(fe.error_tipo(inv.dte_tipo_dte, plural(inv.dte_tipo_dte)), "Facturación electrónica (MH)")
	fecha = _fecha_del_dte(inv)
	datos.error(rd.error_fecha(fecha, ahora_sv().date()))
	moneda = frappe.get_cached_value("Company", inv.company, "default_currency")
	datos.error(rd.error_moneda(inv.company, moneda))
	# Los pagos se revisan antes del formato: su mensaje dice qué corregir en la factura (DTE-FE-04 a 08).
	condicion = lectura.codigo_de_condicion(inv)
	dias = rd.dias_de_plazo(getdate(inv.posting_date), lectura.vencimiento(inv))
	datos.error(
		rd.error_pagos(
			condicion,
			lectura.total_factura(inv),
			lectura.saldo(inv),
			dias,
			lectura.D(inv.get("base_write_off_amount")),
		)
	)
	# El receptor se revisa antes que el formato: su mensaje dice qué falta en el cliente (DTE-FE-01, DTE-FE-06).
	(receptor, _), agente = lectura.receptor(inv)
	retenido = sum(-lectura.D(t.base_tax_amount) for t in inv.taxes if retencion.es_fila_de_retencion(t))
	datos.error(fe.error_receptor(lectura.total_factura(inv) + retenido, receptor, inv.customer_name))
	datos.error(fe.error_agente_sin_documento(agente, receptor, inv.customer_name))
	ambiente = frappe.db.get_value("Emisor DTE", inv.company, "codigo_ambiente")
	documento, contenido, avisos = armar(
		inv,
		identificacion_de_muestra(ambiente, fecha, "00:00:00"),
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
		"ano": _fecha_del_dte(inv).year,
	}
	return (previo if resp.conserva_codigo(rechazado, correccion, ahora) else None), previo


def _reutilizar(nombre, inv, anterior, **fecha):
	"""El DTE rechazado pasa a la factura corregida, con su mismo código y número, y queda Pendiente."""
	anteriores = frappe.db.get_value(DT, nombre, "facturas_anteriores") or ""
	escribir(
		nombre,
		estado=PENDIENTE,
		documento=inv.name,
		facturas_anteriores=(anteriores + "\n" + anterior).strip(),
		validado_por=frappe.session.user,
		situacion="Corrección pendiente de transmitir.",
		motivo_espera=None,
		documento_validado=_copia(inv),
		correo_receptor=inv.get("contact_email"),
		receptor=datos.nombre_de_contraparte(inv),
		**fecha,
	)


def al_validar(inv):
	"""on_submit: crea el DTE Pendiente (o reutiliza el rechazado en una corrección) y encola su emisión."""
	ahora = ahora_sv()
	if inv.flags.dte_correccion:
		nombre = _corregir_venta_de_caja(inv, inv.flags.dte_correccion, ahora)
	else:
		nombre = _nuevo_o_enmendado(inv, ahora)
	frappe.db.set_value(
		inv.doctype, inv.name, {"dte": nombre, "dte_codigo_generacion": nombre}, update_modified=False
	)
	frappe.db.after_commit.add(lambda: encolar_emision(nombre))


def _nuevo_o_enmendado(inv, ahora):
	reutilizable, previo = _rechazado_reutilizable(inv, ahora)
	if reutilizable:
		nombre = reutilizable.name
		_reutilizar(
			nombre,
			inv,
			inv.amended_from,
			fecha_emision=_fecha_del_dte(inv),
			hora_emision=ahora.strftime("%H:%M:%S"),
		)
		bitacora.anotar(
			"Corrección", inv.company, nombre, detalle={"factura": inv.name, "anterior": inv.amended_from}
		)
		return nombre
	nombre = crear(inv, ahora)
	if previo and previo.estado == RECHAZADO:
		escribir(previo.name, dte_nuevo=nombre)
		datos.aviso(
			f"El plazo para corregir con el mismo código venció el {get_datetime(previo.corregir_hasta):%d/%m/%Y %H:%M}"
			"; se emite un DTE nuevo."
			if previo.corregir_hasta and get_datetime(previo.corregir_hasta) < ahora
			else "No se puede conservar el código del DTE rechazado; se emite un DTE nuevo."
		)
	return nombre


def _corregir_venta_de_caja(inv, correccion, ahora):
	"""«Corregir venta de caja cerrada» (ESP-009): el DTE de la venta original pasa a la corregida con su código, número y
	fecha; si ya no se puede, queda Descartado y la corregida lleva uno nuevo. correccion: dte y conserva."""
	original, corregida_por = inv.dte_corrige_a, rcj.corregida_por(inv.name)
	if correccion.conserva:
		_reutilizar(correccion.dte, inv, original)
		espejo = ("dte", "dte_estado", "dte_numero_control", "dte_codigo_generacion")
		frappe.db.set_value(
			inv.doctype,
			original,
			{**dict.fromkeys(espejo), "dte_situacion": corregida_por},
			update_modified=False,
		)
		bitacora.anotar(
			"Documento de origen cambiado",
			inv.company,
			correccion.dte,
			detalle={"factura": inv.name, "anterior": original},
		)
		return correccion.dte
	nombre = crear(inv, ahora)
	escribir(correccion.dte, estado=DESCARTADO, situacion=corregida_por, motivo_espera=None, dte_nuevo=nombre)
	bitacora.anotar(
		"Descarte",
		inv.company,
		correccion.dte,
		detalle={"factura": original, "motivo": "venta de caja corregida", "corregida": inv.name},
	)
	avisar_cambio_de_mes(inv, nombre)
	return nombre


def avisar_cambio_de_mes(inv, nombre):
	"""DTE-CAJA-07: el DTE nuevo de una venta de caja corregida quedó en otro mes que la venta original."""
	original = inv.get("dte_corrige_a")
	if not original:
		return
	while anterior := frappe.db.get_value(inv.doctype, original, "dte_corrige_a"):
		original = anterior
	fecha = getdate(frappe.db.get_value(inv.doctype, original, "posting_date"))
	texto = rcj.msg_caja_07(original, fecha, getdate(inv.posting_date))
	if texto:
		datos.avisar(
			datos.administradores(), f"[DTE-CAJA-07] Venta {original} en otro mes", texto, DT, nombre
		)


def _copia(inv):
	copia = inv.flags.dte_documento_validado
	if not copia:
		frappe.throw(rd.SIN_COPIA_AL_VALIDAR, lectura.FaltaDato)
	return copia


def crear(inv, ahora, documento=None, copia=None):
	"""Registro DTE nuevo, Pendiente, con un código de generación nuevo (RF-002)."""
	codigo = str(uuid.uuid4()).upper()
	copia = copia or _copia(inv)
	receptor = datos.nombre_de_contraparte(inv)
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
				"receptor": receptor,
				"total_pagar": lectura.total_factura(inv),
				"fecha_emision": _fecha_del_dte(inv),
				"hora_emision": ahora.strftime("%H:%M:%S"),
				"establecimiento": inv.dte_establecimiento,
				"punto_de_venta": inv.dte_punto_venta,
				"validado_por": frappe.session.user,
				"correo_receptor": inv.get("contact_email"),
				"envios": 0,
				"copia_externa": None,
				"situacion": "Pendiente de transmitir.",
				"titulo": f"FE · Pendiente · {receptor}",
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
