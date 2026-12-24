"""ESP-016: activar el cálculo de la renta, sus categorías en ERPNext, los convenios y las casillas del proveedor."""

import frappe
from frappe.utils import add_days, getdate, today

from erpnext_dte_sv import bitacora, impresion, personas, renta_configuracion
from erpnext_dte_sv.reglas import renta
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	EMPRESA_2,
	PruebaRenta,
	administrador_dte,
	cuenta_de_pasivo,
	direccion_del_proveedor,
	emisor,
	proveedor,
)

SERVICIOS = "Renta: Servicios"
CONVENIO = "Convenio de doble tributacion"
PARAISO, MOTIVO, GRUPO = "dte_paraiso_fiscal", "dte_motivo_paraiso", "dte_grupo_renta"


class TestCategorias(PruebaRenta):
	def tasas(self, nombre):
		return {
			f.tax_withholding_group: f.tax_withholding_rate
			for f in frappe.get_doc("Tax Withholding Category", nombre).rates
		}

	def test_al_activar_se_crean_las_categorias(self):
		self.assertEqual(
			self.tasas(SERVICIOS),
			{
				"Persona natural del país": 10,
				"Empresa del país": 0,
				"No domiciliado": 20,
				"Paraíso fiscal": 25,
				"Convenio con España": 10,
			},
		)
		self.assertEqual(self.tasas("Renta: Servicios prestados desde el exterior")["Convenio con España"], 0)
		self.assertEqual(self.tasas(f"Renta: {renta.PELICULAS}")["Convenio con España"], 5)
		doc = frappe.get_doc("Tax Withholding Category", SERVICIOS)
		self.assertEqual([(a.company, a.account) for a in doc.accounts], [(EMPRESA, self.cuenta)])

	def test_una_categoria_alterada_vuelve_a_la_ley(self):
		doc = frappe.get_doc("Tax Withholding Category", SERVICIOS)
		doc.rates = doc.rates[:1]
		doc.rates[0].update({"tax_withholding_rate": 1, "single_threshold": 100, "cumulative_threshold": 200})
		doc.update({"disable_cumulative_threshold": 1, "disable_transaction_threshold": 1})
		doc.save()
		doc.reload()
		self.assertEqual(self.tasas(SERVICIOS)["Persona natural del país"], 10)
		self.assertEqual(len(doc.rates), 5)
		self.assertFalse(doc.disable_cumulative_threshold or doc.disable_transaction_threshold)
		self.assertFalse(any(f.single_threshold or f.cumulative_threshold for f in doc.rates))

	def test_una_categoria_ajena_no_se_toca(self):
		otra = frappe.get_doc(
			{
				"doctype": "Tax Withholding Category",
				"name": "La de otra empresa",
				"tax_deduction_basis": "Gross Total",
				"rates": [{"tax_withholding_rate": 3, "from_date": "2027-01-01", "to_date": "2027-12-31"}],
				"accounts": [{"company": EMPRESA, "account": self.cuenta}],
			}
		).insert()
		self.assertEqual((otra.tax_deduction_basis, otra.rates[0].tax_withholding_rate), ("Gross Total", 3))

	def test_la_segunda_empresa_suma_su_cuenta(self):
		cuenta = cuenta_de_pasivo(EMPRESA_2)
		emisor(EMPRESA_2, calcular_renta=1, cuenta_renta_retenida=cuenta)
		doc = frappe.get_doc("Tax Withholding Category", SERVICIOS)
		self.assertEqual(
			{a.company: a.account for a in doc.accounts}, {EMPRESA: self.cuenta, EMPRESA_2: cuenta}
		)

	def test_sin_cuenta_no_se_activa(self):
		self.emisor.cuenta_renta_retenida = None
		self.assertError(
			f"DTE-RENTA-05: Falta «Cuenta de renta retenida por pagar» en el Emisor DTE de {EMPRESA}",
			self.emisor.save,
		)

	def test_formato_del_mh(self):
		filas = dict(dict(impresion.valores(EMPRESA))["Retención de renta"])
		self.assertIn("Persona natural del país 10 % (art. 156)", filas["Servicios"])
		self.assertIn("Empresa del país 0 %; ", filas["Servicios"])
		self.assertIn(
			"Servicios 10 % (art. 13 y protocolo IX)", filas["Convenio con España, desde el 01/01/2010"]
		)
		self.assertIn("Delaware", filas["Países que esa lista nombra solo en parte"])


