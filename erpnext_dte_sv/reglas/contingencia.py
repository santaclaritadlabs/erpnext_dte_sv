"""Reintentos y contingencia (ESP-008): reglas puras. Los datos llegan ya leídos; aquí no se consulta la base de datos.

Todas las horas son de El Salvador, sin zona.
"""

import datetime
import re

from erpnext_dte_sv.reglas import estados, validacion
from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT
from erpnext_dte_sv.reglas.respuesta import lista

DOCTYPE = "Contingencia DTE"

# Valores fijos. La sección «Formato del MH» del Emisor DTE los muestra desde aquí (RNF-097).
PAUSA = 10  # segundos entre intentos (D1): fija, no se configura
MAX_ENVIOS = 3  # el envío y dos reenvíos (MT 3.3)
TIEMPO_DEL_TRABAJO = 600  # segundos
INTENTOS_TOKEN = 3
INTERRUMPIDO = datetime.timedelta(minutes=2)
PRUEBA_CADA = datetime.timedelta(minutes=5)
REPETIR_PRUEBA = 30  # segundos
RECORDATORIO = datetime.timedelta(hours=1)
LOTE_PRIMERA_CONSULTA = datetime.timedelta(minutes=2)
LOTE_CONSULTA_CADA = datetime.timedelta(minutes=5)
LOTE_ENVIADO_CORTADO = datetime.timedelta(minutes=10)
LOTE_SIN_RESULTADO = datetime.timedelta(minutes=60)
PLAZO_EVENTO = datetime.timedelta(hours=24)
PLAZO_CORRECCION = datetime.timedelta(hours=24)
PLAZO_LOTES = datetime.timedelta(hours=72)
AVISO_ANTES = datetime.timedelta(hours=6)
INFORME_TECNICO = datetime.timedelta(hours=72)
SIN_REVISION = datetime.timedelta(minutes=15)
MAX_POR_EVENTO = 1000  # Anexo V, campo 34
MAX_POR_LOTE = 100  # MT 3.4
VERSION_EVENTO = 4
MODELO_DIFERIDO = 2  # CAT-003
TRANSMISION_POR_CONTINGENCIA = 2  # CAT-004
VERSION_LOTE = 2
# Código que el MH nunca recibió: la prueba de conexión lo consulta; cualquier respuesta reconocible = el MH responde.
CODIGO_DE_PRUEBA = "5A0C0C0E-0000-4000-8000-00000000C0DE"

# CAT-005, tipo de contingencia (catálogo que la app no sincroniza).
TIPOS = {
	1: "No disponibilidad de sistema del MH",
	2: "No disponibilidad de sistema del emisor",
	3: "Falla en el suministro de servicio de Internet del Emisor",
	4: "Falla en el suministro de servicio de energía eléctrica del emisor que impida la transmisión de los DTE",
	5: "Otro (deberá digitar un máximo de 500 caracteres explicando el motivo)",
}
TIPO_AUTOMATICO = 1
TIPO_OTRO = 5
MAX_MOTIVO = 500
# NCT 9, cuadros 4 y 5, y NCT 13.2, cuadro 7: tipos que admiten contingencia; 18 es el Evento de Retorno.
ADMITEN = ("01", "03", "04", "05", "06", "07", "11", "14", "18")


def admite(tipo, *, de_otro_mes=False):
	"""de_otro_mes: un comprobante de retención con la fecha de un documento de un mes anterior. No cabe en una contingencia,
	porque el evento solo informa lo emitido entre su inicio y su fin."""
	return tipo in ADMITEN and not de_otro_mes


# Estados del registro Contingencia DTE, del más grave al más leve después de Activa.
ACTIVA = "Activa"
ESPERANDO_INFORME = "Esperando informe técnico"
ENVIANDO = "Enviando al MH"
EVENTO_RECHAZADO = "Evento rechazado"
DETENIDA = "Detenida por plazo vencido"
CERRADA = "Cerrada"

# Etapas de un DTE en Contingencia.
SIN_INFORMAR, INFORMADO, EN_LOTE = "Sin informar", "Informado en evento", "Enviado en lote"


