"""ESP-010: la «Lista de asuetos del MH» y los plazos en días hábiles, el aviso de clientes con el mismo documento y las
casillas de gran contribuyente."""

import datetime
import json
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.utils import get_datetime

from erpnext_dte_sv import asuetos, bitacora, impresion, lectura
from erpnext_dte_sv.patches import gran_contribuyente
from erpnext_dte_sv.reglas import clientes
from erpnext_dte_sv.tests.utils import EMPRESA, Prueba, avisos, emisor, limpiar_con_bitacora

AHORA = datetime.datetime(2026, 5, 6, 10, 0)
VIEJO = datetime.datetime(2026, 5, 14, 23, 59, 59)


def lista(*dias, desde="2026-01-01", hasta="2026-12-31", nombre="Asuetos MH de prueba"):
	return frappe.get_doc(
		{
			"doctype": "Holiday List",
			"holiday_list_name": nombre,
			"from_date": desde,
			"to_date": hasta,
			"holidays": [{"holiday_date": d, "description": "Asueto"} for d in dias],
		}
	).insert()


def dte(nombre, sello, invalidar_hasta=VIEJO, tipo="03"):
	frappe.flags.dte_conector = True
	try:
		doc = frappe.get_doc(
			{
				"doctype": "DTE",
				"name": nombre,
				"clase": "Documento",
				"empresa": EMPRESA,
				"tipo_dte": tipo,
				"estado": "Procesado",
				"fecha_procesamiento": sello,
				"transmitir_invalidacion_hasta": invalidar_hasta,
				"invalidar_hasta": invalidar_hasta,
			}
		)
		doc.db_insert()
	finally:
		frappe.flags.dte_conector = False
	return nombre


def hasta(nombre):
	fila = frappe.db.get_value("DTE", nombre, ["invalidar_hasta", "transmitir_invalidacion_hasta"])
	return [str(get_datetime(f)) for f in fila]


class TestListaDeAsuetos(Prueba):
	def setUp(self):
		limpiar_con_bitacora()
		super().setUp()
		reloj = patch.object(bitacora, "ahora_sv", return_value=AHORA)
		reloj.start()
		self.addCleanup(reloj.stop)

	def test_agregar_un_asueto_recalcula_el_plazo_y_lo_anota(self):
		asueto = lista()
		emisor(lista_asuetos=asueto.name)
		dte("A-1", "2026-04-25 09:00:00")
		dte("A-2", "2026-04-02 09:00:00")
		vencido = dte("A-3", "2026-03-25 09:00:00", datetime.datetime(2026, 5, 5, 23, 59, 59))
		factura = dte("A-4", "2026-04-25 09:00:00", tipo="01")
		asueto.append("holidays", {"holiday_date": "2026-05-01", "description": "Día del Trabajo"})
		asueto.save()
		for nombre in ("A-1", "A-2"):
			self.assertEqual(hasta(nombre), ["2026-05-15 23:59:59"] * 2)
		self.assertEqual(hasta(vencido)[0], "2026-05-05 23:59:59")
		self.assertEqual(hasta(factura)[0], str(VIEJO))
		bitacora.escribir()
		lineas = frappe.get_all(
			"Bitacora DTE", filters={"tipo": "Plazo de invalidación recalculado"}, pluck="detalle"
		)
		self.assertEqual(len(lineas), 1)
		detalle = json.loads(lineas[0])
		self.assertEqual(detalle["invalidar_hasta_anterior"], {"A-1": str(VIEJO), "A-2": str(VIEJO)})
		self.assertEqual(detalle["invalidar_hasta"], "2026-05-15 23:59:59")
		self.assertFalse(avisos("DTE-HABIL-01"))
		asueto.save()  # sin cambios en el plazo no se anota otra vez
		bitacora.escribir()
		self.assertEqual(frappe.db.count("Bitacora DTE", {"tipo": "Plazo de invalidación recalculado"}), 1)

	def test_un_asueto_cargado_tarde_alarga_un_plazo_ya_vencido(self):
		asueto = lista()
		emisor(lista_asuetos=asueto.name)
		dte("A-1", "2026-04-25 09:00:00")
		with patch.object(bitacora, "ahora_sv", return_value=datetime.datetime(2026, 5, 15, 9, 0)):
			asueto.append("holidays", {"holiday_date": "2026-05-01", "description": "Día del Trabajo"})
			asueto.save()
		self.assertEqual(hasta("A-1")[0], "2026-05-15 23:59:59")

	def test_lista_que_no_cubre_el_periodo_cuenta_fines_de_semana_y_avisa(self):
		asueto = lista("2026-04-02", hasta="2026-04-30")
		em = emisor()
		dte("A-1", "2026-04-25 09:00:00", datetime.datetime(2026, 5, 20, 23, 59, 59))
		em.lista_asuetos = asueto.name
		em.save()
		self.assertEqual(hasta("A-1")[0], str(VIEJO))
		self.assertIn(self.administrador, avisos("DTE-HABIL-01"))

	def test_aviso_del_1_de_diciembre(self):
		asueto = lista("2026-05-01")
		emisor(lista_asuetos=asueto.name)
		asuetos.avisar_ano_siguiente()
		self.assertIn(self.administrador, avisos("DTE-HABIL-02"))
		limpiar_con_bitacora()
		emisor(lista_asuetos=lista(hasta="2027-12-31", nombre="Asuetos hasta 2027").name)
		asuetos.avisar_ano_siguiente()
		self.assertFalse(avisos("DTE-HABIL-02"))

	def test_formato_del_mh_muestra_la_lista(self):
		emisor(lista_asuetos=lista("2026-05-01").name)
		self.assertIn(
			"Asuetos MH de prueba: del 01/01/2026 al 31/12/2026; días inhábiles: 1. Un medio día libre cuenta como hábil.",
			impresion.formato_mh_html(EMPRESA),
		)