class TestConvenio(PruebaRenta):
	def migrar(self):
		"""Lo que hace la instalación con la renta. install.after_migrate completo hace commit al anotar la versión."""
		renta_configuracion.cargar_convenios()
		renta_configuracion.preparar()

	def test_lo_que_edita_el_tecnico_se_queda_y_va_a_la_bitacora(self):
		convenio = frappe.get_doc(CONVENIO, "Spain")
		self.assertEqual((convenio.nombre, convenio.grupo), ("España", "Convenio con España"))
		fila = next(f for f in convenio.tasas if f.tipo_de_renta == renta.SERVICIOS)
		fila.tasa = 8
		convenio.save()
		bitacora.escribir()
		self.assertTrue(
			frappe.db.exists(
				"Bitacora DTE", {"cadena": "Sitio", "detalle": ["like", f'%"tasas"%{CONVENIO}%']}
			)
		)
		self.migrar()
		tasas = {
			f.tax_withholding_group: f.tax_withholding_rate
			for f in frappe.get_doc("Tax Withholding Category", SERVICIOS).rates
		}
		self.assertEqual(tasas["Convenio con España"], 8)

	def test_borrado_no_vuelve_al_actualizar(self):
		frappe.delete_doc(CONVENIO, "Spain")
		self.migrar()
		self.assertFalse(frappe.db.exists(CONVENIO, "Spain"))
		grupos = {
			f.tax_withholding_group for f in frappe.get_doc("Tax Withholding Category", SERVICIOS).rates
		}
		self.assertEqual(grupos, set(renta.GRUPOS))

	def test_uno_nuevo_registrado_en_pantalla(self):
		def convenio(pais):
			return frappe.get_doc(
				{
					"doctype": CONVENIO,
					"pais": pais,
					"desde": "2027-01-01",
					"hasta": "2027-12-31",
					"tasas": [{"tipo_de_renta": renta.SERVICIOS, "tasa": 15, "articulo": "art. 14"}],
				}
			)

		nuevo = convenio("Mexico").insert()
		categoria = frappe.get_doc("Tax Withholding Category", SERVICIOS)
		self.assertIn(
			(nuevo.grupo, 15), [(f.tax_withholding_group, f.tax_withholding_rate) for f in categoria.rates]
		)
		vigente = renta_configuracion.convenio_vigente
		self.assertEqual(vigente("Mexico", "2027-12-31").name, "Mexico")
		self.assertIsNone(vigente("Mexico", "2028-01-01"))
		self.assertIsNone(vigente("Mexico", "2026-12-31"))
		self.assertError("no se registran aquí", convenio("Honduras").insert)


