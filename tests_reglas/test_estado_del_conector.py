"""Las filas de «Estado del conector» (ESP-017): qué se marca y cuándo."""

import datetime

import pytest

from erpnext_dte_sv.reglas import estado_del_conector as rec
from erpnext_dte_sv.reglas import estados
from erpnext_dte_sv.reglas.estado_del_conector import Fila

T, F, D = datetime.datetime, datetime.date, datetime.timedelta
AHORA = T(2027, 2, 2, 9)
ANTES = T(2027, 2, 2, 8, 30)
API, CERTIFICADO = "Cambiar contraseña de la API", "Reemplazar certificado"


@pytest.mark.parametrize(
	("estado", "situacion", "color"),
	[
		("Conectado: token vigente hasta el 03/02/2027 09:00", "Conectado", "green"),
		(None, "Sin probar", "gray"),
		("Sin probar", "Sin probar", "gray"),
		("Credenciales rechazadas el 02/02/2027 08:00: DTE-MH-01", "Credenciales rechazadas", "red"),
		("Sin respuesta del MH el 02/02/2027 08:00", "Sin respuesta del MH", "red"),
	],
)
def test_conexion(estado, situacion, color):
	detalle = "Ambiente de pruebas · Última respuesta del MH: 02/02/2027 08:30"
	assert rec.conexion("Pruebas", estado, ANTES, None) == Fila(
		"Conexión con el MH", situacion, color, detalle, API
	)


def test_una_contingencia_abierta_se_dice_y_se_enlaza():
	assert rec.conexion("Producción", "Conectado: x", None, ("CT-1", "Enviando al MH")) == Fila(
		"Conexión con el MH",
		"Contingencia: enviando al MH",
		"orange",
		"Ambiente de producción · Última respuesta del MH: nunca",
		API,
		("Contingencia DTE", "CT-1"),
	)


@pytest.mark.parametrize(
	("vence", "situacion", "color"),
	[
		(F(2027, 2, 1), "Vencido", "red"),
		(F(2027, 2, 2), "Vence hoy", "orange"),
		(F(2027, 2, 3), "Vence mañana", "orange"),
		(F(2027, 2, 4), "Vence en 2 días", "orange"),
		(F(2027, 3, 4), "Vence en 30 días", "orange"),
		(F(2027, 3, 5), "Vigente", "green"),
	],
)
def test_certificado(vence, situacion, color):
	assert rec.certificado(vence, AHORA.date()) == Fila(
		"Certificado", situacion, color, f"Vence el {vence:%d/%m/%Y}", CERTIFICADO
	)


def test_sin_certificado():
	assert rec.certificado(None, AHORA.date()) == Fila(
		"Certificado", "Sin certificado", "red", "", CERTIFICADO
	)


def test_cola():
	assert rec.cola({}, None, AHORA) == Fila("Cola", "Vacía", "green")
	# Un rechazado ya no espera en la cola: se atiende.
	assert rec.cola({estados.RECHAZADO: 2, estados.PENDIENTE: 0}, None, AHORA) == Fila(
		"Cola", "Vacía", "green", "Rechazado: 2"
	)
	cuantos = {estados.RECHAZADO: 1, estados.CONTINGENCIA: 3, estados.TRANSMITIENDO: 1, estados.PENDIENTE: 2}
	assert rec.cola(cuantos, AHORA - D(hours=1), AHORA) == Fila(
		"Cola",
		"6 DTE",
		"gray",
		"Pendiente: 2 · Transmitiendo: 1 · Contingencia: 3 · Rechazado: 1 · El más antiguo: 02/02/2027 08:00",
	)
	atrasada = rec.cola({estados.PENDIENTE: 1}, AHORA - D(hours=1, seconds=1), AHORA)
	assert (atrasada.situacion, atrasada.color) == ("1 DTE, con más de una hora", "orange")
	assert rec.cola({estados.CONTINGENCIA: 1}, None, AHORA) == Fila(
		"Cola", "1 DTE", "gray", "Contingencia: 1"
	)


def test_revision_periodica():
	fila = lambda *resto: Fila("Revisión periódica", *resto)  # noqa: E731
	assert rec.revision(None, AHORA) == fila("Detenida", "red", "Última: nunca")
	assert rec.revision(AHORA - D(minutes=15), AHORA) == fila("Al día", "green", "Última: 02/02/2027 08:45")
	assert rec.revision(AHORA - D(minutes=16), AHORA).situacion == "Detenida"


