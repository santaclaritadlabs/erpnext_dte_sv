"""Resumen diario de integridad (opcional): saca de la base de datos el hash del día, por correo a personas de la
empresa que no administran el servidor. Sin datos de clientes ni montos."""

import datetime

import frappe
from markupsafe import escape

from erpnext_dte_sv import bitacora, datos
from erpnext_dte_sv.bitacora import SITIO, ahora_sv

EMISOR = "Emisor DTE"
HORA = 6
CIERRE = (
	'Guarde este correo. Sirve para comprobar, en una auditoría, que los registros de facturación electrónica no se '
	'cambiaron después de esta fecha: el hash de este correo debe coincidir con el que muestra el sistema para este día en '
	'"Verificar bitácora". Si no coincide, informe a la gerencia.')


def _cuenta(empresa):
	return frappe.db.get_value("Email Account", {"company": empresa, "enable_outgoing": 1}, "email_id") or None


def contenido(empresa, dia, verificacion):
	"""Asunto y cuerpo del resumen del día."""
	nombre = frappe.db.get_value("Company", empresa, "company_name")
	filas = [("Fecha", dia.strftime("%d/%m/%Y"))]
	for cadena, titulo in ((empresa, "empresa"), (SITIO, "sitio")):
		n, h = bitacora.ultima_del_dia(cadena, dia)
		filas.append((f"Última línea del día, cadena de la {titulo}", f"número {n} · SHA-256 {h}"))
	estados = frappe.db.sql("select estado, count(*) from `tabDTE` where empresa=%s and fecha_emision=%s and "
		"clase='Documento' group by estado", (empresa, dia))
	conteo = dict(estados)
	filas.append(("DTE del día por estado", ", ".join(f"{e} {conteo.get(e, 0)}" for e in
		("Procesado", "Rechazado", "Contingencia", "Transmitiendo", "Pendiente", "Descartado"))))
	eventos = frappe.db.sql("select count(*) from `tabDTE` where empresa=%s and fecha_emision=%s and clase<>'Documento'",
		(empresa, dia))[0][0]
	filas.append(("Eventos de contingencia del día", str(eventos)))
	numeros = frappe.db.sql("select min(numero_control), max(numero_control) from `tabDTE` where empresa=%s and "
		"fecha_emision=%s and numero_control is not null and clase='Documento'", (empresa, dia))[0]
	filas.append(("Primer y último número de control", f"{numeros[0] or '—'} · {numeros[1] or '—'}"))
	rotas = [f"{c}: desde la línea {n}" for c, n in verificacion.items() if n]
	filas.append(("Verificación de la bitácora", "; ".join(rotas) if rotas else "Correcta"))
	asunto = f"Resumen de integridad DTE – {nombre} – {dia.strftime('%d/%m/%Y')}"
	cuerpo = "<table>" + "".join(f"<tr><td>{escape(a)}</td><td><b>{escape(b)}</b></td></tr>" for a, b in filas) + \
		f"</table><p>{escape(CIERRE)}</p>"
	return asunto, cuerpo


def enviar_resumenes():
	"""Cada hora: desde las 06:00 (hora de El Salvador), envía el resumen del día anterior a cada emisor que lo tiene
	activo y aún no lo envió. Si a las 23:00 no salió, avisa DTE-BIT-02."""
	ahora = ahora_sv()
	if ahora.hour < HORA:
		return
	ayer = ahora.date() - datetime.timedelta(days=1)
	for e in frappe.get_all(EMISOR, filters={"activo": 1, "resumen_diario": 1}, fields=["name", "resumen_enviado"]):
		if e.resumen_enviado and frappe.utils.getdate(e.resumen_enviado) >= ayer:
			continue
		correos = frappe.get_all("Destinatario Resumen DTE", filters={"parent": e.name, "parenttype": EMISOR},
			pluck="correo")
		verificacion = bitacora.verificar_todo(e.name, usuario="Conector")
		asunto, cuerpo = contenido(e.name, ayer, verificacion)
		try:
			frappe.sendmail(recipients=correos, sender=_cuenta(e.name), subject=asunto, message=cuerpo, now=True,
				add_unsubscribe_link=0)
		except Exception as error:
			frappe.db.rollback()
			if ahora.hour >= 23:
				texto = (f"DTE-BIT-02: El resumen diario de integridad de {e.name} del {ayer:%d/%m/%Y} no se pudo enviar en "
					f"todo el día ({str(error)[:200]}). Revise la cuenta de correo de salida de la empresa.")
				datos.avisar(datos.tecnicos(), "[DTE-BIT-02] Resumen diario sin enviar", texto, EMISOR, e.name)
				datos.avisar(datos.administradores(), "[DTE-BIT-02] Resumen diario sin enviar", texto, EMISOR, e.name)
				bitacora.anotar("Resumen diario", e.name, resultado="Error", usuario="Conector",
					detalle={"dia": str(ayer), "error": str(error)[:500]})
				frappe.db.set_value(EMISOR, e.name, "resumen_enviado", ayer, update_modified=False)
			frappe.db.commit()
			continue
		bitacora.anotar("Resumen diario", e.name, usuario="Conector", detalle={"dia": str(ayer), "destinatarios": correos})
		frappe.db.set_value(EMISOR, e.name, "resumen_enviado", ayer, update_modified=False)
		frappe.db.commit()


def destinatarios_cambiados(doc):
	"""Cambio en la casilla o la tabla: correo a los destinatarios anteriores y a los nuevos, y aviso en ERPNext."""
	antes = doc.get_doc_before_save()
	if not antes:
		return
	viejo = [(r.nombre, r.cargo, r.correo) for r in antes.destinatarios_resumen] if antes.resumen_diario else []
	nuevo = [(r.nombre, r.cargo, r.correo) for r in doc.destinatarios_resumen] if doc.resumen_diario else []
	if viejo == nuevo:
		return
	lista = lambda filas: "; ".join(f"{n}, {c or 'sin cargo'}, {m}" for n, c, m in filas) or "nadie (resumen desactivado)"
	nombre = frappe.db.get_value("Company", doc.empresa, "company_name")
	texto = (f"Se cambiaron los destinatarios del resumen diario de integridad de {nombre}. Antes: {lista(viejo)}. "
		f"Ahora: {lista(nuevo)}. Cambió: {frappe.session.user}, {ahora_sv():%d/%m/%Y %H:%M}. Si usted no esperaba este "
		"cambio, informe a la gerencia.")
	correos = sorted({m for *_, m in viejo + nuevo})
	if correos:
		frappe.sendmail(recipients=correos, sender=_cuenta(doc.empresa), subject=f"Cambio en el resumen de integridad DTE – "
			f"{nombre}", message=f"<p>{escape(texto)}</p>", add_unsubscribe_link=0)
	datos.avisar(datos.administradores(), "Cambio en los destinatarios del resumen de integridad", texto, EMISOR, doc.name)


def error_destinatarios(activo, filas):
	"""Con la casilla marcada hace falta al menos un destinatario con correo."""
	if activo and not any(f.get("correo") for f in filas):
		return "Agrega al menos un destinatario con su correo para enviar el resumen diario de integridad."
	return None
