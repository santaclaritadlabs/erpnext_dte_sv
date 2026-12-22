"""ESP-012: los datos del MH en el proveedor: qué se propone, qué respeta el conector y cuándo se muestra."""

from unittest.mock import patch

import frappe

from erpnext_dte_sv import install, personas
from erpnext_dte_sv.personas import campos_por_tipo, propuestas, tipos_configurados
from erpnext_dte_sv.tests.utils import PruebaDTE

DOMICILIADO, EXCLUIDO, DOCUMENTO = (
	"dte_domiciliado",
	"dte_sujeto_excluido",
	"dte_tipo_documento_identificacion",
)


class TestProveedor(PruebaDTE):
	def proveedor(self, **kw):
		return frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": "Juan Pérez, pintor",
				"supplier_type": "Individual",
				"supplier_group": "_Test Supplier Group",
				**kw,
			}
		)

	def direccion(self, proveedor, pais):
		return frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": f"{proveedor.name} {pais}",
				"address_type": "Billing",
				"address_line1": "Calle 1",
				"city": "San Miguel",
				"country": pais,
				"links": [{"link_doctype": "Supplier", "link_name": proveedor.name}],
			}
		).insert()

	def casillas(self, s):
		return s.get(DOMICILIADO), s.get(EXCLUIDO), s.get(DOCUMENTO)

	def test_lo_que_se_propone_al_crearlo(self):
		vacio, marcado = (self.proveedor(**{DOMICILIADO: n}).as_json() for n in (0, 1))
		# Sin una empresa que lo use, el tipo de documento no se ve ni se propone.
		self.assertEqual(propuestas(marcado)["propuestos"], {DOCUMENTO: None, DOMICILIADO: 1, EXCLUIDO: 1})
		with patch.object(personas, "tipos_configurados", return_value=["14"]):
			self.assertEqual(propuestas(vacio)["propuestos"], {DOCUMENTO: None, DOMICILIADO: 1, EXCLUIDO: 0})
			v = propuestas(marcado)
		self.assertEqual(v["propuestos"], {DOCUMENTO: "13", DOMICILIADO: 1, EXCLUIDO: 1})
		self.assertIn("¿Juan Pérez, pintor está domiciliado", v["pregunta"])

	def test_las_casillas_siguen_a_los_datos_mientras_nadie_las_cambie(self):
		s = self.proveedor(**{EXCLUIDO: 1}).insert()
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
		s = self.proveedor(**{EXCLUIDO: 1}).insert()
		aqui, fuera = self.direccion(s, "El Salvador"), self.direccion(s, "Guatemala")
		s.reload()
		s.supplier_primary_address = aqui.name
		s.save()
		self.assertEqual(self.casillas(s)[:2], (1, 1))
		s.supplier_primary_address = fuera.name
		s.save()
		self.assertEqual(self.casillas(s)[:2], (0, 0))

	def test_la_direccion_de_la_creacion_rapida(self):
		s = self.proveedor(address_line1="1 Main St", city="Miami", country="United States", **{EXCLUIDO: 1})
		s.insert()
		s.reload()
		self.assertTrue(s.supplier_primary_address)
		self.assertEqual(self.casillas(s)[:2], (0, 0))

	def test_sin_domicilio_no_hay_sujeto_excluido(self):
		s = self.proveedor(**{DOMICILIADO: 0, EXCLUIDO: 1, DOCUMENTO: "03"}).insert()
		self.assertEqual(self.casillas(s), (0, 0, "03"))
		# Al que vive aquí con pasaporte se le marca el domicilio, y desde ahí puede ser excluido.
		s.update({DOMICILIADO: 1, EXCLUIDO: 1})
		s.save()
		self.assertEqual(self.casillas(s), (1, 1, "03"))

	def test_formatos_y_tipo_de_persona(self):
		self.assertError("El DUI lleva 9 números", self.proveedor(**{DOCUMENTO: "13", "tax_id": "1"}).insert)
		self.assertError("El NRC lleva solo números", self.proveedor(dte_nrc="ABC").insert)
		self.assertError(
			"El tipo de proveedor debe ser Persona natural o Persona jurídica.",
			self.proveedor(supplier_type="Partnership").insert,
		)

	def test_al_instalar(self):
		s, aqui = self.proveedor().insert(), self.proveedor(supplier_name="Ana").insert()
		self.direccion(s, "Guatemala")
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

	def test_numero_extranjero_sin_una_empresa_que_use_el_tipo_de_documento(self):
		"""El campo del tipo de documento no se ve: su formato no detiene a un proveedor nuevo."""
		s = self.proveedor(supplier_name="Acme Inc.", supplier_type="Company", tax_id="ACM010101AB1").insert()
		self.assertFalse(s.get(DOCUMENTO))
		s.supplier_name = "Acme LLC"
		s.save()
		self.assertFalse(s.get(DOCUMENTO))
