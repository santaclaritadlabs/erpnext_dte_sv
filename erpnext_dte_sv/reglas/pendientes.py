"""Qué necesita que una persona haga algo, cuándo vence y con qué botón se llega (ESP-017, «Por atender»). Reglas puras: los
datos llegan ya leídos. Lo que el conector resuelve solo, o espera de otro DTE en camino, no es un asunto."""

import datetime
from typing import NamedTuple

from erpnext_dte_sv.reglas import autenticacion, cle, contingencia, firma, plazos, proteccion, recibidos
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas.archivo import FALLOS_PARA_AVISAR
from erpnext_dte_sv.reglas.configuracion import EMISOR_03, ENTREGA, LIQUIDACION_A_MANDANTE, en_corto
from erpnext_dte_sv.reglas.correlativo import NUM_01, NUM_05, consecutivo
from erpnext_dte_sv.reglas.estados import GRIS, NARANJA, PENDIENTE, RECHAZADO, ROJO, TRANSMITIENDO
from erpnext_dte_sv.reglas.factura import FUERA_DE_TOLERANCIA
from erpnext_dte_sv.reglas.recuperacion import REGISTRO

EMISOR = "Emisor DTE"
ABRIR_DTE = "Abrir DTE"
DTE = "DTE"
CORRELATIVO = "Correlativo DTE"
# Los que resuelve quien administra la conexión, no quien registró la venta.
DEL_EMISOR = (
	*dict.fromkeys(autenticacion.CODIGOS_MH.values()),
	autenticacion.MH_05,
	firma.CERT_01,
	firma.CERT_02,
	firma.CERT_03,
	firma.CERT_04,
	firma.CERT_05,
	proteccion.LLAVE_01,
	proteccion.LLAVE_02,
	proteccion.LLAVE_03,
	proteccion.SITIO_01,
	EMISOR_03,
)


class Asunto(NamedTuple):
	"""vence: fecha y hora, o None. tipo y nombre: el registro que abre el botón. valores: los del registro nuevo que crea, si
	no abre uno que ya existe. registrar: si crea el documento del DTE recuperado «nombre»."""

	vence: datetime.datetime | None
	problema: str
	persona: str | None
	tipo: str
	nombre: str | None
	accion: str
	valores: dict | None = None
	registrar: bool = False


def ordenar(asuntos, ahora):
	"""Del que vence primero al último; después los vencidos, del más reciente al más antiguo, y los que no tienen fecha."""
	con_fecha = sorted((a for a in asuntos if a.vence), key=lambda a: a.vence)
	vigentes = [a for a in con_fecha if a.vence >= ahora]
	vencidos = [a for a in reversed(con_fecha) if a.vence < ahora]
	return vigentes + vencidos + [a for a in asuntos if not a.vence]


def por_vencer(asuntos, ahora):
	"""Los de Inicio: los que tienen una fecha que todavía no llega. Sin ninguno, todos."""
	return [a for a in asuntos if a.vence and a.vence >= ahora] or asuntos


def cuanto_falta(vence, ahora):
	"""(texto, color): «Vence en 5 horas» en rojo si faltan menos de 6 horas, «Vence mañana» en naranja. Lo vencido y lo que no
	tiene fecha van en gris."""
	if not vence:
		return "Sin fecha", GRIS
	falta = vence - ahora
	if falta < datetime.timedelta(0):
		return "Vencido", GRIS
	color = ROJO if falta < contingencia.AVISO_ANTES else NARANJA
	horas, dias = falta // datetime.timedelta(hours=1), (vence.date() - ahora.date()).days
	if horas < 1:
		return "Vence en menos de una hora", color
	if horas < 24:
		return f"Vence en {horas} hora{'s' if horas > 1 else ''}", color
	return ("Vence mañana" if dias == 1 else f"Vence en {dias} días"), color


def _abrir(doctype):
	return f"Abrir {en_corto(doctype)}"


def del_dte(d, ahora):
	"""El asunto de un DTE de un documento validado, o None. d: estado, motivo_espera, situacion, corregir_hasta, motivo (lo que
	dijo el MH), receptor, documento_tipo y documento. Los detenidos por el emisor se juntan en del_emisor, y los de una
	numeración detenida, en de_la_numeracion."""
	destino = (d["receptor"], d["documento_tipo"], d["documento"])
	if d["estado"] == RECHAZADO:
		hasta = d["corregir_hasta"]
		accion = f"Corregir {en_corto(d['documento_tipo'])}" if hasta and hasta >= ahora else None
		return Asunto(hasta, f"DTE rechazado: {d['motivo']}", *destino, accion or _abrir(d["documento_tipo"]))
	if d["estado"] == PENDIENTE and _detenido(d["motivo_espera"]) and d["motivo_espera"] not in DEL_EMISOR:
		if d["motivo_espera"] == FUERA_DE_TOLERANCIA:
			problema = "DTE sin enviar: ya no se puede enviar con su fecha"
		else:
			problema = "DTE detenido: " + _sin_codigo(d["situacion"])
		return Asunto(None, problema, *destino, _abrir(d["documento_tipo"]))
	return None


