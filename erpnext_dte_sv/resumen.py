"""Resumen diario de integridad (opcional): saca de la base de datos el hash del día, por correo a personas de la
empresa que no administran el servidor. Sin datos de clientes ni montos."""

import datetime

import frappe
from markupsafe import escape

from erpnext_dte_sv import bitacora, conexion, datos, entrega, verificacion
from erpnext_dte_sv.bitacora import SITIO, ahora_sv
from erpnext_dte_sv.registro import DOCUMENTO, DT, EVENTO, EVENTO_DE_RETORNO
from erpnext_dte_sv.reglas import bitacora as reglas_bitacora
from erpnext_dte_sv.reglas import correlativo
from erpnext_dte_sv.reglas.estados import CONECTOR, ESTADOS

EMISOR = "Emisor DTE"
HORA = 6
CIERRE = (
	"Guarde este correo. Sirve para comprobar, en una auditoría, que los registros de facturación electrónica no se "
	"cambiaron después de esta fecha: el hash de este correo debe coincidir con el que muestra el sistema para este día en "
	'"Verificar bitácora". Si no coincide, informe a la gerencia.'
)


def contenido(empresa, dia, verificacion):
	"""Asunto y cuerpo del resumen del día."""
	nombre = frappe.db.get_value("Company", empresa, "company_name")
	filas = [("Fecha", dia.strftime("%d/%m/%Y"))]
	for cadena, titulo in ((empresa, "empresa"), (SITIO, "sitio")):
		n, h = bitacora.ultima_del_dia(cadena, dia)
		filas.append((f"Última línea del día, cadena de la {titulo}", f"número {n} · SHA-256 {h}"))
	estados = frappe.db.sql(
		"select estado, count(*) from `tabDTE` where empresa=%s and fecha_emision=%s and "
		"clase='Documento' group by estado",
		(empresa, dia),
	)
	conteo = dict(estados)
	filas.append(("DTE del día por estado", ", ".join(f"{e} {conteo.get(e, 0)}" for e in ESTADOS)))
	for clase, rotulo in ((EVENTO, "Eventos de contingencia"), (EVENTO_DE_RETORNO, "Eventos de retorno")):
		eventos = frappe.db.count(DT, {"empresa": empresa, "fecha_emision": dia, "clase": clase})
		filas.append((f"{rotulo} del día", str(eventos)))
	filas += _primeros_y_ultimos(empresa, dia)
	rotas = [f"{c}: desde la línea {n}" for c, n in verificacion.items() if n]
	filas.append(("Verificación de la bitácora", "; ".join(rotas) if rotas else "Correcta"))
	asunto = f"Resumen de integridad DTE – {nombre} – {dia.strftime('%d/%m/%Y')}"
	cuerpo = (
		"<table>"
		+ "".join(f"<tr><td>{escape(a)}</td><td><b>{escape(b)}</b></td></tr>" for a, b in filas)
		+ f"</table><p>{escape(CIERRE)}</p>"
	)
	return asunto, cuerpo


def _primeros_y_ultimos(empresa, dia):
	"""Una fila por cada serie que dio números ese día."""
	rotulo = "Primer y último número de control"
	numeracion = frappe.db.get_value(EMISOR, empresa, "numeracion")
	dtes = frappe.get_all(
		DT,
		{"empresa": empresa, "fecha_emision": dia, "clase": DOCUMENTO, "numero_control": ["is", "set"]},
		["ambiente", "establecimiento.codigo_mh", "numero_control"],
	)
	extremos = correlativo.extremos(
		(
			(d.ambiente, correlativo.establecimiento_de_la_serie(numeracion, d.codigo_mh or "")),
			d.numero_control,
		)
		for d in dtes
	)
	return [
		(f"{rotulo}, {', '.join(filter(None, serie))}", f"{primero} · {ultimo}")
		for serie, primero, ultimo in extremos
	] or [(rotulo, "— · —")]


