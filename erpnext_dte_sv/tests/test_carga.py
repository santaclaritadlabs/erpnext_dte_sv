"""Carga masiva de lo que se perdió (ESP-026): qué es de una carga, «Revisar» no deja nada y «Validar carga» no emite nada nuevo."""

import io
import json
import unittest
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
from frappe.utils import add_days, getdate
from openpyxl import load_workbook

from erpnext_dte_sv import bitacora, carga, carga_excel, deshacer, recibidos
from erpnext_dte_sv.archivos import CONSTANCIA
from erpnext_dte_sv.reglas import carga as reglas
from erpnext_dte_sv.reglas.constancia_renta import ENTREGADA
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta, como, usuario_con_roles
from erpnext_dte_sv.tests.utils_carga import excel
from erpnext_dte_sv.tests.utils_recibidos import CODIGO, OTRO, con_firma, dte

SIN_COMPARAR = reglas.SIN_COMPARAR
COMPRA, PAGO, IMPORTACION = reglas.COMPRA, reglas.PAGO, reglas.IMPORTACION
CONTADOR, CUENTAS = "contador.carga@example.com", "cuentas.carga@example.com"

DE_LA_COLA = ("queue", "timeout", "job_id", "deduplicate")


class PruebaCarga(PruebaCompraConRenta):
	"""Confirmar y deshacer llegan hasta un punto de guardado, para que nada de la prueba quede en el sitio."""

	def setUp(self):
		super().setUp()
		self.clavo = self.proveedor("El Clavo", empresa=True)
		usuario_con_roles(CONTADOR, "Administrador DTE", "Accounts User")
		usuario_con_roles(CUENTAS, "Accounts User")
		self.parches = []
		deshacer, confirmar = frappe.db.rollback, lambda: frappe.db.savepoint("confirmado")
		confirmar()
		for que, como_ in (
			("commit", confirmar),
			("rollback", lambda save_point="confirmado": deshacer(save_point=save_point)),
		):
			parche = patch.object(frappe.db, que, como_)
			parche.start()
			self.parches.append(parche)

		def ahora(metodo, **kw):
			if kw.get("enqueue_after_commit"):  # aquí nada se confirma
				return
			frappe.get_attr(metodo)(**{k: v for k, v in kw.items() if k not in DE_LA_COLA})

		for donde, que in (
			("erpnext_dte_sv.carga.frappe.enqueue", ahora),
			("erpnext_dte_sv.carga.is_job_enqueued", lambda _: False),
		):
			parche = patch(donde, que)
			parche.start()
			self.parches.append(parche)

	def tearDown(self):
		for parche in self.parches:
			parche.stop()
		super().tearDown()

	def fila(self, numero="F-1", precio=100, **kw):
		return {
			"Recuperada": "R",
			"supplier": self.clavo.name,
			"company": EMPRESA,
			"currency": "USD",
			"conversion_rate": 1,
			"credit_to": "Creditors - _TC",
			"set_posting_time": 1,
			"posting_date": "2026-12-30",
			"due_date": "2027-01-30",
			"bill_no": numero,
			"disable_rounded_total": 1,
			"items.item_code": "Asesoría sin tipo",
			"items.qty": 1,
			"items.rate": precio,
			"items.expense_account": "_Test Account Cost for Goods Sold - _TC",
			"items.cost_center": "_Test Cost Center - _TC",
			**kw,
		}

	def subir(self, *filas, hoja="Compras"):
		"""(la carga, los documentos que creó)."""
		nombre = carga.crear("compras.xlsx", excel(hoja, *filas))
		return nombre, frappe.get_all(
			reglas.HOJAS[hoja], {"dte_carga": nombre}, pluck="name", order_by="name"
		)

	def resultados(self, nombre):
		return [d["resultado"] for d in carga.estado(nombre)["documentos"]]


