"""Invalidación de un DTE (ESP-009): reglas puras. Los datos llegan ya leídos; aquí no se consulta la base de datos.

Todas las horas son de El Salvador, sin zona.
"""

import calendar
import datetime

from erpnext_dte_sv.reglas import estados, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.contingencia import error_responsable
from erpnext_dte_sv.reglas.formatos import TIPO_DUI
from erpnext_dte_sv.reglas.representacion import codigos_mh, fecha_dmy

# Valores fijos. La sección «Formato del MH» del Emisor DTE los muestra desde aquí (RNF-097).
ESQUEMA = "invalidacion-schema-v3.json"
VERSION = 3
RUTA = "/fesv/anulardte"
ERROR, RESCINDIR, OTRO = 1, 2, 3  # CAT-024
CON_REEMPLAZO = (ERROR, OTRO)  # Anexo V, campo 48, regla 1
# Anexo V, campo 9, regla 7: actividades del emisor con dos años para transmitir la invalidación.
MEDICAMENTOS = ("21001", "21008", "46482", "46484", "46491", "47721")
# Tabla de plazos por tipo de DTE (ESP-009, «Tabla de plazos por tipo de documento»): motivos de CAT-024, meses desde
# la emisión para la fecha del evento (Anexo V, campo 9, regla 5) y meses desde el sello para transmitir (NCT 13.1,
# cuadro 6, filas 2 y 3). Solo los tipos con fila se invalidan; los demás llegan con sus pruebas en el MH.
REGLAS = {
	"01": {
		"motivos": (ERROR, RESCINDIR, OTRO),
		"meses_evento": 3,
		"meses_transmitir": 3,
		"meses_medicamentos": 24,
	},
}
TIPOS = tuple(REGLAS)
FIN_DEL_DIA = datetime.time(23, 59, 59)
PLAZO_CONTINGENCIA = datetime.timedelta(hours=24)  # NCT 9, cuadro 5: desde el fin de la contingencia
AVISO_SIN_RESPUESTA = datetime.timedelta(hours=1)
REENVIOS = 2  # reenvíos seguidos en el mismo trabajo cuando el MH no responde
REENVIAR_DESPUES = datetime.timedelta(minutes=2)  # un envío sin respuesta se repite en la revisión periódica
MAX_DESCRIPCION = 200
MAX_NOMBRE = 100
CODIGO_YA_EXISTE, CODIGO_YA_INVALIDADO, CODIGO_FUERA_DE_PLAZO = "004", "015", "018"

# Motivos de espera de una invalidación Pendiente, en el orden en que se resuelven.
ESPERA_MH = "Esperando que vuelva el MH"
ESPERA_SELLO_DTE = "Esperando el sello del DTE"
ESPERA_REEMPLAZO = "Esperando la factura de reemplazo"
ESPERA_SELLO_REEMPLAZO = "Esperando el sello del reemplazo"
ESPERA_CANCELAR = "Esperando que ERPNext deje cancelar la factura"
DESCARTAR = "descartar"

# Salidas de una respuesta del MH al evento. TOKEN: el MH no aceptó las credenciales; el evento no llegó.
PROCESADO, YA_LO_TENIA, YA_INVALIDADO, RECHAZADO, SIN_RESPUESTA, TOKEN = (
	estados.PROCESADO,
	"Ya lo tenía",
	"Ya invalidado",
	estados.RECHAZADO,
	resp.SIN_RESPUESTA,
	resp.TOKEN,
)


# --- Plazos (MF VII; ESP-009, «Cómo se calcula cada plazo») ---


def mas_meses(fecha, meses):
	"""El mismo día, `meses` después; si ese día no existe en el mes, el último día del mes (30/11 → 28/02)."""
	m = fecha.month - 1 + meses
	ano, mes = fecha.year + m // 12, m % 12 + 1
	return datetime.date(ano, mes, min(fecha.day, calendar.monthrange(ano, mes)[1]))