def cliente(nombre, tax_id, tipo="36", **kw):
	return frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": nombre,
			"customer_type": "Company",
			"tax_id": tax_id,
			"dte_tipo_documento_identificacion": tipo,
			**kw,
		}
	).insert()


class TestClientes(Prueba):
	def avisado(self):
		textos = [m.message for m in frappe.message_log]
		frappe.clear_messages()
		return [t for t in textos if "DTE-CLIENTE-01" in t]

	def test_avisa_al_crear_o_cambiar_el_documento_sin_bloquear(self):
		cliente("Distribuidora El Sol", "0614-010190-101-3", disabled=1)
		self.assertEqual(self.avisado(), [])
		repetido = cliente("El Sol, S.A.", "06140101901013")
		aviso = self.avisado()
		self.assertEqual(len(aviso), 1)
		self.assertIn("Distribuidora El Sol</a> (deshabilitado)", aviso[0])
		repetido.customer_group = "Commercial"
		repetido.save()
		self.assertEqual(self.avisado(), [])
		repetido.tax_id = "06140101901099"
		repetido.save()
		self.assertEqual(self.avisado(), [])
		repetido.tax_id = "0614-010190-101-3"
		repetido.save()
		self.assertEqual(len(self.avisado()), 1)

	def test_otros_documentos_y_clientes_sin_documento(self):
		cliente("Ana", "ab 123", "03")
		cliente("Beto", None)
		cliente("Caro", None)
		self.assertEqual(self.avisado(), [])
		cliente("Ana María", "AB123", "03")
		self.assertEqual(len(self.avisado()), 1)

	def test_quien_retiene_segun_las_tres_casillas(self):
		em = emisor()
		c = cliente("Supermercado", "06140101901013", dte_gran_contribuyente=1)
		venta = frappe._dict(company=EMPRESA, customer=c.name)
		self.assertTrue(lectura.cliente_retiene(venta))
		em.gran_contribuyente = 1
		em.save()
		self.assertFalse(lectura.cliente_retiene(venta))
		c.dte_agente_designado = 1
		c.save()
		self.assertTrue(lectura.cliente_retiene(venta))

	def test_el_parche_pasa_la_casilla_anterior_a_gran_contribuyente(self):
		create_custom_field(
			"Customer",
			{"fieldname": gran_contribuyente.ANTERIOR, "fieldtype": "Check", "label": "Agente de retención"},
		)
		self.addCleanup(self._quitar_el_campo_anterior)
		marcado, otro = cliente("Marcado", "06140101901013"), cliente("Otro", "06140101901021")
		frappe.db.set_value("Customer", marcado.name, gran_contribuyente.ANTERIOR, 1)
		gran_contribuyente.execute()
		self.assertEqual(frappe.db.get_value("Customer", marcado.name, "dte_gran_contribuyente"), 1)
		self.assertEqual(frappe.db.get_value("Customer", otro.name, "dte_gran_contribuyente"), 0)
		self.assertFalse(frappe.db.exists("Custom Field", f"Customer-{gran_contribuyente.ANTERIOR}"))
		self.assertIn(self.administrador, avisos(clientes.ASUNTO_REVISAR_RETENCION))

	def _quitar_el_campo_anterior(self):
		"""Crear el campo confirma la transacción; el borrado del parche se deshace con la prueba."""
		frappe.db.delete("Custom Field", f"Customer-{gran_contribuyente.ANTERIOR}")
		frappe.db.commit()
