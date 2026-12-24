"""La renta en una compra o en un anticipo (ESP-016): qué se retiene en cada línea, por qué, y lo que se avisa."""

import datetime
from decimal import Decimal

from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.reglas.documento import DOS, faltan_del_proveedor, miles, r

AQUI, DESDE_EL_EXTERIOR = "En El Salvador", "Desde el exterior"
LUGARES = (AQUI, DESDE_EL_EXTERIOR)
ASUMIDA = "Renta asumida por la empresa"
QUITADA = "Sin retención: se quitó en esta compra"
RENTA_04 = "DTE-RENTA-04"
EN_EL_PROVEEDOR, EN_LA_DIRECCION = "el proveedor", "la dirección del proveedor"
DATOS_DE_LA_CONSTANCIA = (
	("pais", "su país", EN_LA_DIRECCION),
	("numero", "su número de identificación", EN_EL_PROVEEDOR),
	("domicilio", "su domicilio", EN_LA_DIRECCION),
	("distrito", "el distrito de su dirección", EN_LA_DIRECCION),
)

CATEGORIAS = {renta.nombre_de_la_categoria(tipo): tipo for tipo in renta.TASAS}


def tipo_que_retiene(tipo_del_articulo, lugar=None):
	"""El tipo de renta de una línea, o None si no lleva retención. lugar: dónde se prestó un servicio con convenio."""
	if tipo_del_articulo == renta.SERVICIOS and lugar == DESDE_EL_EXTERIOR:
		return renta.DESDE_EL_EXTERIOR
	return tipo_del_articulo if tipo_del_articulo in renta.TASAS else None


def pregunta_el_lugar(tipo_del_articulo, *, con_certificado):
	return tipo_del_articulo == renta.SERVICIOS and con_certificado


def es_bien(tipo_del_articulo, *, con_inventario):
	return tipo_del_articulo == renta.NINGUNO or bool(con_inventario and not tipo_del_articulo)


# --- El motivo de la tasa ---


def motivo(tipo, quien):
	"""Por qué la línea lleva esa tasa. quien: grupo, el de renta.GRUPOS; tasas, las del convenio que se le aplica, o None; hasta,
	cuándo vence su certificado; convenio y pais, sus nombres; asistencia, si su país es de renta.ASISTENCIA; lugar, el que nombra la lista del
	MH; ano, el de la lista; razon, la de renta.paraiso_propuesto; y motivo, el que escribió una persona."""
	porcentaje, articulo = renta.tasa(tipo, quien["grupo"], quien["tasas"])
	return f"{porcentaje:g} %: {_por_que(tipo, porcentaje, articulo, quien)}"


def _por_que(tipo, porcentaje, articulo, quien):
	grupo = quien["grupo"]
	if grupo in (renta.NATURAL, renta.EMPRESA):
		return f"{grupo.lower()}, {articulo or 'sin retención en este tipo de renta'}"
	if tipo == renta.BIEN_EN_EL_PAIS:
		return f"bien que ya estaba en el país, {articulo}"
	normal = renta.TASAS[tipo][grupo]
	if porcentaje < normal[0]:
		return f"{articulo}, certificado válido hasta el {quien['hasta']:%d/%m/%Y}"
	if normal[0] < renta.TASAS[renta.SERVICIOS][grupo][0]:
		return f"tasa reducida, {articulo}"
	return _por_paraiso(quien) if grupo == renta.PARAISO else _por_no_domiciliado(quien)


def _por_paraiso(quien):
	if quien["motivo"]:
		return f"paraíso fiscal, {quien['motivo'][0].lower()}{quien['motivo'][1:]}"
	return (
		f"dirección en {quien['lugar']}, lista del MH para {quien['ano']}"
		if quien["lugar"]
		else "paraíso fiscal"
	)


def _por_no_domiciliado(quien):
	if not quien["pais"]:
		return "no domiciliado; su dirección no dice el país"
	if quien["asistencia"]:
		return f"domiciliada en {quien['pais']}, país con convenio"
	if quien["tasas"]:
		return f"domiciliada en {quien['pais']}; el convenio no baja este tipo de renta"
	if quien["convenio"]:
		return f"domiciliada en {quien['pais']}, sin certificado vigente"
	return f"no domiciliado; {quien['motivo'] or quien['razon']}"