def plazos(tipo, fec_emi, sello, actividad):
	"""(fecha del evento hasta, transmitir hasta, invalidar hasta) de un DTE del tipo dado, según REGLAS: en la factura,
	tres meses desde la emisión para la fecha del evento; tres meses (dos años con actividad de medicamentos) desde el
	sello para transmitir, hasta las 23:59:59; e «Invalidar hasta», el más próximo de los dos."""
	r = REGLAS[tipo]
	evento_hasta = mas_meses(fec_emi, r["meses_evento"])
	meses = r["meses_medicamentos"] if actividad in MEDICAMENTOS else r["meses_transmitir"]
	transmitir = datetime.datetime.combine(mas_meses(sello.date(), meses), FIN_DEL_DIA)
	return evento_hasta, transmitir, min(datetime.datetime.combine(evento_hasta, FIN_DEL_DIA), transmitir)


def periodo(fecha):
	"""Mes en que se declara la invalidación (NCT 13.1.2): el de la fecha del evento."""
	meses = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
	return f"{meses[fecha.month - 1]} de {fecha.year}"


# --- Cuándo se puede invalidar ---


def por_que_no(c):
	"""Mensaje de la primera condición que falta (DTE-INV-01 o DTE-INV-03), o None. c: es_admin, puede_cancelar,
	tipo, estado, en_curso, invalidar_hasta (None si el DTE aún no tiene sello), ahora, devolucion, sitio_ok. El ensayo
	de cancelación va aparte, porque necesita la base de datos."""
	if not c["es_admin"]:
		return msg_inv_01("Para invalidar necesitas el rol Administrador DTE o System Manager.")
	if not c["puede_cancelar"]:
		return msg_inv_01(SIN_PERMISO_DE_CANCELAR)
	if c["tipo"] not in TIPOS:
		return msg_inv_01("Esta versión del conector solo invalida facturas (01).")
	if c["estado"] not in (estados.PROCESADO, estados.CONTINGENCIA):
		return msg_inv_01("Este DTE no tiene sello del MH: no se puede invalidar.")
	if c["en_curso"]:
		return msg_inv_01("Ya hay una invalidación en curso para este DTE.")
	if c["invalidar_hasta"] and c["ahora"] > c["invalidar_hasta"]:
		return msg_inv_03(c["invalidar_hasta"])
	if c["devolucion"]:
		return msg_inv_01(
			f"Esta factura tiene la devolución {c['devolucion']} validada; no se puede invalidar."
		)
	if not c["sitio_ok"]:
		return msg_inv_01("Este sitio no está autorizado para emitir: desde aquí no se invalida.")
	return None


SIN_PERMISO_DE_CANCELAR = "Para invalidar necesitas permiso de cancelar facturas (rol Accounts Manager). Pídeselo al System Manager."


def error_solicitud(motivo, descripcion, personas):
	"""Mensaje del primer dato que falta o está mal en el cuadro, o None. personas: [(rótulo, nombre, tipo, número)]."""
	if motivo not in (ERROR, RESCINDIR, OTRO):
		return "Elige el motivo de la invalidación."
	if not (descripcion or "").strip():
		return "Escribe la descripción: qué dato está mal o qué pasó. El MH la lee en el evento."
	if len(descripcion.strip()) > MAX_DESCRIPCION:
		return f"La descripción admite hasta {MAX_DESCRIPCION} caracteres."
	return next(filter(None, (error_persona(*p) for p in personas)), None)


def error_persona(rotulo, nombre, tipo, numero):
	"""Nombre, tipo y número de quien solicita o realiza el evento (Anexo III, campos 112 a 117)."""
	if not (nombre or "").strip() or not tipo:
		return f"{rotulo}: escribe el nombre y el tipo de documento."
	if len(nombre.strip()) > MAX_NOMBRE:
		return f"{rotulo}: el nombre admite hasta {MAX_NOMBRE} caracteres."
	error = error_responsable(tipo, numero)
	return f"{rotulo}: {error}" if error else None


def error_responsables(filas):
	"""Tabla «Responsables de invalidación» del Emisor DTE. filas: [(usuario, nombre, tipo, número)]."""
	usuarios = [f[0] for f in filas]
	repetido = next((u for u in usuarios if usuarios.count(u) > 1), None)
	if repetido:
		return f"El usuario {repetido} está dos veces en «Responsables de invalidación»."
	return next(filter(None, (error_persona(f"Responsable {u}", n, t, d) for u, n, t, d in filas)), None)


