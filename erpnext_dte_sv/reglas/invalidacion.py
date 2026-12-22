"""Invalidación de un DTE (ESP-009): reglas puras. Los datos llegan ya leídos; aquí no se consulta la base de datos.

Todas las horas son de El Salvador, sin zona.
"""

import datetime

from erpnext_dte_sv.reglas import estados, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.configuracion import (
	COMPRAS,
	CREDITO_FISCAL,
	EXPORTACION,
	FACTURA,
	NOMBRES,
	NOTA_CREDITO,
	NOTA_DEBITO,
	NOTAS,
	RETENCION,
	RETORNO,
	SIGLAS,
	SUJETO_EXCLUIDO,
	plural,
)
from erpnext_dte_sv.reglas.contingencia import error_responsable
from erpnext_dte_sv.reglas.documento import receptor_con_documento, receptor_de
from erpnext_dte_sv.reglas.documento import tipo as tipo_de
from erpnext_dte_sv.reglas.formatos import TIPO_DUI
from erpnext_dte_sv.reglas.plazos import DIAS_HABILES, EN_DIAS_HABILES, FIN_DEL_DIA, MEDICAMENTOS, mas_meses
from erpnext_dte_sv.reglas.representacion import codigos_mh, fecha_dmy

# Valores fijos. La sección «Formato del MH» del Emisor DTE los muestra desde aquí (RNF-097).
ESQUEMA = "invalidacion-schema-v3.json"
VERSION = 3
RUTA = "/fesv/anulardte"
ERROR, RESCINDIR, OTRO = 1, 2, 3  # CAT-024
# Tabla de plazos por tipo de DTE (ESP-009, «Tabla de plazos por tipo de documento»): motivos de CAT-024, meses desde
# la emisión para la fecha del evento (Anexo V, campo 9, regla 5) y meses desde el sello para transmitir (NCT 13.1,
# cuadro 6, filas 2 y 3); con_reemplazo, los motivos que piden antes el DTE que lo reemplaza (Anexo V, campo 48,
# regla 1). Solo los tipos con fila se invalidan; los demás llegan con sus pruebas en el MH.
DE_LA_FACTURA = {
	"motivos": (ERROR, RESCINDIR, OTRO),
	"con_reemplazo": (ERROR, OTRO),
	"meses_evento": 3,
	"meses_transmitir": 3,
	"meses_medicamentos": 24,
}
REGLAS = {
	FACTURA: DE_LA_FACTURA,
	EXPORTACION: DE_LA_FACTURA,
	# En días hábiles (reglas/plazos.py). El motivo 3 no se ofrece: un cambio en lo económico se ajusta con una nota.
	CREDITO_FISCAL: {"motivos": (ERROR, RESCINDIR), "con_reemplazo": (ERROR,)},
	# Sin reemplazo: primero se invalida la nota equivocada y después se emite la nueva (MF VII; NCT 13.1.1).
	NOTA_CREDITO: {"motivos": (ERROR, RESCINDIR), "con_reemplazo": ()},
	NOTA_DEBITO: {"motivos": (ERROR, RESCINDIR), "con_reemplazo": (ERROR,)},
	# Solo para errores. Una devolución se ajusta con una nota (CT art. 162, inciso 11).
	RETENCION: {"motivos": (ERROR, RESCINDIR), "con_reemplazo": (ERROR,)},
	# Como la factura, sin los dos años de los medicamentos (MF X).
	SUJETO_EXCLUIDO: {
		"motivos": (ERROR, RESCINDIR, OTRO),
		"con_reemplazo": (ERROR, OTRO),
		"meses_evento": 3,
		"meses_transmitir": 3,
	},
	# Solo por errores en su contenido (NCT 13.1, cuadro 6, fila 4) y sin reemplazo (MF VII).
	RETORNO: {"motivos": (ERROR,), "con_reemplazo": ()},
}
TIPOS = tuple(REGLAS)
# Lo que el cuadro explica junto a los motivos de cada tipo.
AYUDA_DE_LA_FACTURA = (
	"1: un dato del DTE está mal (cliente, producto, fecha, precio); antes debes emitir la factura correcta. 2: el "
	"negocio se deshizo por completo, por ejemplo se canceló la venta antes de entregar; no hay factura que la reemplace. "
	"3: se renegoció la venta (otro precio, otra cantidad u otro producto); antes debes emitir la factura nueva con lo "
	"renegociado. Si el cliente devolvió lo que compró o se le reembolsó por un defecto, no se invalida: corresponde un "
	"Evento de Retorno."
)
AYUDA_DE_MOTIVOS = {
	FACTURA: AYUDA_DE_LA_FACTURA,
	EXPORTACION: AYUDA_DE_LA_FACTURA,
	SUJETO_EXCLUIDO: "1: un dato del DTE está mal (proveedor, producto, fecha, precio); antes debes emitir la factura de sujeto "
	"excluido correcta. 2: el negocio se deshizo por completo, por ejemplo se canceló la compra antes de recibirla; no hay "
	"factura que la reemplace. 3: se renegoció la compra (otro precio, otra cantidad u otro producto); antes debes emitir la "
	"factura nueva con lo renegociado. Si devolviste lo que compraste o el proveedor te rebajó el precio, no se invalida: "
	"corresponde un Evento de Retorno.",
	CREDITO_FISCAL: "1: un dato del DTE está mal, por ejemplo el cliente o una descripción; antes debes emitir el crédito "
	"fiscal correcto. 2: el negocio se deshizo por completo, por ejemplo se canceló la venta antes de entregar; no hay "
	"factura que la reemplace. Si cambió la cantidad, el precio o los bienes de la venta, no se invalida: usa Nota de "
	"crédito o Nota de débito.",
	NOTA_CREDITO: "1: un dato de la nota está mal, por ejemplo una cantidad o una descripción; invalídala primero y después "
	"emite la nota correcta desde el documento original. 2: la devolución o la rebaja no se hizo; no hay nota que la reemplace.",
	NOTA_DEBITO: "1: un dato de la nota está mal, por ejemplo el monto del cargo o una descripción; antes debes emitir la nota "
	"de débito correcta. 2: el cargo no correspondía; no hay nota que la reemplace.",
	RETENCION: "1: un dato del comprobante está mal, por ejemplo el proveedor, el número de su documento o el monto; antes debes "
	"emitir el comprobante de retención correcto. 2: la compra se deshizo por completo o no había que retener; no hay "
	"comprobante que lo reemplace. Si devolviste la compra, toda o en parte, no se invalida: usa Nota de "
	"crédito.",
	RETORNO: "1: un dato del retorno está mal, por ejemplo una cantidad o el producto, o la devolución no se hizo; invalídalo y, "
	"si hace falta, emite el retorno correcto desde la factura.",
}
PLAZO_CONTINGENCIA = datetime.timedelta(hours=24)  # NCT 9, cuadro 5: desde el fin de la contingencia
AVISO_SIN_RESPUESTA = datetime.timedelta(hours=1)
REENVIOS = 2  # reenvíos seguidos en el mismo trabajo cuando el MH no responde
REENVIAR_DESPUES = datetime.timedelta(minutes=2)  # un envío sin respuesta se repite en la revisión periódica
RETOMAR_DESPUES = datetime.timedelta(
	minutes=10
)  # una cancelación interrumpida se retoma en la revisión periódica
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
# Qué hace el trabajo de envío con el evento (que_hacer).
ESPERAR, ENVIAR, REENVIAR = "esperar", "enviar", "reenviar"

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


