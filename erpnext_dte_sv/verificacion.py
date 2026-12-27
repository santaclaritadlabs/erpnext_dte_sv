"""Verificación de la bitácora (RNF-046): la cadena de cada emisor y la del sitio, comparadas también con la copia
externa. Diaria con las líneas nuevas, semanal completa y completa a pedido."""

import frappe

from erpnext_dte_sv import agentes, bitacora, conservacion, datos
from erpnext_dte_sv.reglas import bitacora as reglas
from erpnext_dte_sv.reglas.estados import CONECTOR


def verificar_todo(empresa, usuario=None, completa=False):
	"""Cadena de la empresa y del sitio. Anota la verificación y avisa DTE-BIT-01 si algo no coincide."""
	resultado = {}
	for cadena in (empresa, bitacora.SITIO):
		rota = bitacora.verificar(cadena, completa)
		resultado[cadena] = rota
		if rota:
			texto = reglas.msg_bit_01(cadena, rota)
			datos.avisar(datos.administradores_y_tecnicos(), texto, texto, "Emisor DTE", empresa)
	try:
		distintas = conservacion.comparar_bitacora(
			empresa, completa
		)  # avisa DTE-ARCH-02 por cada día distinto
	except Exception:
		frappe.log_error(f"Bitácora de {empresa}: no se pudo comparar con la copia externa")
		distintas = []  # sin acceso a la copia externa: también lo informa la copia de cada hora
	if distintas:
		resultado["copia_externa"] = distintas
	bitacora.anotar(
		"Verificación de la bitácora",
		empresa,
		resultado="Error" if any(resultado.values()) else "Correcto",
		detalle={"primera_linea_rota": resultado, "completa": completa},
		usuario=usuario,
	)
	return resultado


@frappe.whitelist(methods=["POST"])
def verificar_bitacora(empresa):
	"""Revisión completa en segundo plano; avisa a quien la pidió al terminar."""
	agentes.solo_personas()
	frappe.only_for(datos.ROLES_DE_GESTION)
	frappe.enqueue(
		"erpnext_dte_sv.verificacion.verificar_y_avisar",
		queue="long",
		timeout=3600,
		job_id=f"dte-verificar-{empresa}",
		deduplicate=True,
		empresa=empresa,
		usuario=frappe.session.user,
	)
	return "La revisión completa de la bitácora corre en segundo plano. Te avisamos al terminar."


def verificar_y_avisar(empresa, usuario):
	"""Verificación completa pedida con el botón: anota el resultado y lo envía por correo a quien la pidió. Hace commit."""
	resultado = verificar_todo(empresa, usuario=usuario, completa=True)
	frappe.db.commit()
	rotas = [f"{c}: desde la línea {n}" for c, n in resultado.items() if n and c != "copia_externa"]
	rotas += (
		[f"copia externa distinta: {', '.join(resultado['copia_externa'])}"]
		if resultado.get("copia_externa")
		else []
	)
	texto = reglas.msg_verificacion(empresa, rotas)
	datos.avisar(
		[usuario],
		f"Verificación de la bitácora de {empresa} ({bitacora.ahora_sv():%d/%m/%Y %H:%M})",
		texto,
		"Emisor DTE",
		empresa,
	)
	frappe.db.commit()


def verificacion_diaria():
	"""Cada día: verifica las líneas nuevas de cada emisor activo. Hace commit por emisor."""
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		verificar_todo(empresa, usuario=CONECTOR)
		frappe.db.commit()
		_avisar_si_falta_completa(empresa)


def _avisar_si_falta_completa(empresa):
	"""Si la semanal se corta (tiempo máximo, worker caído), nadie lo vería: queda solo en el registro de errores. Hace commit."""
	ultima = frappe.db.get_value(
		bitacora.DT,
		{"cadena": empresa, "tipo": "Verificación de la bitácora", "detalle": ["like", '%"completa": true%']},
		"fecha",
		order_by="numero desc",
	)
	primera = frappe.db.get_value(bitacora.DT, {"cadena": empresa}, "fecha", order_by="numero asc")
	if reglas.falta_completa(ultima, primera, bitacora.ahora_sv()):
		texto = reglas.msg_bit_03(empresa, ultima)
		datos.avisar(
			datos.administradores_y_tecnicos(),
			"[DTE-BIT-03] Bitácora sin verificación completa",
			texto,
			"Emisor DTE",
			empresa,
		)
		frappe.db.commit()


def verificacion_semanal():
	"""La cadena completa: detecta una línea cambiada después de su primera verificación. El programador la corre en la
	cola default con 300 s; cada empresa va a su propio trabajo en la cola long, como la revisión pedida a mano."""
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		frappe.enqueue(
			"erpnext_dte_sv.verificacion.verificacion_completa",
			queue="long",
			timeout=3600,
			job_id=f"dte-verificar-semanal-{empresa}",
			deduplicate=True,
			empresa=empresa,
		)


def verificacion_completa(empresa):
	"""Verificación completa de un emisor, para la tarea semanal. Hace commit."""
	verificar_todo(empresa, usuario=CONECTOR, completa=True)
	frappe.db.commit()