def solicitante_propuesto(receptor):
	"""(nombre, tipo, número) que el cuadro propone como quien solicita: el receptor del DTE si tiene documento (persona
	o empresa, para reemplazar por quien hizo el pedido); sin documento, vacío y DUI."""
	receptor = receptor or {}
	if receptor.get("numDocumento"):
		return receptor.get("nombre") or "", receptor.get("tipoDocumento"), receptor["numDocumento"]
	return "", TIPO_DUI, ""


# --- La factura de reemplazo ---


def error_reemplazo(motivo, reemplazo):
	if motivo in CON_REEMPLAZO and not reemplazo:
		return msg_inv_02(
			"Para invalidar por error, primero emite la factura correcta y elígela como reemplazo."
		)
	return None


def error_reemplazo_elegido(b):
	"""Por qué la factura elegida no puede ser el reemplazo (DTE-INV-02), o None. b: nombre, misma_empresa, docstatus,
	mismo_ambiente, estado (de su DTE), es_la_misma, reemplaza_a, invalidacion_propia, devolucion, mismo_tipo,
	corregible."""
	if b["estado"] in (None, estados.PENDIENTE, estados.DESCARTADO) and b["docstatus"] == 1:
		return msg_inv_02(f"La factura {b['nombre']} todavía no tiene DTE emitido. Espera a que se emita.")
	razones = (
		(not b["misma_empresa"], "es de otra empresa"),
		(b["docstatus"] != 1, "no está validada"),
		(b["es_la_misma"], "es la misma factura que se invalida"),
		(b["devolucion"], "es una devolución"),
		(not b["mismo_tipo"], "es de otro tipo de DTE"),
		(not b["mismo_ambiente"], "su DTE es de otro ambiente"),
		(b["reemplaza_a"], f"ya reemplaza a la factura {b['reemplaza_a']}"),
		(b["invalidacion_propia"], "tiene su propia invalidación"),
		(
			b["estado"] not in (estados.PROCESADO, estados.TRANSMITIENDO, estados.CONTINGENCIA)
			and not (b["estado"] == estados.RECHAZADO and b["corregible"]),
			"su DTE no se puede usar como reemplazo",
		),
	)
	for falla, razon in razones:
		if falla:
			return msg_inv_02(f"La factura {b['nombre']} no puede ser el reemplazo: {razon}.")
	return None


def espera_del_reemplazo(r):
	"""Qué hace la invalidación según la factura de reemplazo: None si su DTE tiene sello (sale), un motivo de espera o
	DESCARTAR. r: docstatus de la factura (None si se borró), estado de su DTE (None si aún no tiene), en_lote (lo
	rechazaron en un lote de contingencia), corregir_hasta y ahora."""
	estado = r["estado"]
	if estado is None:
		return ESPERA_REEMPLAZO if r["docstatus"] == 0 else DESCARTAR
	if estado == estados.PROCESADO:
		return None
	if estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA):
		return ESPERA_SELLO_REEMPLAZO
	if estado == estados.RECHAZADO and not r["en_lote"] and r["corregir_hasta"]:
		return ESPERA_SELLO_REEMPLAZO if r["ahora"] <= r["corregir_hasta"] else DESCARTAR
	return DESCARTAR


# --- El evento (esquema invalidacion-schema-v3.json) ---

EMISOR = (
	"nit",
	"nombre",
	"codEstableMH",
	"codEstable",
	"codPuntoVentaMH",
	"codPuntoVenta",
	"telefono",
	"correo",
)
RECEPTOR = ("tipoDocumento", "numDocumento", "nombre", "telefono", "correo")