class TestLaMarca(PruebaCarga):
	def test_cada_documento_dice_de_que_carga_es_y_entra_como_borrador(self):
		nombre, compras = self.subir(self.fila("F-1"), self.fila("F-2"))
		self.assertEqual(len(compras), 2)
		self.assertEqual({frappe.db.get_value(COMPRA, c, "docstatus") for c in compras}, {0})
		self.assertEqual(
			frappe.db.get_value(IMPORTACION, nombre, ["dte_carga", "submit_after_import"]), (1, 0)
		)

	def test_nadie_pone_ni_quita_la_marca(self):
		nombre, (compra,) = self.subir(self.fila())
		otra = self.compra(self.clavo, ("Asesoría sin tipo", 1, 5), dte_carga=nombre)
		self.assertError("DTE-CARGA-01", otra.insert)
		otra.dte_carga = None
		otra.insert()
		otra.dte_carga = nombre
		self.assertError("DTE-CARGA-01", otra.save)
		suya = frappe.get_doc(COMPRA, compra)
		suya.dte_carga = None
		suya.save()
		self.assertEqual(suya.dte_carga, nombre)
		importacion = {
			"doctype": IMPORTACION,
			"reference_doctype": COMPRA,
			"import_type": "Insert New Records",
		}
		self.assertError("DTE-CARGA-01", frappe.get_doc({**importacion, "dte_carga": 1}).insert)
		self.assertError("DTE-CARGA-03", frappe.delete_doc, IMPORTACION, nombre)

	def test_una_carga_no_puede_validar_al_importar(self):
		nombre, _ = self.subir(self.fila())
		doc = frappe.get_doc(IMPORTACION, nombre)
		doc.update({"submit_after_import": 1, "reference_doctype": PAGO, "dte_revision": "{}"}).save()
		self.assertEqual((doc.submit_after_import, doc.reference_doctype), (0, COMPRA))

	def test_un_archivo_que_no_es_de_por_atender(self):
		for contenido in (excel("Hoja1", {"supplier": "x"}), b"no es un Excel"):
			self.assertError("DTE-CARGA-04: otro.xlsx", carga.crear, "otro.xlsx", contenido)

	def test_la_ven_quienes_registran_y_solo_las_cargas(self):
		nombre, _ = self.subir(self.fila())
		comun = frappe.get_doc(
			{"doctype": IMPORTACION, "reference_doctype": COMPRA, "import_type": "Insert New Records"}
		).insert()
		for correo in (CONTADOR, CUENTAS):
			with como(correo):
				self.assertEqual(frappe.get_list(IMPORTACION, pluck="name"), [nombre])
				self.assertTrue(frappe.get_doc(IMPORTACION, nombre).has_permission("read"))
				self.assertFalse(frappe.get_doc(IMPORTACION, comun.name).has_permission("read"))
				self.assertFalse(frappe.has_permission(IMPORTACION, "create"))


