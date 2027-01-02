"""Las invalidaciones y los retornos que ERPNext perdió al restaurar un respaldo (ESP-022)."""

import datetime
import json
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_to_date, now_datetime

from erpnext_dte_sv import (
	archivos,
	conservacion,
	datos,
	emision,
	entrega,
	invalidacion,
	invalidacion_envio,
	invalidados,
	originales_nube,
	pendientes,
)
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import archivo
from erpnext_dte_sv.reglas import originales as ro
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, SOLICITUD, avisos, como, s3, usuario_con_roles
from erpnext_dte_sv.tests.utils_recuperacion import CORRELATIVO, TrasRestaurar


class TestInvalidados(TrasRestaurar):
	def invalidada(self, *, copiar=False):
		"""La factura de Ana, sellada e invalidada después del respaldo. Devuelve la factura, el código del evento y su archivo."""
		si = self.emitida(copiar=copiar)
		evento = invalidacion.invalidar(si.dte, json.dumps(SOLICITUD))["evento"]
		frappe.db.commit()
		with patch.object(invalidacion_envio, "cancelar_factura"):  # el respaldo la tiene validada
			invalidacion_envio.transmitir(evento)
		if copiar:
			conservacion.copiar(evento)
		si.reload()
		return si, evento, archivos.leer(evento, f"{evento}.json")

	def perder_evento(self, si, evento):
		for dt in ("DTE Archivo", "DTE Observacion"):
			frappe.db.delete(dt, {"parent": evento})
		frappe.db.delete("File", {"attached_to_name": evento})
		frappe.db.delete(DT, {"name": evento})
		if frappe.db.exists(DT, si.dte):
			frappe.db.set_value(DT, si.dte, {"estado": "Procesado", "invalidado_por": None})
		frappe.db.commit()

	def reanudada(self):
		"""El técnico detuvo la numeración y la reanudó con la hora del daño."""
		self.detener()
		dano = add_to_date(now_datetime(), minutes=1)
		frappe.db.set_value(CORRELATIVO, self.serie, {"detenida": 0, "hora_dano": dano})
		frappe.db.commit()

	def quedo_invalidada(self, si, evento, docstatus=2):
		self.assertEqual(self.dte(si, "estado", "invalidado_por"), ("Invalidado", evento))
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), docstatus)
		ev = frappe.get_doc(DT, evento)
		self.assertEqual((ev.estado, ev.recuperado, ev.dte_invalidado), ("Procesado", 1, si.dte))
		self.assertEqual((ev.motivo_invalidacion, ev.solicita_nombre), ("2", "María López"))
		self.assertEqual(pendientes.asuntos(EMPRESA), [])

	def test_invalidada_despues_del_respaldo(self):
		with mh(sin_esperas=True) as falso:
			si, evento, contenido = self.invalidada()
			sello = frappe.db.get_value(DT, evento, "sello")
			self.perder_evento(si, evento)
			self.reanudada()
			enviados = len(falso.invalidaciones)
			r = self.subir(contenido)
			self.assertEqual(r["situacion"], ro.RECUPERADO)
			self.assertEqual(r["texto"], f"Invalidación del DTE {self.dte(si, 'numero_control')}")
			self.quedo_invalidada(si, evento)
			self.assertEqual(frappe.db.get_value(DT, evento, "sello"), sello)
			self.assertEqual(archivos.leer(evento, f"{evento}.json"), contenido)
			self.assertEqual(self.subir(contenido)["situacion"], ro.YA_ESTABA)
			self.assertEqual(len(falso.invalidaciones), enviados)

	def perdieron_los_dos(self):
		si, evento, contenido = self.invalidada()
		original = self.json_de(si)
		self.restaurar(0, [si])
		self.perder_evento(si, evento)
		self.reanudada()
		return si, evento, contenido, original

	def test_se_sube_la_venta_y_despues_su_invalidacion(self):
		with mh(sin_esperas=True):
			si, evento, contenido, original = self.perdieron_los_dos()
			self.subir(original)
			self.subir(contenido)
			self.invalidada_sin_factura(si, evento)

	def test_se_sube_la_invalidacion_antes_que_la_venta(self):
		with mh(sin_esperas=True):
			si, evento, contenido, original = self.perdieron_los_dos()
			self.subir(contenido)
			[asunto] = pendientes.asuntos(EMPRESA)
			self.assertIn("falta recuperar su DTE", asunto.problema)
			self.assertEqual(entrega.acciones_del_dte(evento), [])
			self.subir(original)
			self.invalidada_sin_factura(si, evento)

	def invalidada_sin_factura(self, si, evento):
		frappe.db.delete(CORRELATIVO)  # quedó detenida: su asunto no es el de esta prueba
		self.quedo_invalidada(si, evento, docstatus=1)

	def test_la_nube_recupera_la_venta_y_su_invalidacion(self):
		with s3(), mh(sin_esperas=True) as falso:
			perdida, evento, _ = self.invalidada(copiar=True)
			otra, despues, _ = self.invalidada(copiar=True)
			self.restaurar(0, [perdida])
			self.perder_evento(perdida, evento)
			self.perder_evento(otra, despues)
			self.detener()
			self.reanudar(falso, 2)
			self.quedo_invalidada(perdida, evento, docstatus=1)
			self.quedo_invalidada(otra, despues)
			aviso = frappe.get_last_doc("Notification Log", {"subject": ["like", "%Recuperación%"]})
			self.assertIn("Invalidaciones recuperadas: 2.", aviso.email_content)

	def test_lo_que_no_prueba_una_invalidacion(self):
		with mh(sin_esperas=True):
			si, evento, contenido = self.invalidada()
			self.perder_evento(si, evento)
			sin_sello = json.loads(contenido) | {"selloRecibido": None}
			casos = [(sin_sello, "no lleva el sello")]
			ajeno = json.loads(contenido)
			ajeno["firmaElectronica"] = ajeno["firmaElectronica"][:-8] + "AAAAAAAA"
			casos.append((ajeno, "no está firmado con el certificado"))
			for archivo, texto in casos:
				r = self.subir(json.dumps(archivo).encode())
				self.assertEqual((r["situacion"], r["dte"]), (ro.NO_SE_GUARDO, None))
				self.assertIn(texto, r["texto"])
			self.assertEqual(self.dte(si, "estado"), "Procesado")

	def test_el_tecnico_la_marca_segun_la_consulta_publica(self):
		with mh(sin_esperas=True):
			si, evento, contenido = self.invalidada()
			self.perder_evento(si, evento)
			self.assertFalse(invalidados.se_marca(si.dte))  # nadie restauró un respaldo
			self.assertRaises(frappe.ValidationError, invalidados.marcar, si.dte)
			self.reanudada()
			with como(usuario_con_roles("admin.dte.inv@example.com", "Administrador DTE")):
				self.assertFalse(invalidados.se_marca(si.dte))
				self.assertRaises(frappe.PermissionError, invalidados.marcar, si.dte)
			doc = frappe.get_doc(DT, si.dte)
			doc.run_method("onload")
			self.assertIn(si.dte, doc.get_onload("se_marca_invalidado"))
			invalidados.marcar(si.dte)
			self.assertEqual(
				self.dte(si, "estado", "situacion", "invalidado_fuera"),
				("Invalidado", "Invalidado según la consulta pública", 1),
			)
			self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)
			linea = {"dte": si.dte, "tipo": "DTE invalidado fuera del conector"}
			self.assertEqual(frappe.db.get_value("Bitacora DTE", linea, "usuario"), frappe.session.user)
			# Al subir el archivo del evento deja de ser «según la consulta pública».
			self.subir(contenido)
			self.assertEqual(self.dte(si, "invalidado_fuera", "invalidado_por"), (0, evento))

	def test_cuando_se_acepta_el_archivo_de_una_invalidacion(self):
		"""El sello va fuera de la firma: con uno inventado, el archivo no prueba nada."""
		with mh(sin_esperas=True) as falso:
			si = self.emitida(copiar=False)
			falso.rechazar_invalidacion = ("020", "DATO INVÁLIDO")
			evento = invalidacion.invalidar(si.dte, json.dumps(SOLICITUD))["evento"]
			frappe.db.commit()
			invalidacion_envio.transmitir(evento)
			jws = archivos.leer(evento, f"{evento}.jws").decode()
			contenido = json.dumps({"firmaElectronica": jws, "selloRecibido": "A" * 40}).encode()

			def rechaza(texto):
				r = self.subir(contenido)
				self.assertEqual((r["situacion"], r["dte"]), (ro.NO_SE_GUARDO, None))
				self.assertIn(texto, r["texto"])
				self.assertEqual(self.dte(si, "estado", "invalidado_por"), ("Procesado", None))

			rechaza("el MH rechazó")
			self.perder_evento(si, evento)
			rechaza("después de restaurar un respaldo")
			frappe.db.set_value(CORRELATIVO, self.serie, "hora_dano", "2020-01-01 10:00:00")
			rechaza("después de restaurar un respaldo")  # de un daño anterior a la venta
			self.reanudada()
			with como(usuario_con_roles("admin.dte.inv@example.com", "Administrador DTE")):
				rechaza("La sube el técnico")

	def test_la_nube_recupera_los_retornos(self):
		with s3(), mh(sin_esperas=True):
			self.habilitar("18")
			si = self.emitida(copiar=False)
			devolucion = self.validar(make_sales_return(si.name))
			emision.emitir(devolucion.dte)
			conservacion.copiar(si.dte)
			conservacion.copiar(devolucion.dte)
			self.restaurar(1, [devolucion])
			hoy = datetime.date.fromisoformat(str(self.dte(si, "fecha_emision")))
			retornos, _, fallidos = originales_nube.recuperar(EMPRESA, "Pruebas", hoy, hoy)
			self.assertEqual((retornos, fallidos), ([ro.RECUPERADO], []))
			self.assertEqual(
				self.dte(devolucion, "estado", "documento_original", "recuperado"), ("Procesado", si.dte, 1)
			)
			self.assertEqual(originales_nube.recuperar(EMPRESA, "Pruebas", hoy, hoy), ([], [], []))

	def test_la_bitacora_de_los_dias_perdidos_no_se_avisa(self):
		"""La copia de esos días dice más que el sitio: no es una alteración."""
		with s3() as cliente, mh(sin_esperas=True) as falso:
			self.emitida()
			hoy = ahora_sv()
			nit = datos.nit(EMPRESA)
			clave = archivo.ruta_bitacora(nit, hoy.date())
			cliente.put_object(Bucket="dte-prueba", Key=clave, Body=b"antes", Metadata={"sha256": "0" * 64})
			self.detener()
			conservacion.copiar_bitacora(EMPRESA, cliente, "dte-prueba", nit, hasta=hoy.date())
			self.assertNotIn("copiada", frappe.db.get_value("Emisor DTE", EMPRESA, "bitacora_externa") or "")
			horas = {
				"restaurado": "1",
				"hora_respaldo": str(hoy.replace(hour=0, minute=0, tzinfo=None)),
				"hora_dano": str(hoy.replace(hour=0, minute=1, tzinfo=None)),
			}
			self.reanudar(falso, 1, perdido=json.dumps(horas))
			conservacion.copiar_bitacora(EMPRESA, cliente, "dte-prueba", nit, hasta=hoy.date())
			self.assertEqual(conservacion.comparar_bitacora(EMPRESA, completa=True), [])
			self.assertFalse(avisos("DTE-ARCH-02"))
			self.assertEqual(cliente.get_object(Bucket="dte-prueba", Key=clave)["Body"].read(), b"antes")
			linea = frappe.get_last_doc("Bitacora DTE", {"tipo": "Numeración reanudada"})
			self.assertIn(
				str(hoy.date()), str(json.loads(linea.detalle)["dias_con_otra_bitacora_en_la_nube"])
			)
