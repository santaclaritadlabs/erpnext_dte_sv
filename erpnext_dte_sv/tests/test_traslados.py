"""ESP-013: la nota de remisión de una transferencia de material, a otro establecimiento o al almacén de un cliente. El MH se
simula: ninguna prueba sale a la red."""

import json

import frappe
from erpnext.stock.doctype.warehouse.test_warehouse import create_warehouse

from erpnext_dte_sv import emision, entrega, impresion, invalidacion, invalidacion_envio, traslados
from erpnext_dte_sv.eventos import empresa_remite, valores_propuestos
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	EMPRESA,
	NIT,
	SOLICITUD,
	PruebaRemision,
	direccion,
	establecimiento,
)

SE = "Stock Entry"
BODEGA = "_Test Warehouse - _TC"


class TestTraslados(PruebaRemision):
	"""Una ferretería con una bodega en Apaneca (M001) y una sala en Santa Ana (M002), y una librería que vende por su cuenta."""

	def setUp(self):
		super().setUp()
		self.sala = create_warehouse("Sala Santa Ana", company=EMPRESA)
		self.libreria = create_warehouse("Consignación Librería", company=EMPRESA)
		self.santa_ana = establecimiento(
			codigo="M002",
			nombre="Santa Ana",
			direccion=direccion(address_title="Santa Ana", city="Santa Ana").name,
		)
		self.poner_almacenes(self.est, BODEGA)
		self.poner_almacenes(self.santa_ana, self.sala)
		self.del_cliente(self.libreria, "Consignación")
		self.addCleanup(self._quitar_clientes)
		frappe.db.commit()

	def _quitar_clientes(self):
		vacio = {"dte_cliente": None, "dte_titulo": None}
		frappe.db.set_value("Warehouse", {"name": ["in", (self.sala, self.libreria)]}, vacio)
		frappe.db.commit()

	def poner_almacenes(self, est, *almacenes):
		est.reload()
		est.set("almacenes", [{"almacen": a} for a in almacenes])
		est.save()

	def del_cliente(self, almacen, titulo):
		w = frappe.get_doc("Warehouse", almacen)
		w.update({"dte_cliente": CLIENTE, "dte_titulo": titulo})
		w.save()

	def transferencia(self, *destinos, origen=BODEGA, qty=20, **kw):
		"""Bolsas de cemento con un costo de USD 5.00, sin validar."""
		return frappe.get_doc(
			{
				"doctype": SE,
				"stock_entry_type": "Material Transfer",
				"company": EMPRESA,
				"items": [
					{"item_code": "_Test Item", "s_warehouse": origen, "t_warehouse": d, "qty": qty}
					for d in destinos
				],
				**kw,
			}
		)

	def sellar(self, *destinos, **kw):
		with mh():
			se = self.validar(self.transferencia(*destinos, **kw))
			emision.emitir(se.dte)
			entrega.generar_y_entregar(se.dte)
		se.reload()
		self.assertEqual(se.dte_estado, "Procesado")
		return se

	def test_traslado_entre_establecimientos(self):
		frappe.db.set_value("Bin", {"item_code": "_Test Item", "warehouse": BODEGA}, "valuation_rate", 5)
		se = self.sellar(self.sala)
		self.assertEqual((se.dte_tipo_dte, se.dte_titulo_bienes, se.dte_cliente), ("04", "04", None))
		d = self.json_de(se)
		receptor, santa_ana = d["receptor"], frappe.db.get_value("Address", self.santa_ana.direccion, "city")
		self.assertEqual((receptor["tipoDocumento"], receptor["numDocumento"]), ("36", NIT.replace("-", "")))
		self.assertEqual((receptor["nombre"], receptor["bienTitulo"]), (EMPRESA, "04"))
		self.assertIn(santa_ana, receptor["direccion"]["complemento"])
		self.assertNotEqual(receptor["direccion"], d["emisor"]["direccion"])
		(item,) = d["cuerpoDocumento"]
		self.assertEqual(
			(item["ventaNoSuj"], item["ventaGravada"], item["tributos"]), (se.items[0].amount, 0, None)
		)
		self.assertEqual(
			(d["resumen"]["montoTotalOperacion"], d["resumen"]["tributos"]), (se.total_incoming_value, None)
		)
		self.assertEqual((d["documentoRelacionado"], d["apendice"]), (None, None))
		dte = frappe.get_doc("DTE", se.dte)
		self.assertEqual((dte.receptor, dte.estado_entrega, dte.correo_cola), (EMPRESA, "Sin correo", None))
		self.assertError("DTE-ORIGEN-02: Esta transferencia tiene un DTE con sello", se.cancel)

	def test_el_que_se_registra_otra_vez_se_une_a_su_dte(self):
		self.registrar_otra_vez(self.sellar(self.sala))

	def test_envio_en_consignacion_y_su_regreso(self):
		frappe.db.set_value("Customer", CLIENTE, "email_id", "compras@example.com")
		self.addCleanup(frappe.db.set_value, "Customer", CLIENTE, "email_id", None)
		se = self.sellar(self.libreria)
		self.assertEqual((se.dte_titulo_bienes, se.dte_cliente), ("03", CLIENTE))
		d = self.json_de(se)
		self.assertEqual((d["receptor"]["nombre"], d["receptor"]["bienTitulo"]), (CLIENTE, "03"))
		self.assertEqual(d["resumen"]["totalNoSuj"], se.total_incoming_value)
		dte = frappe.get_doc("DTE", se.dte)
		self.assertEqual((dte.receptor, dte.correo_receptor), (CLIENTE, "compras@example.com"))
		self.assertTrue(dte.correo_cola)
		regreso = self.validar(self.transferencia(BODEGA, origen=self.libreria, qty=5))
		self.assertFalse(regreso.dte or regreso.dte_tipo_dte or regreso.dte_titulo_bienes)

	def test_a_un_cliente_sin_sus_datos(self):
		frappe.db.set_value("Customer", CLIENTE, "dte_actividad_economica", None)
		self.assertIn("DTE-NRE-01", self.error_al_validar(self.transferencia(self.libreria)))
		self.validar(self.transferencia(self.sala))  # un traslado no depende de él

	def test_marcada_como_devolucion(self):
		"""La marca no calla la nota de un traslado. Lo que regresa del taller de un subcontratista no lleva una."""
		se = self.sellar(self.sala, is_return=1)
		self.assertEqual((se.dte_tipo_dte, se.dte_titulo_bienes), ("04", "04"))
		sin_guardar = {"purpose": "Material Transfer", "is_return": 1}
		taller = create_warehouse("Taller de un tercero", company=EMPRESA)
		del_taller = self.transferencia(BODEGA, origen=taller, **sin_guardar)
		self.assertIn("DTE-NRE-05", traslados.error(del_taller))
		del_taller.subcontracting_order = "SC-ORD-1"
		self.assertIsNone(traslados.error(del_taller))
		self.assertIsNone(traslados.envio(del_taller))
		de_bodega = self.transferencia(self.sala, subcontracting_order="SC-ORD-1", **sin_guardar)
		self.assertTrue(traslados.envio(de_bodega))

	def test_las_que_no_dan_una_nota(self):
		tienda = create_warehouse("Tienda Apaneca", company=EMPRESA)
		self.poner_almacenes(self.est, BODEGA, tienda)
		mismo_local = self.validar(self.transferencia(tienda))
		salida = self.transferencia(None, stock_entry_type="Material Issue", dte_titulo_bienes="04")
		for se in (mismo_local, self.validar(salida)):
			self.assertFalse(se.dte or se.dte_tipo_dte or se.dte_titulo_bienes)
		# Con un almacén de tránsito en el establecimiento de destino, solo la salida da una nota.
		transito = create_warehouse("En camino", {"warehouse_type": "Transit"}, company=EMPRESA)
		self.poner_almacenes(self.santa_ana, self.sala, transito)
		sale = self.validar(self.transferencia(transito, add_to_transit=1))
		llega = self.validar(self.transferencia(self.sala, origen=transito, outgoing_stock_entry=sale.name))
		self.assertTrue(sale.dte)
		self.assertFalse(llega.dte)

	def test_un_almacen_sin_establecimiento(self):
		suelto = create_warehouse("Almacén suelto", company=EMPRESA)
		frappe.db.commit()
		texto = f"DTE-NRE-05: El almacén «{suelto}» no está en ningún establecimiento"
		self.assertIn(texto, self.error_al_validar(self.transferencia(suelto)))
		self.santa_ana.db_set("activo", 0)  # con un solo establecimiento, todos sus almacenes están en él
		self.assertFalse(self.validar(self.transferencia(suelto)).dte)
		self.santa_ana.db_set("activo", 1)
		frappe.db.delete("Tipo DTE Emisor", {"parent": EMPRESA, "tipo_documento": "04"})
		self.assertFalse(
			self.validar(self.transferencia(suelto)).dte
		)  # una empresa sin la nota no se detiene

	def test_dos_destinos_no_van_en_una_nota(self):
		self.assertIn("DTE-NRE-09", self.error_al_validar(self.transferencia(self.sala, self.libreria)))
		se = self.sellar(self.sala, self.sala)
		self.assertEqual(len(self.json_de(se)["cuerpoDocumento"]), 2)

	def test_el_titulo_y_el_cliente_no_se_escriben_a_mano(self):
		se = self.transferencia(self.sala, dte_titulo_bienes="02", dte_cliente=CLIENTE)
		se.insert()
		self.assertEqual((se.dte_titulo_bienes, se.dte_cliente), ("04", None))

	def test_donde_esta_cada_almacen(self):
		self.assertError("ya está en el establecimiento M001", self.poner_almacenes, self.santa_ana, BODEGA)
		self.assertError("ya está en el establecimiento M001", self.poner_almacenes, self.est, BODEGA, BODEGA)
		self.assertError("está en el local del cliente", self.poner_almacenes, self.est, self.libreria)
		ajeno = "_Test Warehouse 2 - _TC1"
		self.assertError("es de otra empresa", self.poner_almacenes, self.est, ajeno)
		self.assertError("está en la lista del establecimiento M002", self.del_cliente, self.sala, "Depósito")
		w = frappe.get_doc("Warehouse", self.libreria)
		w.dte_titulo = None
		self.assertError("Elige el título: Consignación o Depósito", w.save)
		w.reload()
		w.dte_cliente = None
		w.save()
		self.assertFalse(w.dte_titulo)

	def test_lo_que_propone_el_formulario(self):
		def propuestos(destino):
			lineas = [{"s_warehouse": BODEGA, "t_warehouse": destino}]
			documento = json.dumps({"purpose": "Material Transfer", "items": lineas})
			return valores_propuestos(SE, EMPRESA, posting_date="2026-12-23", documento=documento)

		v = propuestos(self.libreria)
		self.assertEqual((v["dte_tipo_dte"], v["dte_titulo_bienes"], v["dte_cliente"]), ("04", "03", CLIENTE))
		self.assertEqual(propuestos(self.sala)["dte_titulo_bienes"], "04")
		self.assertFalse(propuestos(BODEGA)["aplica"] or propuestos(None)["aplica"])
		self.assertTrue(empresa_remite("Warehouse", EMPRESA))
		self.assertFalse(empresa_remite("Warehouse", "_Test Company 1"))
		self.assertTrue(impresion.lleva_leyenda(self.transferencia(self.sala, purpose="Material Transfer")))

	def test_invalidar_un_traslado(self):
		se = self.sellar(self.sala)
		seccion = invalidacion.de_la_factura(SE, se.name, se.dte)
		self.assertEqual((seccion["acciones"], seccion["por_que_no"]), (["invalidar"], None))
		cuadro = invalidacion.datos_del_cuadro(se.dte)
		self.assertIn(f"la transferencia {se.name} se cancela", cuadro["confirmacion"])
		self.assertEqual(cuadro["contraparte"], "destinatario")
		with mh(sin_esperas=True):
			r = invalidacion.invalidar(se.dte, json.dumps(SOLICITUD))
			frappe.db.commit()
			invalidacion_envio.transmitir(r["evento"])
		se.reload()
		self.assertEqual((se.docstatus, frappe.db.get_value("DTE", se.dte, "estado")), (2, "Invalidado"))