class TestRevisarYValidar(PruebaCarga):
	def test_revisar_prueba_todo_y_no_deja_nada(self):
		nombre, compras = self.subir(self.fila("F-1"), self.fila(CODIGO))
		antes = frappe.db.count("GL Entry")
		self.assertEqual(self.resultados(nombre), ["Por revisar"] * 2)
		carga.revisar(nombre)
		mala, buena = sorted(self.resultados(nombre))
		self.assertEqual(buena, SIN_COMPARAR)
		self.assertEqual(
			mala,
			f"DTE-CARGA-11: El DTE {CODIGO} no está en «Documentos recibidos». Sube primero su archivo JSON.",
		)
		self.assertEqual({frappe.db.get_value(COMPRA, c, "docstatus") for c in compras}, {0})
		self.assertEqual(frappe.db.count("GL Entry"), antes)

	def test_se_valida_solo_desde_la_carga_lo_que_se_reviso(self):
		nombre, (una, otra) = self.subir(self.fila("F-1"), self.fila("F-2"))
		self.assertError("DTE-CARGA-02", frappe.get_doc(COMPRA, una).submit)
		with como(CONTADOR):
			self.assertError("DTE-CARGA-08", carga.validar_carga, nombre)
		carga.revisar(nombre)
		frappe.get_doc(COMPRA, otra).update({"remarks": "Corregida"}).save()
		frappe.db.commit()
		with como(CONTADOR):
			self.assertFalse(carga.estado(nombre)["validar"])
			self.assertError("DTE-CARGA-08", carga.validar_carga, nombre)
		with como(CUENTAS):
			carga.revisar(nombre)
			self.assertRaises(frappe.PermissionError, carga.validar_carga, nombre)
		with como(CONTADOR):
			self.assertTrue(carga.estado(nombre)["validar"])
			carga.validar_carga(nombre)
		self.assertEqual(self.resultados(nombre), ["Validado"] * 2)

	def test_si_una_falla_al_validar_las_demas_quedan_en_firme(self):
		nombre, (una, _) = self.subir(self.fila("F-1"), self.fila("F-2"))
		carga.revisar(nombre)
		validar = carga.antes_de_validar

		def falla(doc, method=None):
			if doc.name == una:
				frappe.throw("Ya no se puede")
			validar(doc)

		with como(CONTADOR), patch("erpnext_dte_sv.carga.antes_de_validar", falla):
			carga.validar_carga(nombre)
		self.assertEqual(self.resultados(nombre), ["Ya no se puede", "Validado"])
		self.assertFalse(carga.estado(nombre)["validar"])

	def test_no_emite_otra_constancia_de_renta(self):
		con_renta = {"items.item_code": "Licencia", "supplier": self.proveedor().name}
		nombre, _ = self.subir(self.fila(**con_renta))
		carga.revisar(nombre)
		self.assertTrue(self.resultados(nombre)[0].startswith("DTE-CARGA-07"), self.resultados(nombre))
		numero = "RENTA-2026-00012"
		nombre, (compra,) = self.subir(self.fila("F-2", dte_constancia_entregada=numero, **con_renta))
		carga.revisar(nombre)
		carga.validar_carga(nombre)
		suyas = frappe.get_all(CONSTANCIA, {"documento": compra}, ["name", "estado"])
		self.assertEqual(suyas, [{"name": numero, "estado": ENTREGADA}])
		nota = make_debit_note(compra)
		nota.items[0].update({"qty": -1, "rate": 40})
		nota.bill_no = "NC-1"
		nota.insert()
		nota.flags.dte_de_la_carga = True
		nota.db_set("dte_carga", nombre)
		self.assertError("DTE-CARGA-21", nota.submit)

	def test_el_anticipo_con_renta_tambien_lleva_su_constancia(self):
		pago = self.pago(self.proveedor(), 100, dte_tipo_renta="Servicios").insert()
		pago.flags.dte_de_la_carga = pago.flags.ignore_links = True
		pago.db_set("dte_carga", "Carga")
		self.assertError("DTE-CARGA-07", pago.submit)


