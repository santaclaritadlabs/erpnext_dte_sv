import datetime

import frappe
from frappe.tests import IntegrationTestCase

from erpnext_dte_sv import emision
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
from erpnext_dte_sv.numeracion_botones import fijar_punto_de_partida, primeros_numeros, series
from erpnext_dte_sv.patches import series_por_ambiente
from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO, POR_ESTABLECIMIENTO
from erpnext_dte_sv.reglas.correlativo import LIMITE, nombre_de_la_serie
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	EMPRESA_2,
	PruebaDTE,
	PruebaFactura,
	administrador_dte,
	como,
	emisor,
	establecimiento,
	limpiar,
	mensaje,
)

DIC = datetime.date(2026, 12, 31)


class TestCorrelativo(PruebaDTE):
	def test_centralizado_comparten_la_serie(self):
		emisor()
		m1, s1 = establecimiento(codigo="M001"), establecimiento(codigo="S001")
		# una factura y un crédito fiscal seguidos, de dos establecimientos: la misma serie
		self.assertEqual(
			[siguiente_numero(EMPRESA, e.name, "Producción", DIC) for e in (m1, s1, m1)], [1, 2, 3]
		)

	def test_por_establecimiento_series_separadas(self):
		emisor(numeracion="Uno por establecimiento")
		m1, s1 = establecimiento(codigo="M001"), establecimiento(codigo="S001")
		self.assertEqual(
			[siguiente_numero(EMPRESA, e.name, "Producción", DIC) for e in (m1, s1, m1)], [1, 1, 2]
		)

	def test_ano_nuevo_en_hora_de_el_salvador(self):
		emisor()
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", DIC), 1)
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", DIC), 2)
		# 05:59 UTC del 1 de enero todavía es 31 de diciembre en El Salvador
		tarde = datetime.datetime(2027, 1, 1, 5, 59, tzinfo=datetime.UTC)
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", tarde), 3)
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", datetime.date(2027, 1, 1)), 1)

	def test_limite_de_15_digitos(self):
		emisor()
		frappe.get_doc(
			{"doctype": "Correlativo DTE", "empresa": EMPRESA, "ejercicio": 2026, "ultimo_numero": LIMITE - 1}
		).insert()
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", DIC), LIMITE)
		self.assertRaisesRegex(
			frappe.ValidationError, "llegó a su límite", siguiente_numero, EMPRESA, None, "Producción", DIC
		)

	def test_punto_de_partida_y_cambio_de_alcance(self):
		emisor()
		corr = frappe.get_doc(
			{"doctype": "Correlativo DTE", "empresa": EMPRESA, "ejercicio": 2026, "ultimo_numero": 50}
		)
		corr.insert()
		# mal escrito: se corrige mientras el conector no haya asignado números
		corr.ultimo_numero = 500
		corr.save()
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", DIC), 501)
		corr.reload()
		corr.ultimo_numero = 600
		with self.assertRaises(frappe.ValidationError) as cm:
			corr.save()
		self.assertEqual(
			mensaje(cm), "Este correlativo ya asignó números: su punto de partida ya no se corrige."
		)
		# el punto de partida solo antes del primer uso
		with self.assertRaises(frappe.ValidationError) as cm:
			frappe.get_doc(
				{"doctype": "Correlativo DTE", "empresa": EMPRESA, "ejercicio": 2026, "ultimo_numero": 9}
			).insert()
		self.assertIn("ya existe", mensaje(cm))
		# el alcance del correlativo manual sigue a la numeración del emisor
		with self.assertRaises(frappe.ValidationError) as cm:
			frappe.get_doc(
				{
					"doctype": "Correlativo DTE",
					"empresa": EMPRESA,
					"establecimiento": establecimiento().name,
					"ejercicio": 2030,
					"ultimo_numero": 1,
				}
			).insert()
		self.assertIn("deja vacío el establecimiento", mensaje(cm))


