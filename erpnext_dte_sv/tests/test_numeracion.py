"""Un respaldo restaurado no hace repetir números (ESP-005, «Numeración atrasada»)."""

import json
from unittest.mock import patch

import frappe

from erpnext_dte_sv import archivos, conservacion, contingencia, emision, numeracion_botones, pendientes
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura, s3

CORRELATIVO = "Correlativo DTE"


class MHQueNoRepite(SimuladorMH):
	"""Como el MH, rechaza con 004 un número de control que ya usó otro DTE."""

	def __init__(self):
		super().__init__()
		self.numeros = {}

	def post(self, url, cuerpo, token, espera):
		if url.endswith("/recepciondte") and not self.caido:
			ident = json.loads(archivos.contenido_firmado(cuerpo["documento"]))["identificacion"]
			numero, codigo = ident["numeroControl"], ident["codigoGeneracion"]
			if self.numeros.setdefault(numero, codigo) != codigo:
				return 400, {
					"estado": "RECHAZADO",
					"codigoGeneracion": codigo,
					"codigoMsg": "004",
					"descripcionMsg": "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR",
					"observaciones": [],
					"selloRecibido": None,
					"fhProcesamiento": self._hora(),
				}
		return super().post(url, cuerpo, token, espera)


class TestNumeracionTrasRestaurar(PruebaFactura):
	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(f"dte_numeracion_sin_copia:{EMPRESA}")
		frappe.db.delete("Comment", {"reference_doctype": CORRELATIVO})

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
		return f"{EMPRESA}-{emision.ahora_sv().year}"

	def dte(self, si, *campos):
		return frappe.db.get_value(DT, si.dte, campos or ["estado", "motivo_espera", "numero_control"])

	def correlativo(self):
		return frappe.db.get_value(CORRELATIVO, self.serie, ["ultimo_numero", "detenida"])

	def numero(self, si):
		return reglas.consecutivo(self.dte(si, "numero_control"))

	def test_detiene_muestra_lo_que_falta_recupera_y_reanuda(self):
		with s3(), mh(MHQueNoRepite(), sin_esperas=True) as falso:
			self.emitida()
			pendiente, perdida = self.emitida(), self.emitida()
			firmado = archivos.leer(pendiente.dte, f"{pendiente.dte}.jws")
			self.restaurar(1, [perdida], [pendiente])

			nueva = self.validada()
			emision.emitir(nueva.dte)
			self.assertEqual(self.dte(nueva), ("Pendiente", reglas.NUM_01, None))
			self.assertEqual(frappe.db.get_value(DT, nueva.dte, "situacion"), reglas.SITUACION_DETENIDA)
			self.assertEqual(self.correlativo(), (1, 1))
			self.assertNotIn(nueva.dte, falso.sellados)
			asuntos = [a for a in pendientes.asuntos(EMPRESA) if a.tipo == CORRELATIVO]
			self.assertEqual([a.nombre for a in asuntos], [self.serie])
			avisos = {"document_type": CORRELATIVO, "document_name": self.serie}
			cuantos = frappe.db.count("Notification Log", avisos)
			self.assertTrue(cuantos)

			# Detenida, ni otro intento ni una contingencia dan un número, aunque la copia externa ya no responda.
			with patch.object(conservacion, "hay_numeros_desde", lambda *a: False):
				emision.emitir(nueva.dte)
				emision.emitir(pendiente.dte)
			self.assertEqual(self.dte(pendiente)[0], "Pendiente")
			self.assertEqual(frappe.db.count("Notification Log", avisos), cuantos)

			r = numeracion_botones.comparar(self.serie)
			self.assertEqual((r["ultimo"], r["a_mano"]), (3, False))
			self.assertEqual(
				[(f["numero"], f["codigo"], f.get("documento"), f["sellado"]) for f in r["faltan"]],
				[(2, pendiente.dte, pendiente.name, True), (3, perdida.dte, None, True)],
			)
			self.assertEqual(r["faltan"][1]["total"], perdida.grand_total)

			self.assertError("entre 3 y", numeracion_botones.reanudar, self.serie, 2)
			frappe.db.rollback()
			falso.cola.clear()
			numeracion_botones.reanudar(self.serie, 3)
			self.assertEqual(self.correlativo(), (3, 0))
			self.assertIn(nueva.dte, [kw.get("nombre") for _, kw in falso.cola])
			self.assertError("ya se reanudó", numeracion_botones.reanudar, self.serie, 9)
			frappe.db.rollback()

			# La que se había enviado conserva el documento que selló el MH; la nueva sigue la serie.
			contingencia.reintentar(pendiente.dte)
			self.assertEqual((self.dte(pendiente)[0], self.numero(pendiente)), ("Procesado", 2))
			self.assertEqual(archivos.leer(pendiente.dte, f"{pendiente.dte}.jws"), firmado)
			conservacion.copiar(pendiente.dte)
			copia = frappe.get_all(
				"DTE Archivo", {"parent": pendiente.dte, "nombre": f"{pendiente.dte}.jws"}, pluck="copia"
			)
			self.assertEqual(copia, ["Copiado"])
			emision.emitir(nueva.dte)
			self.assertEqual((self.dte(nueva)[0], self.numero(nueva)), ("Procesado", 4))
			comentario = frappe.get_all(
				"Comment",
				{"reference_doctype": CORRELATIVO, "reference_name": self.serie, "comment_type": "Info"},
				pluck="content",
			)
			self.assertEqual(len(comentario), 1)
			self.assertIn(perdida.dte, comentario[0])
			self.assertIn("$ 100.00", comentario[0])

	def test_un_respaldo_del_ano_anterior_no_tiene_la_serie(self):
		with s3(), mh(MHQueNoRepite(), sin_esperas=True):
			self.restaurar(0, [self.emitida()])
			nueva = self.validada()
			emision.emitir(nueva.dte)
			self.assertEqual((self.dte(nueva)[0], self.correlativo()), ("Pendiente", (0, 1)))
			numeracion_botones.reanudar(self.serie, 1)
			emision.emitir(nueva.dte)
			self.assertEqual(self.numero(nueva), 2)

	def test_sin_copia_externa_se_detiene_con_el_rechazo_del_mh(self):
		with mh(MHQueNoRepite(), sin_esperas=True):
			self.emitida(copiar=False)
			self.restaurar(1, [self.emitida(copiar=False), self.emitida(copiar=False)])
			repetida, siguiente = self.validada(), self.validada()
			emision.emitir(repetida.dte)
			self.assertEqual((self.dte(repetida)[0], self.correlativo()), ("Rechazado", (2, 1)))
			emision.emitir(siguiente.dte)
			self.assertEqual(self.dte(siguiente)[:2], ("Pendiente", reglas.NUM_01))
			r = numeracion_botones.comparar(self.serie)
			self.assertEqual(r, {"faltan": [], "ultimo": 2, "a_mano": True})
			numeracion_botones.reanudar(self.serie, 3)
			emision.emitir(siguiente.dte)
			self.assertEqual((self.dte(siguiente)[0], self.numero(siguiente)), ("Procesado", 4))

	def test_un_almacenamiento_que_falla_no_detiene_la_emision(self):
		with s3() as cliente, mh(MHQueNoRepite(), sin_esperas=True):
			with patch.object(cliente, "list_objects_v2", side_effect=RuntimeError("sin permiso")) as lista:
				uno, dos = self.emitida(copiar=False), self.emitida(copiar=False)
				self.assertEqual(lista.call_count, 1)  # no insiste en cinco minutos
			self.assertEqual((self.numero(uno), self.numero(dos)), (1, 2))
			self.assertTrue(
				frappe.db.exists("Notification Log", {"subject": ["like", f"[{reglas.NUM_02}]%"]})
			)

	def test_solo_el_tecnico_reanuda(self):
		with mh(sin_esperas=True):
			self.emitida(copiar=False)
		frappe.db.set_value(CORRELATIVO, self.serie, "detenida", 1)
		usuario = "admin.numeracion@example.com"
		if not frappe.db.exists("User", usuario):
			frappe.get_doc(
				{"doctype": "User", "email": usuario, "first_name": "Ana", "send_welcome_email": 0}
			).insert().add_roles("Administrador DTE")
		doc = frappe.get_doc(CORRELATIVO, self.serie)
		doc.run_method("onload")
		self.assertTrue(doc.get_onload("se_reanuda"))
		frappe.set_user(usuario)
		try:
			for metodo, args in ((numeracion_botones.comparar, ()), (numeracion_botones.reanudar, (5,))):
				self.assertRaises(frappe.PermissionError, metodo, self.serie, *args)
			doc.run_method("onload")
			self.assertFalse(doc.get_onload("se_reanuda"))
		finally:
			frappe.set_user("Administrator")
