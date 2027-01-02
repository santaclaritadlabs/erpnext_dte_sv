"""La constancia de retención de renta (Código Tributario, art. 145; ESP-016): qué dice, en qué estado queda y cuánto sigue retenido
después de una devolución."""

import re
from decimal import Decimal

from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.reglas.documento import miles, total_en_letras

SERIE = "RENTA-"
MAXIMO_DEL_CONCEPTO = 160

ESPERA_SELLO = "Espera el sello"
POR_GENERAR = "Por generar"
FALTA_FIRMA = "Falta firma"
POR_ENTREGAR = "Por entregar"
ENVIANDO = "Enviando"
ENVIADA = "Enviada"
ERROR_AL_ENVIAR = "Error al enviar"
ENTREGADA = "Entregada"
# Estado de antes de «Marcar como entregada», cuando bastaba abrir el PDF: no se sabe si el proveedor la recibió.
IMPRESA = "Impresa"
REEMPLAZADA = "Reemplazada"
ANULADA = "Anulada"
ESTADOS = (
	ESPERA_SELLO,
	POR_GENERAR,
	FALTA_FIRMA,
	POR_ENTREGAR,
	ENVIANDO,
	ENVIADA,
	ERROR_AL_ENVIAR,
	ENTREGADA,
	IMPRESA,
	REEMPLAZADA,
	ANULADA,
)
SIN_VALOR = (REEMPLAZADA, ANULADA)
SIN_PDF = (ESPERA_SELLO, POR_GENERAR)
LLEGO_AL_PROVEEDOR = (ENVIANDO, ENVIADA, ENTREGADA, IMPRESA)

ANTICIPO = "Anticipo del Impuesto sobre la Renta del sujeto de retención."
PAGO_DEFINITIVO = "Pago definitivo del Impuesto sobre la Renta."
AGREGADA = "Agregada por el agente de retención"
LA_ASUMIO = "La renta no se descontó del pago: la asumió el agente de retención."
DECLARACION = (
	"El agente de retención hace constar que retuvo la cantidad indicada, y entrega esta constancia al sujeto de retención en cumplimiento "
	"del artículo 145 del Código Tributario."
)

