"""ESP-016: la renta que retienen los clientes. Cuánto se propone, qué no se acepta y el recordatorio del mes."""

import datetime
from decimal import Decimal as D

import pytest

from erpnext_dte_sv.reglas import plazos, renta
from erpnext_dte_sv.reglas import renta_cobro as rc

LICENCIA = {5: D(1000)}


def test_bases():
	lineas = [
		(renta.INTANGIBLES, D(600)),
		(renta.EQUIPO, D(400)),
		(renta.SERVICIOS, D(50)),
		(None, D(7)),
		(renta.NINGUNO, D(9)),
	]
	assert rc.bases(lineas, renta.EMPRESA) == {5: D(1000)}
	assert rc.bases(lineas, renta.NATURAL) == {10: D(1050)}


@pytest.mark.parametrize(
	("pendiente", "asignado", "filas"),
	[
		(1130, 1080, [(D("1000.00"), 5, D("50.00"))]),  # ya descontada
		(1130, 1130, [(D("1000.00"), 5, D("50.00"))]),  # se asignó el saldo completo
		(1130, 540, [(D("500.00"), 5, D("25.00"))]),  # la mitad
		(565, 565, [(D("500.00"), 5, D("25.00"))]),  # el saldo de una cobrada a medias
		(565, 564, [(D("500.00"), 5, D("25.00"))]),  # nunca más que el saldo
		(1130, 0, []),
	],
)
def test_propuesta(pendiente, asignado, filas):
	assert rc.propuesta(LICENCIA, total=D(1130), pendiente=D(pendiente), asignado=D(asignado)) == filas


def test_propuesta_sin_renta():
	assert rc.propuesta({}, total=D(1130), pendiente=D(1130), asignado=D(1080)) == []
	assert rc.propuesta(LICENCIA, total=D(50), pendiente=D(50), asignado=D(50)) == []
	assert rc.propuesta({5: D("0.05")}, total=D(1), pendiente=D(1), asignado=D(1)) == []


def test_propuesta_con_dos_tasas():
	filas = rc.propuesta({10: D(100), 5: D(200)}, total=D(339), pendiente=D(339), asignado=D(319))
	assert filas == [(D("200.00"), 5, D("10.00")), (D("100.00"), 10, D("10.00"))]


def test_textos():
	assert rc.pregunta(D(1050)) == "Este cliente pudo retenerte $1,050.00 de renta. ¿Lo hizo?"
	assert rc.descripcion("F-1") == "Renta retenida por el cliente en F-1"
	assert rc.FILAS_FIJAS == (
		"Con el pago validado solo se puede completar la constancia: su número, su fecha y el archivo. Para cambiar la renta, cancele el "
		"pago y corríjalo."
	)
	assert rc.ERROR_RETENCION_DE_ERPNEXT == (
		"DTE-RENTA-13: Esta factura lleva la retención de impuestos de ERPNext («Consider for Tax Withholding»), que sube el total y el DTE "
		"saldría con un monto equivocado. Quítela. La renta que retenga el cliente se registra en el pago, en «Renta retenida por el cliente»."
	)


FILA = {
	"numero": 2,
	"factura": "F-1",
	"base": D(1000),
	"monto": D(50),
	"en_el_pago": True,
	"neto": D(1000),
	"otras": D(0),
}


@pytest.mark.parametrize(
	("cambio", "texto"),
	[
		({}, None),
		({"monto": D("0.01")}, None),
		({"en_el_pago": False}, "la factura F-1 no está en las referencias de este pago."),
		({"monto": D(0)}, "la renta retenida debe ser mayor que cero y menor que la base."),
		({"monto": D(1000)}, "la renta retenida debe ser mayor que cero y menor que la base."),
		({"neto": D("999.99")}, "la base pasa del valor sin IVA de la factura F-1, $999.99."),
		(
			{"otras": D("0.01")},
			"la base pasa del valor sin IVA de la factura F-1, $1,000.00, y ya se registraron $0.01.",
		),
	],
)
def test_error_fila(cambio, texto):
	assert rc.error_fila(FILA | cambio) == (texto and f"Renta retenida por el cliente, fila 2: {texto}")


def test_monto_distinto_de_base_por_tasa():
	assert rc.aviso_monto(1, D(1000), 5, D(50)) is None
	assert rc.aviso_monto(1, D(1000), 5, D("50.01")) is None
	assert rc.aviso_monto(1, D(1000), 5, D("49.98")) is not None
	assert rc.aviso_monto(2, D(1000), 5.0, D(999)) == (
		"Renta retenida por el cliente, fila 2: el monto es de $999.00, y $1,000.00 al 5 % son $50.00. Compárelo con la constancia del "
		"cliente. Puede validar igual."
	)


def test_la_constancia_es_privada():
	assert rc.error_constancia_publica(None) is None
	assert rc.error_constancia_publica("/private/files/c.pdf") is None
	assert rc.error_constancia_publica("/files/c.pdf") == (
		"La constancia del cliente es un archivo público: cualquiera que conozca su dirección la puede descargar. Quítela y súbala "
		"otra vez como archivo privado."
	)


def test_recordatorio():
	asuetos = plazos.Asuetos(
		"MH", datetime.date(2027, 1, 1), datetime.date(2027, 12, 31), frozenset({datetime.date(2027, 1, 1)})
	)

	def aviso(dia, cuantas=3, lista=asuetos):
		return rc.recordatorio("Aurora", datetime.date(2027, 1, dia), lista, cuantas)

	# El 1 es asueto, el 2 y el 3 son fin de semana
	assert aviso(3) is None
	assert aviso(1, lista=None) is not None
	assert aviso(4, cuantas=0) is None
	assert aviso(4) == aviso(20)
	assert aviso(4) == (
		"[DTE-RENTA-11] Renta retenida por clientes sin constancia de Aurora, enero de 2027",
		"DTE-RENTA-11: Aurora tiene 3 retenciones de renta de sus clientes sin constancia. Pídala a cada cliente y adjúntela en el pago: es "
		"el respaldo del saldo a favor (Código Tributario, art. 145). Están en el informe «Renta retenida por clientes», con el filtro «Sin "
		"constancia».",
	)
	assert "tiene 1 retención de renta" in aviso(4, cuantas=1)[1]
