"""«Archivos del mes» y la prueba del respaldo (ESP-017): qué lleva el ZIP, quién lo baja, cuándo se borra y qué pasa si algo falla."""

import csv
import errno
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, get_first_day, now_datetime

from erpnext_dte_sv import archivos, conservacion, datos, descarga, emision, panel, recibidos
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.reglas import descarga as reglas
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaFactura, administrador_dte, como, s3
from erpnext_dte_sv.tests.utils_caja import usuario
from erpnext_dte_sv.tests.utils_recibidos import CODIGO, PDF, con_firma, dte

DT = "Descarga DTE"


class CasoDeDescarga(PruebaFactura):
	def setUp(self):
		super().setUp()
		frappe.db.delete(DT, {"empresa": EMPRESA})  # las de otra prueba, que su trabajo ya confirmó
		self.mes = str(get_first_day(ahora_sv().date()))
		self.administrador = administrador_dte()

	def emitida(self, rechazo=None):
		with mh() as simulador:
			si = self.validada()
			if rechazo:
				simulador.rechazar_recepcion("020", rechazo)
			emision.emitir(si.dte)
			frappe.db.commit()
		return si.dte

	def recibido(self):
		"""Un DTE de proveedor de este mes."""
		json_ = dte(ident={"fecEmi": self.mes}, receptor={"nit": datos.nit(EMPRESA)})
		r = recibidos.recibir(EMPRESA, "compra.json", con_firma(json_))
		frappe.db.commit()
		return r["documento"]

	def del_exterior(self):
		"""Una factura del exterior de este mes, sin su compra."""
		with archivos.del_conector():
			campos = {"clase": "Factura del exterior", "tipo": "Factura del exterior", "numero": "77"}
			campos |= {"empresa": EMPRESA, "fecha_emision": self.mes, "total": 90, "moneda": "EUR"}
			campos |= {"estado": "Con PDF", "emisor_nombre": "Lumen", "contraparte_tipo": "Supplier"}
			d = frappe.get_doc({"doctype": "Documento Recibido", **campos}).insert(ignore_permissions=True)
		archivos.guardar(d.name, f"{d.name}.pdf", PDF)
		frappe.db.commit()
		return d.name

	def pedir(self, **kw):
		"""Como lo hacen la pantalla y su trabajo."""
		with como(self.administrador):
			nombre = descarga.pedir(EMPRESA, self.mes, self.mes, **kw)
			frappe.db.commit()
			descarga.preparar(nombre)
		return frappe.get_doc(DT, nombre)

	def zip(self, d, n=0):
		return Path(frappe.get_site_path("private", descarga.CARPETA, d.name, d.zips[n].nombre))

	def avisos(self, d):
		return frappe.get_all(
			"Notification Log",
			{"document_type": DT, "document_name": d.name},
			["for_user", "subject", "email_content"],
		)

	def _url(self, dte, archivo):
		return frappe.db.get_value("DTE Archivo", {"parent": dte, "nombre": archivo}, "archivo")

	def _alterar(self, url, contenido=b"otro"):
		Path(frappe.get_doc("File", {"file_url": url}).get_full_path()).write_bytes(contenido)


