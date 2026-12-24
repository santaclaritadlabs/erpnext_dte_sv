"""Retención de renta (ESP-016): cuánto se retiene según qué se compra y a quién, los paraísos fiscales de la lista del MH y los
convenios para evitar la doble tributación."""

import dataclasses
import datetime
import json
import unicodedata

from erpnext_dte_sv.reglas.catalogos import CARPETA
from erpnext_dte_sv.reglas.formatos import PERSONA_JURIDICA, PERSONA_NATURAL, TIPO_DUI

# Tipos de renta: los del artículo, y dos que solo el conector pone en una línea.
SERVICIOS = "Servicios"
INMUEBLES = "Alquiler de inmuebles"
INTERESES = "Intereses"
INTANGIBLES = "Licencias, marcas y otros intangibles"
EQUIPO = "Alquiler de equipo industrial, comercial o científico"
PELICULAS = "Derechos de películas, música y televisión"
TRANSPORTE = "Transporte internacional"
SEGUROS = "Seguros y fianzas del exterior autorizados por la Superintendencia del Sistema Financiero"
FINANCIAMIENTO = "Financiamiento de una institución calificada por el Banco Central de Reserva"
NINGUNO = "Ninguno: es un bien"
DESDE_EL_EXTERIOR = "Servicios prestados desde el exterior"
BIEN_EN_EL_PAIS = "Bien que ya estaba en el país"

# Grupos del proveedor. Cada convenio suma el suyo.
NATURAL = "Persona natural del país"
EMPRESA = "Empresa del país"
NO_DOMICILIADO = "No domiciliado"
PARAISO = "Paraíso fiscal"
GRUPOS = (NATURAL, EMPRESA, NO_DOMICILIADO, PARAISO)

NADA = (0, "")
_156, _156A, _156B = (10, "art. 156"), (10, "art. 156-A a)"), (5, "art. 156-A b)")
_158, _158A = (20, "art. 158"), (25, "art. 158-A")
# {tipo de renta: (tasa en porcentaje, artículo del Código Tributario) de cada uno de los GRUPOS}
_FILAS = {
	SERVICIOS: (_156, NADA, _158, _158A),
	INMUEBLES: (_156, NADA, _158, _158A),
	INTERESES: (_156, NADA, _158, _158A),
	INTANGIBLES: (_156A, _156B, _158, _158A),
	EQUIPO: (_156A, _156B, _158, _158A),
	PELICULAS: (_156A, _156B, (5, "art. 158 d)"), (5, "art. 158-A d)")),
	TRANSPORTE: (_156, NADA, (5, "art. 158 a)"), (5, "art. 158-A d)")),
	SEGUROS: (NADA, NADA, (5, "art. 158 b)"), (5, "art. 158-A d)")),
	FINANCIAMIENTO: (NADA, NADA, (10, "art. 158 c)"), (10, "art. 158-A d)")),
	DESDE_EL_EXTERIOR: (NADA, NADA, _158, _158A),
	# El art. 158-A a) saca los bienes del 25 %, no del art. 158.
	BIEN_EN_EL_PAIS: (NADA, NADA, _158, _158),
}
TASAS = {tipo: dict(zip(GRUPOS, fila, strict=True)) for tipo, fila in _FILAS.items()}
TIPOS_DEL_ARTICULO = (*(t for t in TASAS if t not in (DESDE_EL_EXTERIOR, BIEN_EN_EL_PAIS)), NINGUNO)
TIPOS_DE_UN_CONVENIO = tuple(t for t in TASAS if t != BIEN_EN_EL_PAIS)

# Convenio centroamericano de asistencia entre administraciones: evita el 25 % (art. 158-A b), no baja la tasa del art. 158.
ASISTENCIA = ("CR", "GT", "HN", "NI")
VIGENCIA_DE_LAS_TASAS = ("2000-01-01", "2099-12-31")
AVISO_DEL_CERTIFICADO = 30  # días antes de que venza

RENTA_05, RENTA_12, RENTA_15 = "DTE-RENTA-05", "DTE-RENTA-12", "DTE-RENTA-15"


