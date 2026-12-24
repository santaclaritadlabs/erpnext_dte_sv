"""Archivos del DTE, copia externa compatible con S3 y color de la representación gráfica."""

import datetime
import re

from erpnext_dte_sv.reglas.constancia_renta import es_constancia

SIN_COPIA = "Sin copia externa"
S3 = "Almacenamiento compatible con S3"
PENDIENTE, COPIADO, ERROR = "Pendiente", "Copiado", "Error"
AVISO_SIN_COPIA = (
	"Sin archivo externo: los DTE y la bitácora solo están en este servidor y en sus copias de respaldo. "
	"Si el servidor se pierde, o alguien con acceso a la base de datos los altera, solo queda lo que tengan esas copias. "
	"La empresa debe conservar los DTE 10 años."
)
DIEZ_ANOS = 10
AVISO_ARCH_01 = datetime.timedelta(hours=24)

# Errores del almacenamiento en palabras claras: qué pasó y qué hacer.
ERRORES_S3 = {
	"InvalidAccessKeyId": "El almacenamiento rechazó la credencial. Revise el identificador y el secreto de la credencial "
	"en esta sección y pulse «Probar archivo».",
	"SignatureDoesNotMatch": "El almacenamiento rechazó la credencial. Revise el identificador y el secreto de la "
	"credencial en esta sección y pulse «Probar archivo».",
	"AccessDenied": "La credencial no tiene permiso para escribir, leer o listar en el contenedor. Revise sus permisos en el "
	"proveedor.",
	"NoSuchBucket": "No existe el contenedor «{bucket}» en el servicio. Revise el nombre del contenedor.",
	"Tiempo": "El servicio no respondió a tiempo. Revise la conexión del servidor a internet.",
}


def descargables(nombre, archivos):
	"""Lo que la lista de DTE ofrece de un registro, «JSON, PDF»: el Archivo DTE o, si no tiene sello, el documento firmado
	(JWS), y el PDF. archivos: los nombres de los que tiene guardados; los reemplazados llevan otro nombre."""
	firmado = next((tipo for tipo in ("JSON", "JWS") if f"{nombre}.{tipo.lower()}" in archivos), None)
	pdf = "PDF" if f"{nombre}.pdf" in archivos else None
	return ", ".join(tipo for tipo in (firmado, pdf) if tipo)


def ruta(nit, ambiente, fecha, nombre):
	"""<NIT>/<ambiente>/<aaaa>/<mm>/<archivo>, por el período de la fecha de emisión (NCT 12.1)."""
	return f"{nit}/{ambiente}/{fecha:%Y}/{fecha:%m}/{nombre}"


def ruta_recibido(nit, ambiente, fecha, nombre):
	"""<NIT>/<ambiente>/recibidos/<aaaa>/<mm>/<archivo>, por la fecha del documento. ambiente vacío: no es un DTE, y va en
	<NIT>/recibidos-sin-dte/."""
	carpeta = f"{ambiente}/recibidos" if ambiente else "recibidos-sin-dte"
	return f"{nit}/{carpeta}/{fecha:%Y}/{fecha:%m}/{nombre}"


def ruta_numeros(nit, ambiente, ano, establecimiento):
	"""La carpeta de los números usados de una serie. establecimiento: su código del MH, vacío si la empresa usa una sola serie."""
	return f"{nit}/{ambiente}/numeros/{ano}/{establecimiento or 'empresa'}/"


def nombre_del_numero(numero, mes, codigo):
	"""Un objeto vacío por DTE: su nombre lleva el número, con ceros para que la lista salga en orden, y dónde está el DTE."""
	return f"{numero:015d}-{mes:02d}-{codigo}"


def leer_numero(nombre):
	"""«000000000000012-12-<código>» → (12, 12, código). None si es otro archivo que alguien dejó en la carpeta."""
	partes = re.fullmatch(r"([0-9]{15})-(0[1-9]|1[0-2])-([0-9A-Z-]+)", nombre)
	return (int(partes[1]), int(partes[2]), partes[3]) if partes else None


def firmado_vigente(codigo, claves):
	"""Las rutas de los documentos firmados de un DTE en la copia, de la más nueva a la más antigua, sin los que el MH
	rechazó. claves: [(ruta, fecha de subida)]."""
	firmados = [
		(fecha, clave)
		for clave, fecha in claves
		if clave.endswith(".jws") and f"{codigo}-rechazado-" not in clave
	]
	return [clave for _, clave in sorted(firmados, reverse=True)]