class TestDescarga(CasoDeDescarga):
	def test_el_zip_el_indice_y_el_registro_dicen_lo_mismo(self):
		sellado, rechazado = self.emitida(), self.emitida("DATO INVALIDO")
		d = self.pedir()
		guardados = frappe.get_all("DTE Archivo", {"parent": ["in", (sellado, rechazado)]}, "nombre")
		self.assertEqual((d.estado, d.cantidad, d.diferencias, d.con_zip), ("Completa", 2, 0, 1))
		with zipfile.ZipFile(self.zip(d)) as z:
			indice = z.read("indice.csv")
			filas = list(csv.DictReader(io.StringIO(indice.decode("utf-8-sig"))))
			self.assertEqual({f["Archivo"] for f in filas} | {"indice.csv"}, set(z.namelist()))
			for f in filas:
				self.assertEqual(archivos.sha256(z.read(f["Archivo"])), f["SHA-256"])
		self.assertEqual(len(filas), len(guardados))
		self.assertEqual({f["Estado"] for f in filas}, {"Procesado", "Rechazado"})
		self.assertEqual([(r.tipo, r.emitidos) for r in d.resumen], [("01 · Factura electrónica", 2)])
		# La bitácora prueba qué ZIP se entregó.
		linea = frappe.get_last_doc("Bitacora DTE", {"tipo": "Descarga de un período"})
		hashes = json.loads(linea.detalle)["archivos"]
		self.assertEqual(linea.usuario, self.administrador)
		self.assertEqual(
			hashes,
			{
				d.zips[0].nombre: archivos.sha256(self.zip(d).read_bytes()),
				"indice.csv": archivos.sha256(indice),
			},
		)
		self.assertEqual(d.zips[0].sha256, hashes[d.zips[0].nombre])
		((quien, _, texto),) = [tuple(a.values()) for a in self.avisos(d)]
		self.assertEqual(quien, self.administrador)
		self.assertIn("DTE-PANEL-03: ", texto)

	def test_el_detalle_se_busca_y_se_lee_por_paginas(self):
		dtes = [self.emitida(), self.emitida(), self.emitida("DATO INVALIDO")]
		d = self.pedir()
		with como(self.administrador), patch.object(descarga, "POR_PAGINA", 2):
			primera, segunda = descarga.detalle(d.name), descarga.detalle(d.name, pagina=1)
			self.assertEqual((primera["total"], len(primera["filas"]), len(segunda["filas"])), (3, 2, 1))
			self.assertEqual({f["codigo"] for f in primera["filas"] + segunda["filas"]}, set(dtes))
			(una,) = descarga.detalle(d.name, buscar=dtes[0].lower())["filas"]
			self.assertTrue(una["archivo"].endswith(f"/{dtes[0]}.json"))
			self.assertEqual(descarga.detalle(d.name, tipo="Evento de Retorno")["total"], 0)
			self.assertFalse(primera["repetir"])

	def test_bajar_el_zip_y_el_csv_queda_en_la_bitacora(self):
		self.emitida()
		d = self.pedir()
		with como(self.administrador):
			with patch.object(descarga, "send_private_file", return_value=frappe._dict(headers={})) as enviar:
				descarga.bajar_zip(d.name, d.zips[0].nombre)
			enviar.assert_called_once_with(f"{descarga.CARPETA}/{d.name}/{d.zips[0].nombre}")
			descarga.bajar_indice(d.name)
		with zipfile.ZipFile(self.zip(d)) as z:
			self.assertEqual(frappe.local.response.filecontent, z.read("indice.csv"))
		lineas = frappe.get_all(
			"Bitacora DTE", {"tipo": "Descarga de archivo", "usuario": self.administrador}, "detalle"
		)
		bajados = {json.loads(l.detalle)["archivo"] for l in lineas if d.name in l.detalle}
		self.assertEqual(bajados, {d.zips[0].nombre, "indice.csv"})

	def test_un_archivo_alterado_y_uno_que_falta_no_van_en_el_zip(self):
		dte = self.emitida()
		self._alterar(self._url(dte, f"{dte}.json"))
		Path(frappe.get_doc("File", {"file_url": self._url(dte, f"{dte}.jws")}).get_full_path()).unlink()
		d = self.pedir()
		self.assertEqual((d.estado, d.diferencias, d.cantidad), ("Con diferencias", 2, 1))
		self.assertEqual(
			{(x.archivo, x.motivo) for x in d.lista_de_diferencias},
			{(f"{dte}.json", "No coincide con la bitácora"), (f"{dte}.jws", "No está")},
		)
		with zipfile.ZipFile(self.zip(d)) as z:
			self.assertFalse(
				[n for n in z.namelist() if n.endswith((".json", ".jws")) and "respuesta" not in n]
			)
		textos = {a.for_user: a.email_content for a in self.avisos(d) if "PANEL-04" in a.email_content}
		self.assertIn(self.administrador, textos)
		self.assertIn("1 archivo no está en el servidor y 1 no coincide", textos[self.administrador])

	def test_un_dte_sin_archivos_tambien_esta_en_el_indice(self):
		"""Uno por emitir todavía no los tiene; a uno con sello que los perdió le faltan."""
		completo, sin_filas = self.emitida(), self.emitida()
		with mh():
			por_emitir = self.validada().dte
		frappe.db.delete("DTE Archivo", {"parent": sin_filas})
		d = self.pedir()
		self.assertEqual((d.estado, d.cantidad, d.diferencias), ("Con diferencias", 3, 1))
		self.assertEqual([(r.tipo, r.emitidos) for r in d.resumen], [("01 · Factura electrónica", 3)])
		(falta,) = d.lista_de_diferencias
		self.assertEqual(
			(falta.documento, falta.archivo, falta.motivo), (sin_filas, f"{sin_filas}.json", "No está")
		)
		with como(self.administrador):
			filas = {f["codigo"]: f for f in descarga.detalle(d.name)["filas"]}
		self.assertEqual({c for c, f in filas.items() if not f["archivo"]}, {sin_filas, por_emitir})
		self.assertTrue(filas[completo]["sha256"])

	def test_lo_recibido_va_en_sus_carpetas_y_se_cuenta_aparte(self):
		emitido, recibido, exterior = self.emitida(), self.recibido(), self.del_exterior()
		d, mes = self.pedir(), self.mes[:7].replace("-", "/")
		self.assertEqual((d.estado, d.cantidad, d.incluye), ("Completa", 3, "Emitidos y recibidos"))
		with zipfile.ZipFile(self.zip(d)) as z:
			nombres = z.namelist()
		self.assertIn(f"emitidos/{mes}/{emitido}.json", nombres)
		self.assertIn(f"recibidos/{mes}/{CODIGO}.json", nombres)
		self.assertIn(f"recibidos-sin-dte/{mes}/{exterior}.pdf", nombres)
		self.assertEqual(
			[(r.tipo, r.emitidos, r.recibidos) for r in d.resumen],
			[
				("01 · Factura electrónica", 1, 0),
				("03 · Comprobante de crédito fiscal electrónico", 0, 1),
				("Factura del exterior", 0, 1),
			],
		)
		with como(self.administrador):
			filas = {f["registro"]: f for f in descarga.detalle(d.name, sentido="Recibido")["filas"]}
		self.assertEqual(set(filas), {recibido, exterior})
		self.assertEqual((filas[exterior]["codigo"], filas[exterior]["moneda"]), ("", "EUR"))
		self.assertEqual(filas[recibido]["codigo"], CODIGO)

	def test_se_pide_solo_lo_recibido_o_solo_lo_emitido(self):
		self.emitida()
		with self.assertRaisesRegex(frappe.ValidationError, "no tiene documentos"):
			self.pedir(incluye="Recibidos")
		self.recibido()
		exterior = self.del_exterior()
		self.assertEqual([self.pedir(incluye=i).cantidad for i in ("Recibidos", "Emitidos")], [2, 1])
		self.assertEqual([m["value"] for m in descarga.meses(EMPRESA, "Producción")], [self.mes])
		# Lo que no es un DTE no tiene ambiente: va con cualquiera de los dos.
		d = self.pedir(ambiente="Producción")
		self.assertEqual([r.tipo for r in d.resumen], ["Factura del exterior"])
		frappe.db.delete("DTE Archivo", {"parent": exterior})
		d = self.pedir(incluye="Recibidos")
		self.assertEqual([x.archivo for x in d.lista_de_diferencias], [f"{exterior}.pdf"])
		with self.assertRaisesRegex(frappe.ValidationError, "Elige"):
			self.pedir(incluye="otro")

	def test_un_periodo_sin_dte_no_se_pide(self):
		self.emitida()
		with como(self.administrador), self.assertRaises(frappe.ValidationError) as cm:
			descarga.pedir(EMPRESA, "2026-02-01", "2026-02-01")
		self.assertIn("Ese período no tiene documentos", str(cm.exception))

	def test_ni_el_zip_ni_el_indice_cambiados_se_entregan(self):
		self.emitida()
		d = self.pedir()
		self.zip(d).write_bytes(b"otro")
		self._alterar(d.indice)
		with como(self.administrador):
			for bajar in (
				lambda: descarga.bajar_zip(d.name, d.zips[0].nombre),
				lambda: descarga.bajar_indice(d.name),
				lambda: descarga.detalle(d.name),
			):
				with self.assertRaises(frappe.ValidationError) as cm:
					bajar()
				self.assertIn("DTE-ARCH-03", str(cm.exception))

	def test_a_las_24_horas_se_borra_el_zip_y_queda_el_detalle(self):
		self.emitida()
		d = self.pedir()
		descarga.limpiar()
		self.assertTrue(self.zip(d).exists())
		frappe.db.set_value("ZIP de Descarga DTE", d.zips[0].name, "se_borra_el", now_datetime())
		with como(self.administrador):  # aunque todavía no haya pasado la limpieza de cada hora
			self.assertRaises(frappe.ValidationError, descarga.bajar_zip, d.name, d.zips[0].nombre)
		descarga.limpiar()
		self.assertFalse(self.zip(d).parent.exists())
		d.reload()
		self.assertEqual((d.con_zip, d.zips[0].borrado), (0, 1))
		with como(self.administrador):
			detalle = descarga.detalle(d.name)
			self.assertEqual((detalle["total"], detalle["repetir"]), (1, True))
			descarga.bajar_indice(d.name)
			otra = descarga.repetir(d.name)
		self.assertNotEqual(otra, d.name)
		self.assertEqual(frappe.db.get_value(DT, otra, "desde"), d.desde)

	def test_un_trabajo_cortado_queda_interrumpido_y_sin_restos(self):
		self.emitida()
		with como(self.administrador):
			nombre = descarga.pedir(EMPRESA, self.mes, self.mes)
			self.assertEqual(descarga.pedir(EMPRESA, self.mes, self.mes), nombre)  # no se pide dos veces
			frappe.db.commit()
		lleno = OSError(errno.ENOSPC, "No space left on device")
		with patch.object(descarga, "_terminar_descarga", side_effect=lleno), self.assertRaises(OSError):
			descarga.preparar(nombre)
		d = frappe.get_doc(DT, nombre)
		self.assertEqual((d.estado, d.motivo), ("Interrumpida", reglas.SIN_ESPACIO_LIBRE))
		self.assertFalse(Path(frappe.get_site_path("private", descarga.CARPETA, nombre)).exists())
		self.assertEqual([a.for_user for a in self.avisos(d)], [self.administrador])
		descarga.preparar(nombre)  # un reintento de la cola no lo revive
		self.assertEqual(frappe.db.get_value(DT, nombre, "estado"), "Interrumpida")

	def test_un_trabajo_que_el_servidor_mato_no_se_queda_en_proceso(self):
		self.emitida()
		with como(self.administrador):
			nombre = descarga.pedir(EMPRESA, self.mes, self.mes)
		with patch.object(descarga, "is_job_enqueued", return_value=False):
			descarga.limpiar()
			self.assertEqual(frappe.db.get_value(DT, nombre, "estado"), "En proceso")  # recién pedido
			frappe.db.set_value(DT, nombre, "creation", add_to_date(now_datetime(), minutes=-6))
			descarga.limpiar()
		self.assertEqual(
			frappe.db.get_value(DT, nombre, ["estado", "motivo"]), ("Interrumpida", reglas.CORTADA)
		)

	def test_sin_espacio_no_empieza(self):
		self.emitida()
		with como(self.administrador), patch.object(descarga, "_libres", return_value=10):
			with self.assertRaises(frappe.ValidationError) as cm:
				descarga.pedir(EMPRESA, self.mes, self.mes)
		self.assertIn("DTE-PANEL-05", str(cm.exception))
		self.assertFalse(frappe.db.exists(DT, {"empresa": EMPRESA, "estado": "En proceso"}))

	def test_mas_de_mil_documentos_van_en_varios_zip_con_el_mismo_indice(self):
		dtes = {self.emitida(), self.emitida(), self.emitida()}
		with patch.object(reglas, "DOCUMENTOS_POR_ZIP", 2):
			d = self.pedir()
		self.assertEqual((len(d.zips), d.cantidad), (2, 3))
		dentro, indices = set(), set()
		for n in range(2):
			with zipfile.ZipFile(self.zip(d, n)) as z:
				indices.add(z.read("indice.csv"))
				dentro |= {Path(f).stem for f in z.namelist() if f.endswith(".json") and "respuesta" not in f}
		self.assertEqual((dentro, len(indices)), (dtes, 1))

	def test_nadie_mas_entra_ni_cambia_ni_borra(self):
		self.emitida()
		d = self.pedir()
		archivo = frappe.get_doc("File", {"file_url": d.indice})
		usuario("cajero.descarga@example.com", ["Sales User"])
		with como("cajero.descarga@example.com"):
			for prohibido in (
				lambda: descarga.meses(EMPRESA),
				lambda: descarga.pedir(EMPRESA, self.mes, self.mes),
				lambda: descarga.probar_respaldo(EMPRESA, self.mes),
				lambda: descarga.detalle(d.name),
				lambda: descarga.bajar_indice(d.name),
				lambda: descarga.bajar_zip(d.name, d.zips[0].nombre),
				lambda: frappe.get_list(DT),
			):
				self.assertRaises(frappe.PermissionError, prohibido)
		with como(self.administrador):
			self.assertRaises(frappe.PermissionError, frappe.delete_doc, DT, d.name)
			self.assertRaises(frappe.PermissionError, frappe.get_doc(DT, d.name).save)
		self.assertRaises(frappe.PermissionError, frappe.delete_doc, DT, d.name)
		self.assertRaises(frappe.PermissionError, archivo.delete)
		with patch.object(frappe.local, "request", frappe._dict(path=d.indice), create=True):
			self.assertRaises(frappe.PermissionError, archivos.bloquear_descarga_directa)

	def test_quien_solo_ve_otra_empresa_no_ve_esta(self):
		self.emitida()
		d = self.pedir()
		otra = frappe.db.get_value("Company", {"name": ["!=", EMPRESA]})
		permiso = frappe.get_doc(
			{"doctype": "User Permission", "user": self.administrador, "allow": "Company", "for_value": otra}
		).insert(ignore_permissions=True)
		try:
			with como(self.administrador):
				self.assertEqual(frappe.get_list(DT), [])
				self.assertRaises(frappe.PermissionError, descarga.detalle, d.name)
				self.assertRaises(frappe.PermissionError, descarga.pedir, EMPRESA, self.mes, self.mes)
		finally:
			permiso.delete(ignore_permissions=True)

	def test_los_meses_que_se_ofrecen_son_los_que_tienen_dte(self):
		dte = self.emitida()
		self.assertEqual([m["value"] for m in descarga.meses(EMPRESA)], [self.mes])
		frappe.db.set_value("DTE", dte, "fecha_emision", "2026-02-10")
		self.assertEqual(descarga.meses(EMPRESA), [{"value": "2026-02-01", "label": "Febrero de 2026"}])
		self.assertEqual(descarga.meses(EMPRESA, "Producción"), [])


