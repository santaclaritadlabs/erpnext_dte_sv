import gzip
import tarfile
from unittest.mock import patch

import frappe
from frappe.utils.file_manager import save_file

from erpnext_dte_sv import ambiente_del_sitio, copia_configuracion
from erpnext_dte_sv.reglas import copia_configuracion as reglas
from erpnext_dte_sv.reglas.ambiente import Sitio
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaDTE, emisor, establecimiento

DATO = "ZQDATO"


class TestCopiaConfiguracion(PruebaDTE):
	def copiar(self, **kw):
		rutas, textos, fuera = copia_configuracion.copiar(**kw)
		for ruta in rutas:
			self.addCleanup(ruta.unlink)
		with gzip.open(rutas[0], "rt", encoding="utf-8") as f:
			return f.read(), tarfile.open(rutas[1]).getnames(), textos, fuera

	def crear(self, doctype, **kw):
		nombre = kw.pop("nombre", None)
		return frappe.get_doc({"doctype": doctype, **kw}).insert(
			ignore_permissions=True, set_name=nombre, ignore_mandatory=True
		)

	def test_no_se_escapa_ningun_dato(self):
		cliente = self.crear("Customer", customer_name=f"{DATO} cliente", customer_type="Individual")
		enlace = [{"link_doctype": "Customer", "link_name": cliente.name}]
		self.crear("Contact", first_name=f"{DATO} contacto", links=enlace)
		self.crear("Address", address_title=f"{DATO} casa", address_line1=DATO, city=DATO, links=enlace)
		self.crear("Supplier", supplier_name=f"{DATO} proveedor")
		self.crear("User", email="zqdato@example.com", first_name=DATO, send_welcome_email=0)
		self.crear(
			"Server Script", nombre=f"{DATO} s", script_type="API", api_method="zq", script=f"x = '{DATO}'"
		)
		self.crear("ToDo", description=DATO)
		save_file(f"{DATO}.txt", DATO.encode(), "Customer", cliente.name, is_private=1)
		self.crear(
			"Item Price",
			item_code="_Test Item",
			price_list="Standard Selling",
			price_list_rate=9,
			customer=cliente.name,
		)
		frappe.db.set_default(f"{DATO}_def", DATO)
		frappe.db.set_single_value("Google Settings", "client_id", DATO)
		frappe.db.set_single_value("System Settings", "otp_issuer_name", DATO)
		frappe.db.set_value("User", "Administrator", {"api_key": DATO, "phone": DATO})
		emisor()
		secretos = (
			"firma_nombre",
			"s3_id",
			"s3_secreto",
			"contrasena_api",
			"certificado_archivo",
			"sitio_autorizado",
		)
		frappe.db.set_value("Emisor DTE", EMPRESA, dict.fromkeys(secretos, DATO))
		sucursal = establecimiento()
		frappe.db.set_value(
			"Establecimiento DTE", sucursal.name, {"responsable_nombre": DATO, "_comments": DATO}
		)

		base, archivos, textos, fuera = self.copiar(con_productos=True)

		self.assertNotIn(DATO.lower(), base.lower())
		self.assertNotIn(DATO, " ".join([*archivos, *textos]))
		self.assertNotIn("INSERT INTO `__Auth`", base)
		self.assertIn("INSERT INTO `tabItem`", base)
		self.assertIn("Responsable de prueba", base)
		for doctype in ("Customer", "Supplier", "Server Script", "ToDo"):
			self.assertGreaterEqual(fuera[doctype], 1, doctype)
		self.assertGreaterEqual(fuera["Google Settings (ajustes)"], 1)
		self.assertGreaterEqual(
			fuera["Item Price (de un cliente, proveedor o usuario, o programa del sitio)"], 1
		)

	def test_no_pasa_lo_que_agregaron_la_empresa_u_otra_aplicacion(self):
		# Crear un Custom Field cambia la tabla y confirma: aquí se simulan en la metadata, sin columna propia.
		emisor()
		frappe.db.set_value("Company", EMPRESA, {"registration_details": DATO, "dte_nrc": "1234567"})
		self.crear(
			"Flow Tool",
			title="ZQ",
			slug="zqtool",
			type="Script",
			description=DATO,
			code=f"def main():\n\treturn '{DATO}'",
		)
		meta = frappe.get_meta("Company")
		propio = meta.get_field("registration_details")
		tabla = frappe._dict(
			fieldname="zq_hijos", fieldtype="Table", options="Employee Education", is_custom_field=1
		)
		with (
			patch.object(propio, "is_custom_field", 1, create=True),
			patch.object(meta, "get_table_fields", return_value=[tabla]),
		):
			base, _archivos, textos, fuera = self.copiar()
			hijas = copia_configuracion.Copia(con_productos=False).hijas()

		self.assertNotIn(DATO.lower(), (base + " ".join(textos)).lower())
		self.assertIn("1234567", base)
		self.assertNotIn("Employee Education", hijas)
		self.assertEqual(fuera["Company: campo Registration Details"], 1)
		self.assertGreaterEqual(
			fuera["Flow Tool (de un cliente, proveedor o usuario, o programa del sitio)"], 1
		)

	def test_senala_los_textos_dudosos(self):
		logo = save_file("zqlogo.png", b"\x89PNG\r\n\x1a\nZQLOGO", None, None, is_private=0)
		self.crear(
			"Letter Head",
			letter_head_name="ZQ membrete",
			source="HTML",
			content=f'<img src="{logo.file_url}">',
		)
		self.crear("Terms and Conditions", title="ZQ reclamos", terms="Llamar a Marta al 7000-0000")
		self.crear("Terms and Conditions", title="ZQ acceso", terms="Entrar con la clave: gato1234")

		base, archivos, textos, _fuera = self.copiar()

		self.assertIn(
			"Terms and Conditions ZQ reclamos: terms: «Llamar a Marta al 7000-0000» Parece contener un teléfono.",
			textos,
		)
		self.assertIn(
			"Terms and Conditions ZQ acceso: terms: parece contener una contraseña. No se muestra.", textos
		)
		self.assertIn(f"./sitio/public{logo.file_url}", archivos)
		self.assertIn(logo.file_url, base)
		self.assertNotIn("INSERT INTO `tabItem`", base)

	def test_ambiente_de_la_copia(self):
		emisor()
		for origen, destino, activo in ((Sitio("Producción"), "Pruebas", 1), (Sitio("Pruebas"), "", 0)):
			ambiente_del_sitio.guardar(origen)
			copia = copia_configuracion.Copia(con_productos=False)
			fila = frappe.db.get_value("Emisor DTE", EMPRESA, "*", as_dict=True)
			self.assertTrue(copia.limpiar("Emisor DTE", fila))
			self.assertEqual((fila.ambiente, int(fila.activo)), (destino, activo))
			copia.unicos()
			self.assertIn(f"'{ambiente_del_sitio.SITIO}','de_pruebas',{activo}", copia.partes[-1])

	def test_la_lista_nombra_lo_que_existe(self):
		existen = set(frappe.get_all("DocType", pluck="name"))
		self.assertEqual(reglas.permitidos((), con_productos=True) - existen, set())
		for doctype, campos in {**reglas.CAMPOS, **reglas.UNICOS}.items():
			faltan = [c for c in campos if not frappe.get_meta(doctype).has_field(c)]
			self.assertEqual(faltan, [], doctype)