def tiempo_hasta_contingencia(espera):
	"""Peor caso de los reintentos: tres consultas y dos reenvíos de `espera` segundos, más tres pausas."""
	return (2 * MAX_ENVIOS - 1) * espera + MAX_ENVIOS * PAUSA


def campos(tipo, motivo):
	"""Los cuatro campos de un DTE en contingencia (Anexo IV): motivoContin solo con el tipo 5."""
	return {
		"tipoModelo": MODELO_DIFERIDO,
		"tipoOperacion": TRANSMISION_POR_CONTINGENCIA,
		"tipoContingencia": int(tipo),
		"motivoContin": motivo if int(tipo) == TIPO_OTRO else None,
	}


def regenerado(documento, tipo, motivo):
	"""Copia del documento firmado con solo los cuatro campos de contingencia cambiados (RNF-023, PMH-04)."""
	nuevo = {**documento, "identificacion": {**documento["identificacion"], **campos(tipo, motivo)}}
	return nuevo


def error_contingencia_manual(tipo, motivo, hasta, ahora):
	"""Texto del error del cuadro «Iniciar contingencia», o None."""
	try:
		tipo = int(tipo)
	except TypeError, ValueError:
		return "Elige el tipo de contingencia."
	if tipo not in TIPOS:
		return "Elige el tipo de contingencia."
	motivo = (motivo or "").strip()
	if tipo == TIPO_OTRO and not motivo:
		return "Con el tipo «5 · Otro» escribe el motivo: el MH lo lee en el evento."
	if len(motivo) > MAX_MOTIVO:
		return f"El motivo tiene {len(motivo)} caracteres; el máximo es {MAX_MOTIVO}."
	if hasta and hasta <= ahora:
		return "«Hasta» debe ser posterior a ahora."
	return None


# --- Reintentos (MT 3.3) ---

GUARDAR, REENVIAR, CONTINGENCIA, DETENER = "guardar", "reenviar", "contingencia", "detener"
ESPERAR = "esperar"
SIN_CONTINGENCIA = "El MH no responde; este documento no admite contingencia"


def siguiente_paso(consulta, envios, *, admite=True, responde=False):
	"""Después de una consulta: «guardar» si el MH tiene el DTE (sellado o rechazado), «detener» si rechazó las
	credenciales, «reenviar» si no lo tiene o no respondió y quedan envíos, y si no, «contingencia». Un DTE que no la admite se
	reenvía cuando el MH contesta que no lo tiene (responde), y mientras tanto, «esperar»."""
	if consulta in (estados.PROCESADO, estados.RECHAZADO):
		return GUARDAR
	if consulta == "Token":
		return DETENER
	if envios < MAX_ENVIOS:
		return REENVIAR
	if admite:
		return CONTINGENCIA
	return REENVIAR if responde else ESPERAR


def no_lo_tiene(cuerpo):
	"""Respuesta de consultadte de un código que el MH nunca recibió: codigoMsg 999 (PMH-01)."""
	return isinstance(cuerpo, dict) and str(cuerpo.get("codigoMsg")) == "999"


def mh_responde(http, cuerpo, token_rechazado=False):
	"""Prueba de conexión: cuenta cualquier JSON con estado reconocible, aunque sea «no lo tiene» (999)."""
	if token_rechazado or http is None or not isinstance(cuerpo, dict):
		return False
	return str(cuerpo.get("estado")).upper() in ("PROCESADO", "RECHAZADO") or no_lo_tiene(cuerpo)


# decision_004: el 004 vale como rechazo, o la consulta no respondió y hay que repetirla.
REAL_004, POR_CONFIRMAR_004 = "real", "por confirmar"


def decision_004(consulta, cuerpo):
	"""Rechazo por repetido (004): qué dice la consulta. «Procesado» = el MH lo tenía sellado; «Rechazado» = lo tiene
	rechazado; «real» = no lo tiene (999), el 004 vale; «por confirmar» = la consulta no respondió."""
	if consulta in (estados.PROCESADO, estados.RECHAZADO):
		return consulta
	if no_lo_tiene(cuerpo):
		return REAL_004
	return POR_CONFIRMAR_004


# --- Evento de Contingencia (Anexo V; esquema contingencia-schema-v4.json) ---


