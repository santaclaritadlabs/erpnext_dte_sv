"""Cadena de hash de la bitácora (RNF-052): cada línea lleva el SHA-256 de su contenido más el de la anterior."""

import datetime
import hashlib
import json

CEROS = "0" * 64
CAMPOS = ("cadena", "numero", "fecha", "usuario", "empresa", "dte", "tipo", "resultado", "detalle")
CONSTANCIA_DE_RENTA = "Constancia de renta"
DESCARGA = "Descarga de archivo"
DESCARGA_DE_UN_PERIODO = "Descarga de un período"
PRUEBA_DEL_RESPALDO = "Prueba del respaldo"
DOCUMENTO_RECIBIDO = "Documento recibido"
CORREO_DE_RESPALDO = "Correo de respaldo"
REGISTRO_DESHECHO = "Registro deshecho"
NUMERACION_DETENIDA = "Numeración detenida"
NUMERACION_REANUDADA = "Numeración reanudada"
DTE_RECUPERADO = "DTE recuperado"
# Tipos de línea de la bitácora: anotar() rechaza cualquier otro, para que un tipo mal escrito no divida la historia.
TIPOS = frozenset(
	(
		"Cambio de configuración",
		"Rol asignado",
		"Rol retirado",
		"Instalación del conector",
		"Verificación de la bitácora",
		"Resumen diario",
		"Copia externa",
		CORREO_DE_RESPALDO,
		"Generación",
		"Aprobación pedida",
		"Aprobación resuelta",
		"Nota de remisión corregida",
		"Firma",
		"Transmisión",
		"Respuesta del MH",
		"Consulta",
		"Consulta en el MH",
		"Reenvío",
		"Envío repetido",
		"Corrección",
		"Documento de origen cambiado",
		REGISTRO_DESHECHO,
		"Renta cambiada",
		CONSTANCIA_DE_RENTA,
		DESCARGA,
		DESCARGA_DE_UN_PERIODO,
		PRUEBA_DEL_RESPALDO,
		DOCUMENTO_RECIBIDO,
		NUMERACION_DETENIDA,
		NUMERACION_REANUDADA,
		DTE_RECUPERADO,
		"Descarte",
		"Representación gráfica",
		"Entrega",
		"Entrega sin sello",
		"Copia de impresión",
		"Contingencia iniciada",
		"Emisión en contingencia",
		"Regeneración en contingencia",
		"Evento de contingencia",
		"Lote",
		"Lote rechazado completo",
		"Contingencia terminada",
		"Contingencia terminada a mano",
		"Contingencia detenida",
		"Contingencia cerrada",
		"Contingencia cerrada sin evento",
		"Cambio de «Hasta»",
		"Prórroga registrada",
		"Informe técnico confirmado",
		"Plazo de invalidación recalculado",
		"Invalidación solicitada",
		"Invalidación en espera",
		"Envío de invalidación",
		"Respuesta a la invalidación",
		"Invalidación corregida",
		"Invalidación descartada",
		"DTE invalidado",
		"DTE invalidado fuera del conector",
		"Factura cancelada por invalidación",
		"Entrega de la invalidación",
		"Cambio en responsables de invalidación",
	)
)
SECRETOS = (
	"contrasena",
	"password",
	"token",
	"certificado",
	"secreto",
	"authorization",
	"clave",
	"llave_privada",
)


def canonico(linea):
	"""JSON canónico: los campos de la línea, claves ordenadas, UTF-8."""
	return json.dumps(
		{c: linea.get(c) for c in CAMPOS},
		sort_keys=True,
		ensure_ascii=False,
		separators=(",", ":"),
		default=str,
	).encode()


def calcular(linea, anterior):
	return hashlib.sha256(canonico(linea) + (anterior or CEROS).encode()).hexdigest()


def encadenar(lineas, numero, anterior):
	"""Pone número, hash anterior y hash a las líneas nuevas, en orden. Devuelve el último hash."""
	for linea in lineas:
		numero += 1
		linea["numero"] = numero
		linea["hash_anterior"] = anterior
		linea["hash"] = anterior = calcular(linea, anterior)
	return numero, anterior


def primera_rota(lineas, numero=0, anterior=CEROS):
	"""lineas en orden de número, desde la siguiente a (numero, anterior). Número de la primera línea cambiada,
	borrada o fuera de orden; None si la cadena está bien."""
	for linea in lineas:
		numero += 1
		if (
			linea["numero"] != numero
			or linea["hash_anterior"] != anterior
			or calcular(linea, anterior) != linea["hash"]
		):
			return numero
		anterior = linea["hash"]
	return None


def sin_secretos(detalle):
	"""Un cambio de credencial se anota como «cambiada», nunca con su valor (RNF-050)."""
	if isinstance(detalle, dict):
		return {
			k: ("cambiada" if any(s in k.lower() for s in SECRETOS) else sin_secretos(v))
			for k, v in detalle.items()
		}
	if isinstance(detalle, list):
		return [sin_secretos(v) for v in detalle]
	return detalle


def cambios(antes, despues, ocultos=()):
	"""{campo: [anterior, nuevo]} de los campos que cambiaron, sin los que escribe el conector."""
	claves = sorted(set(antes) | set(despues))
	return {
		k: [antes.get(k), despues.get(k)]
		for k in claves
		if k not in ocultos and (antes.get(k) or None) != (despues.get(k) or None)
	}


def roles_cambiados(antes, despues, vigilados):
	"""(asignados, retirados) de los roles vigilados."""
	antes, despues = set(antes) & set(vigilados), set(despues) & set(vigilados)
	return sorted(despues - antes), sorted(antes - despues)


SIN_COMPLETA = datetime.timedelta(days=8)  # la completa es semanal: un día de margen


def falta_completa(ultima_completa, primera_linea, ahora):
	"""DTE-BIT-03: más de 8 días sin una verificación completa. Una cadena más nueva que eso todavía no la necesita."""
	desde = ultima_completa or primera_linea
	return desde is not None and ahora - desde > SIN_COMPLETA


def msg_bit_03(empresa, ultima_completa):
	cuando = f"desde el {ultima_completa:%d/%m/%Y}" if ultima_completa else "nunca"
	return (
		f"DTE-BIT-03: La bitácora de {empresa} no tiene una verificación completa {cuando}. La semanal se cortó o no "
		"corrió: revise los workers y el registro de errores, y pulse «Verificar bitácora» en el Emisor DTE."
	)


def msg_bit_01(cadena, linea):
	return (
		f"DTE-BIT-01: La bitácora de {cadena} no coincide desde la línea {linea}: una línea se cambió, se borró "
		"o falta. Informe al técnico y a quien decide en la empresa."
	)


def msg_verificacion(empresa, rotas):
	"""Resultado de la verificación pedida a mano. rotas: textos de lo que no coincide, vacío si todo coincide."""
	if rotas:
		return f"DTE-BIT-01: la bitácora de {empresa} no coincide. {'; '.join(rotas)}"
	return f"La bitácora de {empresa} coincide: ninguna línea se cambió ni se borró."


def msg_bit_02(empresa, dia, error):
	return (
		f"DTE-BIT-02: El resumen diario de integridad de {empresa} del {dia:%d/%m/%Y} no se pudo enviar en "
		f"todo el día ({str(error)[:200]}). Revise la cuenta de correo de salida de la empresa."
	)
