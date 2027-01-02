"""El JSON original de un DTE que la empresa emitió y que ERPNext perdió (ESP-022): si el archivo se acepta y qué se hace según lo que
contesta el MH. Los mensajes llevan DTE-NUM-06."""

import datetime
import json
from typing import NamedTuple

from erpnext_dte_sv.reglas import contingencia, estados, firma
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import respuesta as respuesta_mh
from erpnext_dte_sv.reglas.configuracion import AJUSTES, AMBIENTES, NOMBRES
from erpnext_dte_sv.reglas.cre import CODIGO_DE_GENERACION

NUM_06 = "DTE-NUM-06"
# Qué pasó con un archivo de «Subir DTE» o de la nube.
RECUPERADO, YA_ESTABA, POR_COMPROBAR, NO_SE_GUARDO = (
	"recuperado",
	"ya_estaba",
	"por_comprobar",
	"no_se_guardo",
)
# Lo que contesta el MH cuando se le pregunta por un DTE.
SELLADO, NO_VALE, SIN_RESPUESTA = "sellado", "no vale", "sin respuesta"
FINALES = (estados.PROCESADO, estados.INVALIDADO)


class Original(NamedTuple):
	"""jws: el documento firmado. contenido: el JSON que se firmó, y documento, ese JSON leído."""

	codigo: str
	tipo: str
	numero: str | None
	ambiente: str
	nit: str
	fecha: datetime.date
	hora: str
	establecimiento: str
	punto_de_venta: str
	contenido: str
	documento: dict
	jws: str

	@property
	def nombre(self):
		"""Cómo se nombra en los mensajes: un Evento de Retorno no lleva número."""
		return self.numero or self.codigo


def tipo_firmado(jws):
	"""El tipo del documento firmado, o None si es un evento que no lo lleva."""
	return rd.tipo(rd.leer(firma.contenido(jws)))


def de_firmado(jws):
	"""El Original de un documento firmado. ValueError, KeyError, TypeError o AttributeError si no es el de un DTE."""
	contenido = firma.contenido(jws).decode()
	documento = rd.leer(contenido)
	ident, emisor = documento["identificacion"], documento["emisor"]
	tipo, codigo = rd.tipo(documento), ident["codigoGeneracion"]
	if tipo not in NOMBRES or not CODIGO_DE_GENERACION.fullmatch(codigo):
		raise ValueError
	establecimiento, punto_de_venta = rd.codigos_mh(documento)
	rd.total(documento["resumen"])
	dict(rd.receptor_de(documento))
	return Original(
		codigo=codigo,
		tipo=tipo,
		numero=ident.get("numeroControl"),
		ambiente={v: k for k, v in AMBIENTES.items()}[ident["ambiente"]],
		nit=emisor["nit"],
		fecha=datetime.date.fromisoformat(ident["fecEmi"]),
		hora=ident["horEmi"],
		establecimiento=establecimiento,
		punto_de_venta=punto_de_venta,
		contenido=contenido,
		documento=documento,
		jws=jws,
	)


class Invalidacion(NamedTuple):
	"""El Evento de Invalidación que recibió el MH. invalidado: el código del DTE; numero: su número de control, None en un Evento de
	Retorno. documento: el JSON del evento. contenido: el Archivo DTE que se guarda."""

	codigo: str
	invalidado: str
	numero: str | None
	ambiente: str
	nit: str
	fecha: datetime.date
	hora: str
	sello: str | None
	documento: dict
	jws: str
	contenido: bytes

	@property
	def nombre(self):
		return f"Invalidación del DTE {self.numero or self.invalidado}"


def leer_invalidacion(contenido):
	"""La Invalidacion de un archivo con su firma, o None si el archivo no es el de un Evento de Invalidación. Los datos son los firmados."""
	try:
		json_ = rd.leer(contenido)
		documento = rd.leer(firma.contenido(json_["firmaElectronica"]))
		ident, dte = documento["identificacion"], documento["documento"]
		if not all(CODIGO_DE_GENERACION.fullmatch(d["codigoGeneracion"]) for d in (ident, dte)):
			return None
		int(documento["motivo"]["tipoAnulacion"])
		sello = json_.get("selloRecibido")
		archivo = respuesta_mh.archivo_dte(documento, json_["firmaElectronica"], sello)
		return Invalidacion(
			codigo=ident["codigoGeneracion"],
			invalidado=dte["codigoGeneracion"],
			numero=dte["numeroControl"],
			ambiente={v: k for k, v in AMBIENTES.items()}[ident["ambiente"]],
			nit=documento["emisor"]["nit"],
			fecha=datetime.date.fromisoformat(ident["fecEmi"]),
			hora=ident["horEmi"],
			sello=sello,
			documento=documento,
			jws=json_["firmaElectronica"],
			contenido=json.dumps(archivo, ensure_ascii=False, separators=(",", ":")).encode(),
		)
	except ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError:
		return None


def leer(archivo, contenido):
	"""(Original, None) o (None, error). contenido: los bytes del JSON que recibió el cliente o el correo de respaldo, con o sin sello."""
	try:
		json_ = rd.leer(contenido)
		original = de_firmado(json_["firmaElectronica"])
	except ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration, RecursionError:
		return None, f"{NUM_06}: {archivo} no es el JSON de un DTE."
	# El sello va fuera de la firma: no se toma del archivo, se le pregunta al MH.
	if any(json_.get(campo) != valor for campo, valor in original.documento.items()):
		return (
			None,
			f"{NUM_06}: Los datos de {archivo} no son los que firmó la empresa. Busca el archivo original.",
		)
	return original, None


