"""Carga masiva (ESP-026) de lo que emitió la empresa: el Excel que sale de los DTE recuperados vuelve a dar la misma contabilidad, sin
emitir nada. El MH se simula: ninguna prueba sale a la red."""

import io
import json
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from openpyxl import load_workbook

from erpnext_dte_sv import carga, carga_excel, emision, notas, registro
from erpnext_dte_sv.reglas import carga as reglas
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	CLIENTE,
	COMPRA,
	EMPRESA,
	SI,
	PruebaCreditoFiscal,
	PruebaExportacion,
	PruebaNoInscritos,
	PruebaRetencion,
)
from erpnext_dte_sv.tests.utils_carga import excel

CENTRO = "_Test Cost Center - _TC"
# Lo que la empresa de prueba no tiene configurado y una empresa real sí.
DE_LA_EMPRESA = {
	SI: {
		"currency": "INR",  # la de las cuentas de prueba de ERPNext
		"conversion_rate": 1,
		"disable_rounded_total": 1,
		"debit_to": "Debtors - _TC",
		"cost_center": CENTRO,
		"taxes.cost_center": CENTRO,
		"items.income_account": "Sales - _TC",
		"items.expense_account": "_Test Account Cost for Goods Sold - _TC",
		"items.cost_center": CENTRO,
		"items.warehouse": "_Test Warehouse - _TC",
	},
	COMPRA: {
		"currency": "USD",
		"conversion_rate": 1,
		"disable_rounded_total": 1,
		"credit_to": "Creditors - _TC",
		"taxes.account_head": "_Test Account VAT - _TC",
		"taxes.cost_center": CENTRO,
		"items.expense_account": "_Test Account Cost for Goods Sold - _TC",
		"items.cost_center": CENTRO,
		"items.warehouse": "_Test Warehouse - _TC",
	},
}


class ConCargas:
	"""Para una prueba que emite con el MH simulado: pierde documentos y los vuelve a registrar con su Excel."""

	def setUp(self):
		super().setUp()
		parche = patch.object(carga, "_encolar", lambda nombre, metodo: getattr(carga, metodo)(nombre))
		parche.start()
		self.addCleanup(parche.stop)
		self.addCleanup(self._borrar_cargas)

	def _borrar_cargas(self):
		for tabla in ("Data Import", "Data Import Log"):
			frappe.db.delete(tabla)
		frappe.db.commit()

	def sellada(self, doc):
		with mh():
			doc = self.validar(doc)
			for d in registro.de_documento(doc.doctype, doc.name):
				emision.emitir(d.name)
		return doc.reload()

	def descargar(self, hoja):
		"""(columnas, filas como listas) del Excel."""
		pagina = load_workbook(io.BytesIO(carga_excel.armar(EMPRESA, hoja))).active
		columnas, *filas = pagina.iter_rows(values_only=True)
		return list(columnas), [dict(zip(columnas, f, strict=True)) for f in filas]

	def completar(self, hoja, **cambios):
		"""El Excel que se sube: el descargado, con lo que le falta a la empresa de prueba y los cambios de la persona."""
		_, filas = self.descargar(hoja)
		de_la_empresa = DE_LA_EMPRESA.get(reglas.HOJAS[hoja], {})
		for fila in filas:
			for campo, valor in {**de_la_empresa, **cambios}.items():
				tabla = campo.rpartition(".")[0]
				lleva = any(v is not None for c, v in fila.items() if c.rpartition(".")[0] == tabla)
				if lleva and (campo in cambios or not fila.get(campo)):
					fila[campo] = valor
		return filas

	def cargar(self, hoja, **cambios):
		"""Sube el Excel completado, lo revisa y lo valida. Devuelve los documentos, sin que nada salga al MH."""
		with mh() as falso:
			nombre = carga.crear("carga.xlsx", excel(hoja, *self.completar(hoja, **cambios)))
			self.assertEqual(self.rechazos(nombre), [])
			carga.revisar(nombre)
			estado = carga.estado(nombre)
			self.assertEqual({d["resultado"] for d in estado["documentos"]}, {"Lista"})
			carga.validar_carga(nombre)
			self.assertEqual(falso.recibidos, [])
		documentos = carga.estado(nombre)["documentos"]
		self.assertEqual({d["resultado"] for d in documentos}, {"Validado"})
		return [frappe.get_doc(d["doctype"], d["nombre"]) for d in documentos]

	def rechazos(self, nombre):
		"""Lo último que dijo ERPNext de cada fila que no entró."""
		textos = frappe.get_all("Data Import Log", {"data_import": nombre, "success": 0}, pluck="messages")
		return [json.loads(t)[-1]["message"] for t in textos]

	def libro(self, doc):
		return sorted(
			frappe.get_all(
				"GL Entry",
				{"voucher_no": doc.name, "is_cancelled": 0},
				["account", "party", "debit", "credit", "posting_date"],
				as_list=True,
			)
		)

	def ida_y_vuelta(self, hoja, doc, **cambios):
		"""Pierde un documento sellado y lo carga: la contabilidad es la misma y queda unido a los mismos DTE."""
		antes, cuantos = self.libro(doc), frappe.db.count("DTE")
		codigos = self.perder(doc)
		(nuevo,) = self.cargar(hoja, **cambios)
		self.assertEqual(self.libro(nuevo), antes)
		self.assertEqual([d.name for d in registro.de_documento(nuevo.doctype, nuevo.name)], codigos)
		self.assertEqual((nuevo.dte, nuevo.dte_estado), (codigos[0], "Procesado"))
		self.assertEqual(frappe.db.count("DTE"), cuantos)
		return nuevo


