from typing import NamedTuple

import frappe
from frappe.model.document import Document
from frappe.utils import getdate

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import ambiente as ra
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO, PRUEBAS


class CorrelativoDTE(Document):
	"""Una serie por empresa (o por establecimiento), ejercicio y ambiente, compartida por todos los tipos de DTE.

	El System Manager (técnico) solo lo crea para fijar el punto de partida, aquí o en el Emisor DTE, antes de que el
	conector lo use: si ya existe, el nombre se repite y no se guarda. Puede corregir ese punto de partida
	mientras el conector no haya asignado números; después, el número solo lo cambian siguiente_numero() y
	«Reanudar numeración».
	"""

	def autoname(self):
		self.name = self._nombre()

	def _nombre(self):
		return reglas.nombre_de_la_serie(self.establecimiento or self.empresa, self.ejercicio, self.ambiente)

	def onload(self):
		tecnico = datos.TECNICO in frappe.get_roles()
		self.set_onload("se_reanuda", tecnico and bool(self.detenida))
		numeracion = frappe.db.get_value("Emisor DTE", self.empresa, "numeracion")
		vigente = not reglas.error_alcance(numeracion, self.establecimiento)
		self.set_onload("se_detiene", tecnico and not self.detenida and vigente)

	def validate(self):
		numeracion = frappe.db.get_value("Emisor DTE", self.empresa, "numeracion")
		datos.error(reglas.error_alcance(numeracion, self.establecimiento))
		if self.establecimiento:
			duena = frappe.db.get_value("Establecimiento DTE", self.establecimiento, "emisor")
			datos.error(reglas.error_establecimiento_ajeno(self.establecimiento, duena, self.empresa))
		datos.error(reglas.error_punto_de_partida(self.ultimo_numero or 0))
		nombre = self._nombre()
		datos.error(
			reglas.error_correlativo_existente(
				nombre, self.is_new() and frappe.db.exists("Correlativo DTE", nombre)
			)
		)
		datos.error(
			reglas.error_correccion(
				not self.is_new() and frappe.db.get_value("Correlativo DTE", self.name, "en_uso")
			)
		)


class Serie(NamedTuple):
	nombre: str
	empresa: str
	establecimiento: str
	ejercicio: int
	ambiente: str


def serie(empresa, establecimiento, ambiente, fecha_emision):
	"""La serie de la que toma su número un DTE."""
	ejercicio = reglas.ejercicio(fecha_emision)
	numeracion = frappe.db.get_value("Emisor DTE", empresa, "numeracion")
	establecimiento = reglas.establecimiento_de_la_serie(numeracion, establecimiento)
	nombre = reglas.nombre_de_la_serie(establecimiento or empresa, ejercicio, ambiente)
	return Serie(nombre, empresa, establecimiento, ejercicio, ambiente)


def usado_con_la_otra_numeracion(s):
	"""El mayor número de prueba que dejó la otra forma de numerar (única o por establecimiento), si se cambió en el año: el
	MH de pruebas rechaza los repetidos. En Producción no se cambia con números usados."""
	if s.ambiente != PRUEBAS:
		return 0
	otra = {"establecimiento": ["is", "set" if not s.establecimiento else "not set"]}
	return max(
		frappe.get_all(
			"Correlativo DTE",
			{"empresa": s.empresa, "ejercicio": s.ejercicio, "ambiente": s.ambiente, **otra},
			pluck="ultimo_numero",
		),
		default=0,
	)


def falta_respuesta(s):
	"""Si nadie dijo de qué número sigue la serie, y el conector no lo sabe porque nunca numeró en ella. La respuesta de un año sirve también
	para los DTE con fecha del anterior: en un sitio nuevo toman el 1, y si otro sistema ya lo usó, el MH los rechaza."""
	de_la_serie = {
		"empresa": s.empresa,
		"ambiente": s.ambiente,
		"establecimiento": s.establecimiento or ["is", "not set"],
	}
	conocida = frappe.get_all(
		"Correlativo DTE", de_la_serie, or_filters={"ejercicio": [">=", s.ejercicio], "en_uso": 1}, limit=1
	)
	return not conocida and not usado_con_la_otra_numeracion(s)


def series_del_ano(empresa, numeracion, ambiente):
	"""[(serie, código del establecimiento, si emite)] con esa forma de numerar."""
	ano = reglas.ejercicio(getdate())
	establecimientos = [("", "", 1)]
	if numeracion != CENTRALIZADO:
		establecimientos = frappe.get_all(
			"Establecimiento DTE",
			{"emisor": empresa},
			["name", "codigo_mh", "activo"],
			order_by="codigo_mh",
			as_list=True,
		)
	return [
		(
			Serie(reglas.nombre_de_la_serie(est or empresa, ano, ambiente), empresa, est, ano, ambiente),
			codigo_mh,
			activo,
		)
		for est, codigo_mh, activo in establecimientos
	]


def exigir_respuesta(empresa, numeracion, ambiente):
	"""DTE-AMBIENTE-06: nadie dijo si la empresa ya usó números de control este año en otro sistema."""
	for s, _, activo in series_del_ano(empresa, numeracion, ambiente):
		if activo and falta_respuesta(s):
			frappe.throw(ra.msg_sin_respuesta(empresa, s.ejercicio))


def siguiente_numero(empresa, establecimiento, ambiente, fecha_emision):
	"""Asigna el siguiente número de la serie, dentro de la transacción de quien lo pide.

	El correlativo queda bloqueado hasta que esa transacción termine:
	si dos procesos lo piden a la vez, el segundo espera al primero. Si la transacción se
	deshace, el número no se consume.
	"""
	s = serie(empresa, establecimiento, ambiente, fecha_emision)
	# Crear la serie o sumar uno en una sola sentencia: toma el bloqueo exclusivo de la fila de una
	# vez, así dos procesos nunca se bloquean entre sí (un SELECT ... FOR UPDATE previo sí podría).
	# shortcut: sintaxis de MariaDB/MySQL, la única base de datos que el conector soporta por ahora.
	frappe.db.sql(
		"""insert into `tabCorrelativo DTE`
			(name, empresa, establecimiento, ejercicio, ambiente, ultimo_numero, en_uso, creation, modified, owner, modified_by)
		values (%(nombre)s, %(empresa)s, %(establecimiento)s, %(ejercicio)s, %(ambiente)s, %(desde)s + 1, 1, now(6), now(6),
			%(usuario)s, %(usuario)s)
		on duplicate key update ultimo_numero = greatest(ultimo_numero, %(desde)s) + 1, en_uso = 1, modified = now(6),
			modified_by = %(usuario)s""",
		{
			**s._asdict(),
			"establecimiento": s.establecimiento or None,
			"desde": usado_con_la_otra_numeracion(s),
			"usuario": frappe.session.user,
		},
	)
	numero = frappe.db.sql("select ultimo_numero from `tabCorrelativo DTE` where name = %s", s.nombre)[0][0]
	if not reglas.dentro_del_limite(numero):
		_avisar_limite(s.nombre)
		frappe.throw(reglas.MSG_LIMITE.format(serie=s.nombre))
	return numero


def _avisar_limite(nombre):
	"""Avisa a los administradores DTE y a los System Manager aunque la transacción que pidió el número se deshaga. Hace commit."""

	def avisar():
		texto = reglas.MSG_LIMITE.format(serie=nombre)
		datos.avisar(datos.administradores_y_tecnicos(), texto, texto, "Correlativo DTE", nombre)
		frappe.db.commit()

	frappe.db.after_rollback.add(avisar)
