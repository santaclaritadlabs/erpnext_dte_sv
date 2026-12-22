"""El DTE de una factura al azar contra el total que calcula ERPNext: con más de un centavo de diferencia, el conector no deja
validar la factura. Hypothesis reduce cada fallo a la factura más pequeña que lo reproduce."""

import frappe
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from erpnext_dte_sv import lectura
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import tipos
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCreditoFiscal

DESCUENTOS = st.just(0) | st.integers(0, 9000).map(lambda n: n / 100)
LINEAS = st.fixed_dictionaries(
	{
		"price_list_rate": st.integers(1, 5000).map(lambda n: n / 100),
		"qty": st.integers(1, 20) | st.integers(1, 50000).map(lambda n: n / 1000),
		"discount_percentage": DESCUENTOS,
		"exenta": st.booleans(),
	}
)


class TestTotalesDeERPNext(PruebaCreditoFiscal):
	def test_el_total_del_dte_es_el_de_erpnext(self):
		si = self.borrador()
		(modelo,), (iva,) = si.items, si.taxes
		modelo = modelo.as_dict() | {"rate": 0}  # ERPNext lo calcula del precio y su descuento
		exenta = frappe.get_doc(
			{
				"doctype": "Item Tax Template",
				"title": "Venta exenta",
				"company": EMPRESA,
				"taxes": [{"tax_type": iva.account_head, "tax_rate": 0}],
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Item Tax Template", exenta.name, force=True)

		@settings(max_examples=300, deadline=None)
		@given(
			tipo=st.sampled_from(["01", "03"]),
			lineas=st.lists(LINEAS, min_size=1, max_size=6),
			incluido=st.booleans(),
			sobre=st.sampled_from(["Grand Total", "Net Total"]),
			descuento=DESCUENTOS,
		)
		def cuadra(tipo, lineas, incluido, sobre, descuento):
			si.items = []
			for linea in lineas:
				plantilla = exenta.name if linea["exenta"] else None
				si.append("items", modelo | linea | {"item_tax_template": plantilla})
			iva.included_in_print_rate = int(incluido)
			si.update({"apply_discount_on": sobre, "additional_discount_percentage": descuento})
			si.discount_amount = 0
			si.calculate_taxes_and_totals()
			_, resumen = tipos.REGLAS[tipo].calcular(lectura.ventas(si, iva))
			# Con el IVA incluido y un descuento de centavos sobre el neto, ERPNext toma el IVA de ese descuento (hasta 0.05) por
			# un error de redondeo y lo suma al total: ahí el conector hace bien en no emitir.
			assume(not (incluido and sobre == "Net Total" and 0 < resumen["descuGravada"] < 1))
			assert rd.error_cuadre(rd.monto_total(resumen), lectura.total_factura(si)) is None

		cuadra()