def periodo(inicio_contingencia, fin_contingencia, emisiones):
	"""(inicio, fin) del evento: el inicio cubre el DTE más antiguo, el fin es el de la contingencia."""
	return min([inicio_contingencia, *emisiones]), fin_contingencia


def agrupar(dtes):
	"""dtes: [(punto_de_venta, emisión, código)]. [(punto_de_venta, [códigos])] en orden de emisión, hasta 1000 por
	evento (RF-132: un evento por punto de venta)."""
	grupos = {}
	for pdv, _, codigo in sorted(dtes):  # por punto de venta y, dentro de cada uno, por emisión y código
		grupos.setdefault(pdv, []).append(codigo)
	return [
		(pdv, cods[i : i + MAX_POR_EVENTO])
		for pdv, cods in grupos.items()
		for i in range(0, len(cods), MAX_POR_EVENTO)
	]


def lotes(codigos):
	"""Partes de hasta 100, en el orden recibido (fecha y hora de emisión y número de control)."""
	return [codigos[i : i + MAX_POR_LOTE] for i in range(0, len(codigos), MAX_POR_LOTE)]


def evento(ambiente, codigo, transmision, emisor, detalle, inicio, fin, tipo, motivo):
	"""El JSON del Evento de Contingencia. emisor: nit, nombre, responsable (nombre, tipo, número),
	tipoEstablecimiento, codEstableMH, codPuntoVentaMH, telefono, correo. detalle: [(tipo de DTE, código)]."""
	return {
		"identificacion": {
			"version": VERSION_EVENTO,
			"ambiente": ambiente,
			"codigoGeneracion": codigo,
			"fTransmision": transmision.strftime("%Y-%m-%d"),
			"hTransmision": transmision.strftime("%H:%M:%S"),
		},
		"emisor": emisor,
		"detalleDTE": [
			{"noItem": i, "tipoDoc": t, "codigoGeneracion": c} for i, (t, c) in enumerate(detalle, 1)
		],
		"motivo": {
			"fInicio": inicio.strftime("%Y-%m-%d"),
			"fFin": fin.strftime("%Y-%m-%d"),
			"hInicio": inicio.strftime("%H:%M:%S"),
			"hFin": fin.strftime("%H:%M:%S"),
			"tipoContingencia": int(tipo),
			"motivoContingencia": motivo if int(tipo) == TIPO_OTRO else None,
		},
	}


ESQUEMA_EVENTO = "contingencia-schema-v4.json"


def problemas_evento(documento):
	"""[(ruta, problema)] del evento contra contingencia-schema-v4.json."""
	return validacion.contra_esquema(ESQUEMA_EVENTO, documento)


RECIBIDO, RECHAZADO, SIN_RESPUESTA = "Recibido", "Rechazado", "Sin respuesta"
# Estados de un Lote DTE y resultado de un DTE que la consulta del lote no trajo.
LOTE_ENVIADO, LOTE_RECIBIDO, LOTE_SIN_RESPUESTA, LOTE_RECHAZADO, LOTE_CONSULTADO = (
	"Enviado",
	"Recibido por el MH",
	"Envío sin respuesta",
	"Rechazado completo",
	"Consultado",
)
SIN_RESULTADO = "Sin resultado"


def clasificar_evento(http, cuerpo):
	"""Por estado, no por HTTP: el rechazo llega con HTTP 200 y sin codigoMsg (PMH-05)."""
	if http is None or not isinstance(cuerpo, dict):
		return SIN_RESPUESTA
	estado = str(cuerpo.get("estado")).upper()
	if estado == "RECIBIDO" and cuerpo.get("selloRecibido"):
		return RECIBIDO
	if estado == "RECHAZADO":
		return RECHAZADO
	return SIN_RESPUESTA


def ya_lo_tenia(cuerpo, codigo_evento):
	"""PMH-20: reenviar un evento ya recibido se rechaza citando el código del propio evento. Entonces el MH ya lo tiene."""
	textos = [cuerpo.get("mensaje"), *lista(cuerpo.get("observaciones"))] if isinstance(cuerpo, dict) else []
	return any(
		isinstance(t, str) and "YA EXISTE" in t.upper() and codigo_evento.upper() in t.upper() for t in textos
	)