def tasa(tipo, grupo, convenio=None):
	"""(tasa, artículo) de un tipo de renta. convenio: {tipo de renta: (tasa, artículo)} del que se aplica al proveedor, que
	entonces es un NO_DOMICILIADO: queda la menor de las dos."""
	normal = TASAS[tipo][grupo]
	del_convenio = (convenio or {}).get(tipo)
	return del_convenio if del_convenio and del_convenio[0] < normal[0] else normal


def grupo(tipo_de_persona, *, domiciliado, paraiso):
	if domiciliado:
		return EMPRESA if tipo_de_persona == PERSONA_JURIDICA else NATURAL
	return PARAISO if paraiso else NO_DOMICILIADO


def nombre_de_la_categoria(tipo):
	"""La categoría de retención de ERPNext de un tipo de renta."""
	return f"Renta: {tipo}"


def nombre_del_grupo(convenio):
	return f"Convenio con {convenio}"


# --- F14 ---

F14_VERSION = 17


@dataclasses.dataclass(frozen=True)
class Fila:
	"""Una fila del F14. casillas: proveedores, monto sujeto e impuesto retenido. de: {grupo: tipos de renta} que van en ella.
	interpretacion: el nombre de la fila no dice el caso con exactitud, y el contador la confirma."""

	numero: int
	concepto: str
	casillas: tuple
	de: dict
	interpretacion: bool = False


_DERECHOS = (INTANGIBLES, EQUIPO, PELICULAS)


def _no_domiciliados(*tipos):
	return {NO_DOMICILIADO: tipos, PARAISO: tipos}


# En qué fila va cada retención. Para cambiar una basta con esta tabla y su prueba.
F14 = (
	Fila(
		31,
		"Servicios sin dependencia laboral",
		(60, 106, 152),
		{NATURAL: (SERVICIOS, TRANSPORTE)},
		interpretacion=True,
	),
	Fila(35, "Servicios de arrendamiento a personas naturales", (68, 114, 160), {NATURAL: (INMUEBLES,)}),
	Fila(
		42,
		"Uso o concesión de uso de derechos de bienes tangibles e intangibles (persona natural)",
		(80, 126, 174),
		{NATURAL: _DERECHOS},
		interpretacion=True,
	),
	Fila(
		43,
		"Uso o concesión de uso de derechos de bienes tangibles e intangibles (empresa)",
		(82, 128, 176),
		{EMPRESA: _DERECHOS},
		interpretacion=True,
	),
	Fila(
		44,
		"Operaciones de renta y asimiladas (rendimiento de capitales, títulos valores, otros)",
		(84, 130, 178),
		{NATURAL: (INTERESES,), EMPRESA: (INTERESES,)},
		interpretacion=True,
	),
	Fila(
		66,
		"Rendimiento de capitales invertidos, títulos valores, otros",
		(232, 268, 302),
		{NO_DOMICILIADO: (INTERESES,)},
		interpretacion=True,
	),
	Fila(
		67,
		"Uso o concesión de uso de derechos de bienes tangibles e intangibles a no domiciliados",
		(234, 270, 304),
		{NO_DOMICILIADO: (INTANGIBLES, EQUIPO)},
	),
	Fila(
		69,
		"Rentas obtenidas en el país por personas no domiciliadas",
		(238, 274, 308),
		{NO_DOMICILIADO: (INMUEBLES, BIEN_EN_EL_PAIS), PARAISO: (BIEN_EN_EL_PAIS,)},
	),
	Fila(
		70,
		"Servicios utilizados en el país por actividades originadas en el exterior",
		(240, 276, 310),
		{NO_DOMICILIADO: (SERVICIOS, DESDE_EL_EXTERIOR)},
	),
	Fila(72, "Transporte internacional", (244, 280, 314), _no_domiciliados(TRANSPORTE)),
	Fila(73, "Aseguradoras, reaseguradoras y afianzadoras", (246, 282, 316), _no_domiciliados(SEGUROS)),
	Fila(
		74, "Financiamiento por instituciones financieras", (248, 284, 318), _no_domiciliados(FINANCIAMIENTO)
	),
	Fila(75, "Películas, videos, telenovelas y similares", (250, 286, 320), _no_domiciliados(PELICULAS)),
	Fila(
		76,
		"Personas constituidas, domiciliadas o residentes en países con regímenes fiscales preferentes o paraísos fiscales",
		(252, 288, 322),
		{PARAISO: (SERVICIOS, DESDE_EL_EXTERIOR, INMUEBLES, INTERESES, INTANGIBLES, EQUIPO)},
	),
)
SIN_FILA = "Sin fila asignada"
DE_OTRO_MES = "Devoluciones de un mes anterior"
CANCELADAS = "Canceladas en un mes posterior"
YA_NO_COINCIDE = "No está en las filas de arriba: si este mes ya se declaró, lo declarado ya no coincide"
NO_SE_RESTA = "No se resta: se pide por escrito con la declaración modificatoria (art. 212)"


