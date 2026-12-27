"""«Administración DTE» (ESP-017): la barra, Por atender, Inicio, Estado del conector y los archivos de cada DTE."""

import json
from unittest.mock import patch

import frappe
from frappe.boot import get_bootinfo
from frappe.utils import add_days, add_to_date, now_datetime

from erpnext_dte_sv import (
	archivos,
	conexion,
	contingencia_botones,
	emision,
	eventos,
	panel,
	pendientes,
	verificacion,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.dte_sv.report.asuntos_por_atender import asuntos_por_atender
from erpnext_dte_sv.dte_sv.report.estado_del_conector import estado_del_conector
from erpnext_dte_sv.patches import descargables
from erpnext_dte_sv.reglas import panel as panel_dte
from erpnext_dte_sv.reglas import pendientes as rp
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	EMPRESA_2,
	LIBRO,
	MANDANTE,
	SI,
	PruebaContingencia,
	PruebaMandante,
	PruebaRemision,
	administrador_dte,
	como,
	emisor,
)

BARRA = "Administración DTE"
CAJERO = "cajero.dte@example.com"


def usuario(correo, *roles):
	doc = frappe.get_doc("User", administrador_dte(correo))
	doc.set("roles", [{"role": r} for r in roles])
	doc.save()
	return correo


def barra(correo):
	with como(correo):
		boot = get_bootinfo()
		eventos.menu(boot)
	return [i["label"] for i in boot["module_sidebars"].get(BARRA, {"items": []})["items"]], boot