def evento(codigo, momento, dte, sello, s):
	"""El JSON del evento, armado del documento firmado vigente del DTE (dte) y de la solicitud (s): tipo, descripcion,
	reemplazo (código de generación o None), realiza y solicita ((nombre, tipo, número))."""
	ident, emisor, receptor = dte["identificacion"], dte["emisor"], dte.get("receptor") or {}
	(nr, tr, dr), (ns, ts, ds) = s["realiza"], s["solicita"]
	return {
		"identificacion": {
			"version": VERSION,
			"ambiente": ident["ambiente"],
			"codigoGeneracion": codigo,
			"fecEmi": momento.strftime("%Y-%m-%d"),
			"horEmi": momento.strftime("%H:%M:%S"),
			"fusion": None,
		},
		# La FE no lleva los códigos del MH del establecimiento y del punto de venta: van en su número de control.
		"emisor": {k: emisor.get(k) for k in EMISOR}
		| dict(zip(("codEstableMH", "codPuntoVentaMH"), codigos_mh(ident["numeroControl"]), strict=True)),
		"documento": {
			"tipoDte": ident["tipoDte"],
			"codigoGeneracion": ident["codigoGeneracion"],
			"selloRecibido": sello,
			"numeroControl": ident["numeroControl"],
			"fecEmi": ident["fecEmi"],
			"codigoGeneracionR": s["reemplazo"] if s["tipo"] in CON_REEMPLAZO else None,
			**{k: receptor.get(k) for k in RECEPTOR},
		},
		"motivo": {
			"tipoAnulacion": s["tipo"],
			"motivoAnulacion": s["descripcion"],
			"nombreResponsable": nr,
			"tipDocResponsable": tr,
			"numDocResponsable": dr,
			"nombreSolicita": ns,
			"tipDocSolicita": ts,
			"numDocSolicita": ds,
		},
	}


def problemas(documento):
	"""[(ruta, problema)] contra el esquema, más la regla del reemplazo, que el esquema publicado no exige y el
	validador del MH sí (096, PMH-34)."""
	lista = validacion.contra_esquema(ESQUEMA, documento)
	if (
		documento["motivo"]["tipoAnulacion"] in CON_REEMPLAZO
		and not documento["documento"]["codigoGeneracionR"]
	):
		lista.append(("documento.codigoGeneracionR", "obligatorio con el motivo 1 o 3 (Anexo V, campo 48)"))
	return lista


def cuerpo(ambiente, envio, firmado):
	"""MT 4.5: idEnvio es un entero a discreción del emisor; el conector usa el número de envío del evento."""
	return {"ambiente": ambiente, "idEnvio": envio, "version": VERSION, "documento": firmado}


def archivo(firmado_json, firmado, sello):
	"""El Archivo DTE del evento (Anexo III, campo 121): el JSON firmado con firmaElectronica y selloRecibido."""
	return resp.archivo_dte(firmado_json, firmado, sello)


def jws(codigo, version):
	"""<código>.jws la primera versión firmada; <código>-2.jws la corrección, y así."""
	return f"{codigo}.jws" if version <= 1 else f"{codigo}-{version}.jws"


# --- Respuesta del MH ---


def clasificar(http, r, token_rechazado, hubo_sin_respuesta):
	"""Por estado y sello, como la recepción. Un 004 después de un envío sin respuesta = el MH lo registró en ese
	envío (PMH-11); un 015 = otro evento ya invalidó el DTE (PMH-11b)."""
	salida, r = resp.clasificar(http, r, token_rechazado)
	if salida != estados.RECHAZADO:
		return salida
	codigo = str(r.get("codigoMsg"))
	if codigo == CODIGO_YA_EXISTE and hubo_sin_respuesta:
		return YA_LO_TENIA
	if codigo == CODIGO_YA_INVALIDADO:
		return YA_INVALIDADO
	return RECHAZADO


# --- Cuando ERPNext no deja cancelar ---

