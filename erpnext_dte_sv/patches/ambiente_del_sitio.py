"""ESP-025: un solo ambiente por sitio. Los sitios que ya existen quedan con el de los DTE que numeraron."""

import frappe

from erpnext_dte_sv import ambiente_del_sitio, conexion, datos
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import ambiente as reglas


def execute():
	con_numero = frappe.get_all(DT, {"numero_control": ["is", "set"]}, pluck="ambiente", distinct=True)
	emisores = dict(frappe.get_all("Emisor DTE", fields=["name", "ambiente"], as_list=True))
	sitio = reglas.al_actualizar(set(con_numero), set(emisores.values()))
	ambiente_del_sitio.guardar(sitio)
	if sitio.mezclado:  # cada empresa conserva el suyo, con que se consultan sus DTE
		texto = reglas.MSG_MEZCLADO
		datos.avisar(datos.administradores_y_tecnicos(), texto, texto, ambiente_del_sitio.SITIO)
		return
	ambiente_del_sitio.copiar_a_los_emisores(sitio.ambiente)
	if sitio.usado:
		for emisor in emisores:
			conexion.borrar_credenciales(emisor, reglas.el_otro(sitio.ambiente))