def momento_del_evento(tipo, emision, ahora):
	"""Fecha y hora del evento. En los tipos con plazo en días hábiles la fecha es la de emisión del DTE (MF VII; el MH
	rechaza otra con 027): el mismo día, la hora de la solicitud, y después, la de emisión. En la factura, ahora."""
	return emision if tipo in EN_DIAS_HABILES and ahora.date() != emision.date() else ahora


def plazos(tipo, fec_emi, sello, actividad):
	"""(fecha del evento hasta, transmitir hasta, invalidar hasta) de un DTE del tipo dado, según REGLAS: en la factura,
	tres meses desde la emisión para la fecha del evento; tres meses (dos años con actividad de medicamentos) desde el
	sello para transmitir, hasta las 23:59:59; e «Invalidar hasta», el más próximo de los dos. Con medicamentos, «Invalidar hasta» es el plazo de
	transmisión: el conector deja pedirla y firma la fecha real; si el MH responde 018, sale DTE-INV-04 (ESP-009,
	«Facturas de medicamentos»)."""
	r = REGLAS[tipo]
	evento_hasta = mas_meses(fec_emi, r["meses_evento"])
	medicamentos = "meses_medicamentos" in r and actividad in MEDICAMENTOS
	meses = r["meses_medicamentos"] if medicamentos else r["meses_transmitir"]
	transmitir = datetime.datetime.combine(mas_meses(sello.date(), meses), FIN_DEL_DIA)
	invalidar = (
		transmitir if medicamentos else min(datetime.datetime.combine(evento_hasta, FIN_DEL_DIA), transmitir)
	)
	return evento_hasta, transmitir, invalidar