def _detenido(motivo):
	"""Un motivo con código DTE- lo resuelve una persona; los demás son esperas que terminan solas, como la de un MH que no
	responde."""
	return bool(motivo) and motivo.startswith("DTE-") and motivo not in (autenticacion.MH_02, NUM_01, NUM_05)


def _sin_codigo(situacion):
	"""«En espera: DTE-JSON-01: Falta el distrito.» → «Falta el distrito.»"""
	texto = (situacion or "").removeprefix("En espera: ")
	codigo, separador, resto = texto.partition(": ")
	return resto if separador and codigo.startswith("DTE-") else texto


def del_emisor(empresa, dtes):
	"""Un solo asunto por todos los DTE que esperan al emisor (credenciales, certificado, llave o sitio), o None. dtes:
	[{motivo_espera, situacion}]."""
	esperan = [d for d in dtes if d["motivo_espera"] in DEL_EMISOR]
	if not esperan:
		return None
	cuantos = "1 DTE detenido" if len(esperan) == 1 else f"{len(esperan)} DTE detenidos"
	return Asunto(
		None, f"{cuantos}: {_sin_codigo(esperan[0]['situacion'])}", None, EMISOR, empresa, "Abrir emisor"
	)


def de_la_numeracion(serie):
	"""Una serie que se detuvo para no repetir números. Lo resuelve el técnico."""
	return Asunto(
		None,
		f"Numeración detenida: {serie}. No sale ningún DTE de esta serie",
		None,
		CORRELATIVO,
		serie,
		"Abrir correlativo",
	)


def del_correo_de_respaldo(empresa, sin_copia, fallos, *, en_la_cola):
	"""El correo de respaldo dejó de salir, o None. Un fallo suelto se reintenta solo. sin_copia: cuántos documentos. en_la_cola: si
	alguno está detenido en la cola de ERPNext."""
	if not sin_copia or (fallos < FALLOS_PARA_AVISAR and not en_la_cola):
		return None
	return Asunto(
		None, f"{sin_copia} DTE sin copia en el correo de respaldo", None, EMISOR, empresa, "Abrir emisor"
	)


def de_la_contingencia(c, limites, ahora):
	"""El asunto de una contingencia terminada, o None. c: name, estado, evento_hasta y prorroga_hasta; limites: los de
	contingencia.plazos con algún DTE afectado. Mientras se envía al MH sola, solo cuando le quedan menos de 6 horas."""
	prorroga = c["prorroga_hasta"]
	vence = min((max(p, prorroga or p) for p in limites if p), default=c["evento_hasta"])
	textos = {
		contingencia.ESPERANDO_INFORME: (
			"Contingencia de más de tres días: falta el informe técnico",
			"Confirmar informe",
		),
		contingencia.EVENTO_RECHAZADO: ("Evento de Contingencia rechazado", "Corregir evento"),
		contingencia.DETENIDA: ("Contingencia detenida: venció un plazo", "Registrar prórroga"),
	}
	if c["estado"] == contingencia.ENVIANDO and vence and contingencia.toca_aviso(vence, ahora):
		problema, accion = "Contingencia sin terminar de enviarse al MH", "Abrir contingencia"
	elif c["estado"] in textos:
		problema, accion = textos[c["estado"]]
	else:
		return None
	return Asunto(vence, problema, None, contingencia.DOCTYPE, c["name"], accion)


