import datetime

import frappe
from frappe.tests import IntegrationTestCase

from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import siguiente_numero
from erpnext_dte_sv.reglas.correlativo import LIMITE
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaDTE, emisor, establecimiento, limpiar, mensaje

DIC = datetime.date(2026, 12, 31)


class TestCorrelativo(PruebaDTE):
	def test_centralizado_comparten_la_serie(self):
		emisor()
		m1, s1 = establecimiento(codigo="M001"), establecimiento(codigo="S001")
		# una factura y un crédito fiscal seguidos, de dos establecimientos: la misma serie
		self.assertEqual([siguiente_numero(EMPRESA, e.name, DIC) for e in (m1, s1, m1)], [1, 2, 3])

	def test_por_establecimiento_series_separadas(self):
		emisor(numeracion="Uno por establecimiento")
		m1, s1 = establecimiento(codigo="M001"), establecimiento(codigo="S001")
		self.assertEqual([siguiente_numero(EMPRESA, e.name, DIC) for e in (m1, s1, m1)], [1, 1, 2])

	def test_ano_nuevo_en_hora_de_el_salvador(self):
		emisor()
		self.assertEqual(siguiente_numero(EMPRESA, None, DIC), 1)
		self.assertEqual(siguiente_numero(EMPRESA, None, DIC), 2)
		# 05:59 UTC del 1 de enero todavía es 31 de diciembre en El Salvador
		tarde = datetime.datetime(2027, 1, 1, 5, 59, tzinfo=datetime.UTC)
		self.assertEqual(siguiente_numero(EMPRESA, None, tarde), 3)
		self.assertEqual(siguiente_numero(EMPRESA, None, datetime.date(2027, 1, 1)), 1)

	def test_limite_de_15_digitos(self):
		emisor()
		frappe.get_doc(
			{"doctype": "Correlativo DTE", "empresa": EMPRESA, "ejercicio": 2026, "ultimo_numero": LIMITE - 1}
		).insert()
		self.assertEqual(siguiente_numero(EMPRESA, None, DIC), LIMITE)
		self.assertRaisesRegex(
			frappe.ValidationError, "llegó a su límite", siguiente_numero, EMPRESA, None, DIC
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
		self.assertEqual(siguiente_numero(EMPRESA, None, DIC), 501)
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
		# con números usados este año, la numeración no cambia
		frappe.db.set_value("Correlativo DTE", f"{EMPRESA}-2026", "ejercicio", frappe.utils.getdate().year)
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.numeracion = "Uno por establecimiento"
		self.assertRaisesRegex(frappe.ValidationError, "Ya se emitieron DTE este año", em.save)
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
		n = siguiente_numero(EMPRESA, None, datetime.date(2031, 6, 1))
		frappe.db.rollback()
		self.assertEqual(siguiente_numero(EMPRESA, None, datetime.date(2031, 6, 1)), n)
		frappe.db.rollback()

	def test_dos_procesos_a_la_vez_reciben_numeros_distintos(self):
		fecha = datetime.date(2032, 6, 1)
		with self.primary_connection():
			primero = siguiente_numero(EMPRESA, None, fecha)  # retiene el bloqueo hasta su commit
		with self.secondary_connection():
			frappe.db.sql("set session innodb_lock_wait_timeout = 1")
			# el segundo proceso espera al primero en lugar de recibir el mismo número
			self.assertRaises(frappe.QueryTimeoutError, siguiente_numero, EMPRESA, None, fecha)
			frappe.db.rollback()
		with self.primary_connection():
			frappe.db.commit()  # el primero termina
		with self.secondary_connection():
			segundo = siguiente_numero(EMPRESA, None, fecha)
			frappe.db.commit()
		self.assertEqual((primero, segundo), (1, 2))
