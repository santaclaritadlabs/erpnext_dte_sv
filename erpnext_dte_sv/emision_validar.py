"""Lo que pasa al validar el documento de origen (ESP-007): revisiones, armado del DTE desde ERPNext o desde la copia
tomada al validar, y su registro DTE, nuevo o el rechazado que se corrige."""

import copy
import hashlib
import uuid

import frappe
from frappe import _dict
from frappe.utils import cint, get_datetime, getdate

from erpnext_dte_sv import (
	agentes,
	ambiente_del_sitio,
	bitacora,
	cargos,
	compras,
	datos,
	lectura,
	notas,
	registro,
	relacionados,
	remision,
	retencion,
	turnos,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DESCARTADO, DT, PENDIENTE, RECHAZADO, encolar_emision, escribir
from erpnext_dte_sv.reglas import ambiente as ra
from erpnext_dte_sv.reglas import caja as rcj
from erpnext_dte_sv.reglas import calculo, cre, factura, fse, tipos, validacion
from erpnext_dte_sv.reglas import cargos as reglas_de_cargos
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	DONACION,
	NOTA_DEBITO,
	RETENCION,
	RETORNO,
	SIN_NUMERO_DE_CONTROL,
	tipos_del_punto_de_venta,
	titulo,
)

CODIGO_DE_MUESTRA = "00000000-0000-4000-8000-000000000000"
NUMERO_DE_MUESTRA = "DTE-{tipo}-M001P001-000000000000001"


def identificacion_de_muestra(tipo, ambiente, fecha, hora):
	numero = {} if tipo in SIN_NUMERO_DE_CONTROL else {"numeroControl": NUMERO_DE_MUESTRA.format(tipo=tipo)}
	return {
		"ambiente": ambiente,
		**numero,
		"codigoGeneracion": CODIGO_DE_MUESTRA,
		"fecEmi": str(fecha),
		"horEmi": hora,
	}


def armar(inv, identificacion, empresa, establecimiento, punto_de_venta):
	"""Los bytes del DTE. Lanza con DTE-JSON-01 si falta un dato o no pasa la validación local, y con DTE-NOTA-04 o
	DTE-RET-03 si la nota de crédito o el retorno pasa de lo que queda por acreditar."""
	leer = remision.datos if datos.es_entrega(inv) else lectura.datos
	d = leer(inv, identificacion, empresa, establecimiento, punto_de_venta)
	con_tope = inv.dte_tipo_dte in AJUSTES and inv.dte_tipo_dte != NOTA_DEBITO
	quedan, previas = notas.por_acreditar(inv) if con_tope else (None, None)
	de_retencion = datos.es_nota_de_retencion(inv)
	reglas = tipos.DE_AJUSTE[RETENCION] if de_retencion else tipos.REGLAS[inv.dte_tipo_dte]
	documento = reglas.armar({**d, "quedan": quedan, "previas": previas})
	resumen = documento["resumen"]
	cargos.revisar_propina(inv)
	_revisar_cargos(inv, documento, d["original"] if con_tope else None, previas)
	if descuento := calculo.descuento_sobre_el_total(d, resumen):
		# Antes que el formato: en una venta de caja tampoco cuadran los pagos, y ese error no dice qué corregir.
		total = _total_de_la_factura(inv, resumen)
		datos.error(rd.error_descuento_sobre_el_neto(rd.total(resumen), total, descuento))
	contenido = rd.compacto(documento)
	# Lo que se une a un DTE recuperado no se emite: al cliente creado de nuevo le puede faltar un dato que el DTE no compara.
	problemas = None if inv.get("dte_recuperado") else validacion.revisar(contenido, lectura.catalogos())
	if problemas:
		frappe.throw(validacion.mensaje(problemas), lectura.FaltaDato, title="Facturación electrónica (MH)")
	if de_retencion:
		datos.error(cre.error_fila(abs(compras.retenido(inv)), resumen["totalPagar"]))
	elif (
		inv.dte_tipo_dte != RETENCION
	):  # su total es lo retenido: _revisar_retencion lo compara con la compra
		datos.error(rd.error_cuadre(rd.total(resumen), _total_de_la_factura(inv, resumen)))
	if quedan:
		datos.error(reglas.error_tope(inv.return_against, documento["resumen"], quedan))
	return contenido


