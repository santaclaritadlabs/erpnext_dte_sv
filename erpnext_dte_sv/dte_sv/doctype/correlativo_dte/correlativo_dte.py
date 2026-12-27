import frappe
from frappe.model.document import Document

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import correlativo as reglas


class CorrelativoDTE(Document):
	"""Una serie por empresa (o por establecimiento) y ejercicio, compartida por todos los tipos de DTE.

	El System Manager (técnico) solo lo crea a mano para fijar el punto de partida, antes de que el conector
	lo use: si ya existe, el nombre se repite y no se guarda. Puede corregir ese punto de partida
	mientras el conector no haya asignado números; después, el número solo lo cambian siguiente_numero() y
	«Reanudar numeración».
	"""

	def autoname(self):
		self.name = _nombre(self.empresa, self.establecimiento, self.ejercicio)

	def onload(self):
		self.set_onload("se_reanuda", bool(self.detenida) and datos.TECNICO in frappe.get_roles())

	def validate(self):
		numeracion = frappe.db.get_value("Emisor DTE", self.empresa, "numeracion")
		datos.error(reglas.error_alcance(numeracion, self.establecimiento))
		datos.error(reglas.error_punto_de_partida(self.ultimo_numero or 0))
		nombre = _nombre(self.empresa, self.establecimiento, self.ejercicio)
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


def _nombre(empresa, establecimiento, ejercicio):
	return f"{establecimiento or empresa}-{ejercicio}"


def serie(empresa, establecimiento, fecha_emision):
	"""(nombre del correlativo, establecimiento de la serie, ejercicio) de un DTE."""
	ejercicio = reglas.ejercicio(fecha_emision)
	numeracion = frappe.db.get_value("Emisor DTE", empresa, "numeracion")
	establecimiento = reglas.establecimiento_de_la_serie(numeracion, establecimiento)
	return _nombre(empresa, establecimiento, ejercicio), establecimiento, ejercicio


def siguiente_numero(empresa, establecimiento, fecha_emision):
	"""Asigna el siguiente número de la serie, dentro de la transacción de quien lo pide.

	El correlativo queda bloqueado hasta que esa transacción termine:
	si dos procesos lo piden a la vez, el segundo espera al primero. Si la transacción se
	deshace, el número no se consume.
	"""
	nombre, establecimiento, ejercicio = serie(empresa, establecimiento, fecha_emision)
	# Crear la serie o sumar uno en una sola sentencia: toma el bloqueo exclusivo de la fila de una
	# vez, así dos procesos nunca se bloquean entre sí (un SELECT ... FOR UPDATE previo sí podría).
	# shortcut: sintaxis de MariaDB/MySQL, la única base de datos que el conector soporta por ahora.
	frappe.db.sql(
		"""insert into `tabCorrelativo DTE`
			(name, empresa, establecimiento, ejercicio, ultimo_numero, en_uso, creation, modified, owner, modified_by)
		values (%(nombre)s, %(empresa)s, %(establecimiento)s, %(ejercicio)s, 1, 1, now(6), now(6), %(usuario)s, %(usuario)s)
		on duplicate key update ultimo_numero = ultimo_numero + 1, en_uso = 1, modified = now(6),
			modified_by = %(usuario)s""",
		{
			"nombre": nombre,
			"empresa": empresa,
			"establecimiento": establecimiento or None,
			"ejercicio": ejercicio,
			"usuario": frappe.session.user,
		},
	)
	numero = frappe.db.sql("select ultimo_numero from `tabCorrelativo DTE` where name = %s", nombre)[0][0]
	if not reglas.dentro_del_limite(numero):
		_avisar_limite(nombre)
		frappe.throw(reglas.MSG_LIMITE.format(serie=nombre))
	return numero


def _avisar_limite(nombre):
	"""Avisa a los administradores DTE y a los System Manager aunque la transacción que pidió el número se deshaga. Hace commit."""

	def avisar():
		texto = reglas.MSG_LIMITE.format(serie=nombre)
		datos.avisar(datos.administradores_y_tecnicos(), texto, texto, "Correlativo DTE", nombre)
		frappe.db.commit()

	frappe.db.after_rollback.add(avisar)