# --- Cuándo se puede invalidar ---


def por_que_no(c):
	"""Mensaje de la primera condición que falta (DTE-INV-01 o DTE-INV-03), o None. c: es_admin, puede_cancelar, tipo,
	estado, en_curso, otro_vencido (lo que pide error_otro_vencido, o None), primero_invalidado (si es el segundo DTE del documento y el primero ya se
	invalidó), invalidar_hasta (None si el DTE aún no tiene sello), ajuste ((los tipos de nota con que todavía
	se ajusta, hasta cuándo) o None), ahora, devolucion, sitio_ok. El ensayo de cancelación va aparte, porque necesita la base de
	datos."""
	if not c["es_admin"]:
		return msg_inv_01("Para invalidar necesitas el rol Administrador DTE o System Manager.")
	if not c["puede_cancelar"]:
		return msg_inv_01(SIN_PERMISO_DE_CANCELAR)
	if c["tipo"] not in TIPOS:
		return msg_inv_01(f"Esta versión del conector todavía no invalida {plural(c['tipo'])}.")
	if c["estado"] == estados.INVALIDADO:
		return msg_inv_01("Este DTE ya está invalidado.")
	if c["estado"] not in (estados.PROCESADO, estados.CONTINGENCIA):
		return msg_inv_01("Este DTE no tiene sello del MH: no se puede invalidar.")
	if c["en_curso"]:
		return msg_inv_01(EN_CURSO)
	if vencido := _fuera_de_plazo(c):
		return vencido
	if c["devolucion"]:
		return msg_inv_01(
			f"Este {'crédito fiscal' if c['tipo'] == CREDITO_FISCAL else 'comprobante de retención'} tiene la nota "
			f"{c['devolucion']}: primero invalida esa nota, o cancélala si no tiene sello del MH."
			if c["tipo"] in (CREDITO_FISCAL, RETENCION)
			else f"Esta factura tiene la devolución {c['devolucion']}: primero invalida su Evento de Retorno, o cancélala si no "
			"tiene sello del MH."
		)
	if not c["sitio_ok"]:
		return msg_inv_01("Este sitio no está autorizado para emitir: desde aquí no se invalida.")
	return None