def _revisar_cargos(inv, documento, original, previas):
	"""DTE-CARGO-01 en una venta; DTE-CARGO-04 y 02 en una devolución. original y previas: los JSON que rebaja la devolución."""
	resumen = documento["resumen"]
	if original is None:
		datos.error(reglas_de_cargos.error_sin_ventas(resumen))
		datos.error(reglas_de_cargos.error_descuento_mayor(resumen))
		return
	devueltos = reglas_de_cargos.por_descripcion([documento])
	if not devueltos:
		return
	hasta = frappe.db.get_value(DT, lectura.original(inv).name, "invalidar_hasta")
	vencio = getdate(hasta) if hasta and get_datetime(hasta) < ahora_sv() else None
	datos.error(reglas_de_cargos.error_devolucion_sin_ventas(resumen, devueltos, vencio))
	datos.error(reglas_de_cargos.error_tope(devueltos, reglas_de_cargos.por_devolver(original, previas)))


def _total_de_la_factura(inv, resumen):
	"""El total de una devolución es negativo en ERPNext, que según su configuración devuelve o no la renta retenida."""
	return abs(lectura.total_sin_renta(inv)) - resumen.get("reteRenta", 0)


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
	"""La del día en que se valida, salvo en un comprobante de retención por un documento de un mes anterior."""
	return lectura.fecha_de_emision(inv) if inv.dte_tipo_dte == RETENCION else _dia_de_validacion(inv)


def _dia_de_validacion(inv):
	return rcj.fecha_del_dte(
		getdate(inv.posting_date),
		ahora_sv().date(),
		reemplazo_de_caja=bool(inv.get("dte_reemplaza_a") and turnos.es_de_caja(inv)),
	)


def antes_de_validar(inv):
	"""Revisiones de ESP-007 en la misma petición del submit, después de las de ESP-005."""
	datos.error(rd.error_fecha(_dia_de_validacion(inv), ahora_sv().date()))
	moneda = frappe.get_cached_value("Company", inv.company, "default_currency")
	datos.error(rd.error_moneda(inv.company, moneda))
	avisos = _preparar(inv)
	otro = segundo(inv)
	if otro:
		_revisar_segundo(otro)
		avisos += _preparar(otro)
	inv.flags.dte_segundo = otro
	for aviso in dict.fromkeys(avisos):
		datos.aviso(aviso)


def segundo(inv):
	"""El mismo documento visto como el origen de su segundo DTE, o None si solo da uno: una compra a un no inscrito con la
	retención del 13 %, o su devolución (ESP-012, «Dos DTE en un mismo documento»)."""
	tipo = datos.es_compra(inv) and factura.SEGUNDO.get(inv.dte_tipo_dte)
	if not tipo:
		return None
	if tipo == RETENCION:
		if not lectura.retencion_al_proveedor(inv):
			return None
	elif not datos.devuelve_retencion(inv) or _sin_nota(inv):
		return None
	otro = copy.copy(inv)
	otro.flags = _dict()
	otro.dte_tipo_dte = tipo
	return otro


def _sin_nota(devolucion):
	emision = datos.retencion_original(devolucion).fecha_emision
	return datos.sin_nota(devolucion, getdate(emision), lectura.codigo_del_comprobante(devolucion))


def _revisar_segundo(otro):
	"""Lo que ya se revisó del primero al guardar y al validar: que la empresa y el punto de venta emitan ese tipo y, en una
	devolución, el DTE que ajusta."""
	if otro.dte_tipo_dte in AJUSTES:
		notas.revisar_original(otro)
	titulo_del_punto = frappe.db.get_value("Punto de Venta DTE", otro.dte_punto_venta, "titulo")
	permitidos = tipos_del_punto_de_venta(
		datos.tipos(otro.company), datos.tipos_del_punto_de_venta(otro.dte_punto_venta)
	)
	datos.error(factura.error_tipo_del_punto_de_venta(titulo_del_punto, otro.dte_tipo_dte, permitidos))