class TestSeriesPorAmbiente(PruebaDTE):
	def setUp(self):
		super().setUp()
		self.hoy = frappe.utils.getdate()
		emisor()

	def serie(self, base=EMPRESA, ambiente="Producción"):
		return nombre_de_la_serie(base, self.hoy.year, ambiente)

	def numero(self, ambiente, est=None):
		return siguiente_numero(EMPRESA, est, ambiente, self.hoy)

	def numerar(self, forma):
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.numeracion = forma
		em.save()

	def test_las_pruebas_no_consumen_numeros_de_produccion(self):
		numeros = [self.numero(a) for a in ("Pruebas", "Pruebas", "Pruebas", "Producción")]
		self.assertEqual(numeros, [1, 2, 3, 1])

	def test_punto_de_partida_en_el_emisor(self):
		self.numero("Pruebas")
		fijar_punto_de_partida(EMPRESA, "", "Producción", 18)
		fijar_punto_de_partida(EMPRESA, "", "Producción", 180)
		self.assertEqual(
			primeros_numeros(EMPRESA, CENTRALIZADO), ["Primer número de control en Producción: 181"]
		)
		vista = [(s["ambiente"], s["ultimo"], s["se_corrige"]) for s in series(EMPRESA, CENTRALIZADO)]
		self.assertEqual(vista, [("Producción", 180, True), ("Pruebas", 1, False)])
		self.assertEqual(self.numero("Producción"), 181)
		self.assertFalse(series(EMPRESA, CENTRALIZADO)[0]["se_corrige"])
		with self.assertRaises(frappe.ValidationError) as cm:
			fijar_punto_de_partida(EMPRESA, "", "Producción", 5)
		self.assertEqual(
			mensaje(cm), "Este correlativo ya asignó números: su punto de partida ya no se corrige."
		)

	def test_solo_el_tecnico_fija_el_punto_de_partida(self):
		with como(administrador_dte()):
			self.assertFalse(any(s["se_corrige"] for s in series(EMPRESA, CENTRALIZADO)))
			self.assertRaises(frappe.PermissionError, fijar_punto_de_partida, EMPRESA, "", "Producción", 180)

	def test_las_pruebas_no_impiden_cambiar_la_numeracion_y_siguen_sin_repetir(self):
		est = establecimiento(codigo="M001").name
		fijar_punto_de_partida(EMPRESA, "", "Pruebas", 49)
		self.assertEqual(self.numero("Pruebas", est), 50)
		self.numerar(POR_ESTABLECIMIENTO)
		self.assertEqual([s["ultimo"] for s in series(EMPRESA, POR_ESTABLECIMIENTO)], [0, 50])
		self.assertEqual([self.numero("Pruebas", est) for _ in range(2)], [51, 52])
		self.numerar(CENTRALIZADO)  # de vuelta: la serie única ya existía, en el 50
		self.assertEqual(self.numero("Pruebas", est), 53)

	def test_un_punto_de_partida_de_produccion_impide_cambiar_la_numeracion(self):
		fijar_punto_de_partida(EMPRESA, "", "Producción", 180)
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.run_method("onload")
		self.assertTrue(em.get_onload("numeracion_fija"))
		self.assertRaisesRegex(frappe.ValidationError, "ya tiene números", self.numerar, POR_ESTABLECIMIENTO)
		fijar_punto_de_partida(EMPRESA, "", "Producción", 0)
		self.numerar(POR_ESTABLECIMIENTO)
		self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, "numeracion"), POR_ESTABLECIMIENTO)

	def anterior(self, ultimo, numeros, **campos):
		"""Una serie como la dejaba la versión anterior, con los DTE que numeró. numeros: pares (ambiente, número)."""
		frappe.db.delete("DTE", {"empresa": EMPRESA})
		frappe.db.delete("Correlativo DTE")
		for ambiente, n in numeros:
			codigo = frappe.generate_hash(length=36)
			frappe.get_doc(
				{
					"doctype": "DTE",
					"name": codigo,
					"codigo_generacion": codigo,
					"empresa": EMPRESA,
					"ambiente": ambiente,
					"establecimiento": campos.get("establecimiento"),
					"fecha_emision": self.hoy,
					"numero_control": f"DTE-01-M001P001-{n:015d}",
				}
			).db_insert()
		c = frappe.get_doc(
			{
				"doctype": "Correlativo DTE",
				"empresa": EMPRESA,
				"ejercicio": self.hoy.year,
				"ultimo_numero": ultimo,
				"en_uso": bool(numeros),
				**campos,
			}
		)
		c.flags.ignore_validate = True  # pudo crearse con otra forma de numerar
		c.insert()
		series_por_ambiente.execute()
		series_por_ambiente.execute()  # migrar dos veces no cambia nada
		return dict(
			frappe.get_all("Correlativo DTE", fields=["name", "ultimo_numero"], order_by="name", as_list=True)
		)

	def test_series_que_ya_existen_al_actualizar(self):
		prod, pruebas = self.serie(), self.serie(ambiente="Pruebas")
		self.assertEqual(self.anterior(111, [("Pruebas", 110), ("Pruebas", 111)]), {pruebas: 111})
		self.assertEqual(self.numero("Pruebas"), 112)
		self.assertEqual(self.numero("Producción"), 1)
		self.assertEqual(self.anterior(7, [("Producción", 7)]), {prod: 7})
		mezclada = [("Pruebas", 3), ("Producción", 4), ("Pruebas", 5), ("Producción", 6)]
		self.assertEqual(self.anterior(6, mezclada), {prod: 6, pruebas: 5})
		self.assertEqual((self.numero("Producción"), self.numero("Pruebas")), (7, 6))
		self.assertEqual(self.anterior(180, []), {prod: 180})
		# Un respaldo la dejó detenida sin ningún DTE: es del ambiente en que el emisor emite.
		self.assertEqual(self.anterior(0, [], en_uso=1, detenida=1), {pruebas: 0})

	def test_al_actualizar_una_serie_pudo_numerar_de_otra_forma(self):
		est = establecimiento(codigo="M001").name
		mezclada = [("Pruebas", 5), ("Producción", 6)]
		self.assertEqual(
			self.anterior(6, mezclada, establecimiento=est),  # hoy el emisor tiene una sola serie
			{self.serie(est): 6, self.serie(est, "Pruebas"): 5},
		)
		frappe.db.set_value("Emisor DTE", EMPRESA, "numeracion", POR_ESTABLECIMIENTO)
		self.assertEqual(self.anterior(6, mezclada), {self.serie(): 6, self.serie(ambiente="Pruebas"): 5})

	def test_el_punto_de_partida_no_acepta_el_establecimiento_de_otra_empresa(self):
		emisor(EMPRESA_2)
		ajeno = establecimiento(EMPRESA_2, codigo="M001").name
		self.numerar(POR_ESTABLECIMIENTO)
		with self.assertRaises(frappe.ValidationError) as cm:
			fijar_punto_de_partida(EMPRESA, ajeno, "Producción", 500)
		self.assertEqual(mensaje(cm), f"El establecimiento {ajeno} no es de {EMPRESA}.")