class TestComprasNuevas(PruebaCarga):
	"""Las filas sin R: compras que nadie había registrado antes del daño."""

	def setUp(self):
		super().setUp()
		self.hoy = bitacora.ahora_sv().date()
		self.addCleanup(frappe.db.set_value, "Company", EMPRESA, "accounts_frozen_till_date", None)

	def nueva(self, numero, **kw):
		return self.fila(numero, Recuperada=None, due_date=None, **kw)

	def creadas(self, nombre):
		numeros = frappe.get_all(
			"Data Import Log", {"data_import": nombre, "success": 1}, pluck="docname", order_by="log_index"
		)
		return [frappe.get_doc(COMPRA, n) for n in numeros]

	def test_quedan_fuera_de_la_carga_con_la_fecha_de_hoy_o_la_que_se_escribio(self):
		with patch.object(carga, "dia_del_dano", lambda _: getdate("2026-12-30")):
			nombre, (con_r,) = self.subir(
				self.fila("F-1", bill_date="2026-12-30"),
				self.nueva("F-2", bill_date="2026-12-30"),
				self.nueva("F-3", bill_date="2026-12-31", posting_date="2027-01-01"),
			)
			estado = carga.estado(nombre)
		_, hoy, escrita = self.creadas(nombre)
		self.assertEqual(str(frappe.db.get_value(COMPRA, con_r, "posting_date")), "2026-12-30")
		self.assertEqual([c.dte_carga or None for c in (hoy, escrita)], [None, None])
		self.assertEqual([c.posting_date for c in (hoy, escrita)], [self.hoy, getdate("2027-01-01")])
		self.assertEqual(
			estado["sin_r"],
			{
				"texto": "2 compras quedaron sin R, fuera de la carga; 1 es del día del daño o de antes.",
				"compras": unittest.mock.ANY,
			},
		)
		self.assertEqual(set(estado["sin_r"]["compras"]), {hoy.name, escrita.name})
		self.assertEqual([d["nombre"] for d in estado["documentos"]], [con_r])
		hoy.submit()  # se valida como cualquier otra, sin la carga
		self.assertIn("1 compra quedó", carga.estado(nombre)["sin_r"]["texto"])

	def test_tampoco_entra_dos_veces(self):
		nombre, _ = self.subir(self.nueva("F-1"))
		(compra,) = self.creadas(nombre)
		repetida, _ = self.subir(self.nueva("F-1"))
		self.assertEqual(self.creadas(repetida), [])
		a_mano = self.compra(self.clavo, ("Asesoría sin tipo", 1, 5), bill_no="F-1").insert()
		self.assertError(f"DTE-CARGA-05: La factura F-1 de El Clavo ya está en {a_mano.name}", compra.submit)

	def test_la_que_tiene_un_dte_de_la_empresa_lleva_la_r(self):
		compra = self.compra(self.clavo, ("Asesoría sin tipo", 1, 5), dte_recuperado="X")
		with patch.object(carga, "_que_lo_crea", lambda _: "Carga"):
			self.assertError("DTE-CARGA-13", carga.antes_de_guardar, compra)

	def test_una_compra_nueva_no_trae_constancia(self):
		nombre, _ = self.subir(self.nueva("F-1", dte_constancia_entregada="RENTA-2027-00012"))
		self.assertEqual(self.creadas(nombre), [])

	def test_en_un_mes_cerrado_solo_entra_la_recuperada(self):
		nombre, _ = self.subir(self.fila("F-1"), self.nueva("F-2"))
		_, nueva = self.creadas(nombre)
		nueva.update({"posting_date": "2026-12-30", "due_date": None}).save()
		frappe.db.set_value(
			"Company",
			EMPRESA,
			{
				"accounts_frozen_till_date": "2026-12-31",
				"role_allowed_for_frozen_entries": "Accounts User",
			},
		)
		(mes,) = carga.estado(nombre)["meses"]
		self.assertTrue(mes["cerrado"])
		with como(CONTADOR):  # con el rol autorizado
			self.assertError("DTE-CIERRE-02: Diciembre de 2026", nueva.submit)
			carga.revisar(nombre)
		self.assertEqual(self.resultados(nombre), [SIN_COMPARAR])

	def test_una_fecha_futura_se_rechaza_siempre(self):
		manana = add_days(self.hoy, 1)
		nombre, _ = self.subir(self.fila("F-1", posting_date=str(manana), due_date=str(add_days(manana, 30))))
		carga.revisar(nombre)
		self.assertIn("DTE-FECHA-03", self.resultados(nombre)[0])

	def test_avisa_si_la_fecha_contable_es_anterior_a_la_del_proveedor(self):
		nombre, _ = self.subir(self.fila("F-1", bill_date="2026-12-31"))
		carga.revisar(nombre)
		self.assertIn("es anterior a la del documento", self.resultados(nombre)[0])


