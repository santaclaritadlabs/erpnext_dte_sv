"""Al actualizar desde la entrega de configuración (ESP-005): sitio, protección y credenciales por ambiente."""

import base64

import frappe
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password

from erpnext_dte_sv import conexion, datos
from erpnext_dte_sv.reglas import firma
from erpnext_dte_sv.reglas import proteccion as prot

DT = "Emisor DTE"


def execute():
	for nombre in frappe.get_all(DT, pluck="name"):
		em = frappe.db.get_value(
			DT,
			nombre,
			["ambiente", "certificado_cargado", "contrasena_api", "contrasena_llave"],
			as_dict=True,
		)
		valores = {
			"sitio_autorizado": conexion.identidad_actual(),
			"proteccion": prot.NINGUNA,
			"acepto_riesgo": 0,
			"estado_pruebas": conexion.ESTADO_SIN_PROBAR,
			"estado_produccion": conexion.ESTADO_SIN_PROBAR,
		}
		s = conexion.sufijo(em.ambiente)
		if s:  # en Producción, las credenciales que había son las de producción
			for campo in ("contrasena_api", "contrasena_llave", "certificado"):
				valor = get_decrypted_password(DT, nombre, campo, raise_exception=False)
				if valor:
					set_encrypted_password(DT, nombre, valor, campo + s)
				remove_encrypted_password(DT, nombre, campo)
			valores |= {
				"contrasena_api": None,
				"contrasena_llave": None,
				"certificado_cargado": None,
				"contrasena_api" + s: em.contrasena_api,
				"contrasena_llave" + s: em.contrasena_llave,
				"certificado_cargado" + s: em.certificado_cargado,
			}
		# La vigencia, para el aviso de vencimiento; un certificado que no se lea se valida al firmar.
		cert = get_decrypted_password(DT, nombre, "certificado" + s, raise_exception=False)
		try:
			valores[f"certificado_vence_{conexion.amb(em.ambiente)}"] = firma.fecha_de_vencimiento(
				firma.leer(base64.b64decode(cert or ""))
			)
		except firma.ErrorDeCertificado:
			pass
		frappe.db.set_value(DT, nombre, valores, update_modified=False)
		texto = prot.aviso_sitio_autorizado(
			"La actualización del conector", frappe.local.site, nombre, em.ambiente
		)
		datos.avisar(datos.administradores(), texto, texto, DT, nombre)