def observaciones_evento(cuerpo):
	"""Las observaciones primero: traen la causa; el mensaje («Error de validacion») va al final."""
	textos = [*lista(cuerpo.get("observaciones")), cuerpo.get("mensaje")] if isinstance(cuerpo, dict) else []
	return [t for t in textos if isinstance(t, str) and t.strip()]


def cuerpo_lote(ambiente, id_envio, nit, documentos):
	return {
		"ambiente": ambiente,
		"idEnvio": id_envio,
		"version": VERSION_LOTE,
		"nitEmisor": nit,
		"documentos": documentos,
	}


def clasificar_lote(http, cuerpo):
	"""(salida, códigoLote): recibido con codigoLote, rechazado completo, o sin respuesta."""
	if http is None or not isinstance(cuerpo, dict):
		return SIN_RESPUESTA, None
	estado = str(cuerpo.get("estado")).upper()
	if estado == "RECIBIDO" and cuerpo.get("codigoLote"):
		return RECIBIDO, cuerpo["codigoLote"]
	if estado == "RECHAZADO":
		return RECHAZADO, None
	return SIN_RESPUESTA, None


def resultados_lote(cuerpo):
	"""{código de generación: respuesta del DTE} de la consulta del lote (MT 4.3.2): procesados y rechazados."""
	if not isinstance(cuerpo, dict):
		return {}
	salida = {}
	for clave in ("procesados", "rechazados"):
		for r in lista(cuerpo.get(clave)):
			if isinstance(r, dict) and r.get("codigoGeneracion"):
				salida[str(r["codigoGeneracion"]).upper()] = r
	return salida


# --- Plazos (MF VIII; NCT 13.2) ---


def vencido(plazo, ahora, prorroga=None):
	"""Un plazo vencido sigue vencido hasta que una prórroga registrada lo amplía."""
	return bool(plazo) and ahora > max(plazo, prorroga or plazo)


def toca_aviso(plazo, ahora, prorroga=None):
	"""Aviso DTE-CONT-04: a las 6 horas restantes, antes de vencer."""
	limite = max(plazo, prorroga or plazo) if plazo else None
	return bool(limite) and limite - AVISO_ANTES <= ahora <= limite


def plazos(evento_hasta, eventos, evento_de):
	"""Qué plazo corre para cada DTE en contingencia: [(clave, qué, plazo, DTE afectados)].
	eventos: (nombre, estado, corregir_hasta, lotes_hasta) de cada Evento de Contingencia; evento_de: {DTE: su evento o
	None}. Un evento sellado tiene el plazo de sus lotes y uno rechazado el de su corrección; a sus DTE ya no les
	aplica el plazo para informar el evento, que queda para los DTE sin evento o con el evento sin respuesta."""
	con_plazo_propio = {
		nombre for nombre, estado, _, _ in eventos if estado in (estados.PROCESADO, estados.RECHAZADO)
	}
	lista = [
		("evento", "el evento", evento_hasta, [d for d, e in evento_de.items() if e not in con_plazo_propio])
	]
	for nombre, estado, corregir_hasta, lotes_hasta in eventos:
		suyos = [d for d, e in evento_de.items() if e == nombre]
		if estado == estados.RECHAZADO:
			lista.append((f"corregir-{nombre}", f"el evento corregido {nombre}", corregir_hasta, suyos))
		elif estado == estados.PROCESADO:
			lista.append((f"lotes-{nombre}", f"los lotes del evento {nombre}", lotes_hasta, suyos))
	return lista


def necesita_informe(inicio, fin):
	"""Más de tres días consecutivos (NCT 13.2.1.1)."""
	return fin - inicio > INFORME_TECNICO


def estado_resumen(estados_eventos, detenida):
	"""El estado de una contingencia terminada que se informa: el más grave de sus eventos."""
	if detenida:
		return DETENIDA
	if estados.RECHAZADO in estados_eventos:
		return EVENTO_RECHAZADO
	return ENVIANDO


TERMINAR, RECORDAR, NADA = "terminar", "recordar", "nada"


