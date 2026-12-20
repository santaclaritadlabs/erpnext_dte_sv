"""Catálogos del MH: los carga y actualiza la app desde los archivos de datos de esta carpeta."""

import json
from pathlib import Path

import frappe
from frappe.model.document import Document

from erpnext_dte_sv.reglas.catalogos import CAMPOS, comparar, registros

CARPETA = Path(__file__).parent


class CatalogoMH(Document):
	"""Nadie crea, modifica ni borra un catálogo desde la interfaz o la API: solo la sincronización."""

	def validate(self):
		_solo_la_app()

	def on_trash(self):
		_solo_la_app()


def _solo_la_app():
	if not frappe.flags.dte_sincronizando_catalogos:
		frappe.throw("Los catálogos del MH solo los actualiza la app.", frappe.PermissionError)


def archivo_vigente():
	"""El archivo de datos de la versión más reciente del MH."""
	return max(
		CARPETA.glob("mh-st-003-v*.json"),
		key=lambda p: tuple(int(x) for x in p.stem.split("-v")[1].split(".")),
	)


def sincronizar(archivo=None):
	"""Agrega los valores nuevos, actualiza los cambiados y marca no vigentes los retirados. Nunca borra."""
	datos = json.loads(Path(archivo or archivo_vigente()).read_text(encoding="utf-8"))
	frappe.flags.dte_sincronizando_catalogos = True
	try:
		# Los padres primero: departamento, municipio y distrito están en ese orden en el archivo.
		for doctype, valores in datos["catalogos"].items():
			campos = [c for c in CAMPOS if frappe.get_meta(doctype).has_field(c)]
			cargados = {r.pop("name"): r for r in frappe.get_all(doctype, fields=["name", *campos])}
			nuevos, cambiados, retirados = comparar(registros(doctype, valores, datos["version"]), cargados)
			for nombre, valor in nuevos.items():
				frappe.get_doc({"doctype": doctype, **valor}).insert(set_name=nombre, ignore_permissions=True)
			for nombre, valor in cambiados.items():
				doc = frappe.get_doc(doctype, nombre)
				doc.update(valor)
				doc.save(ignore_permissions=True)
			for nombre in retirados:
				frappe.db.set_value(doctype, nombre, "vigente", 0)
	finally:
		frappe.flags.dte_sincronizando_catalogos = False