IMPRIMIR, REENVIAR, ADJUNTAR, GENERAR, ENTREGAR = (
	"imprimir",
	"reenviar",
	"adjuntar_firmada",
	"generar",
	"marcar_entregada",
)
SIN_ENTREGAR = (POR_ENTREGAR, ERROR_AL_ENVIAR, IMPRESA)
FIRMADAS = {b"%PDF": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG": "png"}
ERROR_ARCHIVO_FIRMADO = "Adjunte la constancia firmada y escaneada en PDF, JPG o PNG."


def es_constancia(nombre):
	return nombre.startswith(SERIE)


# --- La que el proveedor ya tenía antes de restaurar un respaldo (ESP-022) ---

RENTA_21 = "DTE-RENTA-21"


def leer_numero(texto):
	"""«renta-2027-00012» → ("RENTA-2027-00012", 2027, 12). None si no es el número de una constancia."""
	numero = (texto or "").strip().upper()
	partes = re.fullmatch(rf"{SERIE}([0-9]{{4}})-([0-9]{{5,}})", numero)
	return (numero, int(partes[1]), int(partes[2])) if partes else None


def error_del_numero(leido, ano):
	"""leido: el de leer_numero. ano: el de la compra o del pago."""
	if leido and leido[1] == ano and leido[2]:
		return None
	return f"{RENTA_21}: Escribe el número como está en la constancia que tiene el proveedor, por ejemplo {SERIE}{ano}-00012."


def error_de_la_entregada(leido, ultima, *, tras_restaurar, administra):
	"""Por qué no se registra ese número. ultima: la última constancia que conoce ERPNext. administra: si quien valida administra los DTE. Uno más
	alto adelanta la numeración de todas las empresas."""
	if not tras_restaurar:
		return (
			f"{RENTA_21}: El número de una constancia anterior se escribe solo al registrar otra vez una operación que se perdió al restaurar un "
			"respaldo. Borra el número: el conector emite la constancia."
		)
	if leido[2] > ultima and not administra:
		return f"{RENTA_21}: La constancia {leido[0]} es posterior a la última que conoce ERPNext. La registra un administrador DTE."
	return None


def msg_ya_registrada(numero, documento):
	return f"{RENTA_21}: La constancia {numero} ya está registrada en {documento}."


def msg_de_otro_proveedor(numero, proveedor):
	return f"{RENTA_21}: La constancia {numero} es de {proveedor}."


def msg_constancia_detenida():
	return (
		"DTE-RENTA-22: La numeración está detenida y el número de una constancia nueva se puede repetir. Deja el documento en borrador hasta "
		"que un técnico la reanude. Si el proveedor ya tiene su constancia, escribe su número."
	)


def msg_anulada_ya_entregada(numero, proveedor):
	return (
		f"DTE-RENTA-20: La constancia {numero} quedó anulada. Si vas a registrar otra vez la operación, escribe ese mismo número. Si la "
		f"operación ya no vale, avísale a {proveedor}, que la tiene."
	)


def error_ultima_constancia(leido, ano, minima):
	"""La que confirma el técnico en «Reanudar numeración». minima: el número al que llegó ERPNext."""
	if leido and leido[1] == ano and leido[2] >= minima:
		return None
	return f"La última constancia de renta debe ser {numero_de(ano, minima)} o una posterior del mismo año."


def numero_de(ano, consecutivo):
	return f"{SERIE}{ano}-{consecutivo:05d}"


# --- Lo que dice ---


def persona(tipo_de_persona, *, domiciliado):
	return f"Persona {'jurídica' if tipo_de_persona == 'Company' else 'natural'} {'' if domiciliado else 'no '}domiciliada"


def base_legal(tipo, quien, *, anticipo):
	"""quien: el de renta_compra.motivo."""
	articulo = renta.tasa(tipo, quien["grupo"], quien["tasas"])[1]
	normal = renta.tasa(tipo, quien["grupo"])[1]
	if not normal:  # la tabla no pide renta y una persona la agregó
		return AGREGADA
	texto = f"CT, {normal}" if articulo == normal else f"CT, {normal}; {articulo}"
	domiciliado = quien["grupo"] in (renta.NATURAL, renta.EMPRESA)
	return f"{texto}, inciso 2" if anticipo and domiciliado and normal == "art. 156" else texto


def _hasta(maximo, nombres):
	"""«a, b y 3 más»: la constancia es de una hoja."""
	caben = [n for i, n in enumerate(nombres) if i == 0 or len(", ".join(nombres[: i + 1])) <= maximo]
	otros = len(nombres) - len(caben)
	return ", ".join(caben) + (f" y {otros} más" if otros else "")


def concepto(nombres, tipo, *, anticipo):
	"""nombres: los de los artículos que se pagan; un anticipo sin orden de compra no tiene."""
	texto = _hasta(MAXIMO_DEL_CONCEPTO, list(dict.fromkeys(nombres))) or tipo
	return f"Anticipo por {texto[0].lower()}{texto[1:]}" if anticipo else texto


def modelo(c):
	"""Lo que la plantilla escribe. c: los datos copiados al retener, más numero, fecha, lineas y sustituye."""
	lineas = c["lineas"]
	total = sum(Decimal(str(f["renta"])) for f in lineas)
	return {
		**c,
		"plantilla": "constancia_renta.html",
		"filas": [
			(
				f["concepto"],
				f["tipo_de_renta"],
				f"${miles(f['base'])}",
				f"{float(f['tasa']):g} %",
				f"${miles(f['renta'])}",
				f["base_legal"],
			)
			for f in lineas
		],
		"base": f"${miles(sum(Decimal(str(f['base'])) for f in lineas))}",
		"renta": f"${miles(total)}",
		"letras": total_en_letras(total).removesuffix(" USD").capitalize()
		+ " dólares de los Estados Unidos de América.",
		"caracter": ANTICIPO if c["domiciliado"] else PAGO_DEFINITIVO,
		"asumida": LA_ASUMIO if c["asume"] else None,
		"declaracion": DECLARACION,
	}


DEVOLUCION, DEVOLUCION_CANCELADA = "devolución parcial de la compra", "la cancelación de una devolución"
CORRECCION = "corrección de lo retenido"


def sustituye(numero, fecha, motivo):
	return f"Reemplaza a la constancia {numero}, del {fecha:%d/%m/%Y}, por {motivo}."


# --- Lo que sigue retenido ---


def restar(montos, quitado):
	"""{categoría: (base, renta)} menos lo revertido, sin las categorías que quedan en cero."""
	queda = {}
	for categoria, (base, retenida) in montos.items():
		menos_base, menos_renta = quitado.get(categoria, (0, 0))
		if retenida > menos_renta:
			queda[categoria] = (base - menos_base, retenida - menos_renta)
	return queda


def repartir(propia, anticipos, revertida):
	"""Qué parte de lo que revierten las devoluciones de una compra le toca a la constancia de la compra y qué parte, a la de cada
	anticipo, que se toca solo cuando la de la compra ya quedó en cero. Todos: {categoría: (base, renta)}; anticipos: {pago: ellos}."""
	reparto = {None: {}} | {pago: {} for pago in anticipos}
	for categoria, (base, retenida) in revertida.items():
		for pago, montos in ((None, propia), *anticipos.items()):
			tiene_base, tiene_renta = montos.get(categoria, (0, 0))
			parte = min(base, tiene_base), min(retenida, tiene_renta)
			if any(parte):
				reparto[pago][categoria] = parte
			base, retenida = base - parte[0], retenida - parte[1]
	return reparto


# --- Entregarla ---


def por_entregar(*, con_firma, correo):
	"""El estado que la detiene, o None si sale por correo."""
	if not con_firma:
		return FALTA_FIRMA
	return None if correo else POR_ENTREGAR


def acciones(estado, *, puede_firmar, fallo=False, con_pdf=True):
	"""con_pdf: la que el proveedor ya tenía se registra sin su PDF. fallo: el último intento de generarla o de enviarla terminó en error."""
	if estado == POR_GENERAR and fallo:
		return [GENERAR]
	if estado in SIN_PDF or estado == ANULADA or not con_pdf:
		return []
	if estado == FALTA_FIRMA:
		return [IMPRIMIR, ADJUNTAR] if puede_firmar else [IMPRIMIR]
	if estado == REEMPLAZADA:
		return [IMPRIMIR]
	return [IMPRIMIR, REENVIAR, ENTREGAR] if estado in SIN_ENTREGAR and puede_firmar else [IMPRIMIR, REENVIAR]


def extension_de_la_firmada(contenido):
	"""pdf, jpg o png según los primeros bytes, no según el nombre; None si es otra cosa."""
	return next((ext for inicio, ext in FIRMADAS.items() if contenido.startswith(inicio)), None)


AGREGAR_CUENTA = '<a href="/app/email-account/new"><u>Agregar la cuenta</u></a>'


ENVIAR_POR_CORREO, REENVIAR_POR_CORREO = "Enviar por correo", "Reenviar por correo"
LINEAS = {
	ESPERA_SELLO: ("espera el sello de la factura de sujeto excluido", "blue"),
	POR_GENERAR: ("generando el PDF…", "blue"),
	FALTA_FIRMA: ("falta firmarla", "orange"),
	POR_ENTREGAR: ("falta entregarla, porque el proveedor no tiene correo", "orange"),
	ENVIANDO: ("enviando el correo…", "blue"),
	ENVIADA: ("enviada", "green"),
	ENTREGADA: ("entregada", "green"),
	IMPRESA: ("impresa, sin marcar como entregada", "orange"),
	REEMPLAZADA: ("reemplazada", "orange"),
	ANULADA: ("anulada", "gray"),
}


def linea_de_estado(nombre, estado, motivo=None, *, tiene_cuenta=True, puede_crearla=False):
	"""(texto, color) de lo que el formulario de la compra o del pago dice de su constancia. motivo: por qué falló el último intento. Los otros
	dos: si hay una cuenta de correo de salida y si quien mira puede crearla."""
	if estado == ERROR_AL_ENVIAR and not tiene_cuenta:
		resolver = AGREGAR_CUENTA if puede_crearla else "Pídala al técnico."
		texto, color = (
			f"no se envió, porque ERPNext no tiene una cuenta de correo de salida. {resolver}",
			"red",
		)
	elif estado == ERROR_AL_ENVIAR:
		texto, color = f"no se envió. {motivo or ''}".strip(), "red"
	elif estado == POR_GENERAR and motivo:
		texto, color = f"no se pudo generar el PDF. {motivo}", "red"
	else:
		texto, color = LINEAS[estado]
	return f"Constancia {nombre}: {texto}", color


def aviso_sin_entregar(nombre, proveedor, estado, motivo=None):
	"""DTE-RENTA-09."""
	que_falta = {
		FALTA_FIRMA: "no tiene firma. Imprímala, fírmela y adjúntela escaneada con «Adjuntar firmada». Para que las siguientes salgan solas, "
		"cargue la imagen de la firma en el Emisor DTE.",
		POR_ENTREGAR: "no se puede enviar: el proveedor no tiene correo. Escriba uno con «Enviar por correo», o imprímala, entréguela "
		"y elija «Marcar como entregada».",
		ERROR_AL_ENVIAR: f"no se pudo enviar: {(motivo or '')[:300]}. Revise el correo y envíela de nuevo.",
		POR_GENERAR: f"no se pudo generar: {(motivo or '')[:300]}. El conector lo reintenta cada 5 minutos. Si no se resuelve, pida al técnico "
		"que revise el Chrome que genera los PDF.",
	}[estado]
	return (
		f"DTE-RENTA-09: La constancia {nombre} de {proveedor} {que_falta} El Código Tributario pide entregarla al retener (art. 145), y no "
		"hacerlo tiene multa (art. 244, literal j)."
	)


def correo(empresa, nombre, monto):
	"""(asunto, texto) del correo que la lleva."""
	return (
		f"Constancia de retención de renta {nombre} de {empresa}",
		f"{empresa} le envía la constancia de los ${miles(monto)} que le retuvo de Impuesto sobre la Renta. Guárdela: es el comprobante de "
		"esa retención.",
	)


def msg_recuperar(proveedor, nombre):
	return (
		f"DTE-RENTA-20: La constancia {nombre} quedó anulada. {proveedor} puede tenerla en papel y no tiene correo registrado: "
		"avísale que ya no vale."
	)


def correo_de_anulacion(empresa, nombre, documento):
	return (
		f"Constancia de retención de renta {nombre} anulada",
		f"{empresa} le informa que la constancia de retención de renta {nombre} ya no vale, porque la operación que la originó ({documento}) "
		"se anuló o se devolvió por completo. No la use en su declaración.",
	)


def error_firma_publica(url):
	if url and url.startswith("/files/"):
		return (
			"La imagen de la firma es un archivo público: cualquiera que conozca su dirección la puede descargar. Quítela y súbala otra "
			"vez como archivo privado."
		)
	return None