def _preparar(inv):
	"""Revisa y arma el DTE del documento, y guarda la copia con que se firmará. Devuelve los avisos."""
	avisos = _revisar_operacion(inv)
	# La copia con que se firmará el DTE: después no se vuelve a leer la empresa, el cliente ni el artículo.
	inv.flags.dte_documento_validado = de_muestra(inv).decode()
	return avisos


def de_muestra(inv, fecha=None):
	"""El JSON del DTE que daría el documento. fecha: la del DTE, si no es la de hoy."""
	ambiente = frappe.db.get_value("Emisor DTE", inv.company, "codigo_ambiente")
	return armar(
		inv,
		identificacion_de_muestra(inv.dte_tipo_dte, ambiente, fecha or _fecha_del_dte(inv), "00:00:00"),
		inv.company,
		inv.dte_establecimiento,
		inv.dte_punto_venta,
	)


def lo_que_dira(inv):
	"""El contenido de cada DTE que daría el documento guardado, sin su identificación."""
	return [rd.sin_identificacion(de_muestra(d)) for d in (inv, segundo(inv)) if d]


def _palabras(inv):
	return rd.PAGO if datos.es_compra(inv) else rd.COBRO


def _revisar_operacion(inv):
	"""Lo que se revisa en una venta, una entrega o una compra: los pagos y el receptor. Una nota o un retorno los toma de su original, y
	una donación revisa los suyos en su formulario.
	Devuelve los avisos sobre el receptor."""
	if inv.dte_tipo_dte in (*AJUSTES, DONACION):
		return []
	if inv.dte_tipo_dte == RETENCION:
		return _revisar_retencion(inv)
	if datos.es_entrega(inv):  # no se cobra
		return remision.revisar(inv)
	_revisar_pagos(inv)
	return _revisar_compra(inv) if datos.es_compra(inv) else _revisar_cliente(inv)


def _revisar_pagos(inv):
	# Los pagos se revisan antes del formato: su mensaje dice qué corregir en la factura (DTE-FE-04 a 08).
	datos.error(rd.error_ajuste(datos.D(inv.get("base_write_off_amount")), _palabras(inv)))
	condicion = lectura.codigo_de_condicion(inv)
	dias = rd.dias_de_plazo(getdate(inv.posting_date), lectura.vencimiento(inv))
	datos.error(
		rd.error_pagos(
			condicion,
			lectura.por_liquidar(inv),
			lectura.saldo(inv),
			dias,
			_palabras(inv),
		)
	)


def _revisar_cliente(inv):
	# El receptor se revisa antes que el formato: su mensaje dice qué falta en el cliente (DTE-FE-01, DTE-FE-06, DTE-CCF-01).
	receptor, avisos = lectura.receptor(inv)
	retenido = sum(-datos.D(t.base_tax_amount) for t in inv.taxes if retencion.es_fila_de_retencion(t))
	datos.error(
		tipos.REGLAS[inv.dte_tipo_dte].error_cliente(
			{
				"total": lectura.total_factura(inv) + retenido,
				"receptor": receptor,
				"retiene": lectura.cliente_retiene(inv),
				"cliente": inv.customer_name,
				"nit_emisor": datos.nit(inv.company),
			}
		)
	)
	return avisos


def _revisar_compra(inv):
	"""DTE-FSE-01 a 03: una compra a un sujeto excluido."""
	datos.error(fse.error_iva(lectura.filas_de_iva(inv)))
	receptor, avisos = lectura.receptor(inv)
	datos.error(tipos.REGLAS[inv.dte_tipo_dte].error_proveedor(receptor, inv.supplier_name))
	sin_cuenta = not frappe.db.get_value("Emisor DTE", inv.company, "cuenta_renta_retenida")
	if sin_cuenta and lectura.renta(inv)["operacion"]:
		datos.fallar_con_copia(
			inv.company,
			fse.FSE_03,
			f"Falta la cuenta de renta retenida de {inv.company}",
			fse.SIN_CUENTA_DE_RENTA,
		)
	return avisos