# (parte del mensaje de ERPNext, qué hacer), en el orden de la tabla de ESP-009.
PASOS = (
	(
		"POS Closing Entry",
		"cancela el cierre de caja, cancela la factura y crea y valida de nuevo el cierre. El conector no toca el "
		"cierre: cambia los arqueos de la caja",
	),
	("Delivery Note", "cancela la nota de entrega (devuelve el inventario) y después la factura"),
	(
		"status is",
		"reabre o reanuda el pedido de venta, cancela la factura y vuelve a cerrar o poner en espera el pedido si "
		"corresponde",
	),
	("Payment Entry", "desenlaza o cancela el pago y después cancela la factura"),
	(
		"not authorized to add or update entries before",
		"el contador cancela la factura con el rol permitido para asientos congelados, o mueve la fecha de "
		"congelamiento de la empresa («Accounts Frozen Till Date»)",
	),
	(
		"closed Accounting Period",
		"el contador reabre el período contable o quita Sales Invoice de sus documentos cerrados",
	),
	(
		"Books have been closed",
		"el contador resuelve el cierre del ejercicio (Period Closing Voucher); con «Enable Immutable Ledger» "
		"activado en Accounts Settings, ERPNext sí cancela la factura",
	),
	(
		"Stock transactions before",
		"el contador o el encargado de inventario cancela la factura con el rol autorizado de Stock Settings, o "
		"mueve la fecha «Stock Frozen Upto»",
	),
)


def pasos(mensaje):
	"""Qué hacer para que ERPNext deje cancelar la factura, según su mensaje; None si el caso no está en la tabla."""
	return next((que for clave, que in PASOS if clave in mensaje), None)


def por_que_no_cancela(mensaje):
	"""El texto que la sección de la factura muestra en lugar del botón cuando el ensayo de cancelación falla."""
	que = pasos(mensaje)
	hacer = f"primero {que}" if que else "primero resuelve lo que dice ERPNext"
	return f"Para invalidar este DTE, {hacer}. ERPNext dice: «{mensaje}». Después vuelve aquí."


# --- Textos ---


def situacion(estado, motivo_espera=None, fecha=None):
	"""Lo que la factura y el registro del evento muestran en palabras (tabla «Estados» de ESP-009)."""
	if estado == estados.PENDIENTE and motivo_espera:
		return f"Invalidación en espera: {motivo_espera[0].lower()}{motivo_espera[1:]}. Saldrá sola."
	return {
		estados.PENDIENTE: "Invalidación a punto de enviarse al MH.",
		estados.TRANSMITIENDO: "Invalidación enviada al MH, esperando respuesta.",
		estados.PROCESADO: f"DTE invalidado el {fecha:%d/%m/%Y}." if fecha else "DTE invalidado.",
		estados.RECHAZADO: "El MH rechazó la invalidación; el DTE sigue válido.",
		estados.DESCARTADO: "Invalidación descartada; el DTE sigue válido.",
	}[estado]


SIN_SELLO = "El MH ya tenía la invalidación (004): la registró en un envío sin respuesta y su sello no se puede recuperar."


def pago_sin_asignar(factura, reemplazo, monto):
	"""Aviso cuando la factura invalidada tenía pagos: ERPNext los desenlaza al cancelarla y quedan como anticipo."""
	return (
		f"Al cancelar la factura {factura}, ERPNext desenlazó ${monto:,.2f} cobrados, que quedan como anticipo del "
		f"cliente. Una persona con permisos de contabilidad los asigna a la factura de reemplazo {reemplazo} con "
		"«Payment Reconciliation». El conector no mueve pagos."
	)


def correo(numero, fecha, reemplazo=None):
	"""Texto del correo al receptor. reemplazo: (número de control, fecha) de la factura que la reemplaza."""
	texto = (
		f"El Ministerio de Hacienda registró la invalidación del DTE {numero} del {fecha_dmy(fecha)}. Ese documento "
		"ya no tiene validez."
	)
	if reemplazo:
		texto += f" Lo reemplaza el DTE {reemplazo[0]}, que le enviamos el {fecha_dmy(reemplazo[1])}."
	return texto


def confirmacion(numero, factura):
	return (
		f"Se enviará al MH la invalidación del DTE {numero}. Con el sello del MH, este DTE pierde su validez y la "
		f"factura {factura} se cancela en ERPNext. Una invalidación sellada no se puede deshacer."
	)


def msg_inv_01(texto):
	return f"DTE-INV-01: {texto}"


def msg_inv_02(texto):
	return f"DTE-INV-02: {texto}"


