"""ESP-007: una factura de venta validada llega a DTE Procesado, con sus archivos, su representación gráfica, su correo y
una bitácora que pasa la verificación. El MH se simula: ninguna prueba sale a la red."""

import datetime
import json
from unittest.mock import patch

import frappe

from erpnext_dte_sv import (
	archivos,
	bitacora,
	conservacion,
	datos,
	emision,
	entrega,
	impresion,
	resumen,
	retencion,
	verificacion,
)
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import fe
from erpnext_dte_sv.tests.simulador_mh import SimuladorMH, mh
from erpnext_dte_sv.tests.utils import (
	CUENTA_DE_LA_EMPRESA,
	EMPRESA,
	PruebaFactura,
	cuenta_de_la_empresa,
	datos_mh,
	establecimiento,
	factura,
	mensaje,
	s3,
)


class TestPuntaAPunta(PruebaFactura):
	def test_factura_sellada_con_archivos_pdf_correo_y_bitacora(self):
		si = self.validada()
		self.assertEqual(si.dte_estado, "Pendiente")
		with mh() as recepcion:
			emision.emitir(si.dte)
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		self.assertEqual(dte.sello, recepcion.sellados[dte.name])
		self.assertTrue(dte.numero_control.startswith("DTE-01-M001P001-"))
		enviado = recepcion.recibidos[0]
		self.assertEqual(
			(enviado["ambiente"], enviado["tipoDte"], enviado["codigoGeneracion"]), ("00", "01", dte.name)
		)

		entrega.generar_y_entregar(dte.name)
		guardados = {a.nombre for a in frappe.get_doc("DTE", dte.name).archivos}
		self.assertEqual(
			guardados,
			{f"{dte.name}.jws", f"{dte.name}-respuesta.json", f"{dte.name}.json", f"{dte.name}.pdf"},
		)
		# El Archivo DTE lleva la firma y el sello (NCT Anexo I 4.1).
		archivo_dte = json.loads(archivos.leer(dte.name, f"{dte.name}.json"))
		self.assertEqual(archivo_dte["selloRecibido"], recepcion.sellados[dte.name])
		self.assertTrue(archivo_dte["firmaElectronica"].count(".") == 2)
		pdf = archivos.leer(dte.name, f"{dte.name}.pdf")
		self.assertTrue(pdf.startswith(b"%PDF"))
		# ESP-007: menos de 60 KB con Chrome 158; con Chrome 133 el mismo PDF pesa unos 150 KB.
		limite = 200 if (impresion.version_chrome() or "").startswith("133.") else 60
		self.assertLess(len(pdf), limite * 1024)

		# Correo en cola con los dos archivos; la constancia llega cuando sale.
		dte.reload()
		self.assertEqual(dte.estado_entrega, "Pendiente de envío")
		cola = frappe.get_doc("Email Queue", dte.correo_cola)
		for adjunto in (f"{dte.name}.json", f"{dte.name}.pdf"):
			self.assertIn(f'filename="{adjunto}"', cola.message)
		frappe.db.set_value("Email Queue", cola.name, "status", "Sent")
		entrega.revisar_constancias()
		self.assertEqual(frappe.db.get_value("DTE", dte.name, "estado_entrega"), "Enviado")

		tipos = frappe.get_all("Bitacora DTE", filters={"dte": dte.name}, pluck="tipo", order_by="numero asc")
		self.assertEqual(
			tipos,
			["Generación", "Firma", "Transmisión", "Respuesta del MH", "Representación gráfica", "Entrega"],
		)
		self.assertEqual(verificacion.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})
		si.reload()
		self.assertEqual((si.dte_estado, si.dte_numero_control), ("Procesado", dte.numero_control))

		# Ya enviado por correo, sus archivos se siguen imprimiendo, descargando y reenviando.
		self.assertEqual(archivos.entregar(dte.name, f"{dte.name}.pdf"), pdf)
		archivos.descargar(dte.name, f"{dte.name}.json")
		self.assertEqual(json.loads(frappe.local.response.filecontent), archivo_dte)
		entrega.reenviar(dte.name, "otro@example.com")
		self.assertNotEqual(frappe.db.get_value("DTE", dte.name, "correo_cola"), cola.name)

	def test_los_formularios_abiertos_se_enteran_del_sello(self):
		si = self.validada()
		with mh(), patch.object(frappe, "publish_realtime") as avisar:
			emision.emitir(si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Procesado")
		avisados = {
			(a.kwargs["doctype"], a.kwargs["docname"])
			for a in avisar.call_args_list
			if a.args[0] == "dte_actualizado"
		}
		self.assertEqual(avisados, {(si.doctype, si.name), ("DTE", si.dte)})

	def test_el_dte_se_firma_con_la_copia_tomada_al_validar(self):
		si = self.validada()
		copia = rd.leer(frappe.db.get_value("DTE", si.dte, "documento_validado"))
		# Cambios en la empresa, el cliente y el artículo después de validar no llegan al DTE.
		nombre = frappe.db.get_value("Company", EMPRESA, "company_name")
		tipo = frappe.db.get_value("Item", si.items[0].item_code, "dte_tipo_item")
		frappe.db.set_value("Company", EMPRESA, "company_name", "Otra Razón Social")
		frappe.db.set_value("Customer", si.customer, "customer_name", "Otro Cliente")
		frappe.db.set_value("Item", si.items[0].item_code, "dte_tipo_item", None)
		try:
			with mh():
				emision.emitir(si.dte)
		finally:
			frappe.db.set_value("Company", EMPRESA, "company_name", nombre)
			frappe.db.set_value("Customer", si.customer, "customer_name", si.customer_name)
			frappe.db.set_value("Item", si.items[0].item_code, "dte_tipo_item", tipo)
			frappe.db.commit()
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		firmado = json.loads(archivos.leer(dte.name, f"{dte.name}.json"))
		for parte in ("emisor", "receptor", "cuerpoDocumento", "resumen"):
			self.assertEqual(rd.compacto(firmado[parte]), rd.compacto(copia[parte]))
		self.assertEqual(firmado["identificacion"]["numeroControl"], dte.numero_control)
		self.assertTrue(
			frappe.get_all(
				"Bitacora DTE",
				filters={"dte": dte.name, "tipo": "Generación", "detalle": ["like", "%copia_sha256%"]},
			)
		)

	def test_rechazo_y_correccion_con_el_mismo_codigo(self):
		si = self.validada()
		rechazo = SimuladorMH().rechazar_recepcion("020", "[resumen.totalPagar] CALCULO INCORRECTO")
		with mh(rechazo):
			emision.emitir(si.dte)
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Rechazado")
		self.assertTrue(dte.corregir_hasta)
		si.reload()
		si.cancel()
		corregida = frappe.copy_doc(si)
		corregida.docstatus = 0
		corregida.amended_from = si.name
		corregida.contact_email = "nuevo@example.com"  # el rechazo más común: un correo mal escrito
		corregida.insert()
		corregida.submit()
		frappe.db.commit()
		corregida.reload()
		self.assertEqual(corregida.dte, dte.name)  # mismo código de generación
		with mh() as recepcion:
			emision.emitir(dte.name)
		dte.reload()
		self.assertEqual(dte.estado, "Procesado")
		self.assertEqual(recepcion.recibidos[0]["codigoGeneracion"], dte.name)
		nombres = {a.nombre for a in dte.archivos}
		self.assertIn(f"{dte.name}-rechazado-1.jws", nombres)
		self.assertEqual(dte.correo_receptor, "nuevo@example.com")

	def test_rechazo_004_corrige_con_codigo_y_numero_nuevos(self):
		si = self.validada()
		with mh(
			SimuladorMH().rechazar_recepcion(
				"004", "[identificacion.numeroControl] YA EXISTE UN REGISTRO CON ESE VALOR"
			)
		):
			emision.emitir(si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Rechazado")
		corregida = self.corregir(si)
		self.assertNotEqual(corregida.dte, si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "dte_nuevo"), corregida.dte)

	def corregir(self, si, **valores):
		si.reload()
		si.cancel()
		corregida = frappe.copy_doc(si)
		corregida.update({"docstatus": 0, "amended_from": si.name, **valores})
		corregida.insert()
		corregida.submit()
		frappe.db.commit()
		corregida.reload()
		return corregida

	def test_no_se_cancela_un_dte_procesado(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		si.reload()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.cancel()
		self.assertIn("DTE-ORIGEN-02", mensaje(cm))

	def test_archivo_alterado_no_se_entrega(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		entrega.generar_y_entregar(si.dte)
		fila = frappe.db.get_value("DTE Archivo", {"parent": si.dte, "nombre": f"{si.dte}.pdf"}, "archivo")
		ruta = frappe.get_doc("File", {"file_url": fila}).get_full_path()
		with open(ruta, "ab") as f:
			f.write(b"x")
		with self.assertRaises(frappe.ValidationError) as cm:
			archivos.entregar(si.dte, f"{si.dte}.pdf")
		self.assertIn("DTE-ARCH-03", mensaje(cm))

	def test_bitacora_alterada_se_detecta(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		linea = frappe.get_all(
			"Bitacora DTE", filters={"dte": si.dte, "tipo": "Firma"}, fields=["name", "numero"]
		)[0]
		frappe.db.set_value("Bitacora DTE", linea.name, "resultado", "Error", update_modified=False)
		self.assertEqual(bitacora.verificar(EMPRESA), linea.numero)

	def test_linea_cambiada_despues_de_verificada_la_ve_la_revision_completa(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		frappe.db.commit()
		self.assertIsNone(bitacora.verificar(EMPRESA))  # diaria: deja todo verificado
		linea = frappe.get_all(
			"Bitacora DTE", filters={"dte": si.dte, "tipo": "Firma"}, fields=["name", "numero"]
		)[0]
		frappe.db.set_value("Bitacora DTE", linea.name, "resultado", "Error", update_modified=False)
		self.assertIsNone(bitacora.verificar(EMPRESA))  # la diaria ya no mira atrás
		with patch.object(bitacora, "PARTE", 2):  # por partes, cruzando el límite entre partes
			self.assertEqual(bitacora.verificar(EMPRESA, completa=True), linea.numero)
		verificacion.verificar_y_avisar(EMPRESA, "Administrator")
		self.assertTrue(
			frappe.db.exists(
				"Notification Log",
				{
					"for_user": "Administrator",
					"subject": ["like", "Verificación de la bitácora%"],
					"email_content": ["like", "DTE-BIT-01%"],
				},
			)
		)
		# La semanal no corre en el trabajo del programador (cola default, 300 s): encola una completa por empresa en long.
		encolados = []
		with patch.object(bitacora.frappe, "enqueue", lambda *a, **kw: encolados.append((a, kw))):
			verificacion.verificacion_semanal()
		((a, kw),) = encolados
		self.assertEqual(
			(a[0], kw["queue"], kw["timeout"], kw["empresa"]),
			("erpnext_dte_sv.verificacion.verificacion_completa", "long", 3600, EMPRESA),
		)
		verificacion.verificacion_completa(EMPRESA)
		ultima = frappe.get_all(
			"Bitacora DTE",
			filters={"tipo": "Verificación de la bitácora"},
			fields=["detalle"],
			order_by="creation desc, numero desc",
			limit=1,
		)[0]
		self.assertTrue(json.loads(ultima.detalle)["completa"])

	def test_aviso_si_pasan_mas_de_8_dias_sin_verificacion_completa(self):
		verificacion.verificacion_completa(EMPRESA)
		asunto = {"subject": "[DTE-BIT-03] Bitácora sin verificación completa", "document_name": EMPRESA}
		frappe.db.delete("Notification Log", asunto)
		ahora = bitacora.ahora_sv()
		with patch.object(bitacora, "ahora_sv", return_value=ahora + datetime.timedelta(days=7)):
			verificacion._avisar_si_falta_completa(EMPRESA)
		self.assertFalse(frappe.db.exists("Notification Log", asunto))
		with patch.object(bitacora, "ahora_sv", return_value=ahora + datetime.timedelta(days=9)):
			verificacion._avisar_si_falta_completa(EMPRESA)
		self.assertTrue(
			frappe.db.exists("Notification Log", {**asunto, "email_content": ["like", "DTE-BIT-03%"]})
		)

	def test_resumen_diario_enviado_y_anotado(self):
		antes = frappe.db.get_value(
			"Emisor DTE", EMPRESA, ["resumen_diario", "resumen_enviado"], as_dict=True
		)
		self.addCleanup(frappe.db.set_value, "Emisor DTE", EMPRESA, antes, update_modified=False)
		frappe.db.set_value(
			"Emisor DTE", EMPRESA, {"resumen_diario": 1, "resumen_enviado": None}, update_modified=False
		)
		mediodia, enviados = bitacora.ahora_sv().replace(hour=12), []
		with (
			patch.object(resumen, "ahora_sv", return_value=mediodia),
			patch.object(resumen.frappe, "sendmail", lambda **kw: enviados.append(kw)),
		):
			resumen.enviar_resumenes()
		self.assertIn("Resumen de integridad DTE", enviados[0]["subject"])
		self.assertEqual(enviados[0]["sender"], "facturas@example.com")
		self.assertIn("Verificación de la bitácora", enviados[0]["message"])
		ayer = mediodia.date() - datetime.timedelta(days=1)
		self.assertEqual(frappe.db.get_value("Emisor DTE", EMPRESA, "resumen_enviado"), ayer)
		self.assertTrue(
			frappe.db.exists(
				"Bitacora DTE", {"cadena": EMPRESA, "tipo": "Resumen diario", "resultado": "Correcto"}
			)
		)

	def test_resumen_diario_con_los_numeros_de_cada_serie(self):
		dia = datetime.date(2026, 3, 4)
		otro = establecimiento(codigo="S001").name
		numeros = (
			("DTE-03-M001P001-000000000000198", "Producción", self.est.name),
			("DTE-01-M001P001-000000000000199", "Producción", self.est.name),
			("DTE-01-S001P001-000000000000200", "Producción", otro),
			("DTE-01-M001P001-000000000000007", "Pruebas", self.est.name),
		)
		for n, (numero, ambiente, est) in enumerate(numeros):
			frappe.get_doc(
				{
					"doctype": "DTE",
					"name": f"RESUMEN-{n}",
					"codigo_generacion": f"RESUMEN-{n}",
					"clase": "Documento",
					"empresa": EMPRESA,
					"fecha_emision": dia,
					"numero_control": numero,
					"ambiente": ambiente,
					"establecimiento": est,
				}
			).db_insert()
		ccf, fe, fe_s001, prueba = (numero for numero, *_ in numeros)
		rotulo = "Primer y último número de control"
		_, cuerpo = resumen.contenido(EMPRESA, dia, {})
		self.assertIn(f"{rotulo}, Producción</td><td><b>{ccf} · {fe_s001}</b>", cuerpo)
		self.assertIn(f"{rotulo}, Pruebas</td><td><b>{prueba} · {prueba}</b>", cuerpo)
		frappe.db.set_value("Emisor DTE", EMPRESA, "numeracion", "Uno por establecimiento")
		_, cuerpo = resumen.contenido(EMPRESA, dia, {})
		self.assertIn(f"{rotulo}, Producción, M001</td><td><b>{ccf} · {fe}</b>", cuerpo)
		self.assertIn(f"{rotulo}, Producción, S001</td><td><b>{fe_s001} · {fe_s001}</b>", cuerpo)
		_, cuerpo = resumen.contenido(EMPRESA, dia - datetime.timedelta(days=1), {})
		self.assertIn(f"{rotulo}</td><td><b>— · —</b>", cuerpo)

	def test_sin_cuenta_de_correo_saliente(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		frappe.db.set_value(
			"Email Account", "Facturas DTE Prueba", {"enable_outgoing": 0, "default_outgoing": 0}
		)
		entrega.generar_y_entregar(si.dte)
		self.assertEqual(
			frappe.db.get_value("DTE", si.dte, ["estado", "estado_entrega"]), ("Procesado", "Error al enviar")
		)

	def test_el_dte_sale_por_la_cuenta_de_la_empresa_aunque_haya_predeterminada(self):
		cuenta_de_la_empresa()
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		entrega.generar_y_entregar(si.dte)
		cola = frappe.db.get_value("DTE", si.dte, "correo_cola")
		self.assertEqual(frappe.db.get_value("Email Queue", cola, "email_account"), CUENTA_DE_LA_EMPRESA)

	def test_nit_fijo_cuando_la_empresa_ya_emitio(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		# Sin certificado cargado, para que no responda antes DTE-EMISOR-04.
		frappe.db.set_value(
			"Emisor DTE", EMPRESA, {"certificado_cargado": None, "certificado_cargado_produccion": None}
		)
		empresa = frappe.get_doc("Company", EMPRESA)
		empresa.tax_id = "0614-010190-101-2"
		with self.assertRaises(frappe.ValidationError) as cm:
			empresa.save()
		self.assertIn("DTE-EMISOR-06", mensaje(cm))

	def test_ficha_tecnica_del_conector(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		html = frappe.get_print("Emisor DTE", EMPRESA, "Ficha técnica del conector")
		for texto in (
			"Ficha técnica del conector",
			"Configuración del emisor",
			"Sin copia externa",
			"tipoModelo",
			"Bitácora: última línea de cada día",
			"Impresa el",
		):
			self.assertIn(texto, html)

	def test_formato_sin_leyenda_se_avisa(self):
		nombre = "Factura beta de prueba DTE"
		if not frappe.db.exists("Print Format", nombre):
			frappe.get_doc(
				{
					"doctype": "Print Format",
					"name": nombre,
					"doc_type": "Sales Invoice",
					"module": "DTE SV",
					"standard": "No",
					"custom_format": 1,
					"print_format_type": "Jinja",
					"html": "<p>x</p>",
					"pdf_generator": "WeasyPrint",
				}
			).db_insert()  # un formato antiguo: v16 ya no deja crearlo así
		try:
			self.assertIn(f"Formato «{nombre}»", impresion.formato_mh_html(EMPRESA))
		finally:
			frappe.delete_doc("Print Format", nombre, ignore_permissions=True, force=True)

	def test_rol_asignado_y_retirado_queda_en_la_cadena_del_sitio(self):
		from erpnext_dte_sv.tests.utils import administrador_dte

		usuario = frappe.get_doc("User", administrador_dte())
		usuario.set("roles", [])
		usuario.save()
		frappe.db.commit()  # la bitácora se escribe al confirmar la transacción
		usuario.append("roles", {"role": "Administrador DTE"})
		usuario.save()
		frappe.db.commit()
		lineas = frappe.get_all(
			"Bitacora DTE",
			filters={"cadena": bitacora.SITIO, "tipo": ["in", ["Rol asignado", "Rol retirado"]]},
			fields=["tipo", "detalle"],
			order_by="numero desc",
			limit=2,
		)
		self.assertEqual([x.tipo for x in lineas], ["Rol asignado", "Rol retirado"])
		self.assertEqual(json.loads(lineas[0].detalle)["rol"], "Administrador DTE")


class TestAlValidar(PruebaFactura):
	def test_fecha_distinta_de_hoy(self):
		si = factura(posting_date=frappe.utils.add_days(bitacora.ahora_sv().date(), -1))
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-FECHA-01", mensaje(cm))

	def test_condicion_con_anticipos_automaticos(self):
		"""ERPNext asigna los anticipos después de calcular el saldo: USD 50.00 y luego USD 200.00 a una venta de USD 100.00."""
		filtros = {"company": EMPRESA, "account_currency": "INR"}
		frappe.db.set_value("Account", filtros, "account_currency", "USD")
		frappe.clear_cache(doctype="Account")
		vistas = []
		for monto in (50, 200):
			self.anticipo(monto)
			si = factura()
			si.allocate_advances_automatically = 1
			si.insert()
			vistas.append((si.dte_condicion_operacion, si.outstanding_amount))
			si.submit()
			si.cancel()
		frappe.db.rollback()
		frappe.clear_cache(doctype="Account")
		self.assertEqual(vistas, [("3", 50), ("1", 0)])

	def anticipo(self, monto):
		frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Receive",
				"company": EMPRESA,
				"party_type": "Customer",
				"party": "_Test Customer",
				"posting_date": bitacora.ahora_sv().date(),
				"mode_of_payment": "Cash",
				"paid_from": "Debtors - _TC",
				"paid_to": "Cash - _TC",
				"paid_amount": monto,
				"received_amount": monto,
				"source_exchange_rate": 1,
				"target_exchange_rate": 1,
			}
		).insert().submit()

	def test_vence_hoy_con_saldo(self):
		si = factura()
		si.due_date = si.posting_date
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-FE-04", mensaje(cm))

	def test_retencion_del_uno_por_ciento(self):
		cuenta = frappe.get_all(
			"Account",
			filters={"company": EMPRESA, "is_group": 0, "root_type": "Asset"},
			pluck="name",
			limit=1,
		)[0]
		frappe.db.set_value("Emisor DTE", EMPRESA, "cuenta_iva_retenido", cuenta)
		frappe.db.set_value(
			"Customer",
			"_Test Customer",
			{
				"dte_gran_contribuyente": 1,
				"tax_id": "06140101901011",
				"dte_tipo_documento_identificacion": "36",
			},
		)
		try:
			si = factura(rate=113, qty=1)
			si.insert()
			fila = [t for t in si.taxes if t.description == retencion.RETENCION]
			self.assertEqual(len(fila), 1)
			self.assertEqual(rd.r(rd.Decimal(str(fila[0].tax_amount))), rd.Decimal("-1.00"))
			self.assertEqual(si.grand_total, 112)
		finally:
			frappe.db.set_value("Customer", "_Test Customer", "dte_gran_contribuyente", 0)

	def test_formato_del_mh_muestra_los_valores_fijos(self):
		html = impresion.formato_mh_html(EMPRESA)
		for campo in fe.FIJOS:
			self.assertIn(campo, html)
		self.assertIn("fe-f-v2.json", html)
		self.assertIn("Chrome que genera los PDF", html)

	def test_version_de_chrome_admitida_o_no(self):
		self.assertIn("admitida", impresion.texto_chrome("158.0.8127.88"))
		self.assertIn("NO admitida", impresion.texto_chrome("140.0.1.2"))
		self.assertIn("No se encontró", impresion.texto_chrome(None))
		self.assertRegex(impresion.version_chrome() or "", r"^\d+\.\d+\.\d+\.\d+$")


class TestCopiaExternaYEntrega(PruebaFactura):
	"""Copia externa con un S3 simulado (moto), PDF que no se genera y la caja sin rol DTE."""

	def test_correccion_y_bitacora_en_la_copia_externa(self):
		with s3() as cliente:
			si = self.validada()
			with mh(SimuladorMH().rechazar_recepcion("020", "[resumen.totalPagar] CALCULO INCORRECTO")):
				emision.emitir(si.dte)
			conservacion.copiar(si.dte)
			corregida = TestPuntaAPunta.corregir(self, si)
			with mh():
				emision.emitir(corregida.dte)
			entrega.generar_y_entregar(corregida.dte)
			conservacion.copiar(corregida.dte)
			filas = frappe.get_all(
				"DTE Archivo", filters={"parent": corregida.dte}, fields=["nombre", "copia", "clave"]
			)
			self.assertEqual({f.copia for f in filas}, {"Copiado"}, filas)
			claves = {f.nombre: f.clave for f in filas}
			# El firmado rechazado ya estaba copiado con el nombre original: conserva esa ruta. El nuevo usa otra, salvo
			# que se haya firmado en el mismo segundo: entonces es idéntico y reutiliza la misma ruta.
			hashes = {
				f.nombre: f.sha256
				for f in frappe.get_all(
					"DTE Archivo", filters={"parent": corregida.dte}, fields=["nombre", "sha256"]
				)
			}
			igual = hashes[f"{corregida.dte}-rechazado-1.jws"] == hashes[f"{corregida.dte}.jws"]
			self.assertTrue(claves[f"{corregida.dte}-rechazado-1.jws"].endswith(f"/{corregida.dte}.jws"))
			self.assertTrue(
				claves[f"{corregida.dte}.jws"].endswith(f"/{corregida.dte}{'' if igual else '-2'}.jws")
			)
			for f in filas:
				cliente.head_object(Bucket="dte-prueba", Key=f.clave)
			self.assertTrue(frappe.db.get_value("Emisor DTE", EMPRESA, "ultima_copia"))

			# Bitácora de hoy (como día cerrado), copiada una sola vez y comparada con su copia.
			hoy = bitacora.ahora_sv().date()
			nit = datos.nit(EMPRESA)
			conservacion.copiar_bitacora(EMPRESA, cliente, "dte-prueba", nit, hasta=hoy)
			clave = conservacion.reglas.ruta_bitacora(nit, hoy)
			cliente.head_object(Bucket="dte-prueba", Key=clave)
			self.assertEqual(
				json.loads(frappe.db.get_value("Emisor DTE", EMPRESA, "bitacora_externa"))["empresa"][
					"copiada"
				],
				str(hoy),
			)
			self.assertEqual(verificacion.verificar_todo(EMPRESA), {EMPRESA: None, bitacora.SITIO: None})
			cliente.put_object(
				Bucket="dte-prueba", Key=clave, Body=b"alterada", Metadata={"sha256": "0" * 64}
			)
			frappe.db.set_value(
				"Emisor DTE", EMPRESA, "bitacora_externa", json.dumps({"empresa": {"copiada": str(hoy)}})
			)
			self.assertEqual(verificacion.verificar_todo(EMPRESA).get("copia_externa"), [clave])
			conservacion.verificacion_diaria()  # con archivos copiados: lee una muestra sin caerse

	def test_pdf_que_no_se_genera_queda_a_la_vista_y_se_reintenta(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		with patch.object(entrega.representacion, "generar", side_effect=RuntimeError("Printing failed")):
			entrega.generar_y_entregar(si.dte)
			entrega.generar_y_entregar(si.dte)
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado_entrega"), "Sin representación gráfica")
		avisos = frappe.get_all(
			"Notification Log", filters={"subject": ["like", "[DTE-RG-01]%"]}, pluck="for_user"
		)
		self.assertEqual(len(avisos), len(set(avisos)))  # una vez por persona
		self.assertTrue(avisos)
		encolados = []
		frappe.db.set_value(
			"DTE", si.dte, "modified", frappe.utils.add_to_date(None, minutes=-10), update_modified=False
		)
		with patch.object(entrega.frappe, "enqueue", lambda *a, **kw: encolados.append(kw["nombre"])):
			entrega.reintentar_representaciones()
		self.assertEqual(encolados, [si.dte])
		entrega.generar_y_entregar(si.dte)
		self.assertTrue(archivos._fila(si.dte, f"{si.dte}.pdf"))
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado_entrega"), "Pendiente de envío")

	def test_la_caja_imprime_el_dte_sin_abrir_el_registro(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		# Sellado pero sin PDF todavía (lo genera un trabajo en segundo plano): imprimir y reenviar no aparecen.
		self.assertEqual(entrega.acciones_del_dte(si.dte), ["regenerar"])
		entrega.generar_y_entregar(si.dte)
		cajero = "cajero.dte@example.com"
		if not frappe.db.exists("User", cajero):
			frappe.get_doc(
				{"doctype": "User", "email": cajero, "first_name": "Cajero", "send_welcome_email": 0}
			).insert()
		frappe.get_doc("User", cajero).add_roles("Accounts User", "Sales User", "Stock User")
		frappe.db.commit()
		archivo = frappe.get_doc(
			"File", {"attached_to_doctype": "DTE", "attached_to_name": si.dte, "file_name": f"{si.dte}.pdf"}
		)
		self.assertEqual(entrega.acciones_del_dte(si.dte), ["imprimir", "reenviar", "regenerar"])
		frappe.set_user(cajero)
		try:
			self.assertFalse(frappe.has_permission("DTE", "read", si.dte))
			self.assertEqual(entrega.del_documento(si.doctype, si.name)[0].estado, "Procesado")
			self.assertEqual(entrega.del_documento(si.doctype, si.name)[0].acciones, ["imprimir", "reenviar"])
			self.assertRaises(frappe.PermissionError, entrega.acciones_del_dte, si.dte)
			entrega.imprimir(si.dte)
			self.assertTrue(frappe.local.response.filecontent.startswith(b"%PDF"))
		finally:
			frappe.set_user("Administrator")
		# Nadie baja el archivo por su dirección directa, que no revisa el hash (DTE-ARCH-03).
		from types import SimpleNamespace

		with patch.object(frappe.local, "request", SimpleNamespace(path=archivo.file_url), create=True):
			self.assertRaises(frappe.PermissionError, archivos.bloquear_descarga_directa)
		with (
			patch.object(
				frappe.local, "request", SimpleNamespace(path="/api/method/download_file"), create=True
			),
			patch.object(frappe.local, "form_dict", frappe._dict(file_url=archivo.file_url)),
		):
			self.assertRaises(frappe.PermissionError, archivos.bloquear_descarga_directa)

	def test_regenerar_usa_los_ajustes_actuales_del_punto_de_venta(self):
		si = self.validada()
		with mh():
			emision.emitir(si.dte)
		entrega.generar_y_entregar(si.dte)
		pdv = frappe.db.get_value("DTE", si.dte, "punto_de_venta")
		frappe.db.set_value("Punto de Venta DTE", pdv, "margen_carta", 15)
		entrega.regenerar(si.dte, "La impresora cortaba el borde")
		bitacora.escribir()  # la línea se escribe al confirmar; regenerar no confirma
		self.assertEqual(str(frappe.db.get_value("DTE", si.dte, "margen_carta")), "15")
		self.assertFalse(entrega.ajustes_cambiaron(si.dte))
		guardados = {a.nombre for a in frappe.get_doc("DTE", si.dte).archivos}
		self.assertIn(f"{si.dte}-anterior-1.pdf", guardados)
		detalle = json.loads(
			frappe.get_all(
				"Bitacora DTE",
				filters={"dte": si.dte, "tipo": "Representación gráfica"},
				fields=["detalle"],
				order_by="numero desc",
				limit=1,
			)[0].detalle
		)
		self.assertEqual(
			(detalle["ajustes_anteriores"]["margen_carta"], detalle["ajustes"]["margen_carta"]), ("10", "15")
		)


class TestPreciosSinIva(PruebaFactura):
	"""Precios sin IVA con ERPNext de fábrica: la línea conserva sus decimales y el DTE cuadra con la factura
	(Manual Funcional XXI; Normativa 7.2 y 7.3)."""

	def setUp(self):
		super().setUp()
		# Solo para repetir el artículo de prueba en varias líneas; no cambia cómo redondea ERPNext.
		self.multiples = frappe.db.get_single_value("Selling Settings", "allow_multiple_items")
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		frappe.db.commit()

	def tearDown(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", self.multiples)
		frappe.db.commit()
		super().tearDown()

	def test_lineas_sin_iva_cuadran_con_erpnext(self):
		for lineas, precio in ((4, "2.50"), (10, "2.50"), (10, "0.04"), (7, "1.99")):
			with self.subTest(lineas=lineas, precio=precio):
				si = factura(rate=float(precio), qty=1)
				si.items[0].price_list_rate = float(precio)
				si.disable_rounded_total = (
					1  # el sitio de pruebas redondea a enteros; el total es el de la factura
				)
				for _ in range(lineas - 1):
					si.append("items", frappe.copy_doc(si.items[0]).as_dict())
				si.taxes[0].included_in_print_rate = 0
				si.contact_email = "cliente@example.com"
				si.insert()
				si.submit()  # la revisión de cuadre corre al validar
				documento = rd.leer(frappe.db.get_value("DTE", {"documento": si.name}, "documento_validado"))
				self.assertEqual(documento["resumen"]["totalPagar"], rd.Decimal(str(si.grand_total)))
				self.assertEqual(len(documento["cuerpoDocumento"]), lineas)
				frappe.db.rollback()

	def test_descuento_sobre_el_neto_con_una_linea_exenta(self):
		"""El descuento de la factura sobre el neto baja cada línea en la misma proporción de su precio sin IVA."""
		for incluido in (0, 1):
			with self.subTest(iva_incluido=incluido):
				exenta = frappe.get_doc(
					{
						"doctype": "Item Tax Template",
						"title": "Venta exenta de prueba",
						"company": EMPRESA,
						"taxes": [{"tax_type": datos_mh(), "tax_rate": 0}],
					}
				).insert()
				si = factura(rate=113, qty=1)
				si.append(
					"items", {**frappe.copy_doc(si.items[0]).as_dict(), "item_tax_template": exenta.name}
				)
				si.items[1].rate = 50
				si.taxes[0].included_in_print_rate = incluido
				si.disable_rounded_total = 1
				si.apply_discount_on, si.discount_amount = "Net Total", 15
				si.contact_email = "cliente@example.com"
				si.insert()
				si.submit()
				copia = frappe.db.get_value("DTE", {"documento": si.name}, "documento_validado")
				resumen = rd.leer(copia)["resumen"]
				self.assertEqual(resumen["totalPagar"], rd.Decimal(str(si.grand_total)))
				self.assertEqual(
					resumen["totalExenta"] - resumen["descuExenta"],
					rd.r(rd.Decimal(str(si.items[1].net_amount))),
				)
				frappe.db.rollback()


class TestTopeTicket(PruebaFactura):
	"""Tope de ítems por venta en los puntos de venta con ticket de 80 mm (ESP-007, DTE-FE-09)."""

	def setUp(self):
		super().setUp()
		self.multiples = frappe.db.get_single_value("Selling Settings", "allow_multiple_items")
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		frappe.db.commit()

	def tearDown(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", self.multiples)
		frappe.db.commit()
		super().tearDown()

	def con_items(self, n):
		si = factura(qty=1)
		si.dte_punto_venta = self.pdv.name
		for _ in range(n - 1):
			si.append("items", frappe.copy_doc(si.items[0]).as_dict())
		return si

	def test_viene_en_300_y_va_de_1_a_1000(self):
		self.assertEqual(self.pdv.maximo_items_ticket, 300)
		pdv = frappe.get_doc("Punto de Venta DTE", self.pdv.name)
		pdv.update({"impresion_dte": "Ticket 80 mm", "maximo_items_ticket": None})  # vacío, como por la API
		pdv.save()
		self.assertEqual(pdv.maximo_items_ticket, 300)
		for valor in (-1, 1001):
			pdv = frappe.get_doc("Punto de Venta DTE", self.pdv.name)
			pdv.update({"impresion_dte": "Ticket 80 mm", "maximo_items_ticket": valor})
			with self.assertRaises(frappe.ValidationError) as cm:
				pdv.save()
			self.assertIn("de 1 a 1000", mensaje(cm))
		pdv = frappe.get_doc("Punto de Venta DTE", self.pdv.name)
		pdv.update({"impresion_dte": "Ticket 80 mm", "maximo_items_ticket": 1000})
		pdv.save()

	def test_solo_el_system_manager_lo_cambia(self):
		campo = frappe.get_meta("Punto de Venta DTE").get_field("maximo_items_ticket")
		escriben = {
			p.role
			for p in frappe.get_meta("Punto de Venta DTE").permissions
			if p.permlevel == campo.permlevel and p.write
		}
		self.assertEqual(escriben, {"System Manager"})

	def test_ticket_con_mas_items_que_el_tope_no_se_acepta(self):
		frappe.db.set_value(
			"Punto de Venta DTE", self.pdv.name, {"impresion_dte": "Ticket 80 mm", "maximo_items_ticket": 3}
		)
		self.con_items(3).insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			self.con_items(4).insert()
		self.assertIn(
			"DTE-FE-09: Esta venta llegó a 3 ítems. Cobra esta venta y continúa con una nueva.", mensaje(cm)
		)

	def test_carta_no_tiene_tope_de_ticket(self):
		frappe.db.set_value(
			"Punto de Venta DTE", self.pdv.name, {"impresion_dte": "Carta", "maximo_items_ticket": 3}
		)
		self.con_items(4).insert()

	def test_la_caja_conoce_su_tope(self):
		from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

		from erpnext_dte_sv import eventos

		perfil = make_pos_profile().name
		self.addCleanup(lambda: (frappe.delete_doc("POS Profile", perfil, force=1), frappe.db.commit()))
		frappe.db.set_value(
			"Punto de Venta DTE",
			self.pdv.name,
			{"impresion_dte": "Ticket 80 mm", "maximo_items_ticket": 5, "pos_profile": perfil},
		)
		self.assertEqual(eventos.tope_de_items(perfil), 5)
		frappe.db.set_value("Punto de Venta DTE", self.pdv.name, "impresion_dte", "Carta")
		self.assertEqual(eventos.tope_de_items(perfil), 0)