def fila_del_f14(grupo, tipo):
	"""El número de la fila, o None si la tabla no prevé esa retención. El grupo de un convenio cuenta como no domiciliado: cambia la
	tasa, no la fila."""
	if grupo and grupo.startswith(nombre_del_grupo("")):
		grupo = NO_DOMICILIADO
	return next((f.numero for f in F14 if tipo in f.de.get(grupo, ())), None)


def resumen_del_f14(retenciones):
	"""Una línea por fila con cuántos proveedores, el monto y el impuesto, para copiarlos. retenciones: fila, proveedor, base, renta y
	aparte, si no va en su fila: DE_OTRO_MES o CANCELADAS."""
	sumas = {}
	for x in retenciones:
		donde = x["aparte"] or x["fila"] or SIN_FILA
		de_la_fila = sumas.setdefault(donde, {})
		base, monto = de_la_fila.get(x["proveedor"], (0, 0))
		de_la_fila[x["proveedor"]] = (base + x["base"], monto + x["renta"])
	conceptos = [(f.numero, f.concepto, f.casillas) for f in F14]
	conceptos += [
		(SIN_FILA, "El contador decide dónde va", None),
		(DE_OTRO_MES, NO_SE_RESTA, None),
		(CANCELADAS, YA_NO_COINCIDE, None),
	]
	lineas = []
	for donde, concepto, casillas in conceptos:
		# Lo que se devolvió completo en el mismo mes no se declara.
		quedan = [suma for suma in sumas.get(donde, {}).values() if any(suma)]
		if quedan:
			lineas.append(
				{
					"fila": str(donde),
					"concepto": concepto,
					"proveedores": len(quedan),
					"base": sum(base for base, _ in quedan),
					"renta": sum(monto for _, monto in quedan),
					"casillas": ", ".join(map(str, casillas)) if casillas else "",
				}
			)
	return lineas


def filas_a_la_vista():
	"""Las filas del F14, para «Formato del MH»."""
	return [
		(
			f"Fila {f.numero} del F14, versión {F14_VERSION}",
			f"{f.concepto}; casillas {', '.join(map(str, f.casillas))}; "
			+ "; ".join(f"{grupo}: {', '.join(tipos)}" for grupo, tipos in f.de.items())
			+ ("; interpretación, la confirma el contador" if f.interpretacion else ""),
		)
		for f in F14
	]


# --- Paraísos fiscales ---


def _comparable(texto):
	"""Solo sus letras y números: sin espacios, puntos, tildes ni mayúsculas."""
	return "".join(c for c in unicodedata.normalize("NFD", texto or "") if c.isalnum()).casefold()


def listas():
	"""Las listas del MH que trae el conector, {año: lista}."""
	leidas = (json.loads(p.read_bytes()) for p in CARPETA.glob("regimenes_preferentes_*.json"))
	return {lista["ano"]: lista for lista in leidas}


def lista_del_ano(por_ano, ano):
	"""La del año; si falta, la última anterior, o la primera que haya."""
	return por_ano[max((a for a in por_ano if a <= ano), default=min(por_ano))]


def ofrece_paraiso(codigo, *, domiciliado, con_convenio):
	"""Si la ficha del proveedor muestra «Es de un paraíso fiscal»: donde puede cambiar su tasa."""
	return bool(
		codigo and codigo != "SV" and not domiciliado and codigo not in ASISTENCIA and not con_convenio
	)


