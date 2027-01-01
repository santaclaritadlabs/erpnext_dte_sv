"""Las series que numeraban juntos los DTE de Pruebas y de Producción se separan. Los DTE emitidos conservan su número."""

import frappe
from frappe.model.rename_doc import rename_doc

from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas.configuracion import PRUEBAS

CORRELATIVO = "Correlativo DTE"


def execute():
	for s in frappe.get_all(
		CORRELATIVO, fields=["name", "empresa", "establecimiento", "ejercicio", "en_uso", "ambiente"]
	):
		if s.ambiente == PRUEBAS:  # ya separada
			continue
		del_emisor = frappe.db.get_value("Emisor DTE", s.empresa, "ambiente")
		ambiente, de_pruebas = reglas.series_al_actualizar(_mayores(s), s.en_uso, del_emisor)
		nombre_de_pruebas = reglas.nombre_de_la_serie(s.establecimiento or s.empresa, s.ejercicio, PRUEBAS)
		frappe.db.set_value(CORRELATIVO, s.name, "ambiente", ambiente, update_modified=False)
		if ambiente == PRUEBAS:
			rename_doc(
				doctype=CORRELATIVO,
				old=s.name,
				new=nombre_de_pruebas,
				force=True,
				ignore_permissions=True,
				show_alert=False,
			)
		elif de_pruebas and not frappe.db.exists(CORRELATIVO, nombre_de_pruebas):
			serie = {c: s[c] for c in ("empresa", "establecimiento", "ejercicio")}
			nueva = frappe.get_doc(
				{
					"doctype": CORRELATIVO,
					**serie,
					"ambiente": PRUEBAS,
					"ultimo_numero": de_pruebas,
					"en_uso": 1,
				}
			)
			# La serie de otro año pudo numerar de otra forma que la que el emisor tiene hoy.
			nueva.flags.ignore_validate = True
			nueva.insert(ignore_permissions=True)


def _mayores(s):
	"""{ambiente: el mayor número que usó un DTE de la serie}"""
	return dict(
		frappe.db.sql(
			"""select ambiente, max(cast(right(numero_control, 15) as unsigned)) from `tabDTE`
			where empresa = %(empresa)s and year(fecha_emision) = %(ejercicio)s and ifnull(numero_control, '') != ''
				and (%(establecimiento)s is null or establecimiento = %(establecimiento)s)
			group by ambiente""",
			{**s, "establecimiento": s.establecimiento or None},
		)
	)