def error_otro_vencido(tipo, referencia, hasta):
	"""Un documento con dos DTE vigentes solo se cancela si se invalidan los dos: vencido el plazo de uno, no se ofrece para
	ninguno. tipo, referencia y hasta: los del DTE cuyo plazo venció."""
	que_hacer = (
		"Para devolver la compra, usa la devolución: Evento de Retorno sobre la FSEE y nota de crédito sobre el CRE."
		if tipo in COMPRAS
		else "Sin invalidar ese DTE, la devolución no se puede cancelar: consulta con tu contador."
	)
	return f"DTE-INV-03: El plazo para invalidar {_con_articulo(tipo)} {referencia} venció el {hasta:%d/%m/%Y}. {que_hacer}"


def _con_articulo(tipo):
	return f"{'la' if tipo in (NOTA_CREDITO, SUJETO_EXCLUIDO) else 'el'} {SIGLAS[tipo]}"


def error_primero_invalidado(tipo, hasta):
	"""El segundo DTE de una compra o de su devolución, con el primero ya invalidado y su propio plazo vencido: no queda cómo
	deshacer el documento, porque una compra con la factura invalidada tampoco admite devolución."""
	que = (
		"la factura de sujeto excluido de esta compra ya está invalidada: la compra no se puede cancelar ni devolver"
		if tipo in COMPRAS
		else "el Evento de Retorno de esta devolución ya está invalidado: la devolución no se puede cancelar"
	)
	return f"{msg_inv_03(hasta)[:-1]} y {que}. Consulta con tu contador."


def aviso_otro_vigente(tipo, tipo_del_otro, referencia, hasta):
	"""Lo que advierte el cuadro si el documento tiene otro DTE vigente. tipo: el del DTE que se invalida; hasta: cuándo vence el
	plazo del otro, o None si todavía no tiene sello."""
	que = "compra" if tipo in COMPRAS else "devolución"
	return (
		f"Esta {que} tiene otro DTE vigente: {SIGLAS[tipo_del_otro]} {referencia}. Para cancelar la {que}, invalida también "
		f"ese DTE{f' a más tardar el {hasta:%d/%m/%Y}' if hasta else ''}."
	)


def _fuera_de_plazo(c):
	if c.get("otro_vencido"):
		return error_otro_vencido(*c["otro_vencido"])
	if c["invalidar_hasta"] and c["ahora"] > c["invalidar_hasta"]:
		if c.get("primero_invalidado"):
			return error_primero_invalidado(c["tipo"], c["invalidar_hasta"])
		return msg_inv_03(c["invalidar_hasta"], c.get("ajuste"))
	return None


EN_CURSO = "Ya hay una invalidación en curso para este DTE."
NO_PUEDES = "No puedes invalidar este DTE."


def no_existe(factura):
	return f"La factura {factura} no existe."


def no_se_puede_cambiar(estado):
	return f"Esta invalidación está {estado}: no se puede cambiar."


SIN_PERMISO_DE_CANCELAR = "Para invalidar necesitas permiso de cancelar facturas (rol Accounts Manager). Pídeselo al System Manager."


def error_solicitud(tipo, motivo, descripcion, personas):
	"""Mensaje del primer dato que falta o está mal en el cuadro, o None. tipo: tipo de DTE (sus motivos salen de
	REGLAS). personas: [(rótulo, nombre, tipo, número)]."""
	if motivo not in REGLAS[tipo]["motivos"]:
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
	receptor = receptor_con_documento(receptor) or {}
	if receptor.get("numDocumento"):
		return receptor.get("nombre") or "", receptor.get("tipoDocumento"), receptor["numDocumento"]
	return "", TIPO_DUI, ""


# --- La factura de reemplazo ---


def lleva_reemplazo(tipo, motivo):
	"""Si ese motivo pide, para ese tipo de DTE, el DTE que reemplaza al invalidado."""
	return motivo in REGLAS[tipo]["con_reemplazo"]


