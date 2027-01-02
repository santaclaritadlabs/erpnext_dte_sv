"""Un solo ambiente por sitio (ESP-025): elegirlo, dejarlo fijo con el primer número de control y clasificar los sitios que ya existen."""

import frappe

from erpnext_dte_sv import (
	ambiente_del_sitio,
	conexion,
	conservacion,
	datos,
	descarga,
	emision,
	entrega,
	invalidacion,
	numeracion_botones,
	respaldo_correo,
	resumen,
)
from erpnext_dte_sv.numeracion_botones import fijar_punto_de_partida, series
from erpnext_dte_sv.patches import ambiente_del_sitio as parche
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas.ambiente import Sitio
from erpnext_dte_sv.reglas.configuracion import CENTRALIZADO, POR_ESTABLECIMIENTO
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	EMPRESA_2,
	PruebaDTE,
	PruebaFactura,
	credenciales,
	emisor,
	establecimiento,
	limpiar,
	s3,
)
from erpnext_dte_sv.tests.utils_recuperacion import SIN_RESPALDO, TrasRestaurar

PRUEBAS, PRODUCCION = "Pruebas", "Producción"


def _ambientes():
	return dict(frappe.get_all("Emisor DTE", fields=["name", "ambiente"], order_by="name", as_list=True))


def _cambiar(empresa=EMPRESA, **valores):
	frappe.get_doc("Emisor DTE", empresa).update({"confirmar_cambio": 1, **valores}).save()


class TestElegirElAmbiente(PruebaDTE):
	def setUp(self):
		super().setUp()
		limpiar()

	def test_sin_ambiente_o_sin_respuesta_no_se_activa(self):
		em = emisor(activo=0, ambiente=None)
		frappe.db.delete("Correlativo DTE")
		self.assertFalse(em.ambiente)
		self.assertEqual(series(EMPRESA, CENTRALIZADO), [])
		self.assertError("DTE-AMBIENTE-04", _cambiar, activo=1)
		_cambiar(ambiente=PRUEBAS)
		self.assertError("DTE-AMBIENTE-06", _cambiar, activo=1)
		self.assertTrue(series(EMPRESA, CENTRALIZADO)[0]["falta_respuesta"])
		fijar_punto_de_partida(EMPRESA, "", PRUEBAS, 0)
		self.assertFalse(series(EMPRESA, CENTRALIZADO)[0]["falta_respuesta"])
		_cambiar(activo=1)

	def test_cada_sucursal_responde_si_lleva_su_numeracion(self):
		emisor(activo=0, numeracion=POR_ESTABLECIMIENTO)
		una, otra = establecimiento(codigo="M001").name, establecimiento(codigo="S001").name
		frappe.db.delete("Correlativo DTE")
		fijar_punto_de_partida(EMPRESA, una, PRUEBAS, 180)
		self.assertError("DTE-AMBIENTE-06", _cambiar, activo=1)
		fijar_punto_de_partida(EMPRESA, otra, PRUEBAS, 0)
		_cambiar(activo=1)

	def test_es_el_mismo_para_todas_las_empresas(self):
		emisor()
		self.assertEqual(emisor(EMPRESA_2, ambiente=None).ambiente, PRUEBAS)
		credenciales(ambiente=PRODUCCION)
		_cambiar(ambiente=PRODUCCION)
		self.assertEqual(_ambientes(), {EMPRESA: PRODUCCION, EMPRESA_2: PRODUCCION})
		self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA_2, "codigo_ambiente"), "01")

	def test_un_sitio_creado_para_pruebas_no_pasa_a_produccion(self):
		emisor()
		ambiente_del_sitio.guardar(Sitio(PRUEBAS, de_pruebas=True))
		self.assertError("DTE-AMBIENTE-02", credenciales, ambiente=PRODUCCION)
		self.assertError("DTE-AMBIENTE-02", _cambiar, ambiente=PRODUCCION)
		self.assertError("DTE-AMBIENTE-02", conexion.probar_conexion, EMPRESA, PRODUCCION)

	def test_el_documento_del_sitio_no_se_edita(self):
		doc = frappe.get_doc(ambiente_del_sitio.SITIO)
		doc.ambiente = PRODUCCION
		self.assertError("se elige en el Emisor DTE", doc.save)
		self.assertError("no se puede borrar", frappe.delete_doc, doc.doctype, doc.name)

	def test_la_respuesta_es_un_numero_entero(self):
		emisor(activo=0)
		frappe.db.delete("Correlativo DTE")
		for malo in (None, "", "abc", "12x", -5, 1.5):
			self.assertError("debe estar entre 0 y", fijar_punto_de_partida, EMPRESA, "", PRUEBAS, malo)
		fijar_punto_de_partida(EMPRESA, "", PRUEBAS, "180")
		self.assertEqual(series(EMPRESA, CENTRALIZADO)[0]["ultimo"], 180)

	def test_autorizar_una_copia_pide_el_ambiente_y_la_respuesta(self):
		emisor(activo=0, ambiente=None)
		frappe.db.delete("Correlativo DTE")
		self.assertError("DTE-AMBIENTE-04", conexion.autorizar_sitio, EMPRESA)
		_cambiar(ambiente=PRUEBAS)
		self.assertError("DTE-AMBIENTE-06", conexion.autorizar_sitio, EMPRESA)
		fijar_punto_de_partida(EMPRESA, "", PRUEBAS, 180)
		conexion.autorizar_sitio(EMPRESA)


