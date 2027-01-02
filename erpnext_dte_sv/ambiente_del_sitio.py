"""El ambiente del sitio, en el documento único «Ambiente del sitio DTE» (ESP-025)."""

import frappe
from frappe.utils import cint

from erpnext_dte_sv import datos
from erpnext_dte_sv.registro import DOCUMENTO, DT, PENDIENTE
from erpnext_dte_sv.reglas import ambiente as reglas
from erpnext_dte_sv.reglas.configuracion import codigo_ambiente

SITIO = "Ambiente del sitio DTE"


def del_sitio(*, bloquear=False):
	"""bloquear: nadie lo cambia hasta que termine la transacción."""
	filas = dict(
		frappe.db.sql(
			f"select field, value from tabSingles where doctype = %s {'for update' if bloquear else ''}",
			SITIO,
		)
	)
	return reglas.Sitio(
		filas.get("ambiente") or "", *(bool(cint(filas.get(c))) for c in ("usado", "de_pruebas", "mezclado"))
	)


def impedimento(ambiente):
	return reglas.impedimento(del_sitio(), ambiente)


def guardar(sitio):
	frappe.db.set_single_value(SITIO, sitio._asdict())


def error_al_elegir(sitio, ambiente):
	en_espera = {
		"clase": DOCUMENTO,
		"estado": PENDIENTE,
		"numero_control": ["is", "not set"],
		"ambiente": reglas.el_otro(ambiente),
	}
	return reglas.error_al_elegir(sitio, ambiente, frappe.db.count(DT, en_espera))


def elegir(ambiente):
	"""Cambia el ambiente de todas las empresas del sitio. El Emisor DTE ya validó que se puede; se repite con el sitio bloqueado, por si otro
	proceso numeró mientras tanto."""
	sitio = del_sitio(bloquear=True)
	datos.error(error_al_elegir(sitio, ambiente))
	guardar(sitio._replace(ambiente=ambiente))
	copiar_a_los_emisores(ambiente)


def copiar_a_los_emisores(ambiente):
	for emisor in frappe.get_all("Emisor DTE", pluck="name"):
		valores = {"ambiente": ambiente, "codigo_ambiente": codigo_ambiente(ambiente)}
		frappe.db.set_value("Emisor DTE", emisor, valores, update_modified=False)