# --- Lo esperado y lo retenido ---


def esperada(lineas, quien):
	"""La renta que pide la tabla. lineas: [(tipo de renta o None, monto sin IVA)]. ERPNext redondea la de cada tipo."""
	bases = {}
	for tipo, monto in lineas:
		if tipo:
			bases[tipo] = bases.get(tipo, 0) + monto
	return sum(
		(
			r(base * Decimal(str(renta.tasa(tipo, quien["grupo"], quien["tasas"])[0])) / 100)
			for tipo, base in bases.items()
		),
		Decimal(0),
	)


def _montos(real, pide):
	return f"${miles(real)} y la tabla de tasas pide ${miles(pide)}"


def aviso_distinta(real, pide, cambiadas, *, con_anticipo):
	"""DTE-RENTA-03, o None. cambiadas: las líneas en que una persona cambió la retención propuesta."""
	if abs(real - pide) <= DOS and not cambiadas:
		return None
	partes = [f"DTE-RENTA-03: La renta de esta compra es de {_montos(real, pide)}."]
	if cambiadas:
		partes.append(f"Se cambió la retención de: {'; '.join(cambiadas)}.")
	elif con_anticipo:
		partes.append("La diferencia puede venir de un anticipo que se asignó solo en parte.")
	return " ".join([*partes, "Revise el cambio. Puede validar igual."])


def aviso_devolucion_distinta(real, pide):
	"""DTE-RENTA-03 de una devolución, o None. pide: la parte que le toca de lo que retuvo la compra."""
	if abs(real - pide) <= DOS:
		return None
	return (
		f"DTE-RENTA-03: Esta devolución revierte ${miles(real)} de renta y a lo devuelto le tocan ${miles(pide)}, según lo que retuvo "
		"la compra. Revise las retenciones de las dos. Puede validar igual."
	)


# --- Avisos y errores ---


def error_devuelve_de_mas(tipo, revierte, queda, *, devoluciones):
	"""DTE-RENTA-19, o None. queda: lo que retuvo la compra menos lo que ya revirtieron sus otras devoluciones; devoluciones: cuántas son
	con esta, porque cada una redondea su renta al centavo."""
	if revierte - queda <= DOS * devoluciones:
		return None
	return (
		f"DTE-RENTA-19: Esta devolución revierte ${miles(revierte)} de renta por «{tipo}» y de la compra quedan ${miles(max(queda, 0))} por "
		"revertir. Corrija la cantidad o el precio de las líneas."
	)


def error_anticipo_usado(compras):
	"""DTE-RENTA-18, o None. compras: las validadas que ya descontaron la renta del anticipo."""
	if not compras:
		return None
	return (
		f"DTE-RENTA-18: La renta de este anticipo ya se descontó en: {', '.join(compras)}. Sin el anticipo, esa parte quedaría sin retener. "
		"Cancele primero esos documentos y después el anticipo."
	)


def error_datos_del_proveedor(proveedor, datos, enlaces):
	"""DTE-RENTA-01, o None. datos: {campo de DATOS_DE_LA_CONSTANCIA: su valor}; enlaces: {dónde se llena: su enlace}."""
	faltan = faltan_del_proveedor(
		datos, [(campo, nombre, enlaces[donde]) for campo, nombre, donde in DATOS_DE_LA_CONSTANCIA]
	)
	return faltan and (
		f"DTE-RENTA-01: Este documento lleva retención de renta, y la constancia (Código Tributario, art. 145) lleva los datos de "
		f"{proveedor}: {faltan}"
	)


def aviso_sin_tipo(articulos):
	"""DTE-RENTA-02, o None."""
	if not articulos:
		return None
	return (
		f"DTE-RENTA-02: Sin inventario y sin «Tipo de renta»: {', '.join(articulos)}. Si es un servicio, un alquiler o una licencia, elija el "
		"tipo en el artículo. Si no lleva renta, elija «Ninguno: es un bien»."
	)


def aviso_anticipo_sin_asignar(anticipos):
	"""DTE-RENTA-04, o None. anticipos: [(pago, renta que retuvo)]."""
	if not anticipos:
		return None
	pagos = " y ".join(f"{pago} (${miles(monto)})" for pago, monto in anticipos)
	return (
		f"{RENTA_04}: Hay anticipos a este proveedor que ya retuvieron renta y no están asignados a esta compra: {pagos}. Si son de esta "
		"compra, asígnelos en «Anticipos»: si no, la renta se retiene dos veces."
	)


