"""La constancia de retención de renta (Código Tributario, art. 145; ESP-016): qué dice, en qué estado queda y cuánto sigue retenido
después de una devolución."""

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
	IMPRESA,
	REEMPLAZADA,
	ANULADA,
)
SIN_VALOR = (REEMPLAZADA, ANULADA)
SIN_PDF = (ESPERA_SELLO, POR_GENERAR)
LLEGO_AL_PROVEEDOR = (ENVIANDO, ENVIADA, IMPRESA)

ANTICIPO = "Anticipo del Impuesto sobre la Renta del sujeto de retención."
PAGO_DEFINITIVO = "Pago definitivo del Impuesto sobre la Renta."
AGREGADA = "Agregada por el agente de retención"
LA_ASUMIO = "La renta no se descontó del pago: la asumió el agente de retención."
DECLARACION = (
	"El agente de retención hace constar que retuvo la cantidad indicada, y entrega esta constancia al sujeto de retención en cumplimiento "
	"del artículo 145 del Código Tributario."
)

IMPRIMIR, REENVIAR, ADJUNTAR = "imprimir", "reenviar", "adjuntar_firmada"
FIRMADAS = {b"%PDF": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG": "png"}
ERROR_ARCHIVO_FIRMADO = "Adjunte la constancia firmada y escaneada en PDF, JPG o PNG."


def es_constancia(nombre):
	return nombre.startswith(SERIE)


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


def sustituye(numero, fecha, *, devolucion):
	motivo = "devolución parcial de la compra" if devolucion else "la cancelación de una devolución"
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


def acciones(estado, *, puede_firmar):
	if estado in SIN_PDF or estado == ANULADA:
		return []
	if estado == FALTA_FIRMA:
		return [IMPRIMIR, ADJUNTAR] if puede_firmar else [IMPRIMIR]
	return [IMPRIMIR] if estado == REEMPLAZADA else [IMPRIMIR, REENVIAR]


def extension_de_la_firmada(contenido):
	"""pdf, jpg o png según los primeros bytes, no según el nombre; None si es otra cosa."""
	return next((ext for inicio, ext in FIRMADAS.items() if contenido.startswith(inicio)), None)


def aviso_sin_entregar(nombre, proveedor, estado, motivo=None):
	"""DTE-RENTA-09."""
	que_falta = {
		FALTA_FIRMA: "no tiene firma. Imprímala, fírmela y adjúntela escaneada con «Adjuntar firmada». Para que las siguientes salgan solas, "
		"cargue la imagen de la firma en el Emisor DTE.",
		POR_ENTREGAR: "no se puede enviar: el proveedor no tiene correo. Imprímala y entréguela, o escriba el correo con «Reenviar por "
		"correo».",
		ERROR_AL_ENVIAR: f"no se pudo enviar: {(motivo or '')[:300]}. Revise el correo y use «Reenviar por correo».",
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
