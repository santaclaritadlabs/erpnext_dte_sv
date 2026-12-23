"""Plazos en días hábiles (ESP-010, «Días hábiles»): reglas puras. Los días inhábiles llegan ya leídos de la «Lista de
asuetos del MH» del Emisor DTE."""

import calendar
import datetime
import itertools
from typing import NamedTuple

FIN_DEL_DIA = datetime.time(23, 59, 59)
SABADO = 5
# NCT 13.1, cuadro 6: crédito fiscal, nota de remisión, notas de crédito y débito, comprobantes de retención, de liquidación y de donación y
# retorno se invalidan hasta el décimo día hábil del mes siguiente al del sello.
EN_DIAS_HABILES = ("03", "04", "05", "06", "07", "08", "15", "18")
DIAS_HABILES = 10
# Actividades del emisor con dos años para invalidar o retornar una factura (Anexo V, campo 9, regla 7; MF X).
MEDICAMENTOS = ("21001", "21008", "46482", "46484", "46491", "47721")


class Asuetos(NamedTuple):
	"""La lista de asuetos: su nombre, el período que cubre y sus días inhábiles."""

	lista: str
	desde: datetime.date
	hasta: datetime.date
	dias: frozenset


def mas_meses(fecha, meses):
	"""El mismo día, `meses` después; si ese día no existe en el mes, el último día del mes (30/11 → 28/02)."""
	m = fecha.month - 1 + meses
	ano, mes = fecha.year + m // 12, m % 12 + 1
	return datetime.date(ano, mes, min(fecha.day, calendar.monthrange(ano, mes)[1]))


def mes(fecha):
	"""«abril»."""
	meses = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
	return meses[fecha.month - 1]


def periodo(fecha):
	"""«abril de 2026»."""
	return f"{mes(fecha)} de {fecha.year}"


def mes_siguiente(fecha):
	"""El primer día del mes siguiente."""
	return datetime.date(fecha.year + fecha.month // 12, fecha.month % 12 + 1, 1)


def fin_de_mes(fecha):
	return mes_siguiente(fecha) - datetime.timedelta(days=1)


def _habil(desde, cuantos, inhabiles, *, paso=1):
	"""El día hábil número `cuantos` contando desde ese día, hacia adelante o, con paso -1, hacia atrás."""
	dias = (desde + n * datetime.timedelta(days=paso) for n in itertools.count())
	habiles = (dia for dia in dias if dia.weekday() < SABADO and dia not in inhabiles)
	return next(itertools.islice(habiles, cuantos - 1, None))


def habiles_antes_de_fin_de_mes(fecha, cuantos, asuetos):
	"""El día en que quedan `cuantos` días hábiles del mes, contándolo a él. asuetos: la lista del emisor o None."""
	return _habil(fin_de_mes(fecha), cuantos, asuetos.dias if asuetos else (), paso=-1)


def primer_habil(fecha, asuetos):
	"""El primer día hábil del mes de esa fecha. asuetos: la lista del emisor o None."""
	return _habil(fecha.replace(day=1), 1, asuetos.dias if asuetos else ())


def limite(sello, asuetos, cuantos=DIAS_HABILES):
	"""(último día, si la lista cubre el conteo): el décimo día hábil, o el número `cuantos`, del mes siguiente al del sello. Si algún día del
	conteo queda fuera del período de la lista, o no hay lista (None), solo son inhábiles los sábados y domingos: la
	fecha sale igual o anterior a la real, nunca posterior."""
	primero = mes_siguiente(sello)
	if asuetos:
		ultimo = _habil(primero, cuantos, asuetos.dias)
		if asuetos.desde <= primero and ultimo <= asuetos.hasta:
			return ultimo, True
	return _habil(primero, cuantos, ()), False


def en_dias_habiles(tipos):
	return [tipo for tipo in tipos if tipo in EN_DIAS_HABILES]


def falta_el_ano(asuetos, ano):
	"""Si la lista no cubre entero ese año."""
	return asuetos.desde > datetime.date(ano, 1, 1) or asuetos.hasta < datetime.date(ano, 12, 31)


def texto_de_la_lista(asuetos):
	"""La lista elegida, para «Formato del MH»."""
	if not asuetos:
		return "sin elegir"
	return (
		f"{asuetos.lista}: del {asuetos.desde:%d/%m/%Y} al {asuetos.hasta:%d/%m/%Y}; días inhábiles: {len(asuetos.dias)}. "
		"Un medio día libre cuenta como hábil."
	)


def msg_habil_01(empresa, asuetos, sello, ultimo):
	"""DTE-HABIL-01: el plazo se contó sin la lista."""
	lista = (
		f"la «Lista de asuetos del MH» ({asuetos.lista}) cubre del {asuetos.desde:%d/%m/%Y} al {asuetos.hasta:%d/%m/%Y}"
		if asuetos
		else "el Emisor DTE no tiene «Lista de asuetos del MH»"
	)
	return (
		f"DTE-HABIL-01: En {empresa}, {lista}, y el plazo para invalidar los DTE sellados en {periodo(sello)} se cuenta en "
		f"{periodo(ultimo)}. El conector contó como inhábiles solo los sábados y domingos: el plazo vence el "
		f"{ultimo:%d/%m/%Y}, igual o antes que la fecha real. Agrega a la lista los días inhábiles del calendario "
		"tributario del MH; al guardarla, el conector recalcula el plazo."
	)


def msg_habil_02(empresa, asuetos, ano):
	"""DTE-HABIL-02: la lista no cubre el año siguiente."""
	return (
		f"DTE-HABIL-02: La «Lista de asuetos del MH» de {empresa} ({asuetos.lista}) cubre del {asuetos.desde:%d/%m/%Y} al "
		f"{asuetos.hasta:%d/%m/%Y} y no cubre todo {ano}. Agrega los días inhábiles de {ano} del calendario tributario del MH "
		f"y extiende la lista hasta el 31/12/{ano}: sin ellos, los plazos en días hábiles se cuentan solo con sábados y domingos."
	)
