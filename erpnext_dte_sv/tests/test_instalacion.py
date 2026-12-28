import json
import tempfile

import frappe
from frappe.mcp.protocol import server_instructions

from erpnext_dte_sv import install
from erpnext_dte_sv.catalogos import archivo_vigente, sincronizar
from erpnext_dte_sv.reglas.agentes import GUIA
from erpnext_dte_sv.tests.utils import PruebaDTE, direccion, mensaje

CONTEOS = {
	"Tipo de documento MH": 13,
	"Tipo de establecimiento MH": 4,
	"Tipo de item MH": 4,
	"Departamento MH": 15,
	"Municipio MH": 45,
	"Distrito MH": 263,
	"Unidad de medida MH": 40,
	"Tributo MH": 47,
	"Condicion de la operacion MH": 3,
	"Forma de pago MH": 12,
	"Actividad economica MH": 774,
	"Pais MH": 249,
	"Tipo de documento de identificacion MH": 5,
	"Motivo de invalidacion MH": 3,
	"Tipo de servicio medico MH": 6,
	"Documento asociado MH": 4,
	"Recinto fiscal MH": 48,
	"Regimen MH": 90,
	"Tipo de regimen MH": 4,
	"Medio de transporte MH": 6,
	"Tipo de donacion MH": 3,
	"Titulo de remision MH": 5,
}


def _campos_agregados():
	return frappe.get_all(
		"Custom Field", filters={"fieldname": ["like", "dte\\_%"]}, pluck="name", order_by="name"
	)


class TestInstalacion(PruebaDTE):
	def test_instalar_y_migrar_dos_veces(self):
		self.assertTrue(frappe.db.exists("Role", "Administrador DTE"))
		for dt, n in CONTEOS.items():
			self.assertEqual(frappe.db.count(dt), n, dt)
		campos = _campos_agregados()
		for dt, fieldname in (
			("Company", "dte_nrc"),
			("Customer", "dte_tipo_documento_identificacion"),
			("Address", "dte_distrito"),
			("Item", "dte_tipo_item"),
			("UOM", "dte_unidad_medida"),
			("Mode of Payment", "dte_forma_pago"),
			("Account", "dte_tributo"),
		):
			self.assertIn(f"{dt}-{fieldname}", campos)

		install.after_migrate()
		install.after_migrate()
		self.assertEqual(_campos_agregados(), campos)
		for dt, n in CONTEOS.items():
			self.assertEqual(frappe.db.count(dt), n, dt)

	def test_la_seccion_queda_en_la_primera_pestana_con_datos(self):
		for dt in (
			"Company",
			"Customer",
			"Supplier",
			"Item",
			"Account",
			"Sales Invoice",
			"POS Invoice",
			"Purchase Invoice",
			"Delivery Note",
			"Stock Entry",
			"Warehouse",
		):
			pestanas = [[]]
			for d in frappe.get_meta(dt).fields:
				if d.fieldtype == "Tab Break":
					pestanas.append([])
				pestanas[-1].append(d)
			datos = [
				i
				for i, p in enumerate(pestanas)
				if any(
					not d.fieldname.startswith("dte_")
					and d.fieldtype not in ("Tab Break", "Section Break", "Column Break", "HTML")
					for d in p
				)
			]
			con_seccion = [i for i, p in enumerate(pestanas) if any(d.fieldname == "dte_seccion" for d in p)]
			self.assertEqual(con_seccion, datos[:1], dt)

	def test_cada_actualizacion_deja_los_campos_del_documento_en_su_orden(self):
		for _ in range(2):
			install.after_migrate()
			for dt in ("Sales Invoice", "POS Invoice"):
				declarados = [c["fieldname"] for c in install.campos_de_documento(dt)[dt]]
				propina = [campo for campo in declarados if campo.startswith("dte_propina")]
				en_la_seccion = [campo for campo in declarados if campo not in propina]
				del_formulario = [d.fieldname for d in frappe.get_meta(dt, cached=False).fields]
				for antes, campos in (
					("dte_seccion", en_la_seccion[1:]),
					("total_taxes_and_charges", propina),
				):
					i = del_formulario.index(antes) + 1
					self.assertEqual(del_formulario[i : i + len(campos)], campos, dt)

	def test_desinstalar_quita_los_campos_agregados(self):
		try:
			install.before_uninstall()
			self.assertEqual(_campos_agregados(), [])
			self.assertFalse(frappe.get_meta("Company").has_field("dte_nrc"))
		finally:
			install.after_migrate()  # deja el sitio de pruebas como estaba
		self.assertTrue(frappe.get_meta("Company").has_field("dte_nrc"))

	def test_un_agente_recibe_su_guia_sin_perder_las_instrucciones_del_sitio(self):
		self.addCleanup(frappe.db.rollback)
		frappe.db.set_single_value("System Settings", "agent_instructions", "Usa español.")
		install.anunciar_guia()
		install.anunciar_guia()
		self.assertEqual(server_instructions().split("Usa español.")[1].strip(), GUIA)
		self.assertEqual(server_instructions().count(GUIA), 1)

	def test_nadie_edita_un_catalogo(self):
		doc = frappe.get_doc("Tipo de documento MH", "01")
		doc.nombre = "Otra cosa"
		self.assertRaises(frappe.PermissionError, doc.save, ignore_permissions=True)
		self.assertRaises(frappe.PermissionError, doc.delete, ignore_permissions=True)