def _revisar_retencion(inv):
	"""DTE-CRE-01, 02, 05 y 08: una compra a la que la empresa le retiene IVA. Un no inscrito no entrega un documento."""
	d = lectura.documento_del_proveedor(inv)
	con_documento = d["retencion"].codigo == cre.UNO
	if con_documento:
		datos.error(cre.error_documento(d))
	receptor, avisos = lectura.receptor(inv)
	datos.error(cre.error_proveedor(receptor, inv.supplier_name))
	datos.error(cre.error_fila(compras.retenido(inv), d["retencion"].monto))
	if con_documento:
		datos.error(
			cre.error_repetido(inv.supplier_name, d["numero"], registro.compra_con_el_mismo_documento(inv))
		)
	return avisos


def ajustes_de_impresion(punto_de_venta):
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
	anterior = frappe.db.get_value(inv.doctype, inv.amended_from, "dte")
	previo = anterior and _leer_previo(anterior)
	return (previo if previo and conserva_codigo(anterior, inv, ahora) else None), previo


def _leer_previo(nombre):
	return frappe.db.get_value(
		DT,
		nombre,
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


def conserva_codigo(nombre, inv, ahora):
	"""Si el documento corregido puede usar el código y el número de ese DTE rechazado."""
	previo = _leer_previo(nombre)
	if previo.estado != RECHAZADO:
		return False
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
	return resp.conserva_codigo(rechazado, correccion, ahora)


def reutilizar(nombre, inv, anterior, **fecha):
	"""El DTE rechazado pasa a la factura corregida, con su mismo código y número, y queda Pendiente. anterior: la factura que lo
	tenía; None si es el mismo documento."""
	agentes.pide_aprobacion()  # no crea un registro DTE: no lo ve la revisión de los documentos
	anteriores = frappe.db.get_value(DT, nombre, "facturas_anteriores") or ""
	escribir(
		nombre,
		estado=PENDIENTE,
		documento=inv.name,
		facturas_anteriores=(anteriores + "\n" + (anterior or "")).strip(),
		validado_por=frappe.session.user,
		situacion="Corrección pendiente de transmitir.",
		motivo_espera=None,
		documento_validado=_copia(inv),
		documento_original=_original(inv),
		correo_receptor=datos.correo_del_receptor(inv),
		mandante=inv.get("dte_mandante"),
		receptor=datos.nombre_de_contraparte(inv),
		**fecha,
	)


def al_validar(inv):
	"""on_submit: crea el DTE Pendiente (o reutiliza el rechazado en una corrección) y encola su emisión."""
	ambiente = frappe.db.get_value("Emisor DTE", inv.company, "ambiente")
	datos.error(ra.error_sin_elegir(inv.company, ambiente) or ambiente_del_sitio.impedimento(ambiente)[1])
	ahora = ahora_sv()
	if inv.flags.dte_correccion:
		nombre = _corregir_venta_de_caja(inv, inv.flags.dte_correccion, ahora)
	else:
		nombre = _nuevo_o_enmendado(inv, ahora)
	avisar_cambio_de_mes(inv, nombre)
	frappe.db.set_value(
		inv.doctype, inv.name, {"dte": nombre, "dte_codigo_generacion": nombre}, update_modified=False
	)
	registro.guardar_valor_ajustado(_original(inv) or nombre)
	if datos.es_venta(inv):
		for texto in relacionados.avisos(inv):  # queda en la factura también si se validó por la API
			inv.add_comment("Comment", texto)
	if otro := inv.flags.dte_segundo:
		crear(otro, ahora, espera_a=nombre)  # se emite cuando el primero tenga su sello
	if texto := lectura.aviso_de_otro_mes(inv):
		asunto = f"[{cre.CRE_04}] Comprobante de retención con la fecha de otro mes: {inv.name}"
		datos.avisar(datos.administradores(), asunto, texto, DT, nombre)
	frappe.db.after_commit.add(lambda: encolar_emision(nombre))


def _original(inv):
	"""El código del DTE que ajusta la nota o el retorno; None en una venta."""
	return lectura.original(inv).name if inv.dte_tipo_dte in AJUSTES else None


def _nuevo_o_enmendado(inv, ahora):
	reutilizable, previo = _rechazado_reutilizable(inv, ahora)
	if reutilizable:
		nombre = reutilizable.name
		reutilizar(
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
		reutilizar(correccion.dte, inv, original)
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
	return nombre


def avisar_cambio_de_mes(inv, nombre):
	"""DTE-CAJA-07: el DTE de una venta de caja corregida, o del reemplazo de una invalidada, quedó en otro mes que la
	venta. Solo una venta tiene «Corrige a»; una compra y una donación no."""
	if not inv.meta.has_field("dte_corrige_a") or not (inv.dte_corrige_a or inv.dte_reemplaza_a):
		return
	original = inv.name
	while anterior := frappe.db.get_value(inv.doctype, original, "dte_corrige_a"):
		original = anterior
	fecha = getdate(frappe.db.get_value(inv.doctype, original, "posting_date"))
	texto = rcj.msg_caja_07(original, fecha, getdate(frappe.db.get_value(DT, nombre, "fecha_emision")))
	if texto:
		datos.avisar(
			datos.administradores(), f"[DTE-CAJA-07] Venta {original} en otro mes", texto, DT, nombre
		)


def _copia(inv):
	copia = inv.flags.dte_documento_validado
	if not copia:
		frappe.throw(rd.SIN_COPIA_AL_VALIDAR, lectura.FaltaDato)
	return copia


def crear(inv, ahora, copia=None, espera_a=None, *, principal=True):
	"""Registro DTE nuevo, Pendiente, con un código de generación nuevo (RF-002). espera_a: el primer DTE del documento, si este
	es el segundo. principal: False si el documento sigue mostrando otro DTE, como la entrega que se corrige."""
	codigo = str(uuid.uuid4()).upper()
	copia = copia or _copia(inv)
	receptor = datos.nombre_de_contraparte(inv)
	emisor = frappe.db.get_value("Emisor DTE", inv.company, ["ambiente"], as_dict=True)
	frappe.flags.dte_conector = True
	try:
		frappe.get_doc(
			{
				"doctype": DT,
				"clase": registro.EVENTO_DE_RETORNO if inv.dte_tipo_dte == RETORNO else registro.DOCUMENTO,
				"codigo_generacion": codigo,
				"estado": PENDIENTE,
				"empresa": inv.company,
				"tipo_dte": inv.dte_tipo_dte,
				"ambiente": emisor.ambiente,
				"documento_tipo": inv.doctype,
				"documento": inv.name,
				"receptor": receptor,
				"mandante": inv.get("dte_mandante"),
				"documento_original": _original(inv),
				"espera_a": espera_a,
				"total_pagar": rd.total(rd.leer(copia)["resumen"]),
				"fecha_emision": _fecha_del_dte(inv),
				"hora_emision": ahora.strftime("%H:%M:%S"),
				"establecimiento": inv.dte_establecimiento,
				"punto_de_venta": inv.dte_punto_venta,
				"validado_por": frappe.session.user,
				"correo_receptor": datos.correo_del_receptor(inv),
				"envios": 0,
				"copia_externa": None,
				"situacion": "Pendiente de transmitir.",
				"titulo": titulo(inv.dte_tipo_dte, PENDIENTE, receptor),
				"documento_validado": copia,
				**ajustes_de_impresion(inv.dte_punto_venta),
			}
		).insert(ignore_permissions=True)
	finally:
		frappe.flags.dte_conector = False
	if principal and not espera_a:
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
