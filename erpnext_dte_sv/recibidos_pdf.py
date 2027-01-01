"""Unir cada PDF con su DTE recibido (ESP-017): lo que la persona revisa antes de guardar varios archivos, y pasar un PDF al DTE correcto
si se unió mal. Las decisiones están en reglas/union_pdf.py."""

import frappe
from frappe.utils import cint

from erpnext_dte_sv import archivos, lectura_pdf, recibidos
from erpnext_dte_sv.reglas import documento as documentos
from erpnext_dte_sv.reglas import recibidos as reglas
from erpnext_dte_sv.reglas import union_pdf

DT = reglas.DOCTYPE


@frappe.whitelist(methods=["POST"])
def leer(empresa):
	"""Qué es un archivo antes de guardarlo: {error}, {dte} de un JSON o {pdf} con los códigos que trae impresos. No guarda nada."""
	recibidos.revisar_acceso(empresa)
	archivo, contenido = recibidos.del_pedido()
	if reglas.es_pdf(contenido):
		if not lectura_pdf.se_abre(contenido):
			return {"error": reglas.msg_no_es_pdf(archivo)}
		return {"pdf": lectura_pdf.leer(contenido)._asdict()}
	leido, _, error = recibidos.leer_para(empresa, archivo, contenido)
	if error:
		return {"error": error}
	return {
		"dte": {
			"codigo": leido.codigo,
			"numero": leido.numero,
			"tipo": leido.tipo,
			"emisor": leido.emisor_nombre,
			"fecha": documentos.fecha_sv(leido.fecha),
			"total": str(leido.total),
		}
	}


@frappe.whitelist(methods=["POST"])
def proponer(empresa, pdfs, dtes):
	"""A qué DTE se une cada PDF. pdfs: [{archivo, codigos, numeros}] y dtes: [lo que devolvió leer(), con su archivo]. Devuelve los DTE
	que se pueden escoger, también los que ya estaban guardados, y una propuesta por PDF."""
	recibidos.revisar_acceso(empresa)
	pdfs = [
		(p["archivo"], union_pdf.DelPdf(tuple(p["codigos"]), tuple(p["numeros"])))
		for p in frappe.parse_json(pdfs)
	]
	nuevos = {d["codigo"]: d for d in frappe.parse_json(dtes)}
	guardados = _guardados(pdfs, nuevos)
	todos = {c: d | (guardados.get(c) or {}) for c, d in (guardados | nuevos).items()}
	return {
		"dtes": [
			{
				"codigo": c,
				"rotulo": union_pdf.rotulo(d),
				"documento": d.get("documento"),
				"con_pdf": d.get("con_pdf", False),
			}
			for c, d in todos.items()
		],
		"pdfs": [{"codigo": c, "motivo": m} for c, m in union_pdf.proponer(pdfs, list(todos.values()))],
	}


def _guardados(pdfs, nuevos):
	"""Los documentos guardados que nombra algún PDF o que se vuelven a subir, por su código, como los de leer()."""
	nombrados = {c for archivo, del_pdf in pdfs for c in (reglas.codigo_en(archivo), *del_pdf.codigos) if c}
	guardados = frappe.get_all(
		DT,
		{"empresa": ["in", recibidos.empresas()], "codigo": ["in", [*nombrados, *nuevos, ""]]},
		["name", "codigo", "numero", "tipo", "emisor_nombre", "fecha_emision", "total", "descargables"],
	)
	return {
		g.codigo: {
			"codigo": g.codigo,
			"numero": g.numero,
			"tipo": g.tipo,
			"emisor": g.emisor_nombre,
			"fecha": documentos.fecha_sv(g.fecha_emision),
			"total": g.total,
			"archivo": None,
			"documento": g.name,
			"con_pdf": reglas.tiene_pdf(g.descargables),
		}
		for g in guardados
		if g.codigo
	}


@frappe.whitelist(methods=["POST"])
def pasar(documento, destino, confirmado=False):
	"""Pasa el PDF de un documento recibido a otro, donde debió unirse. Si ese ya tiene uno, pregunta y los intercambia. Cada documento
	conserva el que tenía, con otro nombre."""
	# En el mismo orden siempre: dos personas que los pasan en sentidos contrarios se esperan, no se bloquean.
	docs = {nombre: _con_permiso(nombre) for nombre in sorted((documento, destino))}
	de, a = docs[documento], docs[destino]
	if de.name == a.name or de.empresa != a.empresa or not reglas.tiene_pdf(de.descargables):
		frappe.throw("Ese PDF no se puede pasar a ese documento.")
	intercambio = reglas.tiene_pdf(a.descargables)
	if intercambio and not cint(confirmado):
		return recibidos.respuesta_de(
			recibidos.PREGUNTAR, union_pdf.msg_intercambiar(a.numero or a.codigo), a.name
		)
	pasos = [(de, a), (a, de)] if intercambio else [(de, a)]
	suyos = [(*_pdf_de(origen), origen, llega) for origen, llega in pasos]
	for _, _, origen, llega in suyos:
		archivos.renombrar_anterior(origen.name, f"{origen.codigo}.pdf", "de-otro-dte")
		recibidos.anotar(origen, f"PDF pasado a {llega.name}")
	for original, contenido, _, llega in suyos:
		recibidos.guardar_pdf(llega.name, original, contenido)
	return recibidos.respuesta_de(recibidos.GUARDADO, None, a.name)


def _con_permiso(nombre):
	d = frappe.get_doc(DT, nombre, for_update=True)
	d.check_permission("write")
	if d.clase in reglas.SIN_DTE:
		frappe.throw("Ese PDF no se puede pasar a ese documento.")
	return d


def _pdf_de(d):
	"""(nombre original, contenido) del PDF que vale. Si cambió desde que se guardó, no se entrega (DTE-ARCH-03)."""
	archivo = f"{d.codigo}.pdf"
	original = next(f.nombre_original for f in d.archivos if f.nombre == archivo)
	return original, archivos.entregar(d.name, archivo, "pasar a otro DTE")