def manual_que_hacer(hasta, ahora, mh_responde_, ultimo_recordatorio):
	"""Contingencia manual Activa (D3): con «Hasta» pasado y el MH respondiendo, terminarla; sin «Hasta», recordar cada
	hora mientras el MH responde; en los demás casos, nada."""
	if not mh_responde_:
		return NADA
	if hasta:
		return TERMINAR if ahora >= hasta else NADA
	if not ultimo_recordatorio or ahora - ultimo_recordatorio >= RECORDATORIO:
		return RECORDAR
	return NADA


# --- Responsable del establecimiento (Anexo V, campos 20 a 22) ---

TIPO_OTROS_MAX = 25


def error_responsable(tipo, numero):
	"""Mensaje del número de documento del responsable según su tipo (CAT-022), o None."""
	numero = (numero or "").strip()
	if not numero:
		return "Escribe el número de documento del responsable."
	if tipo == TIPO_DUI and not re.fullmatch("[0-9]{9}", numero):
		return "El DUI son 9 números sin guion, por ejemplo 012345678."
	if tipo == TIPO_NIT and not re.fullmatch("[0-9]{14}", numero):
		return "El NIT son 14 números sin guiones, por ejemplo 06140101001234."
	if len(numero) > TIPO_OTROS_MAX:
		return f"El número de documento tiene {len(numero)} caracteres; el máximo es {TIPO_OTROS_MAX}."
	return None


def numero_responsable(numero):
	"""El número como va al MH. error_responsable ya exige DUI y NIT sin guiones."""
	return (numero or "").strip()


# --- Textos ---


def fecha(valor):
	return valor.strftime("%d/%m/%Y %H:%M")