def lugar_en_la_lista(lista, codigo, estado):
	"""El país o la parte del país que nombra la lista, o None. codigo: el ISO del país; estado: como lo escribió una persona en la
	dirección."""
	if completo := lista["completos"].get(codigo):
		return completo
	escrito = _comparable(estado)
	partes = lista["partes"].get(codigo, {})
	return next(
		(p for p, formas in partes.items() if escrito and escrito in map(_comparable, (p, *formas))), None
	)


def paraiso_propuesto(lista, codigo, pais, estado):
	"""(si la dirección está en la lista, la razón). pais: su nombre; codigo y estado: los de lugar_en_la_lista."""
	if lugar := lugar_en_la_lista(lista, codigo, estado):
		return True, f"{lugar} está en la lista del MH para {lista['ano']}"
	en_parte = codigo in lista["partes"]
	if en_parte and not _comparable(estado):
		return (
			False,
			f"La dirección no dice el estado, y la lista del MH para {lista['ano']} nombra una parte de {pais}",
		)
	return False, f"{estado.strip() if en_parte else pais} no está en la lista del MH para {lista['ano']}"


def error_sin_motivo(razon):
	return (
		f"Escriba por qué cambia «Es de un paraíso fiscal». El conector propuso otra respuesta: {razon}. Por ejemplo: "
		"«Constituida en Delaware»."
	)


def aviso_contradice(proveedor, razon, motivo):
	"""La dirección cambió y la casilla quedó como la puso una persona."""
	return (
		f"Revise «Es de un paraíso fiscal» de {proveedor}: {razon}, pero la casilla sigue como la dejó una persona, con el "
		f"motivo «{motivo}»."
	)


def aviso_constitucion(estado, pais):
	"""DTE-RENTA-16: el MH lista solo una parte del país y la casilla quedó sin marcar."""
	donde = f"está en {estado.strip()}" if _comparable(estado) else "no dice el estado"
	return (
		f"DTE-RENTA-16: Su dirección {donde}, y el MH solo nombra una parte de {pais} en su lista de paraísos fiscales. ¿Se "
		"constituyó en otro estado, o tiene un régimen especial, como un holding, un trust o una IBC? Muchas empresas de "
		"Estados Unidos se constituyen en Delaware. Si es así, marque «Es de un paraíso fiscal» y escriba el motivo."
	)


def aviso_persona_como_empresa(proveedor, tipo_de_persona, *, domiciliado, documento, nrc):
	"""DTE-RENTA-17, o None. ERPNext crea cada proveedor como persona jurídica."""
	if tipo_de_persona == PERSONA_NATURAL or not domiciliado or (documento != TIPO_DUI and nrc):
		return None
	pista = "se identifica con DUI" if documento == TIPO_DUI else "no tiene NRC"
	return (
		f"DTE-RENTA-17: {proveedor} figura como empresa y {pista}. Si es una persona, cambie «Tipo de proveedor» a «Persona "
		f"natural»: sus servicios llevan {TASAS[SERVICIOS][NATURAL][0]} % de renta."
	)


ASUNTO_LISTA_NUEVA = f"[{RENTA_12}] Proveedores que revisar con la lista nueva de paraísos fiscales"


def aviso_lista_nueva(lista, cambian, a_mano):
	"""DTE-RENTA-12, o None si no hay a quién revisar. cambian y a_mano: los nombres de los proveedores."""
	if not cambian and not a_mano:
		return None
	partes = [
		f"{RENTA_12}: El conector ya usa la lista de regímenes fiscales preferentes del MH para {lista['ano']} ({lista['guia']})."
	]
	if cambian:
		partes.append(
			f"Con ella cambia la propuesta de «Es de un paraíso fiscal» de: {', '.join(cambian)}. Abra y guarde cada uno para "
			"aplicarla."
		)
	if a_mano:
		partes.append(
			f"Una persona cambió la casilla de: {', '.join(a_mano)}. Revise si su motivo sigue vigente."
		)
	return " ".join(partes)


# --- Convenios ---