def error_reemplazo(tipo, motivo, reemplazo):
	if lleva_reemplazo(tipo, motivo) and not reemplazo:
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
	ident, emisor, tipo = dte["identificacion"], dte["emisor"], tipo_de(dte)
	receptor = receptor_con_documento(receptor_de(dte)) or {}
	(nr, tr, dr), (ns, ts, ds) = s["realiza"], s["solicita"]
	numero = ident.get("numeroControl")
	establecimiento, punto_de_venta = codigos_mh(dte)
	return {
		"identificacion": {
			"version": VERSION,
			"ambiente": ident["ambiente"],
			"codigoGeneracion": codigo,
			"fecEmi": momento.strftime("%Y-%m-%d"),
			"horEmi": momento.strftime("%H:%M:%S"),
			"fusion": None,
		},
		"emisor": {k: emisor.get(k) for k in EMISOR}
		| {"codEstableMH": establecimiento, "codPuntoVentaMH": punto_de_venta},
		"documento": {
			"tipoDte": tipo,
			"codigoGeneracion": ident["codigoGeneracion"],
			"selloRecibido": sello,
			"numeroControl": numero,
			"fecEmi": ident["fecEmi"],
			"codigoGeneracionR": s["reemplazo"] if lleva_reemplazo(tipo, s["tipo"]) else None,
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
		lleva_reemplazo(documento["documento"]["tipoDte"], documento["motivo"]["tipoAnulacion"])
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


def clasificar(http, r, *, token_rechazado, hubo_sin_respuesta):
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


def rechazo_de_medicamentos(codigo_msg, actividad, fecha_evento, evento_hasta):
	"""Si un rechazo es el 018 de una factura de medicamentos pedida después de los tres meses de la fecha del evento:
	la duda que ESP-009 deja abierta, con su propio texto de DTE-INV-04."""
	return (
		str(codigo_msg) == CODIGO_FUERA_DE_PLAZO and actividad in MEDICAMENTOS and fecha_evento > evento_hasta
	)


# --- Cuando ERPNext no deja cancelar ---

# (partes del mensaje de ERPNext, qué hacer antes de pedir la invalidación, qué hacer después del sello), en el orden de
# la tabla de ESP-009. Cada mensaje va en inglés y en la traducción al español de ERPNext 16 (es.po), porque ERPNext lo
# escribe en el idioma del usuario y no da otro dato del caso. En otro idioma sale el texto general.
PASOS = (
	(
		("is currently open", "está abierto"),
		"cierra el turno abierto de esa caja; el conector rehace el cierre que tomó esta factura",
		"cierra el turno abierto de esa caja, cancela el cierre que tomó esta factura, cancela la factura y crea de "
		"nuevo el cierre con la fecha del anterior",
	),
	(
		("POS Closing Entry", "cierre de TPV", "cierre de POS"),
		"cancela el cierre de caja; créalo y valídalo de nuevo después de invalidar. El conector no toca el cierre: "
		"cambia los arqueos de la caja",
		"cancela el cierre de caja, cancela la factura y crea y valida de nuevo el cierre. El conector no toca el "
		"cierre: cambia los arqueos de la caja",
	),
	(
		("Delivery Note", "Nota de entrega"),
		"cancela la nota de entrega (devuelve el inventario)",
		"cancela la nota de entrega (devuelve el inventario) y después la factura",
	),
	(
		("status is Closed", "status is On Hold", "el estado es"),
		"reabre o reanuda el pedido de venta; después de invalidar, vuelve a cerrarlo o ponerlo en espera si "
		"corresponde",
		"reabre o reanuda el pedido de venta, cancela la factura y vuelve a cerrar o poner en espera el pedido si "
		"corresponde",
	),
	(
		("Payment Entry", "Entrada de pago"),
		"desenlaza o cancela el pago",
		"desenlaza o cancela el pago y después cancela la factura",
	),
	(
		("not authorized to add or update entries before", "No tiene permisos para agregar o actualizar"),
		"pide la invalidación una persona con el rol permitido para asientos congelados, o el contador mueve la "
		"fecha de congelamiento de la empresa («Accounts Frozen Till Date»)",
		"el contador cancela la factura con el rol permitido para asientos congelados, o mueve la fecha de "
		"congelamiento de la empresa («Accounts Frozen Till Date»)",
	),
	(
		("closed Accounting Period", "período contable cerrado"),
		"el contador reabre el período contable o quita Sales Invoice de sus documentos cerrados",
		"el contador reabre el período contable o quita Sales Invoice de sus documentos cerrados",
	),
	(
		("Books have been closed", "libros estarán cerrados"),
		"el contador resuelve el cierre del ejercicio (Period Closing Voucher); con «Enable Immutable Ledger» "
		"activado en Accounts Settings, ERPNext sí cancela la factura",
		"el contador resuelve el cierre del ejercicio (Period Closing Voucher); con «Enable Immutable Ledger» "
		"activado en Accounts Settings, ERPNext sí cancela la factura",
	),
	(
		("Stock transactions before", "operaciones de inventario antes de"),
		"pide la invalidación una persona con el rol autorizado de Stock Settings, o el contador o el encargado de "
		"inventario mueve la fecha «Stock Frozen Upto»",
		"el contador o el encargado de inventario cancela la factura con el rol autorizado de Stock Settings, o "
		"mueve la fecha «Stock Frozen Upto»",
	),
)


def pasos(mensaje, *, despues_del_sello=False):
	"""Qué hacer para que ERPNext deje cancelar la factura, según su mensaje; None si el caso no está en la tabla.
	Antes del sello la factura la cancela el conector; después, una persona."""
	for claves, antes, despues in PASOS:
		if any(c in mensaje for c in claves):
			return despues if despues_del_sello else antes
	return None


def por_que_no_cancela(mensaje):
	"""El texto que la sección de la factura muestra en lugar del botón cuando el ensayo de cancelación falla."""
	que = pasos(mensaje)
	hacer = f"primero {que}" if que else "primero resuelve lo que dice ERPNext"
	return f"Para invalidar este DTE, {hacer}. ERPNext dice: «{mensaje}». Después vuelve aquí."


def cobrado(total, pendiente, *, con_pago_propio):
	"""Lo cobrado que ERPNext desenlaza al cancelar la factura y queda como anticipo. En una venta de caja o una compra pagada
	al validarla, el pago se revierte con la factura: no queda nada."""
	return 0 if con_pago_propio else max(total - pendiente, 0)


def que_hacer(estado, motivo, *, en_plazo):
	"""Qué hace el trabajo de envío con un evento Pendiente o Transmitiendo según su espera (motivo, DESCARTAR o None).
	Transmitiendo no se descarta, porque el MH puede tenerlo: se reenvía mientras siga el plazo de transmisión, salvo
	con el MH caído; vencido el plazo, ya no."""
	if estado == estados.PENDIENTE:
		return DESCARTAR if motivo == DESCARTAR else ESPERAR if motivo else ENVIAR
	if not en_plazo or motivo in (ESPERA_MH, ESPERA_SELLO_DTE):
		return ESPERAR
	return REENVIAR


def toca_revisar(estado, desde_el_envio, *, en_plazo):
	"""Si la revisión periódica encola el evento: Pendiente siempre; Transmitiendo, dentro del plazo de transmisión y
	pasados unos minutos del último envío sin respuesta."""
	if estado == estados.PENDIENTE:
		return True
	return en_plazo and bool(desde_el_envio) and desde_el_envio >= REENVIAR_DESPUES


# --- Textos ---


def texto_de_plazos(tipo):
	"""La fila de REGLAS del tipo en palabras, para «Formato del MH»."""
	r = REGLAS[tipo]
	motivos = f"motivos {', '.join(map(str, r['motivos']))}"
	if tipo in EN_DIAS_HABILES:
		return (
			f"{motivos}; fecha del evento: la de emisión del DTE; transmisión hasta el día hábil número {DIAS_HABILES} del "
			f"mes siguiente al del sello, a las {FIN_DEL_DIA:%H:%M:%S}"
		)
	texto = (
		f"{motivos}; fecha del evento hasta {r['meses_evento']} meses después de la emisión; transmisión hasta "
		f"{r['meses_transmitir']} meses después del sello, a las {FIN_DEL_DIA:%H:%M:%S}"
	)
	if "meses_medicamentos" not in r:
		return texto
	return f"{texto}; {r['meses_medicamentos']} meses si la actividad del emisor en el DTE es {', '.join(MEDICAMENTOS)}"


def situacion(estado, motivo_espera=None, fecha=None, reemplazo=None):
	"""Lo que la factura y el registro del evento muestran en palabras (tabla «Estados» de ESP-009). reemplazo: la
	factura de reemplazo en borrador, que una persona tiene que validar."""
	if estado == estados.PENDIENTE and motivo_espera == ESPERA_REEMPLAZO and reemplazo:
		return f"Invalidación pendiente: falta validar la factura de reemplazo {reemplazo}."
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
		f"Al cancelar la factura {factura}, ERPNext desenlazó sus pagos por ${monto:,.2f}, que quedan como anticipo sin "
		f"asignar. Una persona con permisos de contabilidad los asigna a la factura de reemplazo {reemplazo} con "
		"«Payment Reconciliation». El conector no mueve pagos."
	)


def correo(numero, fecha, reemplazo=None):
	"""Texto del correo al receptor. numero: el de control, o el código de generación de un retorno. reemplazo: (número de control, fecha) de la factura que la reemplaza, solo si es
	del mismo receptor (al cliente no se le muestra el documento de otro)."""
	texto = (
		f"El Ministerio de Hacienda registró la invalidación del DTE {numero} del {fecha_dmy(fecha)}. Ese documento "
		"ya no tiene validez."
	)
	if reemplazo:
		texto += f" Lo reemplaza el DTE {reemplazo[0]}, que le enviamos el {fecha_dmy(reemplazo[1])}."
	return texto


def confirmacion(tipo, numero, factura, *, con_otro=False):
	"""con_otro: si el documento tiene otro DTE vigente, que también hay que invalidar."""
	que = "nota" if tipo in NOTAS else "devolución" if tipo == RETORNO else "factura"
	cuando = " cuando se invalide también su otro DTE" if con_otro else ""
	return (
		f"Se enviará al MH la invalidación del DTE {numero}. Con el sello del MH, este DTE pierde su validez y la "
		f"{que} {factura} se cancela en ERPNext{cuando}. Una invalidación sellada no se puede deshacer."
	)


def msg_inv_01(texto):
	return f"DTE-INV-01: {texto}"


def msg_inv_02(texto):
	return f"DTE-INV-02: {texto}"


def msg_inv_03(hasta, ajuste=None):
	"""ajuste: (los tipos de nota o el retorno, el último día) con que todavía se ajusta, la alternativa que sigue abierta (RF-122)."""
	vencido = f"DTE-INV-03: El plazo para invalidar este DTE venció el {hasta:%d/%m/%Y}."
	if not ajuste:
		return vencido
	tipos, limite = ajuste
	ajustes = " o ".join(f"{'un' if t == RETORNO else 'una'} {NOMBRES[t].lower()}" for t in tipos)
	return f"{vencido} Todavía puedes ajustarlo con {ajustes}, hasta el {limite:%d/%m/%Y}."


def msg_inv_04(numero, motivo, hasta, *, medicamentos=False):
	if medicamentos:
		return (
			f"DTE-INV-04: El MH rechazó por plazo ({CODIGO_FUERA_DE_PLAZO}) la invalidación de una factura de "
			"medicamentos con más de tres meses. La factura sigue vigente. Consulta al MH cómo invalidarla."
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
	que = pasos(mensaje, despues_del_sello=despues_del_sello)
	hacer = f" Para resolverlo, {que}." if que else ""
	if despues_del_sello:
		return (
			f"DTE-INV-07: El MH invalidó el DTE de {factura}, pero ERPNext no dejó cancelar la factura: «{mensaje}»."
			f"{hacer or ' Resuelve lo que dice ERPNext y después cancela la factura a mano.'}"
		)
	return (
		f"DTE-INV-07: La invalidación de {factura} no se envió: ERPNext ya no deja cancelar la factura: «{mensaje}»."
		f"{hacer} La invalidación saldrá sola."
	)


def msg_inv_07_por_vencer(factura, hasta):
	return (
		f"DTE-INV-07: Faltan menos de 6 horas para «Invalidar hasta» ({hasta:%d/%m/%Y %H:%M}) y ERPNext todavía no "
		f"deja cancelar la factura {factura}. Resuelve lo que la detiene o la invalidación se descartará."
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
REEMPLAZO_SIN_ESE_DTE = "la factura de reemplazo no dio un DTE del mismo tipo"
REEMPLAZO_DESCARTADO = "el DTE de la factura de reemplazo se descartó"
YA_INVALIDADO_POR_OTRA = "el DTE ya quedó invalidado por otra solicitud"


PIDE_OTRA = "Si hace falta, pide otra invalidación."
SIN_VIGENCIA = (estados.RECHAZADO, estados.DESCARTADO, estados.INVALIDADO)


def que_hacer_si_se_descarta(v):
	"""Si quedan dos DTE por una venta de caja, dice cómo dejar uno solo. v: factura (la original) y estado (de su DTE),
	reemplazo, reemplazo_validado y estado_reemplazo (de su DTE), en_cierre (el cierre tomó el reemplazo y no la original),
	caja_abierta (el turno de la venta sigue abierto) y vencida (la original ya no se puede invalidar)."""
	dos = v["reemplazo_validado"] and not {v["estado"], v["estado_reemplazo"]} & {None, *SIN_VIGENCIA}
	if not dos or not (v["en_cierre"] or v["caja_abierta"]):
		return PIDE_OTRA
	a, b = v["factura"], v["reemplazo"]
	invalidar_b = f"invalida {b} con el motivo {ERROR} y {a} como reemplazo"
	if v["en_cierre"]:
		quedan = f"{a}, que ningún cierre de caja tomó, y {b}, que está en el cierre"
		antes = ""
		invalidar_b += f"; el conector rehace el cierre con {a}"
	else:
		quedan = f"{a} y {b}. El cierre de la caja contará las dos"
		antes = " antes de cerrar la caja"
	texto = f"Quedan dos DTE por la misma venta: {quedan}. "
	if v["vencida"]:
		return f"{texto}Como {a} ya no se puede invalidar, {invalidar_b}{antes}."
	return f"{texto}Pide de nuevo la invalidación de {a}{antes} y elige {b} como reemplazo. Si no se puede, {invalidar_b}."


def msg_inv_10(numero, causa, que_hacer=PIDE_OTRA):
	"""que_hacer: el de que_hacer_si_se_descarta."""
	return f"DTE-INV-10: Se descartó la invalidación del DTE {numero}: {causa}. La factura sigue vigente. {que_hacer}"


def msg_inv_11(reemplazo, factura, hasta):
	return (
		f"DTE-INV-11: Valida la factura de reemplazo {reemplazo} antes del {hasta:%d/%m/%Y a las %H:%M:%S}, o la "
		f"factura {factura} no se podrá invalidar."
	)


def msg_json_01(lista):
	return "DTE-JSON-01: El Evento de Invalidación no pasa el esquema del MH: " + "; ".join(
		f"{r}: {p}" for r, p in lista[:5]
	)
