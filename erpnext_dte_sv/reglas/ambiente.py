"""Un solo ambiente por sitio (ESP-025): cuándo se elige, cuándo queda fijo y cómo quedan los sitios que ya existían."""

from typing import NamedTuple

from erpnext_dte_sv.reglas.configuracion import PRODUCCION, PRUEBAS

AMBIENTE_01, AMBIENTE_02, AMBIENTE_03 = "DTE-AMBIENTE-01", "DTE-AMBIENTE-02", "DTE-AMBIENTE-03"
AMBIENTE_04, AMBIENTE_05, AMBIENTE_06 = "DTE-AMBIENTE-04", "DTE-AMBIENTE-05", "DTE-AMBIENTE-06"
DEL_SITIO = (
	AMBIENTE_01,
	AMBIENTE_02,
	AMBIENTE_03,
	AMBIENTE_04,
	AMBIENTE_06,
)  # dejan en espera a todos los DTE de la empresa
MSG_SIN_AMBIENTE = f"{AMBIENTE_04}: El técnico debe elegir el ambiente del sitio en el Emisor DTE."
MSG_DE_PRUEBAS = f"{AMBIENTE_02}: Este sitio se creó para pruebas y no puede pasar a Producción."
MSG_MEZCLADO = f"{AMBIENTE_03}: Este sitio tiene DTE de Pruebas y de Producción, y ya no puede emitir. El técnico debe crear otro sitio."


class Sitio(NamedTuple):
	ambiente: str = ""  # vacío: el técnico todavía no lo elige
	usado: bool = False  # ya dio un número de control
	de_pruebas: bool = False  # lo creó el comando que copia la configuración
	mezclado: bool = False  # al instalar esta regla ya tenía DTE de los dos ambientes

	@property
	def fijo(self):
		return self.usado or self.de_pruebas or self.mezclado


def el_otro(ambiente):
	return PRUEBAS if ambiente == PRODUCCION else PRODUCCION


def al_actualizar(con_numero, de_los_emisores):
	"""Cómo queda un sitio que ya existía. con_numero: los ambientes de sus DTE con número de control. de_los_emisores: los que tienen elegidos
	sus empresas."""
	if len(con_numero) > 1:
		return Sitio(mezclado=True)
	elegidos = con_numero or de_los_emisores
	return Sitio(next(iter(elegidos)) if len(elegidos) == 1 else "", usado=bool(con_numero))


def impedimento(sitio, ambiente):
	"""(código, texto) de por qué el sitio, con su ambiente ya fijo, no acepta ese: ni elegirlo, ni sus credenciales, ni emitir en él.
	(None, None) si lo acepta."""
	if sitio.mezclado:
		return AMBIENTE_03, MSG_MEZCLADO
	if not sitio.fijo or ambiente == sitio.ambiente:
		return None, None
	if sitio.de_pruebas:
		return AMBIENTE_02, MSG_DE_PRUEBAS
	if not sitio.ambiente:
		return AMBIENTE_04, MSG_SIN_AMBIENTE
	return AMBIENTE_01, (
		f"{AMBIENTE_01}: Este sitio ya usó números de control en {sitio.ambiente} y no puede cambiar de ambiente. "
		f"Para trabajar en {ambiente}, usa otro sitio."
	)


def error_al_elegir(sitio, ambiente, en_espera):
	"""en_espera: cuántos DTE sin número esperan su envío en el otro ambiente."""
	if error := impedimento(sitio, ambiente)[1]:
		return error
	if not en_espera:
		return None
	return f"{AMBIENTE_05}: Hay {en_espera} documentos en espera de envío en {el_otro(ambiente)}. Cancélalos antes de cambiar el ambiente."


def error_sin_elegir(empresa, ambiente):
	if ambiente:
		return None
	return f"{AMBIENTE_04}: Elige el ambiente en el Emisor DTE de {empresa} antes de activarlo."


def msg_sin_respuesta(empresa, ano):
	return f"{AMBIENTE_06}: Responde si {empresa} ya usó números de control en {ano} en otro sistema."