def certificado_vigente(archivo, emision, hasta, fecha):
	return bool(archivo and emision and hasta and emision <= fecha <= hasta)


def vence_propuesto(emision):
	"""Un año después de la emisión, el plazo que indica la Agencia Tributaria de España."""
	try:
		return emision.replace(year=emision.year + 1)
	except ValueError:  # 29 de febrero
		return datetime.date(emision.year + 1, 2, 28)


def error_certificado(convenio, archivo, emision, hasta):
	"""Lo que falta o no cuadra al marcar «Aplicar el convenio con <país>», o None."""
	if not archivo or not emision:
		return (
			f"Para aplicar el convenio con {convenio}, adjunte el certificado de residencia fiscal del proveedor y escriba su "
			"fecha de emisión. Mientras no llega, deje la casilla sin marcar: se retiene la tasa normal."
		)
	if archivo.startswith("/files/"):
		return "Suba el certificado de residencia fiscal como archivo privado."
	if hasta and hasta < emision:
		return "El certificado de residencia fiscal no puede vencer antes de su fecha de emisión."
	return None


def aviso_certificado(proveedor, convenio, hasta, hoy):
	"""(asunto, texto) de DTE-RENTA-15 desde 30 días antes de que venza el certificado, o None."""
	dias = (hasta - hoy).days
	if dias > AVISO_DEL_CERTIFICADO:
		return None
	cuando = "venció" if dias < 0 else "vence"
	que = f"certificado de residencia fiscal {cuando} el {hasta:%d/%m/%Y}"
	return (
		f"[{RENTA_15}] Un {que}",
		f"{RENTA_15}: El {que}. Pida uno nuevo a {proveedor}: sin él, las compras llevan la tasa normal y no la del convenio con "
		f"{convenio}.",
	)


def error_convenio(codigo, tasas):
	"""tasas: [(tipo de renta, tasa)] de las filas del convenio."""
	if codigo == "SV":
		return "El convenio se registra con el otro país, no con El Salvador."
	if codigo in ASISTENCIA:
		return (
			"Costa Rica, Guatemala, Honduras y Nicaragua no se registran aquí: su convenio es de asistencia entre "
			"administraciones y no baja la tasa del 20 % (Código Tributario, art. 158-A b)."
		)
	tipos = [tipo for tipo, _ in tasas]
	repetido = next((t for t in tipos if tipos.count(t) > 1), None)
	if repetido:
		return f"El tipo de renta «{repetido}» está dos veces en el convenio."
	fuera = next((t for t, porcentaje in tasas if not 0 <= porcentaje <= 100), None)
	return f"La tasa de «{fuera}» debe estar entre 0 y 100." if fuera else None


# --- Emisor DTE ---


def error_sin_cuenta(empresa, campo, para):
	"""DTE-RENTA-05."""
	return f"{RENTA_05}: Falta «{campo}» en el Emisor DTE de {empresa}: hace falta para {para}. La elige el contador."


# (lo que no se hace, qué pasa en su lugar), para «Formato del MH»
NO_SE_HACE = (
	(
		"Sueldos, premios, utilidades y dividendos, préstamos que la empresa otorga y pagos a la casa matriz.",
		"Se registran fuera de esta función.",
	),
	(
		"Saber si un servicio de un proveedor con convenio se prestó desde el exterior.",
		"Con certificado vigente se retiene la tasa del convenio, como si se hubiera prestado aquí. La persona de compras lo cambia y queda "
		"en 0 %.",
	),
	(
		"Comprobar que el certificado de residencia sea auténtico.",
		"Lo revisa quien lo adjunta.",
	),
	(
		"Exención de las empresas en zona franca o de servicios internacionales (art. 158 inciso 2).",
		"La persona quita la retención de la línea.",
	),
	(
		"Reconocer a la persona natural contratada para recolectar productos agrícolas de temporada, que no lleva retención (art. 156).",
		"La persona quita la retención de la línea.",
	),
	(
		"Porcentaje mayor autorizado por el MH a pedido del proveedor (art. 156 inciso 3).",
		"La persona cambia la tasa en la compra.",
	),
	("IVA de servicios del exterior (art. 161).", "El contador lo declara aparte."),
)
