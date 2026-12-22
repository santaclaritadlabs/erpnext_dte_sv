"""ESP-010: el crédito fiscal de punta a punta, con su retención, su percepción, sus documentos asociados y su
invalidación, y la propuesta del tipo de documento del cliente. El MH se simula: ninguna prueba sale a la red."""

import json

import frappe
from frappe.utils import add_days, getdate

from erpnext_dte_sv import (
	bitacora,
	conservacion,
	emision,
	entrega,
	impresion,
	install,
	invalidacion,
	invalidacion_envio,
	retencion,
)
from erpnext_dte_sv.eventos import documento_del_cliente, valores_propuestos
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import (
	EMPRESA,
	NIT,
	SI,
	SOLICITUD,
	PruebaFactura,
	avisos,
	factura,
	lista,
	mensaje,
)

CLIENTE = "_Test Customer"
NIT_CLIENTE = "0614-010190-101-3"
DATOS_DEL_CLIENTE = {
	"tax_id": NIT_CLIENTE,
	"dte_tipo_documento_identificacion": "36",
	"dte_nrc": "98765-4",
	"dte_actividad_economica": "46100",
}
ORDEN = {"de_quien": "2", "identificacion": "OC-2027-015", "descripcion": "Orden de compra de 10 sillas"}


class PruebaCreditoFiscal(PruebaFactura):
	def setUp(self):
		super().setUp()
		hoy = bitacora.ahora_sv().date()
		asuetos = lista(desde=str(hoy), hasta=str(add_days(hoy, 90)), nombre="Asuetos MH del crédito fiscal")
		em = frappe.get_doc("Emisor DTE", EMPRESA)
		em.lista_asuetos = asuetos.name
		em.append("tipos_dte", {"tipo_documento": "03"})
		em.save()
		campos = [*DATOS_DEL_CLIENTE, "dte_gran_contribuyente", "dte_agente_designado"]
		antes = frappe.db.get_value("Customer", CLIENTE, campos, as_dict=True)
		frappe.db.set_value("Customer", CLIENTE, DATOS_DEL_CLIENTE)
		self.direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Distribuidora El Sol",
				"address_type": "Billing",
				"address_line1": "Bulevar Los Próceres 1200",
				"city": "Apaneca",
				"country": "El Salvador",
				"dte_distrito": "01-14-02",
				"links": [{"link_doctype": "Customer", "link_name": CLIENTE}],
			}
		).insert()
		self.addCleanup(self._limpiar, asuetos.name, self.direccion.name, antes)

	def _limpiar(self, asuetos, direccion, cliente):
		frappe.db.set_value("Customer", CLIENTE, cliente)
		frappe.delete_doc("Holiday List", asuetos, force=True)
		frappe.delete_doc("Address", direccion, force=True)
		frappe.db.commit()

	def borrador(self, asociados=(), **kw):
		"""Diez sillas de USD 20.00 más IVA."""
		si = factura(rate=20, qty=10, **kw)
		si.taxes[0].included_in_print_rate = 0
		si.dte_tipo_dte = "03"
		si.customer_address = self.direccion.name
		si.contact_email = "compras@example.com"
		for fila in asociados:
			si.append("dte_documentos_asociados", fila)
		return si

	def validar(self, si):
		si.insert()
		si.submit()
		frappe.db.commit()
		si.reload()
		return si

	def cuenta(self, campo, tipo):
		cuenta = frappe.db.get_value(
			"Account", {"company": EMPRESA, "is_group": 0, "root_type": tipo, "account_type": ""}
		)
		frappe.db.set_value("Emisor DTE", EMPRESA, campo, cuenta)
		return cuenta


