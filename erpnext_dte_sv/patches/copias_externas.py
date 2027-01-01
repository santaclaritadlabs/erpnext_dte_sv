"""La lista «Copia externa de los DTE» pasa a ser dos casillas; cada empresa conserva lo que eligió. Lo que no tiene sello deja de
esperar su copia, y cada invalidación ya copiada deja su marca en la próxima copia, sin subir el evento de nuevo."""

import frappe

from erpnext_dte_sv.registro import DT, INVALIDACION
from erpnext_dte_sv.reglas import archivo

EN_LA_NUBE = "Almacenamiento compatible con S3"  # la opción de la lista anterior


def execute():
	if frappe.db.has_column("Emisor DTE", "copia_externa"):
		frappe.db.sql(
			"update `tabEmisor DTE` set copia_nube = 1, copia_correo = 0 where copia_externa = %s", EN_LA_NUBE
		)
	sin_sello = frappe.get_all(
		DT,
		{
			"estado": ["not in", archivo.SE_COPIAN],
			"copia_externa": ["in", (archivo.PENDIENTE, archivo.ERROR)],
		},
		pluck="name",
	)
	if sin_sello:
		frappe.db.sql(
			"""update `tabDTE Archivo` set copia = if(nombre like %s, %s, %s), copia_error = null, intentos_desde = null
			where parenttype = %s and parent in %s and copia in %s""",
			(
				f"%-{archivo.SUFIJO_RECHAZADO}-%",
				archivo.SIN_COPIA,
				archivo.AL_SELLAR,
				DT,
				sin_sello,
				(archivo.PENDIENTE, archivo.ERROR),
			),
		)
		frappe.db.sql(
			f"update `tab{DT}` set copia_externa = %s where name in %s", (archivo.AL_SELLAR, sin_sello)
		)
	frappe.db.sql(
		f"""update `tabDTE Archivo` a join `tab{DT}` d on d.name = a.parent set a.copia = %s
		where a.parenttype = %s and a.copia = %s and a.nombre = concat(a.parent, '.json') and d.clase = %s""",
		(archivo.PENDIENTE, DT, archivo.COPIADO, INVALIDACION),
	)
