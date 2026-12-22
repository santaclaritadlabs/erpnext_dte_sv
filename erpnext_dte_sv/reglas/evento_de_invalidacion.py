"""El Evento de Invalidación que recibe el MH (ESP-009): cómo se arma, se comprueba y se envía, y qué significa su respuesta.
Reglas puras. Cuándo se puede invalidar y con qué plazos está en reglas/invalidacion.py."""

from erpnext_dte_sv.reglas import estados, validacion
from erpnext_dte_sv.reglas import respuesta as resp
from erpnext_dte_sv.reglas.documento import receptor_con_documento, receptor_de
from erpnext_dte_sv.reglas.documento import tipo as tipo_de
from erpnext_dte_sv.reglas.invalidacion import CODIGO_FUERA_DE_PLAZO, lleva_reemplazo
from erpnext_dte_sv.reglas.plazos import MEDICAMENTOS
from erpnext_dte_sv.reglas.representacion import codigos_mh

# Valores fijos. La sección «Formato del MH» del Emisor DTE los muestra desde aquí (RNF-097).
ESQUEMA = "invalidacion-schema-v3.json"
VERSION = 3
RUTA = "/fesv/anulardte"
CODIGO_YA_EXISTE, CODIGO_YA_INVALIDADO = "004", "015"

# Salidas de una respuesta del MH al evento. TOKEN: el MH no aceptó las credenciales; el evento no llegó.
PROCESADO, YA_LO_TENIA, YA_INVALIDADO, RECHAZADO, SIN_RESPUESTA, TOKEN = (
	estados.PROCESADO,
	"Ya lo tenía",
	"Ya invalidado",
	estados.RECHAZADO,
	resp.SIN_RESPUESTA,
	resp.TOKEN,
)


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
		| {"nit": emisor.get("nit") or emisor["numDocumento"]}  # un CDE lo identifica con tipo y número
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


def clasificar(codigos, respuesta, *, hubo_sin_respuesta):
	"""codigos: el del evento y el del DTE que invalida, porque el MT 4.5 no dice cuál de los dos trae la respuesta.
	respuesta: (http, JSON, si el MH rechazó el token). Por estado y sello, como la recepción. Un 004 después de un envío sin respuesta = el MH lo registró en ese
	envío (PMH-11); un 015 = otro evento ya invalidó el DTE (PMH-11b)."""
	salida, r = resp.clasificar(codigos, *respuesta)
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