class TestCreditoFiscal(PruebaCreditoFiscal):
	def test_credito_fiscal_sellado_con_sus_documentos_asociados(self):
		with mh() as simulador:
			si = self.validar(self.borrador([ORDEN]))
			emision.emitir(si.dte)
			enviado = simulador.recibidos[0]
			self.assertEqual((enviado["tipoDte"], enviado["version"]), ("03", 4))
			entrega.generar_y_entregar(si.dte)
		dte = frappe.get_doc("DTE", si.dte)
		self.assertEqual(dte.estado, "Procesado")
		self.assertTrue(dte.numero_control.startswith("DTE-03-M001P001-"))
		self.assertTrue(dte.titulo.startswith(f"CCFE · {dte.numero_control}"))
		json_ = json.loads(conservacion.leer(dte.name, f"{dte.name}.json"))
		self.assertEqual(json_["receptor"]["nit"], "06140101901013")
		self.assertEqual(json_["resumen"]["tributos"][0]["valor"], 26)
		self.assertEqual((json_["resumen"]["montoTotalOperacion"], si.grand_total), (226, 226))
		self.assertEqual(json_["otrosDocumentos"][0]["descDocumento"], "OC-2027-015")
		self.assertTrue(conservacion.leer(dte.name, f"{dte.name}.pdf").startswith(b"%PDF"))
		self.assertIn(
			dte.numero_control,
			frappe.db.get_value("Email Queue", dte.correo_cola, "message").replace("=\n", ""),
		)
		# El evento de invalidación llevaría la fecha del crédito fiscal, y el plazo se cuenta en días hábiles.
		self.assertEqual(dte.fecha_evento_hasta, getdate(dte.fecha_emision))
		self.assertGreater(getdate(dte.invalidar_hasta).day, 10)

	def test_faltan_datos_del_cliente(self):
		frappe.db.set_value("Customer", CLIENTE, "dte_nrc", None)
		si = self.borrador()
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-CCF-01: Para emitir un crédito fiscal", mensaje(cm))
		self.assertIn("falta su NRC", mensaje(cm))

	def test_no_se_emite_a_la_propia_empresa(self):
		frappe.db.set_value("Customer", CLIENTE, "tax_id", NIT)
		si = self.borrador()
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("DTE-CCF-03", mensaje(cm))

	def test_documento_asociado_incompleto(self):
		si = self.borrador([{**ORDEN, "descripcion": None}])
		si.insert()
		with self.assertRaises(frappe.ValidationError) as cm:
			si.submit()
		self.assertIn("En «Documentos asociados», fila 1: falta la descripción.", mensaje(cm))

	def test_retencion_de_un_gran_contribuyente(self):
		cuenta = self.cuenta("cuenta_iva_retenido", "Asset")
		frappe.db.set_value("Customer", CLIENTE, "dte_gran_contribuyente", 1)
		si = self.validar(self.borrador())
		self.assertEqual(
			[(t.account_head, t.tax_amount) for t in si.taxes if t.description == retencion.RETENCION],
			[(cuenta, -2)],
		)
		self.assertEqual(si.grand_total, 224)

	def test_percepcion_solo_en_el_credito_fiscal(self):
		cuenta = self.cuenta("cuenta_iva_percibido", "Liability")
		frappe.db.set_value("Emisor DTE", EMPRESA, "gran_contribuyente", 1)
		si = self.borrador()
		si.insert()
		percibido = lambda: [  # noqa: E731
			(t.account_head, t.tax_amount) for t in si.taxes if t.description == retencion.PERCEPCION
		]
		self.assertEqual((percibido(), si.grand_total), ([(cuenta, 2)], 228))
		si.dte_tipo_dte = "01"
		si.save()
		self.assertEqual((percibido(), si.grand_total), ([], 226))
		si.dte_tipo_dte = "03"
		si.save()
		with mh() as simulador:
			si.submit()
			frappe.db.commit()
			si.reload()
			emision.emitir(si.dte)
			firmado = json.loads(conservacion.contenido_firmado(simulador.recibidos[0]["documento"]))
		self.assertEqual((firmado["resumen"]["ivaPerci"], firmado["resumen"]["totalPagar"]), (2, 228))

	def test_percepcion_sin_cuenta_avisa_al_tecnico(self):
		frappe.db.set_value("Emisor DTE", EMPRESA, "gran_contribuyente", 1)
		with self.assertRaises(frappe.ValidationError) as cm:
			self.borrador().insert()
		self.assertIn("DTE-CCF-02", mensaje(cm))
		frappe.db.rollback()
		self.assertTrue(avisos("DTE-CCF-02"))

	def test_quien_puede_ser_el_dueno_del_documento_asociado(self):
		opciones = lambda: valores_propuestos(  # noqa: E731
			doctype=SI, company=EMPRESA, customer=CLIENTE, posting_date=None, due_date=None
		)["documentos_asociados"]
		self.assertEqual(list(opciones()), ["1", "2"])
		antes = frappe.db.get_value("Company", EMPRESA, "dte_actividad_economica")
		frappe.db.set_value("Company", EMPRESA, "dte_actividad_economica", "86201")
		self.addCleanup(frappe.db.set_value, "Company", EMPRESA, "dte_actividad_economica", antes)
		self.assertEqual(list(opciones()), ["1", "2", "3"])

	def test_formato_del_mh(self):
		grupos = dict(impresion.valores(EMPRESA))
		self.assertIn("version", dict(grupos[f"Valores fijos del JSON · {conf.NOMBRES['03']}"]))
		self.assertIn(
			"fe-ccf-v4.json", " ".join(n for n, _ in grupos["Archivos del MH que trae el conector"])
		)
		self.assertEqual(len(grupos["Lo que el conector no hace"]), len(conf.NO_SE_HACE))
		self.assertIn("Percepción de IVA 1 %", dict(grupos["Impuestos"]))


