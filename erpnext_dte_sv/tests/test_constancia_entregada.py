"""La constancia de renta que el proveedor ya tenía antes de restaurar un respaldo (ESP-022)."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.utils import add_days

from erpnext_dte_sv import constancia_renta as cr
from erpnext_dte_sv import eventos, numeracion_botones, pendientes, renta_compra
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.reglas import constancia_renta as t
from erpnext_dte_sv.tests.utils import EMPRESA, como, usuario_con_roles
from erpnext_dte_sv.tests.utils_constancia import PruebaConstancia


class TestConstanciaYaEntregada(PruebaConstancia):
	def setUp(self):
		super().setUp()
		self.ano = ahora_sv().year
		self.serie = f"{EMPRESA}-{self.ano}-Pruebas"
		encolar = patch.object(frappe, "enqueue")
		self.cola = encolar.start()
		self.addCleanup(encolar.stop)

	def numero(self, consecutivo):
		return t.numero_de(self.ano, cr.ultima_del_ano(self.ano) + consecutivo)

	def registrada(self, numero=None, proveedor=None):
		pi = self.compra(
			proveedor or self.proveedor(), ("Reparación", 1, 300), contact_email="juan@example.com"
		)
		pi.dte_constancia_entregada = numero
		pi.insert().submit()
		return pi

	def detener(self):
		numeracion_botones.detener(EMPRESA, "", "Pruebas")

	def restaurada(self, dias):
		"""El técnico reanudó la numeración y escribió un daño de dentro de esos días: el de antes de la compra de hoy, o el de después."""
		self.detener()
		dano = add_days(ahora_sv().date(), dias)
		frappe.db.set_value("Correlativo DTE", self.serie, {"detenida": 0, "hora_dano": dano})

	def test_conserva_su_numero_y_no_sale_otra(self):
		numero = self.numero(5)
		juan = self.proveedor()
		self.detener()
		with self.assertRaisesRegex(frappe.ValidationError, "DTE-RENTA-22"):
			self.registrada(proveedor=juan)
		pi = self.registrada(numero.lower(), juan)
		c = self.constancia(pi)
		self.assertEqual(
			(c.name, c.estado, c.ya_entregada, c.renta, len(c.archivos)), (numero, t.ENTREGADA, 1, 30, 0)
		)
		self.assertEqual(cr.del_documento(pi.doctype, pi.name)["acciones"], [])
		cr.emitir(c.name)
		cr.revisar()
		self.assertEqual(c.reload().estado, t.ENTREGADA)
		self.assertNotIn("constancia", str(self.cola.call_args_list))
		with self.assertRaisesRegex(frappe.ValidationError, f"ya está registrada en {pi.name}"):
			self.registrada(numero, juan)
		# La siguiente que da ERPNext no repite el número.
		frappe.db.set_value("Correlativo DTE", self.serie, "detenida", 0)
		self.assertEqual(
			self.constancia(self.registrada(proveedor=juan)).name, t.numero_de(self.ano, int(numero[-5:]) + 1)
		)

	def test_solo_despues_de_restaurar_un_respaldo(self):
		juan, ultima = self.proveedor(), cr.ultima_del_ano(self.ano)
		with self.assertRaisesRegex(frappe.ValidationError, "solo al registrar otra vez una operación"):
			self.registrada(self.numero(1), juan)
		self.detener()
		compra = self.compra(juan, ("Reparación", 1, 300))
		compra.dte_constancia_entregada = self.numero(1)
		compra.insert()
		with como(usuario_con_roles("compras.dte@example.com", "Purchase User", "Accounts User")):
			with self.assertRaisesRegex(frappe.ValidationError, "La registra un administrador DTE"):
				cr._ya_entregada(compra)
		self.assertEqual(cr.ultima_del_ano(self.ano), ultima)

	def test_registrarla_otra_vez_despues_de_cancelar(self):
		self.detener()
		numero, juan = self.numero(1), self.proveedor()
		pi = self.registrada(numero, juan)
		avisos = self.avisos_de(pi.cancel)
		self.assertIn("escribe ese mismo número", avisos)
		self.assertNotIn("avisar_anulacion", str(self.cola.call_args_list))
		self.assertEqual(frappe.db.get_value(cr.DT, numero, "estado"), t.ANULADA)
		otra = self.registrada(numero, juan)
		c = self.constancia(otra)
		self.assertEqual((c.name, c.estado, len(c.lineas)), (numero, t.ENTREGADA, 1))

	def deshecha(self, pi):
		pi.flags.dte_se_deshace = True
		pi.cancel()

	def por_atender(self):
		titulos = [a.problema for a in pendientes.asuntos(EMPRESA)]
		return [x.split(":")[0] for x in titulos if x.startswith("Constancia")]

	def test_al_registrar_otra_vez_la_compra_deshecha_sigue_la_misma(self):
		self.restaurada(1)
		numero, juan = self.numero(1), self.proveedor()
		self.deshecha(self.registrada(numero, juan))
		antes = frappe.get_doc(cr.DT, numero)
		self.assertEqual(self.por_atender(), [f"Constancia {numero}"])
		with self.assertRaisesRegex(frappe.ValidationError, f"{numero} es de Juan Pérez"):
			self.registrada(numero, self.proveedor("Ana"))
		# La que se deshizo entra siempre, sin mirar cuándo fue el daño.
		frappe.db.set_value("Correlativo DTE", self.serie, "hora_dano", None)
		otra = self.registrada(numero, juan)
		c = self.constancia(otra)
		self.assertEqual((c.name, c.estado, c.datos), (numero, t.ENTREGADA, antes.datos))
		self.assertEqual(self.por_atender(), [])
		self.restaurada(1)
		with self.assertRaisesRegex(frappe.ValidationError, f"ya está registrada en {otra.name}"):
			self.registrada(numero, juan)

	def test_si_se_corrige_lo_retenido_sale_otra_que_la_reemplaza(self):
		self.restaurada(1)
		numero, juan = self.numero(1), self.proveedor()
		self.deshecha(self.registrada(numero, juan))
		pi = self.compra(juan, ("Reparación", 1, 200), dte_constancia_entregada=numero).insert().submit()
		nueva = self.constancia(pi)
		self.assertEqual(
			(nueva.reemplaza, nueva.renta, nueva.ya_entregada, nueva.estado), (numero, 20, 0, t.POR_GENERAR)
		)
		self.assertIn("por corrección de lo retenido", nueva.sustituye)
		self.assertEqual(
			frappe.db.get_value(cr.DT, numero, ["estado", "reemplazada_por", "documento"]),
			(t.REEMPLAZADA, nueva.name, pi.name),
		)
		with self.assertRaisesRegex(frappe.ValidationError, "ya está registrada"):
			self.registrada(numero, juan)

	def test_una_devolucion_la_reemplaza_con_una_nueva(self):
		self.restaurada(1)
		pi = self.registrada(self.numero(3))
		vieja = self.constancia(pi)
		nota = make_debit_note(pi.name)
		nota.items[0].update({"qty": -1, "rate": 100})
		nota.insert().submit()
		nueva = self.constancia(pi)
		self.assertEqual((nueva.reemplaza, nueva.renta, nueva.ya_entregada), (vieja.name, 20, 0))
		self.assertIn(vieja.name, nueva.sustituye)

	def test_un_anticipo(self):
		numero, juan = self.numero(1), self.proveedor()
		self.detener()
		pago = self.pago(juan, 1000, dte_tipo_renta="Servicios", dte_constancia_entregada=numero)
		self.assertTrue(renta_compra.del_pago(pago.as_json())["constancia_entregada"])
		pago.insert().submit()
		self.assertEqual(self.constancia(pago).name, numero)

	def test_cuando_se_pregunta(self):
		compra = self.compra(self.proveedor(), ("Reparación", 1, 300))
		self.assertFalse(eventos._renta_del_proveedor(compra)["constancia_entregada"])
		self.detener()
		self.assertTrue(eventos._renta_del_proveedor(compra)["constancia_entregada"])
		self.restaurada(-1)
		self.assertFalse(eventos._renta_del_proveedor(compra)["constancia_entregada"])
		self.restaurada(1)
		self.assertTrue(eventos._renta_del_proveedor(compra)["constancia_entregada"])

	def test_el_tecnico_confirma_la_ultima_al_reanudar(self):
		juan = self.proveedor()
		primera = self.constancia(self.registrada(proveedor=juan)).name
		self.detener()
		self.assertEqual(numeracion_botones.comparar(self.serie)["constancia"], primera)
		ultimo = frappe.db.get_value("Correlativo DTE", self.serie, "ultimo_numero")
		menor = frappe.as_json({"restaurado": "0", "constancia": t.numero_de(self.ano, 0)})
		with self.assertRaisesRegex(frappe.ValidationError, f"debe ser {primera} o una posterior"):
			numeracion_botones.reanudar(self.serie, ultimo, sin_nube=1, perdido=menor)
		ultima = self.numero(4)
		numeracion_botones.reanudar(
			self.serie, ultimo, sin_nube=1, perdido=frappe.as_json({"restaurado": "0", "constancia": ultima})
		)
		siguiente = self.constancia(self.registrada(proveedor=juan)).name
		self.assertEqual(siguiente, t.numero_de(self.ano, int(ultima[-5:]) + 1))