class TestAdministracion(PruebaContingencia):
	def rechazada(self, **kw):
		with mh() as simulador:
			si = self.validada(**kw)
			simulador.rechazar_recepcion("020", "DATO INVALIDO")
			emision.emitir(si.dte)
			frappe.db.commit()
		return si

	def test_la_barra_reemplaza_la_que_arma_frappe(self):
		"""Quien administra los DTE la ve completa; quien lleva cuentas, solo los reportes que puede abrir; un cajero, nada."""
		completa, boot = barra(self.administrador)
		self.assertEqual(completa[:3], ["Hoy", "Inicio", "Por atender"])
		self.assertIn("Estado del conector", completa)
		configuracion = completa[completa.index("Configuración") : completa.index("Sistema")]
		self.assertIn("Emisor DTE", configuracion)
		self.assertIn("Códigos del MH", barra("Administrator")[0])
		self.assertNotIn("Códigos del MH", completa)  # con solo este rol no puede abrir ninguna de sus listas
		self.assertNotIn("DTE SV", boot["module_sidebars"])
		self.assertEqual(boot["dte_emisores"], {EMPRESA: "Pruebas"})
		self.assertEqual(boot["dte_en_dos_ambientes"], [])
		self.validada()
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		self.assertEqual(barra(self.administrador)[1]["dte_en_dos_ambientes"], [EMPRESA])
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Pruebas")
		cuentas, boot = barra(usuario("cuentas.dte@example.com", "Accounts User"))
		self.assertEqual(cuentas, ["Renta retenida a proveedores", "Renta retenida por clientes"])
		self.assertNotIn("dte_emisores", boot)
		self.assertEqual(barra(usuario(CAJERO, "Sales User"))[0], [])

	def test_las_listas_de_los_codigos_del_mh_muestran_el_codigo(self):
		opciones = frappe.get_doc("Sidebar", BARRA).items
		grupo = [o.label for o in opciones].index("Códigos del MH")
		listas = {o.link_to for o in opciones[grupo + 1 : grupo + 5]}
		campos = {
			"Account": "dte_tributo",
			"Mode of Payment": "dte_forma_pago",
			"UOM": "dte_unidad_medida",
			"Item Tax Template": "dte_no_sujeta",
		}
		self.assertEqual(listas, campos.keys())
		for doctype, campo in campos.items():
			self.assertTrue(frappe.get_meta(doctype).get_field(campo).in_list_view, doctype)

	def test_quien_administra_los_dte_la_abre_desde_los_menus_de_erpnext(self):
		"""La fila va junto a las facturas de los menús que la persona ve; quien no administra los DTE no la tiene."""

		def menus(correo):
			return {
				menu: [i["link_to"] for i in b["items"]]
				for menu, b in barra(correo)[1]["module_sidebars"].items()
				if menu in panel_dte.MENUS
			}

		vistos = menus("Administrator")
		self.assertEqual(vistos.keys(), panel_dte.MENUS.keys())
		for menu, antes in panel_dte.MENUS.items():
			lugar = vistos[menu].index("inicio-dte")
			self.assertEqual(vistos[menu][lugar - 1], antes)
			self.assertEqual(vistos[menu].count("inicio-dte"), 1)
		for opciones in menus(usuario("cuentas.dte@example.com", "Accounts User")).values():
			self.assertNotIn("inicio-dte", opciones)
		# Un menú sin opciones no impide entrar a ERPNext.
		boot = frappe._dict(user={}, module_sidebars={"Accounts": {}, "Selling": {"items": None}})
		eventos.menu(boot)
		self.assertEqual(
			[b["items"] for b in boot.module_sidebars.values()], [[panel_dte.ENTRADA], [panel_dte.ENTRADA]]
		)

	def test_un_rechazo_se_atiende_hasta_que_se_cancela(self):
		si = self.rechazada()
		(asunto,) = pendientes.asuntos(EMPRESA)
		self.assertEqual((asunto.tipo, asunto.nombre, asunto.accion), (SI, si.name, "Corregir factura"))
		self.assertTrue(asunto.problema.startswith("DTE rechazado: "), asunto.problema)
		self.assertEqual(asunto.vence, frappe.db.get_value("DTE", si.dte, "corregir_hasta"))
		inicio = panel.inicio()
		self.assertEqual((inicio["total"], inicio["con_fecha"]), (1, True))
		self.assertEqual(inicio["asuntos"], panel.por_atender()["asuntos"])
		self.assertEqual(asuntos_por_atender.execute({"empresa": EMPRESA})[1], [asunto._asdict()])

		frappe.db.set_value("DTE", si.dte, "corregir_hasta", add_days(ahora_sv(), -1))
		inicio = panel.inicio()
		# Sin nada por vencer, Inicio muestra lo que hay: nunca «Nada pendiente».
		self.assertEqual((inicio["total"], inicio["con_fecha"]), (1, False))
		self.assertEqual(
			[(a["cuando"], a["accion"]) for a in inicio["asuntos"]], [("Vencido", "Abrir factura")]
		)

		si.reload()
		si.cancel()
		self.assertEqual(pendientes.asuntos(EMPRESA), [])

	def test_un_dte_sellado_no_es_un_asunto_y_uno_detenido_por_el_emisor_si(self):
		with mh():
			si = self.validada()
			emision.emitir(si.dte)
			frappe.db.commit()
		self.assertEqual(panel.inicio()["total"], 0)
		for motivo in ("DTE-MH-01", "DTE-JSON-01"):
			frappe.db.set_value(
				"DTE",
				si.dte,
				{"estado": "Pendiente", "motivo_espera": motivo, "situacion": f"{motivo}: Falla."},
			)
			(asunto,) = pendientes.asuntos(EMPRESA)
			self.assertEqual(asunto.nombre, EMPRESA if motivo == "DTE-MH-01" else si.name)
			self.assertIsNone(asunto.vence)

	def test_cuantas_consultas_no_depende_de_cuantos_rechazos(self):
		self.rechazada()
		self._consultas()  # la primera llena la caché
		antes = self._consultas()
		self.rechazada()
		self.assertEqual(self._consultas(), antes)

	def _consultas(self):
		original, cuantas = frappe.db.sql, []
		frappe.db.sql = lambda *a, **kw: cuantas.append(a[0]) or original(*a, **kw)
		try:
			pendientes.asuntos(EMPRESA)
		finally:
			frappe.db.sql = original
		return len(cuantas)

	def test_una_contingencia_con_poco_tiempo_se_atiende_y_su_formulario_lo_dice(self):
		with mh(sin_esperas=True) as falso:
			conexion.obtener_token(EMPRESA)
			si = self.contingencia_automatica(falso)
		nombre = frappe.db.get_value("DTE", si.dte, "contingencia")
		self.assertEqual(pendientes.asuntos(EMPRESA), [])  # activa: no espera a nadie
		frappe.db.set_value(
			"Contingencia DTE",
			nombre,
			{"estado": "Enviando al MH", "evento_hasta": add_to_date(ahora_sv(), hours=3.5)},
		)
		(asunto,) = pendientes.asuntos(EMPRESA)
		self.assertEqual(
			(asunto.tipo, asunto.nombre, asunto.accion), ("Contingencia DTE", nombre, "Abrir contingencia")
		)
		self.assertEqual(panel.por_atender()["asuntos"][0]["cuando"], "Vence en 3 horas")
		fila = panel.estado(EMPRESA)[0]
		self.assertEqual(
			(fila.situacion, fila.enlace),
			("Contingencia: enviando al MH", ("Contingencia DTE", nombre)),
		)

	def test_el_plazo_de_un_evento_dice_cuanto_falta(self):
		ev = frappe._dict(
			estado="Rechazado", corregir_hasta=add_to_date(ahora_sv(), hours=5.5), lotes_hasta=None
		)
		plazo = contingencia_botones.plazo_del_evento(ev, abierta=True)
		self.assertEqual(
			(plazo["nombre"], plazo["falta"], plazo["color"]),
			("Corregir evento hasta", "Vence en 5 horas", "red"),
		)
		self.assertIsNone(contingencia_botones.plazo_del_evento(ev, abierta=False)["falta"])
		self.assertIsNone(
			contingencia_botones.plazo_del_evento(frappe._dict(ev, estado="Procesado"), abierta=True)
		)

	def test_buscar_un_dte(self):
		with mh():
			una, otra = self.validada(), self.validada()
			emision.emitir(una.dte)
			frappe.db.commit()
		sello, control = frappe.db.get_value("DTE", una.dte, ["sello", "numero_control"])
		for texto in (una.dte, sello, control, control[-6:], una.name, f" {una.name} "):
			self.assertEqual(panel.buscar(EMPRESA, texto), {"dte": una.dte}, texto)
		receptor = frappe.db.get_value("DTE", otra.dte, "receptor")
		self.assertEqual(
			panel.buscar(EMPRESA, receptor),
			{"filtros": {"empresa": EMPRESA, "receptor": ["like", f"%{receptor}%"]}},
		)
		self.assertEqual((panel.buscar(EMPRESA, "  "), panel.buscar(EMPRESA, "No existe")), ({}, {}))

	def test_estado_del_conector(self):
		filas = {f["dato"]: f for f in estado_del_conector.execute({"empresa": EMPRESA})[1]}
		self.assertEqual(filas["Certificado"]["situacion"], "Vigente")
		self.assertEqual(filas["Cola"]["situacion"], "Vacía")
		self.assertEqual(filas["Copia externa"]["situacion"], "Sin copia externa")
		self.assertEqual(filas["Bitácora"]["situacion"], "Falta la verificación completa")
		si = self.validada()
		self.assertEqual(self._fila("Cola").situacion, "1 DTE")
		frappe.db.set_value("DTE", si.dte, "creation", add_to_date(now_datetime(), hours=-2))
		self.assertEqual(self._fila("Cola").situacion, "1 DTE, con más de una hora")

	def test_nada_pendiente_solo_se_dice_si_es_verdad(self):
		with patch.object(panel, "version_chrome", return_value="133"):
			verificacion.verificar_todo(EMPRESA, completa=True)
			frappe.db.commit()
			with patch.object(panel.contingencia, "ultima_revision", return_value=ahora_sv()):
				self.assertEqual([f for f in panel.inicio()["estado"] if f["color"] in ("red", "orange")], [])
				self.assertTrue(panel.inicio()["al_dia"])
				si = self.validada()
				frappe.db.set_value(
					"DTE",
					si.dte,
					{"estado": "Transmitiendo", "creation": add_days(now_datetime(), -20)},
				)
				inicio = panel.inicio()
				self.assertEqual((inicio["total"], inicio["al_dia"]), (0, False))
				self.assertFalse(panel.por_atender()["al_dia"])

	def test_el_estado_sin_empresa_sale_vacio(self):
		self.assertEqual(estado_del_conector.execute()[1], [])

	def _fila(self, dato):
		return next(f for f in panel.estado(EMPRESA) if f.dato == dato)

	def test_la_verificacion_completa_se_distingue_de_la_diaria(self):
		self.validada()
		verificacion.verificar_todo(EMPRESA, completa=True)
		frappe.db.commit()
		self.assertEqual(self._fila("Bitácora").situacion, "Sin diferencias")

	def test_quien_no_administra_no_entra_ni_por_la_api(self):
		self.rechazada()
		cuentas = usuario("cuentas.dte@example.com", "Accounts Manager", "Sales User")
		with como(cuentas):
			for llamada in (
				panel.inicio,
				panel.por_atender,
				lambda: panel.buscar(EMPRESA, "a"),
				lambda: asuntos_por_atender.execute({"empresa": EMPRESA}),
				lambda: estado_del_conector.execute({"empresa": EMPRESA}),
				lambda: frappe.get_list("DTE"),
			):
				with self.assertRaises(frappe.PermissionError):
					llamada()

	def test_quien_solo_ve_una_empresa_no_ve_la_otra(self):
		self.rechazada()
		emisor(EMPRESA_2, activo=1)
		permiso = frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": self.administrador,
				"allow": "Company",
				"for_value": EMPRESA_2,
			}
		).insert()
		frappe.db.commit()
		self.addCleanup(permiso.delete)
		with como(self.administrador):
			self.assertEqual(panel.inicio(EMPRESA)["empresas"], [EMPRESA_2])
			self.assertEqual(panel.inicio(EMPRESA)["total"], 0)
			self.assertEqual(frappe.get_list("DTE"), [])
			for llamada in (
				lambda: panel.buscar(EMPRESA, "a"),
				lambda: asuntos_por_atender.execute({"empresa": EMPRESA}),
				lambda: estado_del_conector.execute({"empresa": EMPRESA}),
			):
				with self.assertRaises(frappe.PermissionError):
					llamada()

	def test_los_archivos_que_ofrece_la_lista_y_su_descarga(self):
		with mh():
			si = self.validada()
			emision.emitir(si.dte)
			frappe.db.commit()
		guardados = frappe.get_all("DTE Archivo", {"parent": si.dte}, pluck="nombre")
		ofrecidos = frappe.db.get_value("DTE", si.dte, "descargables")
		self.assertTrue(ofrecidos.startswith("JSON"), guardados)
		self.assertEqual("PDF" in ofrecidos, f"{si.dte}.pdf" in guardados)
		frappe.db.set_value("DTE", si.dte, "descargables", None)
		descargables.execute()
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "descargables"), ofrecidos)

		with como(self.administrador):
			archivos.descargar(si.dte, f"{si.dte}.json")
		linea = frappe.get_last_doc("Bitacora DTE", {"dte": si.dte})
		self.assertEqual((linea.tipo, linea.usuario), ("Descarga de archivo", self.administrador))
		self.assertEqual(json.loads(linea.detalle)["archivo"], f"{si.dte}.json")
		# La línea nueva no estorba a la revisión del hash de la descarga siguiente.
		archivos.descargar(si.dte, f"{si.dte}.json")

	def test_un_rechazo_deja_el_documento_firmado(self):
		self.assertEqual(frappe.db.get_value("DTE", self.rechazada().dte, "descargables"), "JWS")