class TestRepetidos(PruebaCarga):
	def test_la_misma_compra_no_entra_dos_veces(self):
		_, (compra,) = self.subir(self.fila())
		nombre, compras = self.subir(self.fila(), self.fila("F-2"))
		self.assertEqual(len(compras), 1)
		mensajes = frappe.db.get_value("Data Import Log", {"data_import": nombre, "success": 0}, "messages")
		mensajes = [m["message"] for m in json.loads(mensajes)]
		self.assertIn(f"DTE-CARGA-05: La factura F-1 de El Clavo ya está en {compra}.", mensajes)

	def test_dos_compras_sin_numero_se_aceptan_y_si_son_iguales_avisa(self):
		nombre, creadas = self.subir(
			self.fila("S/N", 100), self.fila("S/N", 50), self.fila("s/n", 50), self.fila("S/N", 50)
		)
		self.assertEqual(len(creadas), 4)
		carga.revisar(nombre)
		con_aviso = [r.startswith("Sin número") for r in self.resultados(nombre)]
		self.assertEqual(con_aviso.count(False), 1, self.resultados(nombre))

	def pago(self, **kw):
		return {
			"payment_type": "Pay",
			"company": EMPRESA,
			"posting_date": "2026-12-30",
			"party_type": "Supplier",
			"party": self.clavo.name,
			"paid_from": "Cash - _TC",
			"paid_to": "Creditors - _TC",
			"paid_amount": 20,
			"received_amount": 20,
			"source_exchange_rate": 1,
			"target_exchange_rate": 1,
			"reference_date": "2026-12-30",
			"dte_tipo_renta": "Ninguno: es un bien",
			**kw,
		}

	def test_un_pago_igual_se_rechaza_y_sin_referencia_solo_avisa(self):
		_, pagos = self.subir(self.pago(reference_no="TR-1"), self.pago(reference_no="TR-1"), hoja="Pagos")
		self.assertEqual(len(pagos), 1)
		nombre, pagos = self.subir(
			self.pago(), self.pago(), self.pago(paid_amount=30, received_amount=30), hoja="Pagos"
		)
		self.assertEqual(len(pagos), 3)
		carga.revisar(nombre)
		resultados = self.resultados(nombre)
		self.assertEqual(sum(r.startswith("Sin referencia") for r in resultados), 2)
		self.assertEqual(resultados.count(SIN_COMPARAR), 1)
		with como(CONTADOR):
			carga.validar_carga(nombre)
		self.assertEqual(self.resultados(nombre), ["Validado"] * 3)