def test_bitacora():
	fila = lambda *resto: Fila("Bitácora", *resto)  # noqa: E731
	diaria, hace_una_semana = (ANTES, True), (AHORA - D(days=7), True)
	bien = "Diaria: 02/02/2027 08:30 · Completa: 26/01/2027 09:00"
	assert rec.bitacora(diaria, hace_una_semana, AHORA) == fila("Sin diferencias", "green", bien)
	assert rec.bitacora(None, None, AHORA) == fila(
		"Falta la verificación completa", "orange", "Diaria: nunca · Completa: nunca"
	)
	vieja = (AHORA - D(days=7, seconds=1), True)
	assert rec.bitacora(diaria, vieja, AHORA).situacion == "Falta la verificación completa"
	for con_diferencias in (((ANTES, False), hace_una_semana), (diaria, (AHORA - D(days=7), False))):
		assert rec.bitacora(*con_diferencias, AHORA) == fila("Con diferencias", "red", bien)


def test_copia_en_la_nube():
	fila = lambda *resto: Fila("Copia en la nube", *resto)  # noqa: E731
	assert rec.copia_en_la_nube(0, 3, 3, None) == fila("No se usa", "gray")
	ultima = " · Última copia: 02/02/2027 08:30"
	assert rec.copia_en_la_nube(1, 0, 0, ANTES) == fila("Al día", "green", "Pendientes: 0" + ultima)
	assert rec.copia_en_la_nube(1, 2, 0, ANTES) == fila("Pendiente", "gray", "Pendientes: 2" + ultima)
	assert rec.copia_en_la_nube(1, 2, 1, ANTES) == fila(
		"1 archivo con error", "red", "Pendientes: 2" + ultima
	)
	assert rec.copia_en_la_nube(1, 2, 4, ANTES).situacion == "4 archivos con error"


def test_correo_de_respaldo():
	fila = lambda *resto: Fila("Correo de respaldo", *resto)  # noqa: E731
	assert rec.correo_de_respaldo(0, None, 2, "e") == fila("No se usa", "gray")
	assert rec.correo_de_respaldo(1, "b@x.com", 0, None) == fila("Al día", "green", "b@x.com")
	assert rec.correo_de_respaldo(1, "b@x.com", 2, "El buzón está lleno") == fila(
		"2 sin copia", "red", "El buzón está lleno"
	)
	assert rec.correo_de_respaldo(1, "b@x.com", 1, None) == fila("1 sin copia", "red", "")


def test_prueba_del_respaldo():
	hoy = AHORA.date()
	fila = lambda *resto: Fila("Prueba del respaldo", *resto)  # noqa: E731

	def ver(ultima=None, en_la_nube=1, *, hay_dte=True):
		return rec.respaldo(en_la_nube, ultima, hoy, hay_dte=hay_dte)

	def prueba(estado, fecha=hoy, diferencias=0):
		return {
			"name": "P1",
			"periodo": "Enero de 2027",
			"estado": estado,
			"diferencias": diferencias,
			"fecha": fecha,
		}

	assert ver(en_la_nube=0) == fila("No se usa", "gray")
	assert ver(hay_dte=False) == fila("Todavía no hay DTE", "gray")
	assert ver() == fila("Nunca se ha hecho", "orange", "", "Probar respaldo")
	resto = ("Enero de 2027 · 02/02/2027", "Probar respaldo", ("Descarga DTE", "P1"))
	assert ver(prueba("Completa")) == fila("Sin diferencias", "green", *resto)
	assert ver(prueba("Con diferencias", diferencias=2)) == fila("2 diferencias", "red", *resto)
	assert ver(prueba("Interrumpida")) == fila("Interrumpida", "orange", *resto)
	assert ver(prueba("En proceso")) == fila("En proceso", "gray", resto[0], None, resto[2])
	hace_un_ano = datetime.date(2026, 2, 2)
	assert ver(prueba("Completa", hace_un_ano)).situacion == "Sin diferencias"
	vieja = ver(prueba("Completa", hace_un_ano - D(days=1)))
	assert (vieja.situacion, vieja.color) == ("Tiene más de 12 meses", "orange")


def test_versiones():
	assert rec.versiones("1", "16.68", "16.64", "133") == Fila(
		"Versiones", "Completas", "green", "Conector 1 · Frappe 16.68 · ERPNext 16.64 · Chrome 133"
	)
	assert rec.versiones("1", "16.68", "16.64", None) == Fila(
		"Versiones",
		"Falta el Chrome de los PDF",
		"red",
		"Conector 1 · Frappe 16.68 · ERPNext 16.64 · Chrome no encontrado",
	)


def test_inicio_dice_la_conexion_la_cola_y_los_problemas():
	filas = [
		Fila("Conexión con el MH", "Conectado", "green"),
		Fila("Certificado", "Vence mañana", "orange"),
		Fila("Cola", "Vacía", "green"),
		Fila("Revisión periódica", "Detenida", "red"),
		Fila("Copia externa", "Sin copia externa", "gray"),
		Fila("Versiones", "Completas", "green"),
	]
	assert rec.en_una_linea(filas) == filas[:4]
