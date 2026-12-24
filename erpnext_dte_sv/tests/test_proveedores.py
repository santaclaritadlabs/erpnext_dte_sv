"""ESP-012: los datos del MH en el proveedor: qué se propone, qué respeta el conector y cuándo se muestra."""

from unittest.mock import patch

import frappe

from erpnext_dte_sv import install, personas
from erpnext_dte_sv.personas import campos_por_tipo, propuestas, tipos_configurados
from erpnext_dte_sv.tests.utils import PruebaDTE, direccion_del_proveedor, proveedor

DOMICILIADO, EXCLUIDO, DOCUMENTO, PARAISO = (
	"dte_domiciliado",
	"dte_sujeto_excluido",
	"dte_tipo_documento_identificacion",
	"dte_paraiso_fiscal",
)


class TestProveedor(PruebaDTE):
	def casillas(self, s):
		return s.get(DOMICILIADO), s.get(EXCLUIDO), s.get(DOCUMENTO)

	def test_lo_que_se_propone_al_crearlo(self):
		vacio, marcado = (proveedor(**{DOMICILIADO: n}).as_json() for n in (0, 1))
		# Sin una empresa que lo use, el tipo de documento no se ve ni se propone.
		self.assertEqual(
			propuestas(marcado)["propuestos"], {DOCUMENTO: None, DOMICILIADO: 1, EXCLUIDO: 1, PARAISO: 0}
		)
		with patch.object(personas, "tipos_configurados", return_value=["14"]):
			self.assertEqual(
				propuestas(vacio)["propuestos"], {DOCUMENTO: None, DOMICILIADO: 1, EXCLUIDO: 0, PARAISO: 0}
			)
			v = propuestas(marcado)
		self.assertEqual(v["propuestos"], {DOCUMENTO: "13", DOMICILIADO: 1, EXCLUIDO: 1, PARAISO: 0})
		self.assertIn("¿Juan Pérez, pintor está domiciliado", v["pregunta"])

	def test_las_casillas_siguen_a_los_datos_mientras_nadie_las_cambie(self):
		s = proveedor(**{EXCLUIDO: 1}).insert()
		self.assertEqual(self.casillas(s), (1, 1, "13"))
		s.dte_nrc = "123456-7"
		s.save()
		self.assertEqual(self.casillas(s), (1, 0, "36"))
		s.dte_nrc = None
		s.save()
		self.assertEqual(self.casillas(s), (1, 1, "13"))
		s.set(EXCLUIDO, 0)
		s.save()
		s.supplier_name = "Juan Pérez"
		s.save()
		self.assertEqual(s.get(EXCLUIDO), 0)  # lo decidió una persona

	def test_una_direccion_en_otro_pais_quita_el_domicilio(self):
		s = proveedor(**{EXCLUIDO: 1}).insert()
		aqui, fuera = direccion_del_proveedor(s, "El Salvador"), direccion_del_proveedor(s, "Guatemala")
		s.reload()
		s.supplier_primary_address = aqui.name
		s.save()
		self.assertEqual(self.casillas(s)[:2], (1, 1))
		s.supplier_primary_address = fuera.name
		s.save()
		self.assertEqual(self.casillas(s)[:2], (0, 0))

	def test_la_direccion_de_la_creacion_rapida(self):
		s = proveedor(address_line1="1 Main St", city="Miami", country="United States", **{EXCLUIDO: 1})
		s.insert()
		s.reload()
		self.assertTrue(s.supplier_primary_address)
		self.assertEqual(self.casillas(s)[:2], (0, 0))

	def test_el_numero_de_otro_pais_no_se_revisa_como_nit(self):
		s = proveedor(supplier_type="Company", address_line1="Calle 10", city="Medellín", country="Colombia")
		s.insert()
		otro = proveedor(supplier_name="Otro", supplier_type="Company").insert()
		self.assertEqual(otro.get(DOCUMENTO), "36")
		direccion_del_proveedor(otro, "Colombia")
		c = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": "Otro",
				"customer_type": "Company",
				"address_line1": "Calle 10",
				"city": "Medellín",
				"country": "Colombia",
			}
		).insert()
		for doc in (s, otro, c):
			doc.reload()
			self.assertFalse(doc.get(DOCUMENTO), doc.doctype)
			doc.tax_id = "900.123.456-7"
			doc.save()

	def test_sin_domicilio_no_hay_sujeto_excluido(self):
		s = proveedor(**{DOMICILIADO: 0, EXCLUIDO: 1, DOCUMENTO: "03"}).insert()
		self.assertEqual(self.casillas(s), (0, 0, "03"))
		# Al que vive aquí con pasaporte se le marca el domicilio, y desde ahí puede ser excluido.
		s.update({DOMICILIADO: 1, EXCLUIDO: 1})
		s.save()
		self.assertEqual(self.casillas(s), (1, 1, "03"))

	def test_formatos_y_tipo_de_persona(self):
		self.assertError("El DUI lleva 9 números", proveedor(**{DOCUMENTO: "13", "tax_id": "1"}).insert)
		self.assertError("El NRC lleva solo números", proveedor(dte_nrc="ABC").insert)
		self.assertError(
			"El tipo de proveedor debe ser Persona natural o Persona jurídica.",
			proveedor(supplier_type="Partnership").insert,
		)

	def test_al_instalar(self):
		s, aqui = proveedor().insert(), proveedor(supplier_name="Ana").insert()
		direccion_del_proveedor(s, "Guatemala")
		frappe.db.set_value("Supplier", s.name, "supplier_type", "Partnership")
		install.tipos_de_persona()
		install.domicilio_de_los_proveedores()
		self.assertEqual(
			frappe.db.get_value("Supplier", s.name, ["supplier_type", DOMICILIADO]), ("Company", 0)
		)
		self.assertEqual(frappe.db.get_value("Supplier", aqui.name, DOMICILIADO), 1)
		self.assertEqual(frappe.get_meta("Supplier").get_options("supplier_type"), "Company\nIndividual")

	def test_sin_una_empresa_que_compre_con_dte_no_se_muestra_nada(self):
		self.assertEqual(tipos_configurados("Supplier"), [])
		self.assertEqual(
			campos_por_tipo(), {DOMICILIADO: False, EXCLUIDO: False, "dte_gran_contribuyente": False}
		)

	def test_guardar_la_direccion_quita_el_domicilio(self):
		s = proveedor(**{EXCLUIDO: 1}).insert()
		direccion_ = direccion_del_proveedor(s, "Guatemala")
		s.reload()
		self.assertEqual(self.casillas(s)[:2], (0, 0))
		direccion_.country = "El Salvador"
		direccion_.save()
		s.reload()
		self.assertEqual(self.casillas(s)[:2], (1, 0))

	def test_numero_extranjero_sin_una_empresa_que_use_el_tipo_de_documento(self):
		"""El campo del tipo de documento no se ve: su formato no detiene a un proveedor nuevo."""
		s = proveedor(supplier_name="Acme Inc.", supplier_type="Company", tax_id="ACM010101AB1").insert()
		self.assertFalse(s.get(DOCUMENTO))
		s.supplier_name = "Acme LLC"
		s.save()
		self.assertFalse(s.get(DOCUMENTO))