class TestPruebaDelRespaldo(CasoDeDescarga):
	def probar(self):
		with como(self.administrador):
			nombre = descarga.probar_respaldo(EMPRESA, self.mes)
			frappe.db.commit()
			descarga.probar(nombre)
		return frappe.get_doc(DT, nombre)

	def _fila(self):
		return next(f for f in panel.estado(EMPRESA) if f.dato == "Prueba del respaldo")

	def test_sin_copia_externa_no_se_ofrece_ni_se_acepta(self):
		self.assertEqual((self._fila().situacion, self._fila().accion), ("Sin copia externa", None))
		self.emitida()
		with self.assertRaises(frappe.ValidationError) as cm:
			descarga.probar_respaldo(EMPRESA, self.mes)
		self.assertIn("no tiene copia externa", str(cm.exception))

	def test_lee_el_mes_completo_sin_diferencias(self):
		with s3():
			dte = self.emitida()
			self.assertEqual(self._fila().situacion, "Nunca se ha hecho")
			conservacion.copiar(dte)
			d = self.probar()
			self.assertEqual(
				(d.estado, d.cantidad), ("Completa", frappe.db.count("DTE Archivo", {"parent": dte}))
			)
			self.assertEqual(self._fila().situacion, "Sin diferencias")
			self.assertEqual(self._fila().enlace, (DT, d.name))
		self.assertFalse(d.zips or d.indice)
		linea = frappe.get_last_doc("Bitacora DTE", {"tipo": "Prueba del respaldo"})
		self.assertEqual((linea.resultado, linea.usuario), ("Correcto", self.administrador))
		self.assertIn("sin diferencias", self.avisos(d)[0].email_content)

	def test_dice_lo_que_falta_y_lo_que_cambio(self):
		with s3() as cliente:
			dte = self.emitida()
			conservacion.copiar(dte)
			claves = dict(frappe.get_all("DTE Archivo", {"parent": dte}, ["nombre", "clave"], as_list=True))
			cliente.put_object(Bucket="dte-prueba", Key=claves[f"{dte}.json"], Body=b"otro")
			cliente.delete_object(Bucket="dte-prueba", Key=claves[f"{dte}.jws"])
			d = self.probar()
			self.assertEqual((self._fila().situacion, self._fila().color), ("2 diferencias", "red"))
		self.assertEqual(
			{(x.archivo, x.motivo) for x in d.lista_de_diferencias},
			{(f"{dte}.json", "No coincide con la bitácora"), (f"{dte}.jws", "No está")},
		)

	def test_tambien_lee_lo_recibido(self):
		with s3():
			recibido, exterior = self.recibido(), self.del_exterior()
			conservacion.copiar(recibido)
			d = self.probar()
			self.assertEqual((d.cantidad, d.diferencias), (2, 1))
			self.assertEqual(d.lista_de_diferencias[0].documento, exterior)
			conservacion.copiar(exterior)
			self.assertEqual(self.probar().estado, "Completa")

	def test_un_dte_con_sello_que_perdio_sus_archivos_es_una_diferencia(self):
		with s3():
			dte = self.emitida()
			conservacion.copiar(dte)
			frappe.db.delete("DTE Archivo", {"parent": dte})
			d = self.probar()
		self.assertEqual((d.estado, d.diferencias), ("Con diferencias", 1))
		self.assertEqual(d.lista_de_diferencias[0].archivo, f"{dte}.json")

	def test_si_la_copia_no_responde_queda_interrumpida_y_dice_por_que(self):
		with s3() as cliente:
			self.emitida()
			cliente.delete_bucket(Bucket="dte-prueba")
			self.assertRaises(Exception, self.probar)
		d = frappe.get_last_doc(DT)
		self.assertEqual(d.estado, "Interrumpida")
		self.assertIn("No existe el contenedor «dte-prueba»", d.motivo)