def situacion_contingencia(estado, inicio, manual=False, rechazados=0):
	minutos = int(PRUEBA_CADA.total_seconds() // 60)
	causa = "la inició una persona" if manual else "el MH no responde"
	textos = {
		ACTIVA: f"Activa desde el {fecha(inicio)}: {causa}. Las ventas se siguen facturando y se entregan sin "
		f"sello. El conector prueba la conexión cada {minutos} minutos.",
		ESPERANDO_INFORME: "La contingencia terminó y duró más de tres días: presente el informe técnico al MH y pulse "
		"«Confirmar informe presentado». El plazo de 24 horas del evento sigue corriendo.",
		ENVIANDO: "Se está informando al MH: consulta previa, eventos, lotes y resultados. No hace falta hacer nada.",
		EVENTO_RECHAZADO: "El MH rechazó un evento: corrija el dato que indica y pulse «Enviar de nuevo el evento» antes "
		"de 24 horas.",
		DETENIDA: "Venció un plazo y la transmisión se detuvo: justifique el atraso ante el MH, pida una prórroga y "
		"regístrela con «Registrar prórroga».",
		CERRADA: "Todos los DTE de esta contingencia tienen resultado del MH."
		+ (
			(
				" 1 fue rechazado: atiéndalo"
				if rechazados == 1
				else f" {rechazados} fueron rechazados: atiéndalos"
			)
			+ " según el aviso DTE-CONT-06."
			if rechazados
			else ""
		),
	}
	return textos[estado]


SITUACION_DTE = {
	SIN_INFORMAR: "Emitido en contingencia, sin sello. Se transmitirá al MH cuando vuelva el servicio.",
	INFORMADO: "Emitido en contingencia, sin sello. Ya se informó al MH; falta enviarlo en un lote.",
	EN_LOTE: "Emitido en contingencia, sin sello. Se envió al MH en un lote; se espera su resultado.",
}
NOTA_SIN_SELLO = (
	"Este DTE se emitió en contingencia, porque no fue posible transmitirlo al Ministerio de Hacienda en este "
	"momento. Todavía no tiene sello de recepción. Cuando lo tenga, le enviaremos la versión con sello."
)


def nota_con_sello(fecha_sin_sello):
	return (
		f"Este es el DTE con sello de recepción del Ministerio de Hacienda que le enviamos sin sello el "
		f"{fecha_sin_sello:%d/%m/%Y}. Reemplaza al anterior."
	)


NOTA_ORIGINAL_VALIDO = (
	"Este es el DTE con sello de recepción del Ministerio de Hacienda. Le enviamos antes una versión "
	"emitida en contingencia; vale esta, que es la que recibió el Ministerio."
)


def msg_cont_01(nombre, inicio, tipo, quien=None):
	tipo_texto = f"«{tipo} · {TIPOS[int(tipo)]}»"
	if quien:
		return (
			f"DTE-CONT-01: {quien} inició a las {inicio:%H:%M} del {inicio:%d/%m/%Y} la contingencia {nombre} con tipo "
			f"{tipo_texto}. Las ventas se siguen facturando y se entregan sin sello."
		)
	return (
		f"DTE-CONT-01: El MH no responde desde las {inicio:%H:%M} del {inicio:%d/%m/%Y}. Se inició la contingencia "
		f"{nombre} con tipo {tipo_texto}. Las ventas se siguen facturando y se entregan sin sello."
	)


def msg_cont_02(nombre):
	return (
		f"DTE-CONT-02: La contingencia {nombre} cumple 72 horas. Antes de transmitir el evento, la empresa debe "
		"presentar al MH un Informe Técnico de Contingencia con las causas, por qué no se superó, el plan de acción y las "
		"medidas de control (NCT 13.2.1.1). El formato «Informe de contingencia» del registro sirve de base."
	)


def msg_cont_03(nombre, evento, observaciones, hasta):
	return (
		f"DTE-CONT-03: El MH rechazó el evento {evento} de la contingencia {nombre}: {'; '.join(observaciones)}. "
		f"Corrija el dato y pulse «Enviar de nuevo el evento» antes del {fecha(hasta)}."
	)


def msg_cont_04(nombre, que, hasta):
	return (
		f"DTE-CONT-04: Faltan menos de 6 horas para el plazo de {que} de la contingencia {nombre} "
		f"(vence el {fecha(hasta)}). Resuelva lo que detiene la transmisión."
	)


def msg_cont_05(nombre, que):
	return (
		f"DTE-CONT-05: Venció el plazo para transmitir {que} de la contingencia {nombre}. La empresa debe justificar "
		"el atraso por escrito ante el MH y pedir una prórroga. Cuando la tenga, regístrela con «Registrar prórroga» y el "
		"conector reanudará la transmisión."
	)


def msg_cont_06(codigo, numero, motivo):
	return (
		f"DTE-CONT-06: El MH rechazó en el lote el DTE {numero or codigo} emitido en contingencia: {motivo}. No se "
		"corrige con el mismo código. Cancele y corrija la factura, que crea un DTE nuevo, y avise al cliente. Si la caja "
		"de esa venta ya cerró, el cierre no se rehace: el encargado la corrige en un turno abierto con «Corregir venta de "
		"caja cerrada». Revise el ajuste contable, que hace la propia cancelación."
	)


def msg_cont_07(codigo):
	return (
		f"DTE-CONT-07: La consulta previa encontró sellado el envío original del DTE {codigo}. Vale el original; se "
		"envió al cliente la versión con sello."
	)


def msg_cont_08(nombre):
	return f"DTE-CONT-08: El MH responde. Si la causa de la contingencia {nombre} pasó, pulse «Terminar contingencia»."


def msg_cont_09(establecimientos):
	return (
		"DTE-CONT-09: Estos establecimientos no tienen responsable, que el Evento de Contingencia exige: "
		f"{', '.join(establecimientos)}. Complete el responsable; el conector reintenta en la siguiente revisión."
	)


def msg_cont_10(lote, motivo):
	return (
		f"DTE-CONT-10: El MH rechazó completo el lote {lote}: {motivo}. Es un error del conector. Revise el error y "
		"pulse «Enviar lotes pendientes» en la contingencia."
	)


def msg_cont_11(nombre):
	return f"DTE-CONT-11: La contingencia manual {nombre} terminó: pasó la hora indicada y el MH responde."


def msg_cont_12(ultima):
	cuando = f"desde el {fecha(ultima)}" if ultima else "nunca"
	return (
		f"DTE-CONT-12: La revisión periódica no corre {cuando} y hay una contingencia abierta: nadie prueba la "
		"conexión con el MH ni vigila los plazos. Revise que el programador de Frappe esté activo."
	)


def msg_json_01_evento(problemas):
	return "DTE-JSON-01: El Evento de Contingencia no pasa el esquema del MH: " + "; ".join(
		f"{r}: {p}" for r, p in problemas[:5]
	)