class TestInvalidarCreditoFiscal(PruebaCreditoFiscal):
	def test_motivo_1_con_reemplazo_del_mismo_tipo(self):
		with mh(sin_esperas=True) as simulador:
			si = self.validar(self.borrador([ORDEN]))
			emision.emitir(si.dte)
			cuadro = invalidacion.datos_del_cuadro(si.dte)
			self.assertEqual([m["value"] for m in cuadro["motivos"]], ["1", "2"])
			self.assertIn("usa Nota de crédito o Nota de débito", cuadro["ayuda_de_motivos"])
			self.assertEqual(cuadro["solicita"]["numero"], "06140101901013")
			with self.assertRaises(frappe.ValidationError):
				invalidacion.invalidar(si.dte, json.dumps({**SOLICITUD, "motivo": "3"}))
			r = invalidacion.invalidar(
				si.dte, json.dumps({**SOLICITUD, "motivo": "1", "reemplazo_modo": "crear"})
			)
			nueva = frappe.get_doc(SI, r["factura_reemplazo"])
			self.assertEqual(nueva.dte_tipo_dte, "03")
			self.assertEqual(
				[{c: f.get(c) for c in ORDEN} for f in nueva.dte_documentos_asociados],
				[ORDEN],
			)
			nueva.submit()
			frappe.db.commit()
			nueva.reload()
			emision.emitir(nueva.dte)
			invalidacion_envio.transmitir(r["evento"])
			evento = json.loads(conservacion.contenido_firmado(simulador.ultima_invalidacion["documento"]))
		documento = evento["documento"]
		self.assertEqual((documento["tipoDte"], documento["codigoGeneracionR"]), ("03", nueva.dte))
		self.assertEqual((documento["tipoDocumento"], documento["numDocumento"]), ("36", "06140101901013"))
		self.assertEqual(evento["identificacion"]["fecEmi"], documento["fecEmi"])
		self.assertEqual(frappe.db.get_value("DTE", si.dte, "estado"), "Invalidado")


class TestDocumentoDelCliente(PruebaFactura):
	def cliente(self, **kw):
		return frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": "Cliente de prueba del tipo de documento",
				"customer_type": "Individual",
				"customer_group": "_Test Customer Group",
				"territory": "_Test Territory",
				**kw,
			}
		)

	def test_se_propone_segun_la_persona_y_el_nrc(self):
		c = self.cliente().insert()
		self.assertEqual(c.dte_tipo_documento_identificacion, "13")
		c.dte_nrc = "123456-7"
		c.save()
		self.assertEqual(c.dte_tipo_documento_identificacion, "36")
		c.dte_tipo_documento_identificacion = "03"  # lo eligió una persona: no se cambia
		c.dte_nrc = None
		c.save()
		self.assertEqual(c.dte_tipo_documento_identificacion, "03")
		c.delete()

	def test_una_direccion_en_otro_pais_no_propone(self):
		c = self.cliente(customer_type="Company").insert()
		self.assertEqual(c.dte_tipo_documento_identificacion, "36")
		self.assertIn("advertencia", documento_del_cliente(c.as_json()))
		direccion = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "Exterior",
				"address_type": "Billing",
				"address_line1": "1 Main St",
				"city": "Miami",
				"country": "United States",
				"is_primary_address": 1,
				"links": [{"link_doctype": "Customer", "link_name": c.name}],
			}
		).insert()
		self.assertIsNone(documento_del_cliente(frappe.get_doc("Customer", c.name).as_json())["propuesto"])
		direccion.delete()
		c.delete()

	def test_una_sociedad_pasa_a_persona_juridica(self):
		c = self.cliente().insert()
		frappe.db.set_value("Customer", c.name, "customer_type", "Partnership")
		install.personas_del_cliente()
		self.assertEqual(frappe.db.get_value("Customer", c.name, "customer_type"), "Company")
		self.assertEqual(frappe.get_meta("Customer").get_options("customer_type"), "Company\nIndividual")
		frappe.get_doc("Customer", c.name).save()
		frappe.delete_doc("Customer", c.name)