class TestVentas(ConCargas, PruebaCreditoFiscal):
	def test_la_factura_y_el_credito_fiscal_como_se_escribieron(self):
		"""Con el IVA incluido y sin él, con descuento en la línea y en la factura."""
		for tipo in ("01", "03"):
			for incluido in (0, 1):
				with self.subTest(tipo=tipo, incluido=incluido):
					si = self.borrador()
					si.dte_tipo_dte = tipo
					si.taxes[0].included_in_print_rate = incluido
					si.items[0].update({"qty": 3, "price_list_rate": 9.99, "rate": 7.77})
					si.update({"apply_discount_on": "Grand Total", "discount_amount": 2.5})
					nuevo = self.ida_y_vuelta(reglas.VENTAS, self.sellada(si))
					self.assertEqual(nuevo.taxes[0].included_in_print_rate, incluido)
					self.assertEqual(nuevo.items[0].rate, 7.77)

	def test_la_venta_de_contado_con_su_pago(self):
		si = self.borrador()
		si.update({"is_pos": 1, "payments": []})
		si.append("payments", {"mode_of_payment": "Cash", "amount": 226, "account": "Cash - _TC"})
		nuevo = self.ida_y_vuelta(reglas.VENTAS, self.sellada(si), **{"pos_profile": None})
		self.assertEqual((nuevo.outstanding_amount, nuevo.payments[0].amount), (0, 226))

	def test_la_nota_de_credito_la_de_debito_y_el_retorno(self):
		self.habilitar("05", "06", "18")
		antes = {
			"set_posting_time": 1,
			"posting_time": "08:00:00",
		}  # la devolución no cae en el mismo segundo
		credito = self.sellada(self.borrador().update(antes))
		debito = notas.nota_de_debito(credito.name)
		debito.items[0].update({"qty": 1, "rate": 5})
		for doc in (debito, make_sales_return(credito.name)):
			doc.due_date = None if doc.is_return else doc.due_date
			self.ida_y_vuelta(reglas.NOTAS_DE_VENTA, self.sellada(doc))
		de_contado = self.borrador().update(antes | {"dte_tipo_dte": "01"})
		de_contado = self.sellada(de_contado)
		self.ida_y_vuelta(reglas.NOTAS_DE_VENTA, self.sellada(make_sales_return(de_contado.name)))

	def test_el_mismo_excel_dos_veces(self):
		si = self.sellada(self.borrador())
		(codigo,) = self.perder(si)
		filas = self.completar(reglas.VENTAS)
		self.cargar(reglas.VENTAS)
		nombre = carga.crear("otra.xlsx", excel(reglas.VENTAS, *filas))
		self.assertIn(f"DTE-CARGA-05: El DTE {codigo} ya está en", self.rechazos(nombre)[0])
		self.assertError("No hay nada que cargar", carga_excel.armar, EMPRESA, reglas.VENTAS)

	def test_un_dte_que_se_invalida_despues_de_descargar(self):
		si = self.sellada(self.borrador())
		(codigo,) = self.perder(si)
		nombre = carga.crear("v.xlsx", excel(reglas.VENTAS, *self.completar(reglas.VENTAS)))
		registro.escribir(codigo, estado="Invalidado")
		frappe.db.commit()
		carga.revisar(nombre)
		(d,) = carga.estado(nombre)["documentos"]
		self.assertIn("DTE-NUM-03", d["resultado"])

	def _con_choques(self, cuantos):
		"""Como si alguien guardara lo mismo mientras se valida, esa cantidad de veces."""
		choques, original = [frappe.QueryDeadlockError] * cuantos, carga._validar_uno

		def validar(d):
			if choques:
				raise choques.pop()
			return original(d)

		return patch.object(carga, "_validar_uno", validar)

	def test_otra_persona_guarda_a_la_vez(self):
		self.perder(self.sellada(self.borrador()))
		nombre = carga.crear("v.xlsx", excel(reglas.VENTAS, *self.completar(reglas.VENTAS)))
		for choques, hacer, resultado in (
			(2, carga.revisar, reglas.CHOQUE),
			(1, carga.revisar, "Lista"),
			(2, carga.validar_carga, reglas.CHOQUE),
			(0, carga.revisar, "Lista"),
			(1, carga.validar_carga, "Validado"),
		):
			with self.subTest(choques=choques, hacer=hacer.__name__), self._con_choques(choques):
				hacer(nombre)
				(d,) = carga.estado(nombre)["documentos"]
				self.assertEqual(d["resultado"], resultado)

	def test_lo_que_suman_sus_dte(self):
		for _ in range(2):
			self.perder(self.sellada(self.borrador()))
		nombre = carga.crear("v.xlsx", excel(reglas.VENTAS, *self.completar(reglas.VENTAS)))
		por_validar = carga.estado(nombre)["por_validar"]
		self.assertEqual(por_validar["dte"], {"cuantos": 2, "total": por_validar["total"]})

	def test_el_cliente_que_falta(self):
		si = self.sellada(self.borrador())
		self.perder(si)
		nit = frappe.db.get_value("Customer", CLIENTE, "tax_id")
		frappe.db.set_value("Customer", CLIENTE, "tax_id", "0614-999999-999-9")
		_, (fila,) = self.descargar(reglas.CLIENTES)
		self.assertEqual(fila["tax_id"], nit.replace("-", ""))
		self.assertIsNone(self.descargar(reglas.VENTAS)[1][0]["customer"])

	def test_el_cobro_de_una_venta_a_credito(self):
		self.perder(self.sellada(self.borrador()))
		(si,) = self.cargar(reglas.VENTAS)
		_, (fila,) = self.descargar(reglas.PAGOS)
		self.assertEqual(
			(fila["payment_type"], fila["party"], fila["references.reference_name"]),
			("Receive", CLIENTE, si.name),
		)
		self.assertEqual((fila["paid_from"], fila["paid_to"]), (si.debit_to, None))


class TestExportaciones(ConCargas, PruebaExportacion):
	def test_la_exportacion_de_bienes_con_seguro_y_flete(self):
		nuevo = self.ida_y_vuelta(reglas.VENTAS, self.sellada(self.de_bienes()))
		self.assertEqual(
			(nuevo.dte_recinto_fiscal, nuevo.dte_regimen, nuevo.incoterm), ("02", "1000.000", "FOB")
		)


class TestComprasConRetencion(ConCargas, PruebaRetencion):
	def test_la_compra_de_la_que_solo_quedo_el_comprobante(self):
		pi = self.sellada(self.compra())
		articulo = {"items.item_code": "_Test Item", "items.description": "Café"}
		nuevo = self.ida_y_vuelta(reglas.COMPRAS, pi, **articulo)
		self.assertEqual((nuevo.bill_no, nuevo.grand_total), ("15", pi.grand_total))


class TestComprasANoInscritos(ConCargas, PruebaNoInscritos):
	def test_la_compra_con_sus_dos_dte(self):
		with mh():
			pi = self.validar(self.compra())
			self.emitir(pi)
		self.ida_y_vuelta(reglas.COMPRAS, pi.reload())
