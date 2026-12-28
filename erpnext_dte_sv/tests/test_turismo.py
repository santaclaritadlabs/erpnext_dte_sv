"""La contribución de turismo del 5 % en la factura y el crédito fiscal (ESP-020)."""

import json

import frappe

from erpnext_dte_sv import archivos, emision
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import CENA, HABITACION, PruebaHotel, cobrar_propina, en_pantalla


class TestTurismo(PruebaHotel):
	def emitida(self, si):
		with mh():
			si = self.validar(si)
			emision.emitir(si.dte)
		si.reload()
		self.assertEqual(si.dte_estado, "Procesado")
		firmado = archivos.leer(si.dte, f"{si.dte}.jws")
		return si, json.loads(archivos.contenido_firmado(firmado.decode()))

	def test_el_ejemplo_de_la_especificacion(self):
		"""Dos noches, una cena y la propina sugerida, solo sobre la cena."""
		cobrar_propina(self.pdv, "Sugerida")
		for tipo, tributos in (("01", [("59", 10)]), ("03", [("20", 29.9), ("59", 10)])):
			with self.subTest(tipo):
				si = self.estadia(tipo)
				si.dte_punto_venta = self.pdv.name
				self.assertEqual(en_pantalla(si)["propina"], 3)
				si.dte_propina = 3
				si, d = self.emitida(si)
				r = d["resumen"]
				self.assertEqual(si.grand_total, 272.9)
				self.assertEqual((r["montoTotalOperacion"], r["totalPagar"]), (269.9, 272.9))
				self.assertEqual([(t["codigo"], t["valor"]) for t in r["tributos"]], tributos)
				self.assertEqual(
					frappe.db.get_value(
						"GL Entry", {"voucher_no": si.name, "account": self.turismo.name}, "credit"
					),
					10,
				)

	def test_los_descuentos_y_el_iva_incluido(self):
		for sobre, incluido in (("Grand Total", 0), ("Net Total", 0), ("Grand Total", 1), ("Net Total", 1)):
			with self.subTest(sobre=sobre, incluido=incluido):
				si = self.estadia("01")
				si.taxes[0].included_in_print_rate = incluido
				si.update({"apply_discount_on": sobre, "additional_discount_percentage": 7.5})
				_, d = self.emitida(si)
				self.assertEqual(d["resumen"]["tributos"][0]["valor"], 9.25 if not incluido else 8.19)

	def test_el_medio_centavo_se_redondea_como_en_erpnext(self):
		"""92.50 + 12.025 de IVA + 4.625 de turismo: un sitio nuevo de Frappe redondea los dos al par y cobra 109.14."""
		for tipo in ("01", "03"):
			for noche, cena, total, turismo in ((92.5, 0, 109.14, 4.62), (70.5, 12.5, 97.31, 3.52)):
				with self.subTest(tipo=tipo, noche=noche):
					si = self.estadia(tipo)
					si.items[0].update({"qty": 1, "rate": noche})
					si.items[1].rate = cena
					si.items = si.items[: 2 if cena else 1]
					si, d = self.emitida(si)
					self.assertEqual(si.grand_total, total)
					self.assertAlmostEqual(d["resumen"]["totalPagar"], total, delta=0.0101)
					self.assertEqual(d["resumen"]["tributos"][-1]["valor"], turismo)

	def test_una_fila_que_no_es_el_5_del_neto(self):
		del_neto = {"charge_type": "On Net Total", "rate": 0}
		for filas in (
			[{"charge_type": "Actual", "tax_amount": 10}],
			[{"charge_type": "On Previous Row Total", "rate": 5, "row_id": 1}],
			[{"charge_type": "On Item Quantity", "rate": 5}],
			[del_neto, del_neto],
		):
			with self.subTest(filas):
				si = self.estadia()
				si.items = si.items[
					1:
				]  # la cena: con la plantilla del alojamiento, ERPNext ya detiene un monto fijo
				for fila in filas:
					si.append(
						"taxes",
						{
							**fila,
							"account_head": self.turismo.name,
							"description": "Turismo",
							"cost_center": si.items[0].cost_center,
						},
					)
				self.assertError("DTE-TUR-04: La fila de turismo «Turismo» va una sola vez", si.insert)

	def test_una_tasa_que_no_es_el_5(self):
		habitacion = frappe.get_doc("Item", HABITACION)
		habitacion.taxes[0].item_tax_template = self.plantilla_de_turismo("Alojamiento al 8", 8)
		habitacion.save()
		si = self.estadia()
		self.assertError(f"DTE-TUR-01: El artículo {HABITACION} cobra 8 % de turismo.", si.insert)

	def test_la_fila_incluida_en_el_precio(self):
		si = self.estadia()
		fila = {"charge_type": "On Net Total", "account_head": self.turismo.name, "description": "Turismo"}
		si.append("taxes", {**fila, "rate": 0, "included_in_print_rate": 1})
		si.taxes[0].included_in_print_rate = 1
		self.assertError("DTE-TUR-02", si.insert)

	def test_el_alojamiento_no_se_exporta(self):
		self.habilitar("11")
		self.assertError(f"DTE-TUR-03: {HABITACION} es alojamiento", self.estadia("11").insert)

	def test_sin_alojamiento_no_hay_fila(self):
		si = self.estadia()
		si.items = si.items[1:]
		si.insert()
		self.assertEqual([it.item_code for it in si.items], [CENA])
		self.assertEqual(len(si.taxes), 1)