def msg_inv_03(hasta):
	return f"DTE-INV-03: El plazo para invalidar este DTE venció el {hasta:%d/%m/%Y}."


def msg_inv_04(numero, motivo, hasta, *, medicamentos=False):
	if medicamentos:
		return (
			f"DTE-INV-04: El MH rechazó por plazo ({CODIGO_FUERA_DE_PLAZO}) la invalidación de una factura de "
			f"medicamentos con más de tres meses (DTE {numero}). La factura sigue vigente. Consulta al MH cómo "
			"invalidarla."
		)
	return (
		f"DTE-INV-04: El MH rechazó la invalidación del DTE {numero}: {motivo}. El DTE sigue válido. Corrígela y "
		f"envíala de nuevo, o descártala, antes del {hasta:%d/%m/%Y %H:%M}."
	)


def msg_inv_05(numero, hasta):
	return (
		f"DTE-INV-05: Faltan menos de 6 horas para el plazo de transmisión ({hasta:%d/%m/%Y %H:%M}) de la "
		f"invalidación del DTE {numero}, que todavía no sale o no tiene respuesta. Resuelve lo que la detiene."
	)


def msg_inv_06(numero, limite, *, vencido=False):
	if vencido:
		return (
			f"DTE-INV-06: Pasaron las 24 horas desde el fin de la contingencia ({limite:%d/%m/%Y %H:%M}) y la "
			f"invalidación del DTE {numero} no ha salido. El conector la envía igual en cuanto pueda."
		)
	return (
		f"DTE-INV-06: Faltan menos de 6 horas para las 24 horas desde el fin de la contingencia "
		f"({limite:%d/%m/%Y %H:%M}) y la invalidación del DTE {numero} no ha salido. Resuelve lo que la detiene."
	)


def msg_inv_07(factura, mensaje, *, despues_del_sello=False):
	que = pasos(mensaje)
	hacer = f" Para resolverlo, {que}." if que else ""
	if despues_del_sello:
		return (
			f"DTE-INV-07: El MH invalidó el DTE de {factura}, pero ERPNext no dejó cancelar la factura: «{mensaje}»."
			f"{hacer} Después cancela la factura a mano."
		)
	return (
		f"DTE-INV-07: La invalidación de {factura} no se envió: ERPNext ya no deja cancelar la factura: «{mensaje}»."
		f"{hacer} La invalidación saldrá sola."
	)


def msg_inv_08(numero):
	return (
		f"DTE-INV-08: El MH dice que el DTE {numero} ya estaba invalidado por un evento que el conector no envió. "
		"Averigua quién lo invalidó (por ejemplo, en el Sitio de Emisores del MH) y guarda ese evento fuera del "
		"conector: el conector no tiene sus archivos."
	)


def msg_inv_09(numero):
	return (
		f"DTE-INV-09: La invalidación del DTE {numero} se envió y el MH no ha respondido. El conector sigue "
		"intentando. No la pidas de nuevo."
	)


# Causas de DTE-INV-10.
RECHAZADO_EN_LOTE = "el MH rechazó el DTE en su lote de contingencia"
REEMPLAZO_BORRADO = "la factura de reemplazo se borró o se canceló sin sello"
VENCIO = "venció «Invalidar hasta» antes de poder enviarla"
REEMPLAZO_SIN_CORRECCION = "el DTE de la factura de reemplazo se rechazó y ya no se puede corregir"


def msg_inv_10(numero, causa):
	return (
		f"DTE-INV-10: Se descartó la invalidación del DTE {numero}: {causa}. La factura sigue vigente. Si hace "
		"falta, pide otra invalidación."
	)


def msg_inv_11(reemplazo, factura, hasta):
	return (
		f"DTE-INV-11: Valida la factura de reemplazo {reemplazo} antes del {hasta:%d/%m/%Y a las %H:%M:%S}, o la "
		f"factura {factura} no se podrá invalidar."
	)


def msg_json_01(lista):
	return "DTE-JSON-01: El Evento de Invalidación no pasa el esquema del MH: " + "; ".join(
		f"{r}: {p}" for r, p in lista[:5]
	)