class TestAmbienteFijo(PruebaFactura):
	def emitida(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		return si

	def test_el_primer_numero_lo_fija_y_borra_las_otras_credenciales(self):
		credenciales(ambiente=PRODUCCION)
		self.assertFalse(ambiente_del_sitio.del_sitio().fijo)
		self.emitida()
		self.assertEqual(ambiente_del_sitio.del_sitio(), Sitio(PRUEBAS, usado=True))
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		self.assertFalse(em.contrasena_api_produccion or em.certificado_cargado_produccion)
		self.assertTrue(em.contrasena_api and em.certificado_cargado)
		for campo in ("contrasena_api", "contrasena_llave", "certificado"):
			self.assertFalse(conexion.leer(EMPRESA, f"{campo}_produccion", None, EMPRESA))
		self.assertError("DTE-AMBIENTE-01", _cambiar, ambiente=PRODUCCION)
		self.assertError("DTE-AMBIENTE-01", credenciales, ambiente=PRODUCCION)
		for boton, mas in ((conexion.probar_conexion, ()), (conexion.cambiar_contrasena_api, ("clave",))):
			self.assertError("DTE-AMBIENTE-01", boton, EMPRESA, PRODUCCION, *mas)

	def test_con_un_dte_en_espera_no_se_cambia(self):
		si = self.validada()
		credenciales(ambiente=PRODUCCION)
		self.assertError("DTE-AMBIENTE-05: Hay 1 documentos", _cambiar, ambiente=PRODUCCION)
		frappe.get_doc("Sales Invoice", si.name).cancel()
		_cambiar(ambiente=PRODUCCION)
		self.assertEqual(ambiente_del_sitio.del_sitio(), Sitio(PRODUCCION))

	def test_sin_respuesta_el_dte_espera_y_se_avisa_una_vez(self):
		si, otra = self.validada(), self.validada()
		frappe.db.delete("Correlativo DTE")
		frappe.db.delete("Notification Log")
		frappe.db.commit()
		with mh():
			emision.emitir(si.dte)
			estado = frappe.db.get_value("DTE", si.dte, ["estado", "motivo_espera", "numero_control"])
			self.assertEqual(estado, ("Pendiente", "DTE-AMBIENTE-06", None))
			self.assertFalse(ambiente_del_sitio.del_sitio().fijo)
			emision.emitir(otra.dte)
			aviso = {"subject": f"[DTE-AMBIENTE-06] {EMPRESA}", "document_name": EMPRESA}
			avisados = frappe.get_all("Notification Log", aviso, pluck="for_user")
			self.assertEqual(sorted(avisados), sorted(set(datos.administradores_y_tecnicos())))
			self.assertTrue(avisados)
			fijar_punto_de_partida(EMPRESA, "", PRUEBAS, 180)
			frappe.db.commit()
			emision.emitir(si.dte)
		self.assertTrue(frappe.db.get_value("DTE", si.dte, "numero_control").endswith("181"))

	def test_sin_ambiente_elegido_el_dte_espera_y_dice_por_que(self):
		si = self.validada()
		ambiente_del_sitio.guardar(Sitio())
		frappe.db.commit()
		with mh() as falso:
			emision.emitir(si.dte)
		self.assertEqual(falso.recibidos, [])
		self.assertIn("debe elegir el ambiente", frappe.db.get_value("DTE", si.dte, "situacion"))
		self.assertIsNone(ambiente_del_sitio.error_al_elegir(Sitio(), PRUEBAS))

	def test_un_dte_alterado_a_produccion_no_llega_al_mh(self):
		self.emitida()
		si = self.validada()
		frappe.db.set_value("DTE", si.dte, "ambiente", PRODUCCION)
		frappe.db.commit()
		with mh() as falso:
			emision.emitir(si.dte)
		self.assertEqual(falso.recibidos, [])
		self.assertEqual(ambiente_del_sitio.del_sitio(), Sitio(PRUEBAS, usado=True))

	def test_un_sitio_con_los_dos_ambientes_no_emite(self):
		previa = self.emitida()
		espera = self.validada()
		ambiente_del_sitio.guardar(Sitio(mezclado=True))
		frappe.db.commit()
		self.assertError("DTE-AMBIENTE-03", self.validada)
		frappe.db.rollback()
		with mh() as falso:
			emision.emitir(espera.dte)
		self.assertEqual(falso.recibidos, [])
		self.assertEqual(frappe.db.get_value("DTE", espera.dte, "motivo_espera"), "DTE-AMBIENTE-03")
		self.assertError("DTE-AMBIENTE-03", conexion.firmar, EMPRESA, b"{}")

		self.assertIn("DTE-AMBIENTE-03", invalidacion.por_que_no(previa.dte, "Administrator"))
		_cambiar(activo=0)  # puede dejar de emitir, y ya no volver
		self.assertError("DTE-AMBIENTE-03", _cambiar, activo=1)


class TestSitiosQueYaExisten(PruebaDTE):
	"""Un sitio de ejemplo por cada fila de la tabla de ESP-025."""

	def actualizar(self, de_los_emisores, con_numero):
		limpiar()
		for empresa, ambiente in zip((EMPRESA, EMPRESA_2), de_los_emisores, strict=True):
			emisor(empresa)
			for a in (PRUEBAS, PRODUCCION):
				conexion.guardar(empresa, "contrasena_api" + conexion.sufijo(a), a, None)
			frappe.db.set_value("Emisor DTE", empresa, "ambiente", ambiente)
		for i, ambiente in enumerate((*con_numero, None)):  # el último no tiene número: no cuenta
			codigo = frappe.generate_hash(length=36)
			dte = {"doctype": "DTE", "name": codigo, "codigo_generacion": codigo, "empresa": EMPRESA}
			numero = ambiente and f"DTE-01-M001P001-{i + 1:015d}"
			frappe.get_doc({**dte, "ambiente": ambiente or PRUEBAS, "numero_control": numero}).db_insert()
		frappe.db.delete("Singles", {"doctype": ambiente_del_sitio.SITIO})
		parche.execute()
		return ambiente_del_sitio.del_sitio(), list(_ambientes().values())

	def guardadas(self):
		return [
			a
			for a in (PRUEBAS, PRODUCCION)
			if conexion.leer(EMPRESA_2, "contrasena_api" + conexion.sufijo(a), None, EMPRESA_2)
		]

	def test_solo_facturas_de_produccion(self):
		sitio, ambientes = self.actualizar((PRODUCCION, PRUEBAS), [PRODUCCION])
		self.assertEqual((sitio, ambientes), (Sitio(PRODUCCION, usado=True), [PRODUCCION] * 2))
		self.assertEqual(self.guardadas(), [PRODUCCION])

	def test_solo_facturas_de_pruebas(self):
		sitio, ambientes = self.actualizar((PRODUCCION, PRUEBAS), [PRUEBAS])
		self.assertEqual((sitio, ambientes), (Sitio(PRUEBAS, usado=True), [PRUEBAS] * 2))
		self.assertEqual(self.guardadas(), [PRUEBAS])

	def test_facturas_de_los_dos(self):
		sitio, ambientes = self.actualizar((PRODUCCION, PRUEBAS), [PRUEBAS, PRODUCCION])
		self.assertEqual((sitio, ambientes), (Sitio(mezclado=True), [PRODUCCION, PRUEBAS]))
		self.assertEqual(self.guardadas(), [PRUEBAS, PRODUCCION])

	def test_ninguna_factura(self):
		self.assertEqual(self.actualizar((PRODUCCION, PRODUCCION), []), (Sitio(PRODUCCION), [PRODUCCION] * 2))
		self.assertEqual(self.actualizar((PRODUCCION, PRUEBAS), []), (Sitio(), ["", ""]))
		self.assertEqual(self.guardadas(), [PRUEBAS, PRODUCCION])


class TestSitioSinAutorizar(TrasRestaurar):
	"""Una copia completa en otro sitio: nada sale de ella hasta autorizarla."""

	def test_no_envia_correos_ni_usa_la_nube(self):
		with s3() as nube, mh():
			si = self.emitida(copiar=False)
			json_de_la_venta = self.json_de(si)
			frappe.db.set_value(
				"Emisor DTE",
				EMPRESA,
				{
					"sitio_autorizado": "original.example.com|otra_base",
					"copia_correo": 1,
					"resumen_diario": 1,
				},
			)
			frappe.db.set_value(
				"DTE Archivo", {"parent": si.dte}, {"copia": "Pendiente", "correo": "Pendiente"}
			)
			frappe.db.delete("Email Queue")
			frappe.db.commit()

			entrega.generar_y_entregar(si.dte)
			respaldo_correo.reintentar()
			respaldo_correo.enviar(si.dte)
			resumen.enviar_resumenes()
			conservacion.copiar(si.dte)
			conservacion.reintentar_copias()
			conservacion.verificacion_diaria()
			self.assertEqual(conservacion.comparar_bitacora(EMPRESA, completa=True), [])
			with self.assertRaises(entrega.CorreoQueNoSaldria):
				entrega.encolar_correo(EMPRESA, "a@example.com", (DT, si.dte), subject="", message="")
			self.assertFalse(respaldo_correo.probar(EMPRESA, "a@example.com")["ok"])
			self.detener()  # se puede: protege a la copia
			for boton, *args in (
				(conservacion.probar_archivo, EMPRESA),
				(conservacion.copiar_pendientes_ahora, EMPRESA),
				(descarga.probar_respaldo, EMPRESA, "2027-01-01"),
				(numeracion_botones.comparar, self.serie),
				(numeracion_botones.reanudar, self.serie, 5, 0, 0, SIN_RESPALDO),
				(self.subir, json_de_la_venta),
			):
				with self.subTest(boton=boton.__name__):
					self.assertError("DTE-SITIO-01", boton, *args)

			self.assertNotIn("Contents", nube.list_objects_v2(Bucket="dte-prueba"))
		self.assertEqual(frappe.db.count("Email Queue"), 0)
		self.assertEqual(frappe.db.count("DTE Archivo", {"parent": si.dte, "copia": ["!=", "Pendiente"]}), 0)