class TestSincronizacion(PruebaDTE):
	def test_agrega_actualiza_y_retira_sin_borrar(self):
		datos = json.loads(archivo_vigente().read_text(encoding="utf-8"))
		tipos = datos["catalogos"]["Tipo de documento MH"]
		tipos[:] = [t for t in tipos if t["codigo"] != "18"]  # retirado
		next(t for t in tipos if t["codigo"] == "01")["nombre"] = "Factura electrónica"  # cambia el nombre
		tipos.append({"codigo": "99", "nombre": "Nuevo"})  # nuevo
		datos["version"] = "9.9"
		with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8") as f:
			json.dump(datos, f, ensure_ascii=False)
			f.flush()
			sincronizar(f.name)

		self.assertEqual(frappe.db.get_value("Tipo de documento MH", "99", "titulo"), "99 · Nuevo")
		self.assertEqual(
			frappe.db.get_value("Tipo de documento MH", "01", "titulo"), "01 · Factura electrónica"
		)
		self.assertEqual(frappe.db.get_value("Tipo de documento MH", "18", "vigente"), 0)
		self.assertEqual(frappe.db.count("Tipo de documento MH"), 14)  # el retirado no se borra
		self.assertEqual(frappe.db.get_value("Tipo de documento MH", "01", "version_catalogo"), "9.9")


class TestJerarquiaGeografica(PruebaDTE):
	def test_todo_distrito_y_municipio_tiene_padre(self):
		self.assertFalse(frappe.get_all("Distrito MH", filters={"padre": ["is", "not set"]}))
		self.assertFalse(frappe.get_all("Municipio MH", filters={"padre": ["is", "not set"]}))
		municipios = set(frappe.get_all("Municipio MH", pluck="name"))
		self.assertTrue(set(frappe.get_all("Distrito MH", pluck="padre")) <= municipios)

	def test_elegir_el_distrito_completa_sus_padres(self):

		d = direccion(distrito="01-14-02")  # APANECA, Ahuachapán Centro
		self.assertEqual((d.dte_municipio, d.dte_departamento), ("01-14", "01"))

	def test_combinacion_incorrecta(self):

		with self.assertRaises(frappe.ValidationError) as cm:
			direccion(distrito="01-14-02", dte_municipio="01-13")
		self.assertEqual(
			mensaje(cm),
			"El distrito APANECA pertenece al municipio AHUACHAPAN CENTRO. Cambia el municipio o el distrito.",
		)
		with self.assertRaises(frappe.ValidationError) as cm:
			direccion(distrito=None, dte_municipio="01-14", dte_departamento="02")
		self.assertIn("no pertenece al departamento elegido", mensaje(cm))