def aviso_anticipo_de_otro_tipo(tipo, anticipo, lineas):
	"""DTE-RENTA-04, o None. anticipo y lineas: el monto del anticipo asignado y el de las líneas de ese tipo de renta."""
	if anticipo - lineas <= DOS:
		return None
	return (
		f"{RENTA_04}: El anticipo asignado es de ${miles(anticipo)} por «{tipo}» y la compra tiene ${miles(lineas)} de ese tipo de renta. "
		"ERPNext solo descuenta el anticipo de las líneas de su mismo tipo, y retiene de más. Corrija el tipo de renta del artículo o del "
		"anticipo."
	)


AVISO_INTERESES = (
	"DTE-RENTA-06: Son intereses a una empresa del país y no se les retiene renta. Si son rendimientos de capitales invertidos o de títulos "
	"valores, el Código Tributario, art. 156-B, pide 10 %. Consulte al contador."
)
AVISO_DESDE_EL_EXTERIOR = (
	"DTE-RENTA-07: Un servicio con convenio queda en 0 % porque se prestó desde el exterior. Confirme que nadie vino a El Salvador a "
	"prestarlo, y guarde el contrato y una prueba de dónde se trabajó."
)


def aviso_falta_la_lista(ano, ano_de_la_lista):
	"""DTE-RENTA-08, o None si la lista es la de ese año. ESP-016: la del MH vale para un solo año."""
	if ano == ano_de_la_lista:
		return None
	return (
		f"DTE-RENTA-08: El conector no tiene la lista de paraísos fiscales del MH para {ano} y usa la de {ano_de_la_lista}. Pida al técnico "
		"que actualice el conector."
	)


def aviso_bien_en_el_pais(articulos):
	"""DTE-RENTA-14, o None: bienes comprados a un no domiciliado con dirección en El Salvador."""
	if not articulos:
		return None
	return (
		f"DTE-RENTA-14: El proveedor no está domiciliado y su dirección es de El Salvador. Si ya estaba en el país: {', '.join(articulos)}, "
		f"elija en la línea la categoría de retención «{renta.nombre_de_la_categoria(renta.BIEN_EN_EL_PAIS)}», que lleva "
		f"{renta.TASAS[renta.BIEN_EN_EL_PAIS][renta.NO_DOMICILIADO][0]} %."
	)


def _dos_anos_despues(fecha):
	dia = 28 if (fecha.month, fecha.day) == (2, 29) else fecha.day
	return datetime.date(fecha.year + 2, fecha.month, dia)


def aviso_otro_mes(monto, retenida, hoy):
	"""DTE-RENTA-10, o None. retenida: la fecha en que se retuvo; hoy: la de la devolución o de la cancelación. El plazo de los arts. 104 y
	212 corre desde el pago al MH, que es posterior: contarlo desde la retención nunca pasa del límite."""
	if not monto or (retenida.year, retenida.month) >= (hoy.year, hoy.month):
		return None
	return (
		f"DTE-RENTA-10: La renta de ${miles(monto)} se retuvo el {retenida:%d/%m/%Y}, en un mes anterior, y pudo haberse declarado. No la "
		"reste en el F14 de este mes. El contador presenta la declaración modificatoria y pide la devolución por escrito al MH, a más "
		f"tardar el {_dos_anos_despues(retenida):%d/%m/%Y}."
	)


AVISO_ASUMIDA_CON_FSEE = (
	"La empresa no puede asumir la renta en una compra con factura de sujeto excluido: ese documento la resta del total que se le paga al "
	"proveedor. La casilla se quitó."
)
AVISO_ASUMIDA_EN_ANTICIPO = (
	"La empresa asume la renta de este proveedor, pero un anticipo se la descuenta. Si cobra el monto completo, registre la compra con «Está "
	"pagado» en vez de un anticipo."
)
SIN_TIPO_EN_EL_ANTICIPO = (
	"Elija el «Tipo de renta» de este anticipo: la renta se retiene al pagarlo (Código Tributario, art. 156). Si paga un bien, elija "
	"«Ninguno: es un bien»."
)