class TestEmisionPorAmbiente(PruebaFactura):
	def test_un_dte_de_pruebas_pendiente_conserva_su_serie_al_pasar_a_produccion(self):
		si = self.validada()
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		with mh():
			emision.emitir(si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")
		ano = emision.ahora_sv().year
		usadas = frappe.get_all("Correlativo DTE", {"empresa": EMPRESA, "ejercicio": ano}, pluck="name")
		self.assertEqual(usadas, [f"{EMPRESA}-{ano}-Pruebas"])


class TestCorrelativoTransacciones(IntegrationTestCase):
	"""Necesita datos confirmados para que dos conexiones los vean; al final los borra."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		import erpnext.tests.utils  # noqa: F401  (importarlo crea _Test Company)

		limpiar()
		emisor()
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		limpiar()
		frappe.db.commit()
		super().tearDownClass()

	def test_transaccion_deshecha_no_consume_numero(self):
		n = siguiente_numero(EMPRESA, None, "Producción", datetime.date(2031, 6, 1))
		frappe.db.rollback()
		self.assertEqual(siguiente_numero(EMPRESA, None, "Producción", datetime.date(2031, 6, 1)), n)
		frappe.db.rollback()

	def test_dos_procesos_a_la_vez_reciben_numeros_distintos(self):
		fecha = datetime.date(2032, 6, 1)
		with self.primary_connection():
			primero = siguiente_numero(
				EMPRESA, None, "Producción", fecha
			)  # retiene el bloqueo hasta su commit
		with self.secondary_connection():
			frappe.db.sql("set session innodb_lock_wait_timeout = 1")
			# el segundo proceso espera al primero en lugar de recibir el mismo número
			self.assertRaises(frappe.QueryTimeoutError, siguiente_numero, EMPRESA, None, "Producción", fecha)
			frappe.db.rollback()
		with self.primary_connection():
			frappe.db.commit()  # el primero termina
		with self.secondary_connection():
			segundo = siguiente_numero(EMPRESA, None, "Producción", fecha)
			frappe.db.commit()
		self.assertEqual((primero, segundo), (1, 2))