class TestProveedorDelExterior(PruebaRenta):
	def del_exterior(self, pais="United States", **kw):
		s = proveedor(supplier_name=f"Acme Inc. {pais}", supplier_type="Company").insert()
		direccion = direccion_del_proveedor(s, pais, **kw)
		s.reload()
		return s, direccion

	def casillas(self, s):
		return s.get(PARAISO), s.get(MOTIVO), s.get(GRUPO)

	def avisos(self):
		avisos = [m["message"] for m in frappe.get_message_log()]
		frappe.clear_messages()
		return avisos

	def test_grupos_de_los_domiciliados(self):
		self.assertEqual(proveedor().insert().get(GRUPO), "Persona natural del país")
		frappe.clear_messages()
		empresa = proveedor(supplier_name="Códice Digital", supplier_type="Company").insert()
		self.assertEqual(empresa.get(GRUPO), "Empresa del país")
		self.assertEqual(sum("DTE-RENTA-17" in a for a in self.avisos()), 1)
		empresa.save()
		self.assertEqual(self.avisos(), [])

	def test_la_direccion_propone_la_casilla(self):
		s, direccion = self.del_exterior(state="DE")
		self.assertEqual(self.casillas(s), (1, None, "Paraíso fiscal"))
		self.assertEqual(s.dte_razon_paraiso, "Delaware está en la lista del MH para 2027")
		frappe.clear_messages()
		direccion.state = "California"
		direccion.save()
		s.reload()
		self.assertEqual(self.casillas(s), (0, None, "No domiciliado"))
		self.assertEqual(sum("DTE-RENTA-16" in a for a in self.avisos()), 1)
		direccion.country = "Belize"
		direccion.save()
		s.reload()
		self.assertEqual(self.casillas(s), (1, None, "Paraíso fiscal"))

	def test_la_creacion_rapida(self):
		s = proveedor(
			supplier_name="Rápida LLC",
			address_line1="1 Main St",
			city="Dover",
			country="United States",
			state="DE",
		).insert()
		self.assertEqual(self.casillas(s), (1, None, "Paraíso fiscal"))
		s.save()
		self.assertEqual(self.casillas(frappe.get_doc("Supplier", s.name)), (1, None, "Paraíso fiscal"))

	def test_una_persona_la_cambia_con_motivo(self):
		s, direccion = self.del_exterior(state="California")
		s.set(PARAISO, 1)
		self.assertError("Escriba por qué cambia «Es de un paraíso fiscal»", s.save)
		s.reload()
		s.set(PARAISO, 1)
		s.set(MOTIVO, "Constituida en Delaware")
		s.save()
		self.assertEqual(self.casillas(s), (1, "Constituida en Delaware", "Paraíso fiscal"))
		frappe.clear_messages()
		direccion.state = "Oregon"
		direccion.save()
		s.reload()
		self.assertEqual(self.casillas(s), (1, "Constituida en Delaware", "Paraíso fiscal"))
		self.assertEqual(sum("la casilla sigue como la dejó una persona" in a for a in self.avisos()), 1)
		s.set(PARAISO, 0)
		s.save()
		self.assertEqual(self.casillas(s), (0, None, "No domiciliado"))

	def test_donde_no_cambia_la_tasa_no_se_ofrece(self):
		for pais in ("Costa Rica", "Spain"):
			s, _ = self.del_exterior(pais)
			s.set(PARAISO, 1)
			s.save()
			self.assertEqual(self.casillas(s), (0, None, "No domiciliado"))
		self.assertTrue(
			personas.propuestas(self.del_exterior("Panama")[0].as_json())["renta"]["ofrece_paraiso"]
		)

	def test_el_convenio_pide_su_certificado(self):
		s, _ = self.del_exterior("Spain")
		self.assertEqual(personas.propuestas(s.as_json())["renta"]["convenio"], "España")
		s.dte_aplica_convenio = 1
		self.assertError("adjunte el certificado de residencia fiscal", s.save)
		s.reload()
		s.dte_aplica_convenio = 1
		s.dte_certificado_residencia = "/private/files/certificado.pdf"
		s.dte_certificado_emision = "2027-03-14"
		s.save()
		self.assertEqual(getdate(s.dte_certificado_hasta), getdate("2028-03-14"))
		otro, _ = self.del_exterior("Costa Rica")
		otro.dte_aplica_convenio = 1
		otro.save()
		self.assertEqual(otro.dte_aplica_convenio, 0)

	def test_aviso_del_certificado_que_vence(self):
		admin = administrador_dte()
		s, _ = self.del_exterior("Spain")
		s.update(
			{
				"dte_aplica_convenio": 1,
				"dte_certificado_residencia": "/private/files/certificado.pdf",
				"dte_certificado_emision": add_days(today(), -300),
				"dte_certificado_hasta": add_days(today(), 31),
			}
		)
		s.save()

		def avisos():
			renta_configuracion.revisar_certificados()
			return frappe.db.count("Notification Log", {"document_name": s.name, "for_user": admin})

		self.assertEqual(avisos(), 0)
		s.db_set("dte_certificado_hasta", add_days(today(), 30))
		self.assertEqual((avisos(), avisos()), (1, 1))
		s.db_set("dte_certificado_hasta", add_days(today(), -1))
		self.assertEqual((avisos(), avisos()), (2, 2))

	def test_la_lista_de_otro_ano(self):
		admin = administrador_dte()
		s, _ = self.del_exterior(state="DE")
		s.db_set("dte_paraiso_propuesto", 0)  # como si la lista anterior no lo nombrara
		frappe.db.set_default(renta_configuracion.LISTA_REVISADA, "2026")
		for _vez in range(2):
			renta_configuracion.revisar_lista_nueva()
			avisos = frappe.get_all(
				"Notification Log",
				{"subject": renta.ASUNTO_LISTA_NUEVA, "for_user": admin},
				pluck="email_content",
			)
			self.assertEqual(len(avisos), 1)
		self.assertIn("Acme Inc. United States", avisos[0])

	def test_los_que_ya_existian_al_activar(self):
		s, _ = self.del_exterior(state="DE")
		s.db_set({PARAISO: 0, "dte_paraiso_propuesto": 0, GRUPO: None})
		renta_configuracion.actualizar_proveedores()
		s.reload()
		self.assertEqual(self.casillas(s), (1, None, "Paraíso fiscal"))

	def test_lo_que_muestran_los_formularios(self):
		self.assertTrue(personas.campos_por_tipo()["dte_domiciliado"])
		self.assertTrue(personas.se_calcula_la_renta())
		self.emisor.calcular_renta = 0
		self.emisor.save()
		self.assertFalse(personas.campos_por_tipo()["dte_domiciliado"])
		self.assertFalse(personas.se_calcula_la_renta())
		self.assertNotIn("renta", personas.propuestas(self.del_exterior()[0].as_json()))