class TestComprasDeUnDTE(PruebaCarga):
	"""Del JSON del proveedor al Excel, y de ahí a la compra validada."""

	IVA = "_Test Account VAT - _TC"

	def setUp(self):
		super().setUp()
		plantilla = {
			"doctype": "Purchase Taxes and Charges Template",
			"title": "IVA 13 %",
			"company": EMPRESA,
			"is_default": 1,
			"taxes": [
				{
					"category": "Total",
					"add_deduct_tax": "Add",
					"charge_type": "On Net Total",
					"account_head": self.IVA,
					"rate": 13,
					"description": "IVA",
				}
			],
		}
		frappe.get_doc(plantilla).insert()
		frappe.db.set_single_value("Buying Settings", "allow_multiple_items", 1)
		exenta = {"doctype": "Item Tax Template", "title": "Exento", "company": EMPRESA}
		self.exenta = (
			frappe.get_doc({**exenta, "taxes": [{"tax_type": self.IVA, "tax_rate": 0}]}).insert().name
		)

	def recibir(self, ident=None, **kw):
		credito = {
			"cuerpoDocumento": [
				{"codigo": "P-1", "descripcion": "=Tornillos", "cantidad": 2, "ventaGravada": 100},
				{"codigo": "P-2", "descripcion": "Libro", "cantidad": 1, "ventaExenta": 20},
			],
			"resumen": {
				"totalGravada": 100,
				"totalExenta": 20,
				"tributos": [{"codigo": "20", "descripcion": "IVA", "valor": 13}],
				"totalPagar": 133,
			},
		}
		ident = {"fecEmi": "2026-12-30", **(ident or {})}
		r = recibidos.recibir(EMPRESA, "a.json", con_firma(dte(ident, **{**credito, **kw})))
		self.assertEqual(r["situacion"], "guardado", r)

	def descargar(self, hoja="Compras"):
		"""Las filas del Excel, como {columna: valor}."""
		columnas, *filas = load_workbook(io.BytesIO(carga_excel.armar(EMPRESA, hoja))).active.iter_rows(
			values_only=True
		)
		return [dict(zip(columnas, f, strict=True)) for f in filas]

	def completar(self, filas, **kw):
		"""Lo que escribe la persona: el artículo de cada línea y, en este sitio, lo que ERPNext no trae configurado."""
		fijos = {
			"items.item_code": "Asesoría sin tipo",
			"items.expense_account": "_Test Account Cost for Goods Sold - _TC",
		}
		filas = [f | fijos | {"items.cost_center": "_Test Cost Center - _TC"} for f in filas]
		filas[0] |= {
			"currency": "USD",
			"conversion_rate": 1,
			"credit_to": "Creditors - _TC",
			"update_stock": 0,
			"Recuperada": "R",
			**kw,
		}
		return filas

	def test_la_compra_sale_llena_del_json_y_se_valida(self):
		self.recibir()
		filas = self.descargar()
		self.assertEqual([f["items.description"] for f in filas], ["=Tornillos", "Libro"])
		self.assertEqual([f["items.item_code"] for f in filas], [None, None])
		self.assertEqual((filas[0]["supplier"], filas[0]["bill_no"]), (self.clavo.name, CODIGO))
		self.assertEqual(filas[1]["items.item_tax_template"], self.exenta)
		nombre, (compra,) = self.subir(*self.completar(filas))
		carga.revisar(nombre)
		self.assertEqual(self.resultados(nombre), ["Lista"])
		with como(CONTADOR):
			carga.validar_carga(nombre)
		c = frappe.get_doc(COMPRA, compra)
		self.assertEqual((c.docstatus, c.grand_total, str(c.posting_date)), (1, 133, "2026-12-30"))
		self.assertTrue(c.dte_documento_recibido)
		self.assertEqual(self.descargar(), [])
		(pago,) = self.descargar("Pagos")
		self.assertEqual(
			(pago["references.reference_name"], pago["references.outstanding_amount"]), (compra, 133)
		)
		self.assertEqual(pago["posting_date"], None)

	def test_los_totales_de_cada_mes(self):
		"""Las validadas y los borradores de la carga, no los demás borradores; la nota de crédito resta y el IVA al costo no cuenta."""
		iva = {"category": "Total", "add_deduct_tax": "Add", "charge_type": "On Net Total", "rate": 13}
		iva |= {"account_head": self.IVA, "description": "IVA"}
		frappe.db.set_value("Account", self.IVA, "dte_tributo", "20")

		def compra(monto, dia, categoria="Total", validar=True):
			doc = self.compra(
				self.clavo, ("Asesoría sin tipo", 1, monto), set_posting_time=1, posting_date=dia
			)
			doc.update({"due_date": None, "disable_rounded_total": 1, "taxes": []})
			doc.append("taxes", iva | {"category": categoria})
			doc.insert()
			return doc.submit() if validar else doc

		def diciembre():
			return carga.compras.totales(EMPRESA, getdate("2026-12-01"), getdate("2026-12-31"), nombre)

		self.recibir()
		nombre, _ = self.subir(*self.completar(self.descargar()))
		antes = diciembre()
		compra(200, "2026-12-15")
		compra(300, "2026-12-15", validar=False)
		compra(400, "2027-01-01")
		devuelta = frappe.copy_doc(compra(100, "2026-12-15"))
		devuelta.update({"is_return": 1, "posting_date": "2026-12-16", "set_posting_time": 1})
		devuelta.items[0].qty = -1
		devuelta.insert().reload()
		devuelta.submit()
		ahora = diciembre()
		self.assertEqual(ahora["registradas"] - antes["registradas"], 3)
		self.assertAlmostEqual(ahora["total"] - antes["total"], 226)
		self.assertAlmostEqual(ahora["credito"] - antes["credito"], 26)
		(mes,) = carga.estado(nombre)["meses"]
		self.assertEqual((mes["mes"], mes["de_la_carga"], mes["cerrado"]), ("Diciembre de 2026", 1, False))
		self.assertEqual(mes["credito"], ahora["credito"])

	def test_lo_que_no_es_igual_al_dte(self):
		self.recibir()
		filas = self.completar(self.descargar(), bill_date="2026-12-29", dte_documento_proveedor="Factura")
		filas[0]["items.rate"] = 60
		nombre, _ = self.subir(*filas)
		carga.revisar(nombre)
		(texto,) = self.resultados(nombre)
		for que in (
			"El tipo de documento",
			"La fecha del documento",
			"El total no coincide: la compra dice $155.60 y el DTE $133.00",
		):
			self.assertIn(que, texto)

	def test_una_diferencia_de_iva_con_el_mismo_total_solo_avisa(self):
		self.recibir()
		filas = self.completar(self.descargar())
		filas[0] |= {"items.item_tax_template": self.exenta, "items.rate": 56.5}
		nombre, _ = self.subir(*filas)
		carga.revisar(nombre)
		(texto,) = self.resultados(nombre)
		self.assertIn("El crédito fiscal no coincide: la compra dice $0.00 y el DTE $13.00", texto)
		with como(CONTADOR):
			self.assertTrue(carga.estado(nombre)["validar"])

	def test_una_factura_lleva_el_iva_en_el_precio(self):
		cuerpo = [{"cantidad": 1, "descripcion": "Café", "ventaGravada": 11.3, "ivaItem": 1.3}]
		self.recibir(
			{"tipoDte": "01"},
			cuerpoDocumento=cuerpo,
			resumen={"totalGravada": 11.3, "totalIva": 1.3, "totalPagar": 11.3},
		)
		nombre, (compra,) = self.subir(*self.completar(self.descargar()))
		carga.revisar(nombre)
		self.assertEqual(self.resultados(nombre), ["Lista"])
		self.assertEqual(frappe.db.get_value(COMPRA, compra, "grand_total"), 11.3)

	def test_la_compra_deshecha_deja_libre_el_documento_recibido(self):
		self.recibir()
		for _ in range(2):
			nombre, compras = self.subir(*self.completar(self.descargar()))
			self.assertEqual(len(compras), 1)
			carga.revisar(nombre)
			usuario_con_roles(CONTADOR, "Administrador DTE", "Accounts Manager", "Accounts User")
			with como(CONTADOR):
				carga.validar_carga(nombre)
				deshacer.deshacer(COMPRA, json.dumps(compras), "El artículo era otro", nombre)
			self.assertEqual(frappe.db.get_value(COMPRA, compras[0], "docstatus"), 2, carga.estado(nombre))

	def test_una_nota_de_credito_se_une_a_su_compra(self):
		self.recibir()
		nombre, (compra,) = self.subir(*self.completar(self.descargar()))
		carga.revisar(nombre)
		with como(CONTADOR):
			carga.validar_carga(nombre)
		self.recibir(
			{"tipoDte": "05", "codigoGeneracion": OTRO, "numeroControl": "DTE-05-M001P001-000000000000001"},
			documentoRelacionado=[{"numeroDocumento": CODIGO}],
			cuerpoDocumento=[{"cantidad": 1, "descripcion": "Devuelto", "ventaGravada": 50}],
			resumen={
				"totalGravada": 50,
				"tributos": [{"codigo": "20", "valor": 6.5}],
				"montoTotalOperacion": 56.5,
			},
		)
		self.assertEqual(self.descargar(), [])
		filas = self.descargar("Notas de proveedores")
		self.assertEqual((filas[0]["is_return"], filas[0]["return_against"]), (1, compra))
		nombre, _ = self.subir(*self.completar(filas), hoja="Notas de proveedores")
		carga.revisar(nombre)
		self.assertEqual(self.resultados(nombre), ["Lista"])

	def test_el_proveedor_que_falta(self):
		self.recibir(emisor={"nit": "06140101901099", "nombre": "Nuevo, S.A.", "nrc": "7654321"})
		self.assertIsNone(self.descargar()[0]["supplier"])
		(fila,) = self.descargar("Proveedores")
		self.assertEqual((fila["supplier_name"], fila["tax_id"]), ("Nuevo, S.A.", "06140101901099"))
		nombre = carga.crear(
			"p.xlsx",
			excel(
				"Proveedores", fila | {"supplier_type": "Company", "supplier_group": "_Test Supplier Group"}
			),
		)
		self.assertEqual(self.resultados(nombre), [])
		self.assertEqual(self.descargar()[0]["supplier"], "Nuevo, S.A.")
		self.assertError("No hay nada que cargar en «Proveedores»", carga_excel.armar, EMPRESA, "Proveedores")