class TestEntregaPorFacturar(PruebaRemision):
	def test_una_entrega_sin_facturar_se_atiende(self):
		with mh():
			dn = self.sellada()
		(asunto,) = pendientes.asuntos(EMPRESA)
		self.assertEqual((asunto.nombre, asunto.accion), (dn.name, "Facturar"))
		self.assertGreater(asunto.vence, ahora_sv())
		frappe.db.set_value("Emisor DTE", EMPRESA, "ambiente", "Producción")
		self.assertEqual(pendientes.asuntos(EMPRESA), [])  # la de Pruebas no se factura en Producción


class TestVentasPorLiquidar(PruebaMandante):
	def test_se_atienden_y_abren_la_liquidacion_ya_llena(self):
		with mh():
			si = self.validada(item_code=LIBRO, rate=113)
			emision.emitir(si.dte)
			frappe.db.commit()
		hoy = ahora_sv().date()
		with patch.object(rp, "meses_por_liquidar", return_value=[(hoy, hoy, False)]):
			(asunto,) = pendientes.asuntos(EMPRESA)
		self.assertEqual((asunto.persona, asunto.nombre, asunto.accion), (MANDANTE, None, "Liquidar"))
		nueva = frappe.get_doc({"doctype": asunto.tipo, **asunto.valores})
		self.assertEqual((nueva.company, nueva.customer), (EMPRESA, MANDANTE))
		with patch.object(rp, "meses_por_liquidar", return_value=[]):
			self.assertEqual(pendientes.asuntos(EMPRESA), [])