def ruta_bitacora(nit, dia, de_sitio=False):
	return f"{nit}/{'bitacora-sitio' if de_sitio else 'bitacora'}/{dia:%Y}/{dia:%m}/{dia:%Y-%m-%d}.jsonl"


def explicar_error(codigo, bucket):
	return ERRORES_S3.get(
		codigo, "El almacenamiento devolvió un error. Pulse «Probar archivo» para ver el detalle."
	).format(bucket=bucket)


def comparar_objeto(hash_registrado, hash_del_objeto):
	"""Qué hacer con un objeto antes de subirlo: subir, ya copiado, o distinto (no se sobrescribe)."""
	if hash_del_objeto is None:
		return "subir"
	return COPIADO if hash_del_objeto == hash_registrado else "distinto"


def texto_bloqueo(modo, hasta, hoy):
	"""Resultado de la comprobación del bloqueo de 10 años. hasta: fecha de retención o None."""
	if modo is None and hasta is None:
		return "No se pudo comprobar el bloqueo de 10 años; confírmelo en el proveedor."
	minimo = (
		hoy.replace(year=hoy.year + DIEZ_ANOS)
		if not (hoy.month == 2 and hoy.day == 29)
		else hoy.replace(year=hoy.year + DIEZ_ANOS, day=28)
	)
	if not hasta or hasta < minimo:
		limite = f"la retención llega hasta el {hasta:%d/%m/%Y}" if hasta else "no tiene bloqueo"
		return (
			f"El almacenamiento no protege los archivos 10 años: {limite}. Configure en el proveedor una retención de "
			"al menos 10 años."
		)
	texto = (
		f"Bloqueo comprobado: los archivos nuevos quedan protegidos hasta el {hasta:%d/%m/%Y} (modo {modo})."
	)
	if modo == "GOVERNANCE":
		texto += " En este modo, un usuario con permiso especial del almacenamiento puede quitar el bloqueo."
	return texto


def hasta_por_regla(dias=None, anos=None, hoy=None):
	"""Fecha de retención de la regla por omisión del contenedor (GetObjectLockConfiguration)."""
	if anos:
		return hoy.replace(year=hoy.year + anos)
	return hoy + datetime.timedelta(days=dias) if dias else None


# --- Color de la representación gráfica (WCAG 2.2, 1.4.3) ---


def _luminancia(color):
	r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))

	def canal(c):
		return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

	return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b)


def contraste_con_blanco(color):
	return 1.05 / (_luminancia(color) + 0.05)


def error_color(color):
	"""DTE-EMISOR-08: el título del DTE va en blanco sobre el color."""
	if not color:
		return None
	if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
		return "Escribe el color como #RRGGBB, por ejemplo #2F3338."
	if contraste_con_blanco(color) >= 4.5:
		return None
	return (
		"DTE-EMISOR-08: Este color es muy claro para el título del DTE, que va en letra blanca. Elige uno más oscuro "
		"(contraste mínimo 4.5:1)."
	)


def iniciales(nombre):
	palabras = [p for p in re.split(r"\W+", nombre or "") if p]
	return "".join(p[0] for p in palabras[:2]).upper() or "?"


def msg_arch_01(cantidad, empresa):
	return (
		f"DTE-ARCH-01: {cantidad} archivos de DTE de {empresa} llevan más de 24 horas sin poder copiarse al "
		"archivo externo. Revise el último error en la sección «Archivo de conservación» del Emisor DTE."
	)


def de_quien(nombre):
	return f"{'La constancia' if es_constancia(nombre) else 'El DTE'} {nombre}"


def _del(nombre):
	return f"{'de la constancia' if es_constancia(nombre) else 'del DTE'} {nombre}"


def msg_arch_02(archivo, nombre):
	return (
		f"DTE-ARCH-02: El archivo {archivo} {_del(nombre)} no coincide con su copia o con su hash registrado. "
		"Revise cuál de los dos cambió y restaure el original."
	)


def msg_arch_02_bitacora(clave):
	return (
		f"DTE-ARCH-02: La copia externa de la bitácora {clave} no coincide con la bitácora del sitio. "
		"Revise cuál de las dos cambió."
	)


def msg_arch_03(archivo, nombre):
	return (
		f"DTE-ARCH-03: El archivo {archivo} {_del(nombre)} cambió después de guardarse y no se entrega, para no dar "
		"un documento alterado. Pida al técnico que lo restaure desde la copia externa."
	)
