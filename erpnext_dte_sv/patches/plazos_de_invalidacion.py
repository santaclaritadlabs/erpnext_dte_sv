"""Al actualizar a la entrega de invalidación (ESP-009): los plazos para invalidar de las facturas ya selladas, y el
código del bloqueo de credenciales, que antes solo estaba dentro del texto."""

import json
import re

import frappe

from erpnext_dte_sv import conservacion
from erpnext_dte_sv.registro import DOCUMENTO, DT, PROCESADO, escribir, jws_vigente
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.transmision import plazos_de_invalidacion


def completar(campo, tipos):
	"""Llena los plazos de los DTE sellados de esos tipos que no tienen el del campo."""
	for d in frappe.get_all(
		DT,
		filters={
			"clase": DOCUMENTO,
			"estado": PROCESADO,
			"tipo_dte": ["in", tipos],
			campo: ["is", "not set"],
		},
		fields=["name", "empresa", "fecha_procesamiento"],
	):
		try:
			documento = json.loads(
				conservacion.contenido_firmado(conservacion.leer(d.name, jws_vigente(d.name)).decode())
			)
		except ValueError, KeyError, OSError, frappe.ValidationError:
			# un archivo ilegible no detiene la actualización: ese DTE queda sin plazos y se revisa a mano
			frappe.log_error(
				"Plazos de invalidación", f"No se pudo leer el documento firmado de {d.name}", DT, d.name
			)
			continue
		escribir(d.name, **plazos_de_invalidacion(d.empresa, documento, d.fecha_procesamiento))


def execute():
	completar("invalidar_hasta", ri.TIPOS)
	for e in frappe.get_all("Emisor DTE", fields=["name", "bloqueo_pruebas", "bloqueo_produccion"]):
		for a in ("pruebas", "produccion"):
			# shortcut: el texto viejo empieza con su código; solo esta migración lo lee del texto (R18)
			codigo = re.match(r"(DTE-[A-Z]+-\d+)", e.get(f"bloqueo_{a}") or "")
			if codigo:
				frappe.db.set_value(
					"Emisor DTE", e.name, f"codigo_bloqueo_{a}", codigo.group(1), update_modified=False
				)
