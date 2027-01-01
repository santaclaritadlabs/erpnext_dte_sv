"""Un respaldo restaurado no hace repetir números (ESP-005, «Numeración atrasada»)."""

import datetime
from unittest.mock import patch

import frappe

from erpnext_dte_sv import (
	archivos,
	conexion,
	conservacion,
	contingencia,
	datos,
	emision,
	entrega,
	numeracion,
	numeracion_botones,
	pendientes,
	regularizacion,
)
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura, credenciales, s3

CORRELATIVO = "Correlativo DTE"


class TrasRestaurar(PruebaFactura):
	"""Un sitio que vuelve a un respaldo."""

	def setUp(self):
		super().setUp()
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
		return f"{EMPRESA}-{emision.ahora_sv().year}-Pruebas"

	def detener(self):
		numeracion_botones.detener(EMPRESA, "", "Pruebas")
		frappe.db.commit()  # como al terminar la petición

	def reanudar(self, falso, ultimo, **kw):
		"""Reanuda y corre el trabajo en segundo plano."""
		falso.cola.clear()
		numeracion_botones.reanudar(self.serie, ultimo, **kw)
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


class TestNumeracionTrasRestaurar(TrasRestaurar):
	def test_detiene_muestra_lo_que_falta_recupera_y_reanuda(self):
		with s3(), mh(sin_esperas=True) as falso:
			self.emitida()
			pendiente, perdida = self.emitida(), self.emitida()
			firmado = archivos.leer(pendiente.dte, f"{pendiente.dte}.jws")
			self.restaurar(1, [perdida], [pendiente])

			self.detener()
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

			# Detenida, otro intento no da un número, y detenerla otra vez no repite el aviso.
			emision.emitir(nueva.dte)
			emision.emitir(pendiente.dte)
			self.detener()
			self.assertEqual(self.dte(pendiente)[0], "Pendiente")
			self.assertEqual(frappe.db.count("Notification Log", avisos), cuantos)

			r = numeracion_botones.comparar(self.serie)
			self.assertEqual((r["en_erpnext"], r["en_la_nube"], r["sin_nube"], r["minimo"]), (1, 3, None, 3))
			self.assertEqual(
				[(f["numero"], f["codigo"], f.get("documento"), f["sellado"]) for f in r["faltan"]],
				[(2, pendiente.dte, pendiente.name, True), (3, perdida.dte, None, True)],
			)
			self.assertEqual(r["faltan"][1]["total"], perdida.grand_total)

			self.assertError("debe estar entre 3 y", numeracion_botones.reanudar, self.serie, 2)
			frappe.db.rollback()
			self.reanudar(falso, 3, margen=7)
			self.assertEqual(self.correlativo(), (10, 0))
			self.assertIn(nueva.dte, [kw.get("nombre") for _, kw in falso.cola])
			self.assertError("ya se reanudó", numeracion_botones.reanudar, self.serie, 11)
			frappe.db.rollback()

			# La que se había enviado conserva el documento que selló el MH; la nueva sigue la serie.
			self.assertEqual((self.dte(pendiente)[0], self.numero(pendiente)), ("Procesado", 2))
			self.assertEqual(archivos.leer(pendiente.dte, f"{pendiente.dte}.jws"), firmado)
			conservacion.copiar(pendiente.dte)
			copia = frappe.get_all(
				"DTE Archivo", {"parent": pendiente.dte, "nombre": f"{pendiente.dte}.jws"}, pluck="copia"
			)
			self.assertEqual(copia, ["Copiado"])
			emision.emitir(nueva.dte)
			self.assertEqual((self.dte(nueva)[0], self.numero(nueva)), ("Procesado", 11))
			comentario = frappe.get_all(
				"Comment",
				{"reference_doctype": CORRELATIVO, "reference_name": self.serie, "comment_type": "Info"},
				pluck="content",
			)
			self.assertEqual(len(comentario), 1)
			self.assertIn(perdida.dte, comentario[0])
			self.assertIn("$ 100.00", comentario[0])

	def test_un_respaldo_del_ano_anterior_no_tiene_la_serie(self):
		with s3(), mh(sin_esperas=True) as falso:
			self.restaurar(0, [self.emitida()])
			self.detener()
			nueva = self.validada()
			emision.emitir(nueva.dte)
			self.assertEqual((self.dte(nueva)[0], self.correlativo()), ("Pendiente", (0, 1)))
			self.reanudar(falso, 1)
			emision.emitir(nueva.dte)
			self.assertEqual(self.numero(nueva), 2)

	def test_sin_copia_externa_se_detiene_con_el_rechazo_del_mh(self):
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			self.restaurar(1, [self.emitida(copiar=False), self.emitida(copiar=False)])
			repetida, siguiente = self.validada(), self.validada()
			emision.emitir(repetida.dte)
			self.assertEqual((self.dte(repetida)[0], self.correlativo()), ("Rechazado", (2, 1)))
			emision.emitir(siguiente.dte)
			self.assertEqual(self.dte(siguiente)[:2], ("Pendiente", reglas.NUM_01))
			r = numeracion_botones.comparar(self.serie)
			self.assertEqual(
				r,
				{"faltan": [], "en_erpnext": 2, "en_la_nube": 0, "sin_nube": reglas.SIN_NUBE, "minimo": 2}
				| {"margen": reglas.MARGEN},
			)
			self.assertError(reglas.SIN_NUBE, numeracion_botones.reanudar, self.serie, 3)
			frappe.db.rollback()
			self.reanudar(falso, 3, sin_nube=1)
			emision.emitir(siguiente.dte)
			self.assertEqual((self.dte(siguiente)[0], self.numero(siguiente)), ("Procesado", 4))

	def test_un_004_de_pruebas_no_detiene_la_serie_de_produccion(self):
		de_prueba = self.validada()
		credenciales(ambiente="Producción")
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		frappe.db.commit()
		repetido = SimuladorMH().rechazar_recepcion(
			"004", "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR"
		)
		with mh(repetido):
			emision.emitir(de_prueba.dte)
		self.assertEqual(frappe.db.get_value("Correlativo DTE", self.serie, "detenida"), 1)
		with mh() as falso:
			real = self.emitida(copiar=False)
		self.assertEqual((self.dte(real)[0], self.numero(real)), ("Procesado", 1))
		self.assertEqual(falso.llamadas[0][0], "Producción")  # se autenticó en Producción

	def test_el_004_por_confirmar_tambien_detiene(self):
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			self.restaurar(1, [self.emitida(copiar=False)])
			repetida = self.validada()
			falso.consulta_caida = True
			emision.emitir(repetida.dte)
			self.assertEqual((self.dte(repetida, "rechazo_004"), self.correlativo()), (1, (2, 0)))
			falso.consulta_caida = False
			contingencia.revisar()
			self.assertEqual((self.dte(repetida)[0], self.correlativo()), ("Rechazado", (2, 1)))

	def test_el_004_del_lote_detiene_aunque_la_consulta_no_responda(self):
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			self.restaurar(1, [self.emitida(copiar=False)])
			falso.caido = True
			conexion.borrar_token(EMPRESA, "Pruebas")
			si = self.validada()
			emision.emitir(si.dte)
			nombre = self.dte(si, "contingencia")
			falso.caido = False
			contingencia.revisar()
			regularizacion.regularizar(nombre)
			frappe.db.set_value("Lote DTE", {"contingencia": nombre}, "proxima_consulta", "2020-01-01")
			frappe.db.commit()
			falso.consulta_caida = True
			regularizacion.regularizar(nombre)
			self.assertEqual((self.dte(si, "rechazo_004"), self.correlativo()), (1, (2, 0)))
			falso.consulta_caida = False
			contingencia.revisar()
			self.assertEqual((self.dte(si)[0], self.correlativo()), ("Rechazado", (2, 1)))

	def test_un_archivo_ajeno_en_la_carpeta_no_cuenta(self):
		with s3() as cliente, mh(sin_esperas=True):
			self.emitida()
			carpeta = conservacion.carpeta_de_numeros(
				datos.nit(EMPRESA), "Pruebas", emision.ahora_sv().year, ""
			)
			cliente.put_object(Bucket="dte-prueba", Key=f"{carpeta}leeme.txt", Body=b"x")
			dos = self.emitida()
			self.assertEqual((self.dte(dos)[0], self.numero(dos)), ("Procesado", 2))
			self.restaurar(1, [dos])
			self.detener()
			self.assertEqual(numeracion_botones.comparar(self.serie)["en_la_nube"], 2)

	def test_pide_el_original_de_un_pendiente_que_no_esta_en_la_nube(self):
		with s3() as cliente, mh(sin_esperas=True) as falso:
			self.emitida()
			pendiente = self.emitida()
			self.restaurar(1, [], [pendiente])
			for o in cliente.list_objects_v2(Bucket="dte-prueba")["Contents"]:
				if o["Key"].endswith(f"{pendiente.dte}.jws"):
					cliente.delete_object(Bucket="dte-prueba", Key=o["Key"])
			self.detener()
			self.reanudar(falso, 2)
			self.assertEqual(self.correlativo(), (2, 0))
			self.sin_original(pendiente)

	def test_una_serie_detenida_no_se_corrige_guardando_el_registro(self):
		with s3(), mh(sin_esperas=True):
			self.emitida()
			self.restaurar(0, [self.emitida()])
			serie = {
				"doctype": CORRELATIVO,
				"empresa": EMPRESA,
				"ejercicio": emision.ahora_sv().year,
				"ambiente": "Pruebas",
			}
			frappe.get_doc({**serie, "ultimo_numero": 1}).insert()  # el punto de partida fijado a mano
			frappe.db.commit()
			self.detener()
			self.assertEqual(self.correlativo(), (1, 1))
			doc = frappe.get_doc(CORRELATIVO, self.serie)
			doc.detenida = 0
			self.assertError("ya asignó números", doc.save)
			frappe.db.rollback()

	def test_emitir_no_consulta_la_nube(self):
		with s3() as cliente, mh(sin_esperas=True):
			with patch.object(cliente, "list_objects_v2", side_effect=RuntimeError("sin red")) as lista:
				self.assertEqual([self.numero(self.emitida(copiar=False)) for _ in range(2)], [1, 2])
				self.assertEqual(lista.call_count, 0)

	def test_con_la_nube_caida_el_tecnico_escribe_el_numero(self):
		with s3(), mh(sin_esperas=True):
			self.emitida()
			self.restaurar(1, [self.emitida()])
			self.detener()
			with patch.object(conservacion, "numeros_copiados", side_effect=RuntimeError("sin red")):
				r = numeracion_botones.comparar(self.serie)
				self.assertEqual((r["minimo"], r["faltan"]), (1, []))
				self.assertIn("No se pudo leer el último número de la nube", r["sin_nube"])
				# Si la nube falla después de abrir el cuadro, no se acepta un número menor que el que mostró.
				self.assertError("No se pudo leer", numeracion_botones.reanudar, self.serie, 1)
				frappe.db.rollback()
				numeracion_botones.reanudar(self.serie, 5, sin_nube=1)
			self.assertEqual(self.correlativo(), (5, 0))
			self.detener()
			# Si la nube ya responde, su número vuelve a ser el mínimo.
			self.restaurar(1)
			frappe.db.set_value(CORRELATIVO, self.serie, "reanudada_desde", 0)
			self.assertError("debe estar entre 2 y", numeracion_botones.reanudar, self.serie, 1, sin_nube=1)
			frappe.db.rollback()

	def test_no_guarda_el_sello_de_otro_archivo(self):
		"""Carla: su DTE salió con el 2 después del respaldo, que lo recuerda sin número."""
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			carla = self.emitida(copiar=False)
			self.restaurar(1, [], [carla])
			self.detener()
			self.reanudar(falso, 30, sin_nube=1)
			self.assertEqual(self.dte(carla, "numero_control"), None)
			self.sin_original(carla)
			enviados = len(falso.recibidos)
			emision.emitir(carla.dte)
			emision.revisar_pendientes()
			self.assertEqual(len(falso.recibidos), enviados)

	def test_un_sello_anterior_a_la_firma_es_de_otro_archivo(self):
		"""La respuesta del envío se pierde y la consulta trae el sello que el MH dio a otro archivo horas antes."""
		with mh(sin_esperas=True) as falso:
			propio, ajeno = self.validada(), self.validada()
			for si in (propio, ajeno):
				falso.perder.add(("recepcion", si.dte))
				emision.emitir(si.dte)
			antes = emision.ahora_sv() - datetime.timedelta(hours=3)
			falso.horas[ajeno.dte] = antes.strftime("%d/%m/%Y %H:%M:%S")
			contingencia.reintentar(propio.dte)
			contingencia.reintentar(ajeno.dte)
			self.assertEqual(self.dte(propio)[0], "Procesado")
			self.sin_original(ajeno)

	def test_con_la_serie_detenida_una_consulta_no_sella(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))
			emision.emitir(si.dte)
			self.detener()
			contingencia.reintentar(si.dte)
			self.assertEqual(self.dte(si, "estado", "sello"), ("Transmitiendo", None))
			r = emision.consultar_en_el_mh(si.dte)
			self.assertEqual(r, {"estado": "Transmitiendo", "texto": reglas.MH_LO_TIENE_Y_ESTA_DETENIDA})

	def test_otro_tipo_de_dte_no_repite_el_numero_perdido(self):
		with s3(), mh(sin_esperas=True):
			self.emitida()
			self.restaurar(1, [self.emitida()])
			self.detener()
			numeracion_botones.reanudar(self.serie, 2)
			credito = frappe._dict(
				empresa=EMPRESA, establecimiento=None, ambiente="Pruebas", fecha_emision=emision.ahora_sv()
			)
			self.assertEqual(numeracion.asignar(credito), 3)
			frappe.db.rollback()

	def test_detener_revisa_la_serie(self):
		self.assertError("Elige el ambiente", numeracion_botones.detener, EMPRESA, "", "Otro")
		self.assertError("deja vacío el establecimiento", numeracion_botones.detener, EMPRESA, "X", "Pruebas")
		self.assertError(
			"no tiene una serie de 1999", numeracion_botones.detener, EMPRESA, "", "Pruebas", 1999
		)
		self.detener()
		fila = next(f for f in numeracion_botones.series(EMPRESA, CENTRALIZADO) if f["ambiente"] == "Pruebas")
		self.assertEqual((fila["nombre"], fila["detenida"], fila["se_detiene"]), (self.serie, 1, False))
		real = next(f for f in numeracion_botones.series(EMPRESA, CENTRALIZADO) if f["ambiente"] != "Pruebas")
		self.assertEqual((real["detenida"], real["se_detiene"]), (0, True))

	def test_solo_el_tecnico_detiene_y_reanuda(self):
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
		self.assertEqual((doc.get_onload("se_reanuda"), doc.get_onload("se_detiene")), (True, False))
		frappe.set_user(usuario)
		try:
			for metodo, args in ((numeracion_botones.comparar, ()), (numeracion_botones.reanudar, (5,))):
				self.assertRaises(frappe.PermissionError, metodo, self.serie, *args)
			self.assertRaises(frappe.PermissionError, self.detener)
			self.assertFalse(any(f["se_detiene"] for f in numeracion_botones.series(EMPRESA, CENTRALIZADO)))
			doc.run_method("onload")
			self.assertFalse(doc.get_onload("se_reanuda"))
			doc.detenida = 0
			doc.run_method("onload")
			self.assertFalse(doc.get_onload("se_detiene"))
		finally:
			frappe.set_user("Administrator")
