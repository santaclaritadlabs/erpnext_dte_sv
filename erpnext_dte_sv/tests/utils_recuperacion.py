"""Lo común de las pruebas de un respaldo restaurado (ESP-005 y ESP-022)."""

import frappe

from erpnext_dte_sv import (
	archivos,
	conservacion,
	emision,
	entrega,
	numeracion_botones,
	originales,
	pendientes,
)
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura

CORRELATIVO = "Correlativo DTE"
# Lo que contesta el técnico cuando la serie se detuvo sin restaurar un respaldo.
SIN_RESPALDO = '{"restaurado": "0"}'


class TrasRestaurar(PruebaFactura):
	"""Un sitio que vuelve a un respaldo."""

	def setUp(self):
		super().setUp()
		frappe.db.delete("Comment", {"reference_doctype": CORRELATIVO})
		self.addCleanup(setattr, frappe.local, "uploaded_file", None)

	def subir(self, contenido, archivo="ana.json"):
		frappe.local.uploaded_file, frappe.local.uploaded_filename = contenido, archivo
		r = originales.subir()
		frappe.db.commit()
		return r

	def json_de(self, si):
		return archivos.leer(si.dte, f"{si.dte}.json")

	def emitida(self, *, copiar=True):
		si = self.validada()
		emision.emitir(si.dte)
		if copiar:
			conservacion.copiar(si.dte)
		return si

	def restaurar(self, ultimo, perdidas=(), pendientes_=()):
		"""Deja la base como un respaldo tomado antes: sin unas facturas, y con otras todavía Pendientes."""
		for si in perdidas:
			for dt in ("DTE Archivo", "DTE Observacion"):
				frappe.db.delete(dt, {"parent": si.dte})
			frappe.db.delete("File", {"attached_to_name": si.dte})
			frappe.db.delete(DT, {"name": si.dte})
			frappe.db.set_value("Sales Invoice", si.name, {"dte": None, "dte_codigo_generacion": None})
		for si in pendientes_:
			frappe.db.delete("DTE Archivo", {"parent": si.dte})
			frappe.db.delete("File", {"attached_to_name": si.dte})
			frappe.db.set_value(
				DT,
				si.dte,
				{"estado": "Pendiente", "numero_control": None, "envios": 0, "sello": None, "total_pagar": 0},
			)
		if ultimo:
			frappe.db.set_value(CORRELATIVO, self.serie, "ultimo_numero", ultimo)
		else:
			frappe.db.delete(CORRELATIVO)
		frappe.db.commit()

	@property
	def serie(self):
		return f"{EMPRESA}-{emision.ahora_sv().year}-Pruebas"

	def detener(self):
		numeracion_botones.detener(EMPRESA, "", "Pruebas")
		frappe.db.commit()  # como al terminar la petición

	def reanudar(self, falso, ultimo, **kw):
		"""Reanuda y corre el trabajo en segundo plano."""
		falso.cola.clear()
		numeracion_botones.reanudar(self.serie, ultimo, **{"perdido": SIN_RESPALDO} | kw)
		[trabajo] = [kw for (metodo, *_), kw in falso.cola if metodo.endswith("numeracion_botones.recuperar")]
		numeracion_botones.recuperar(**{c: trabajo[c] for c in ("nombre", "desde", "sin_nube")})

	def dte(self, si, *campos):
		return frappe.db.get_value(DT, si.dte, campos or ["estado", "motivo_espera", "numero_control"])

	def correlativo(self):
		return frappe.db.get_value(CORRELATIVO, self.serie, ["ultimo_numero", "detenida"])

	def numero(self, si):
		return reglas.consecutivo(self.dte(si, "numero_control"))

	def sin_original(self, si):
		"""El MH lo selló con otro archivo: no toma ese sello, no se vuelve a enviar, no se cancela y queda en «Por atender»."""
		self.assertEqual(self.dte(si, "estado", "motivo_espera", "sello"), ("Pendiente", reglas.NUM_04, None))
		asuntos = [a for a in pendientes.asuntos(EMPRESA) if a.nombre == si.name]
		self.assertEqual(
			[a.problema for a in asuntos],
			["DTE detenido: El MH ya lo selló con otro archivo. Falta el JSON original."],
		)
		self.assertError(reglas.SITUACION_SIN_ORIGINAL, emision.emitir_ahora, si.dte)
		self.assertError("DTE-NUM-04", frappe.get_doc("Sales Invoice", si.name).cancel)
		self.assertFalse(entrega.del_documento("Sales Invoice", si.name)[0].se_cancela)
		frappe.db.rollback()