def enviar_resumenes():
	"""Cada hora: desde las 06:00 (hora de El Salvador), envía el resumen del día anterior a cada emisor que lo tiene
	activo y aún no lo envió. Si a las 23:00 no salió, avisa DTE-BIT-02. Hace commit."""
	ahora = ahora_sv()
	if ahora.hour < HORA:
		return
	ayer = ahora.date() - datetime.timedelta(days=1)
	for e in frappe.get_all(
		EMISOR,
		filters={"activo": 1, "resumen_diario": 1, "sitio_autorizado": conexion.identidad_actual()},
		fields=["name", "resumen_enviado"],
	):
		if e.resumen_enviado and frappe.utils.getdate(e.resumen_enviado) >= ayer:
			continue
		correos = frappe.get_all(
			"Destinatario Resumen DTE", filters={"parent": e.name, "parenttype": EMISOR}, pluck="correo"
		)
		resultado = verificacion.verificar_todo(e.name, usuario=CONECTOR)
		asunto, cuerpo = contenido(e.name, ayer, resultado)
		try:
			frappe.sendmail(
				recipients=correos,
				sender=entrega.cuenta_interna(e.name),
				subject=asunto,
				message=cuerpo,
				now=True,
				add_unsubscribe_link=0,
			)
		except Exception as error:
			frappe.db.rollback()
			if ahora.hour >= 23:
				texto = reglas_bitacora.msg_bit_02(e.name, ayer, error)
				datos.avisar(
					datos.administradores_y_tecnicos(),
					"[DTE-BIT-02] Resumen diario sin enviar",
					texto,
					EMISOR,
					e.name,
				)
				bitacora.anotar(
					"Resumen diario",
					e.name,
					resultado="Error",
					usuario=CONECTOR,
					detalle={"dia": str(ayer), "error": str(error)[:500]},
				)
				frappe.db.set_value(EMISOR, e.name, "resumen_enviado", ayer, update_modified=False)
			frappe.db.commit()
			continue
		bitacora.anotar(
			"Resumen diario", e.name, usuario=CONECTOR, detalle={"dia": str(ayer), "destinatarios": correos}
		)
		frappe.db.set_value(EMISOR, e.name, "resumen_enviado", ayer, update_modified=False)
		frappe.db.commit()


def destinatarios_cambiados(doc):
	"""Cambio en la casilla o la tabla: correo a los destinatarios anteriores y a los nuevos, y aviso en ERPNext."""
	antes = doc.get_doc_before_save()
	if not antes:
		return
	viejo = (
		[(r.nombre, r.cargo, r.correo) for r in antes.destinatarios_resumen] if antes.resumen_diario else []
	)
	nuevo = [(r.nombre, r.cargo, r.correo) for r in doc.destinatarios_resumen] if doc.resumen_diario else []
	if viejo == nuevo:
		return
	lista = lambda filas: (
		"; ".join(f"{n}, {c or 'sin cargo'}, {m}" for n, c, m in filas) or "nadie (resumen desactivado)"
	)
	nombre = frappe.db.get_value("Company", doc.empresa, "company_name")
	texto = (
		f"Se cambiaron los destinatarios del resumen diario de integridad de {nombre}. Antes: {lista(viejo)}. "
		f"Ahora: {lista(nuevo)}. Cambió: {frappe.session.user}, {ahora_sv():%d/%m/%Y %H:%M}. Si usted no esperaba este "
		"cambio, informe a la gerencia."
	)
	correos = sorted({m for *_, m in viejo + nuevo})
	if correos and conexion.sitio_autorizado(doc.empresa):
		frappe.sendmail(
			recipients=correos,
			sender=entrega.cuenta_interna(doc.empresa),
			subject=f"Cambio en el resumen de integridad DTE – {nombre}",
			message=f"<p>{escape(texto)}</p>",
			add_unsubscribe_link=0,
		)
	datos.avisar(
		datos.administradores(),
		"Cambio en los destinatarios del resumen de integridad",
		texto,
		EMISOR,
		doc.name,
	)