def de_la_invalidacion(ev):
	"""El asunto de una invalidación en curso, o None si sale sola. ev: estado, motivo_espera, sin_respuesta (cuánto tiempo lleva
	así, o None), factura_reemplazo, transmitir (hasta cuándo), invalidar, receptor, documento_tipo y documento."""
	destino = (ev["receptor"], ev["documento_tipo"], ev["documento"])
	abrir = _abrir(ev["documento_tipo"])
	if ev["estado"] == RECHAZADO:
		return Asunto(ev["transmitir"], "Invalidación rechazada", *destino, abrir)
	if ev["estado"] == TRANSMITIENDO:
		if not ev["sin_respuesta"] or ev["sin_respuesta"] < ri.AVISO_SIN_RESPUESTA:
			return None
		return Asunto(ev["transmitir"], "Invalidación sin respuesta del MH", *destino, abrir)
	if ev["motivo_espera"] == ri.ESPERA_REEMPLAZO:
		falta = f"falta validar el reemplazo {ev['factura_reemplazo']}"
		return Asunto(ev["invalidar"], f"Invalidación en espera: {falta}", *destino, abrir)
	if ev["motivo_espera"] == ri.ESPERA_CANCELAR:
		return Asunto(
			ev["invalidar"], "Invalidación en espera: ERPNext no deja cancelar el documento", *destino, abrir
		)
	return None


def de_la_entrega(nombre, cliente, ultimo):
	"""Una entrega con nota de remisión sin facturar. ultimo: el último día para facturarla."""
	return Asunto(_fin(ultimo), "Entrega sin facturar", cliente, ENTREGA, nombre, "Facturar")


def del_recibido(nombre, emisor):
	"""Un DTE de un proveedor que llegó sin el sello: no es deducible hasta que lo tenga."""
	return Asunto(None, "DTE recibido sin sello", emisor, recibidos.DOCTYPE, nombre, "Subir archivo")


def de_la_constancia(c):
	"""Una constancia de renta que el proveedor tiene y cuyo registro se deshizo. c: name, nombre_del_proveedor, documento_tipo y documento."""
	titulo = f"Constancia {c['name']}: su registro se deshizo y falta hacerlo otra vez con ese número"
	abrir = _abrir(c["documento_tipo"])
	return Asunto(None, titulo, c["nombre_del_proveedor"], c["documento_tipo"], c["documento"], abrir)


def de_la_invalidacion_recuperada(nombre, titulo):
	"""Su DTE no está en ERPNext: sin él no aparece entre los invalidados del período. titulo: «Invalidación · 101 · Ana»."""
	return Asunto(None, f"{titulo}: falta recuperar su DTE", None, DTE, nombre, ABRIR_DTE)


def del_recuperado(d, *, borrador=None, falta_el_original=False):
	"""Un DTE recuperado sin su documento: «DTE 101 de Ana: falta su factura». d: name, tipo_dte, numero_control y receptor.
	borrador: (DocType, nombre) del que ya se guardó y falta validar.
	falta_el_original: una nota o un retorno no se registra sin la factura que ajusta, y su DTE tampoco está en ERPNext."""
	_, documento, accion = REGISTRO[d["tipo_dte"]]
	cual = f"DTE {consecutivo(d['numero_control'])}" if d["numero_control"] else "Evento de Retorno"
	quien = f"{cual} de {d['receptor']}" if d["receptor"] else cual
	if falta_el_original:
		return Asunto(None, f"{quien}: falta recuperar el DTE que ajusta", None, DTE, d["name"], ABRIR_DTE)
	falta = f"{quien}: falta {documento}"
	if borrador:
		return Asunto(None, f"{falta}, que está en borrador", None, *borrador, _abrir(borrador[0]))
	return Asunto(None, falta, None, DTE, d["name"], accion, registrar=True)


def por_liquidar(empresa, mandante, nombre, mes):
	"""Las ventas de un mandante sin liquidar. mes: uno de los de meses_por_liquidar."""
	fecha, ultimo, atrasada = mes
	valores = {"company": empresa, "customer": mandante, "mes_anterior": int(atrasada)}
	problema = f"Ventas de {plazos.mes(fecha)} por cuenta de un mandante, sin liquidar"
	return Asunto(_fin(ultimo), problema, nombre, LIQUIDACION_A_MANDANTE, None, "Liquidar", valores)


def meses_por_liquidar(hoy, asuetos):
	"""[(fecha, último día, si es del mes pasado)] que se atienden hoy: el mes pasado, hasta su décimo día hábil, y este desde
	cinco días hábiles antes de que termine."""
	meses = []
	if atrasada := cle.fecha_atrasada(hoy, asuetos):
		meses.append((atrasada, plazos.limite(atrasada, asuetos)[0], True))
	if hoy >= plazos.habiles_antes_de_fin_de_mes(hoy, cle.DIAS_DE_AVISO, asuetos):
		meses.append((hoy, plazos.fin_de_mes(hoy), False))
	return meses


def _fin(dia):
	return datetime.datetime.combine(dia, plazos.FIN_DEL_DIA)