def error_de_empresa(archivo, nit):
	return f"{NUM_06}: {archivo} es del NIT {nit}, que no es de una empresa de este ERPNext que emita DTE."


def error_de_ambiente(archivo, empresa, del_archivo, de_la_empresa):
	if del_archivo == de_la_empresa:
		return None
	return f"{NUM_06}: {archivo} es de {del_archivo} y {empresa} emite en {de_la_empresa}."


def error_de_firma(archivo, empresa):
	return f"{NUM_06}: {archivo} no está firmado con el certificado que {empresa} tiene cargado."


def error_sin_sello(archivo):
	return f"{NUM_06}: {archivo} no lleva el sello del MH, así que no prueba que el DTE se invalidó."


def error_de_la_invalidacion(archivo, *, es_tecnico, tras_restaurar, rechazada):
	"""El sello de un evento va fuera de la firma y el MH no lo confirma: el archivo prueba lo mismo que la consulta pública. rechazada: ERPNext
	tiene ese mismo archivo y el MH lo rechazó."""
	if rechazada:
		return f"{NUM_06}: {archivo} es una invalidación que el MH rechazó."
	if not tras_restaurar:
		return f"{NUM_06}: {archivo} es una invalidación. Solo se sube después de restaurar un respaldo que no la tiene."
	if not es_tecnico:
		return f"{NUM_06}: {archivo} es una invalidación. La sube el técnico (System Manager)."
	return None


def se_marca_invalidado(*, sellado, es_tecnico, restaurado):
	"""Si el técnico puede marcar a mano un DTE que la consulta pública del MH muestra invalidado. Solo después de restaurar un respaldo:
	en los demás casos el conector ya lo sabe."""
	return sellado and es_tecnico and restaurado


SEGUN_LA_CONSULTA = "Invalidado según la consulta pública"


def respuesta(salida, cuerpo):
	"""SELLADO, NO_VALE (el MH no lo tiene o lo rechazó) o SIN_RESPUESTA. salida y cuerpo: los de la consulta."""
	if salida == estados.PROCESADO:
		return SELLADO
	if salida == estados.RECHAZADO or contingencia.no_lo_tiene(cuerpo):
		return NO_VALE
	return SIN_RESPUESTA


def lo_envia_erpnext(*, respuesta, estado, con_factura):
	"""Si el DTE que se recupera sigue su camino en ERPNext: el MH no lo tiene y su factura sí está, o no contesta y ya se había enviado o está
	en contingencia."""
	if respuesta == NO_VALE:
		return con_factura and estado in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA)
	return (
		respuesta == SIN_RESPUESTA and con_factura and estado in (estados.TRANSMITIENDO, estados.CONTINGENCIA)
	)


def sello_del_enviado(*, estado, consultar_antes_evento, restaurado):
	"""Si el sello de un DTE por comprobar es del archivo que tiene ERPNext: lo envió, no le llegó la respuesta y no se restauró un respaldo
	desde entonces."""
	enviado = estado == estados.TRANSMITIENDO or (estado == estados.CONTINGENCIA and consultar_antes_evento)
	return bool(enviado and not restaurado)


def msg_lo_envia_erpnext(numero):
	return f"{NUM_06}: ERPNext ya tiene el DTE {numero} con su factura y lo envía al MH. No hay que facturar esa venta de nuevo."


def de_otro_mes(fecha, hoy):
	"""Si la venta es de un mes que ya pudo declararse."""
	return (fecha.year, fecha.month) < (hoy.year, hoy.month)


def msg_no_vale(numero, fecha, hoy):
	"""fecha: la del DTE. Solo el contador sabe si una venta de otro mes ya se declaró."""
	texto = f"{NUM_06}: El MH no tiene sellado el DTE {numero}. Esa venta se factura de nuevo."
	if not de_otro_mes(fecha, hoy):
		return texto
	return f"{texto} Es del {fecha:%d/%m/%Y}: antes, el contador revisa si ya se declaró en ese mes, porque el IVA se declararía dos veces."


def msg_distinta(documento, diferencia):
	"""La factura que el respaldo sí tiene no es la del DTE original. diferencia: el DTE-NUM-03."""
	return f"{diferencia} Cancela {documento} y registra otra con los datos del DTE."


def relacionado(documento):
	"""El código del DTE que ajusta una nota o un Evento de Retorno; None en los demás."""
	if rd.tipo(documento) not in AJUSTES:
		return None
	primero = documento["documentoRelacionado"][0]
	return primero.get("codigoGeneracion") or primero.get("numeroDocumento")


def msg_resumen(recuperados, por_comprobar, faltan, *, invalidaciones=0):
	"""El aviso al terminar la recuperación desde la nube. faltan: los números o códigos que no se pudieron recuperar."""
	partes = [f"DTE recuperados: {recuperados}."]
	if invalidaciones:
		partes.append(f"Invalidaciones recuperadas: {invalidaciones}.")
	if por_comprobar:
		partes.append(f"Por comprobar en el MH: {por_comprobar}. El conector sigue preguntando.")
	if faltan:
		partes.append(f"Sin recuperar: {', '.join(faltan)}. Busca sus archivos JSON y usa «Subir DTE».")
	return " ".join(partes)
