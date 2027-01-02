"""Recuperar los DTE que ERPNext perdió al restaurar un respaldo (ESP-022): «Subir DTE», la nube y «Por comprobar»."""

import datetime
import io
import json
from unittest.mock import patch

import frappe
from frappe.utils import now_datetime
from pypdf import PdfWriter

from erpnext_dte_sv import (
	archivos,
	conservacion,
	contingencia,
	emision,
	entrega,
	numeracion_botones,
	originales,
	regularizacion,
)
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas import originales as ro
from erpnext_dte_sv.tests import sintetico
from erpnext_dte_sv.tests.simulador_mh import mh
from erpnext_dte_sv.tests.utils import EMPRESA, avisos, como, s3, usuario_con_roles
from erpnext_dte_sv.tests.utils_recuperacion import CORRELATIVO, TrasRestaurar

DT = "DTE"


class TestOriginales(TrasRestaurar):
	def perdida(self, **kw):
		"""La venta de Ana: el MH la selló y el respaldo no la tiene. Devuelve la factura y el JSON que recibió ella."""
		si = self.emitida(**kw)
		si.reload()
		contenido = self.json_de(si)
		self.restaurar(0, [si])
		return si, contenido

	def test_ana_sin_nube(self):
		with mh(sin_esperas=True) as falso:
			ana, contenido = self.perdida(copiar=False)
			sello = falso.sellados[ana.dte]
			r = self.subir(contenido)
			self.assertEqual((r["situacion"], r["dte"]), (ro.RECUPERADO, ana.dte))
			dte = frappe.get_doc(DT, ana.dte)
			self.assertEqual((dte.estado, dte.sello, dte.recuperado), ("Procesado", sello, 1))
			self.assertEqual((dte.numero_control, dte.total_pagar), (ana.dte_numero_control, ana.grand_total))
			self.assertEqual((dte.punto_de_venta, dte.documento), (self.pdv.name, None))
			self.assertEqual(self.json_de(ana), contenido)
			# La serie iba por el 0: se detiene para no repetir el 1, y el cuadro ya lo cuenta.
			self.assertEqual(self.correlativo(), (0, 1))
			self.assertEqual(numeracion_botones.comparar(self.serie)["minimo"], 1)
			self.assertEqual(self.subir(contenido)["situacion"], ro.YA_ESTABA)
			self.assertEqual(frappe.db.count(DT, {"recuperado": 1}), 1)
			# La factura se registra otra vez y queda unida, sin otro envío ni otro DTE.
			enviados = len(falso.recibidos)
			nueva = self.validar(self.copia_recuperada(ana, ana.dte))
			self.assertEqual(
				(nueva.dte, nueva.dte_estado, len(falso.recibidos)), (ana.dte, "Procesado", enviados)
			)

	def test_no_le_envia_otro_correo_al_cliente(self):
		with mh(sin_esperas=True):
			ana, contenido = self.perdida(copiar=False)
			self.subir(contenido)
			frappe.db.delete("Email Queue")
			hoja, pdf = PdfWriter(), io.BytesIO()
			hoja.add_blank_page(100, 100)
			hoja.write(pdf)
			with patch.object(entrega.representacion, "generar", return_value=pdf.getvalue()):
				entrega.generar_y_entregar(ana.dte)
			self.assertTrue(archivos.existe(ana.dte, f"{ana.dte}.pdf"))
			linea = {"dte": ana.dte, "tipo": "Representación gráfica"}
			self.assertIn('"regenerado": true', frappe.db.get_value("Bitacora DTE", linea, "detalle"))
			self.assertEqual(frappe.db.count("Email Queue"), 0)
			self.assertFalse(frappe.db.get_value(DT, ana.dte, "estado_entrega"))

	def test_lo_que_no_se_guarda(self):
		with mh(sin_esperas=True) as falso:
			ana, contenido = self.perdida(copiar=False)
			bueno = json.loads(contenido)
			alterado = bueno | {"resumen": bueno["resumen"] | {"totalPagar": 1}}
			ajeno = self.firmado_por_otro(bueno)
			otra_empresa = self.firmado(bueno, emisor=bueno["emisor"] | {"nit": "06149999999999"})
			de_produccion = self.firmado(bueno, identificacion=bueno["identificacion"] | {"ambiente": "01"})
			casos = (
				(alterado, "no son los que firmó"),
				(ajeno, "no está firmado con el certificado"),
				(otra_empresa, "no es de una empresa"),
				(de_produccion, "es de Producción"),
			)
			for archivo, texto in casos:
				r = self.subir(json.dumps(archivo).encode())
				self.assertEqual((r["situacion"], r["dte"]), (ro.NO_SE_GUARDO, None))
				self.assertIn(texto, r["texto"])
			del falso.sellados[ana.dte]
			r = self.subir(contenido)
			self.assertEqual(r["situacion"], ro.NO_SE_GUARDO)
			self.assertIn("El MH no tiene sellado", r["texto"])
			self.assertEqual(frappe.db.count(DT), 0)

	def firmado(self, bueno, llave=None, **cambios):
		documento = {c: v for c, v in bueno.items() if c not in ("firmaElectronica", "selloRecibido")}
		documento |= cambios
		contenido = json.dumps(documento).encode()
		firmar = llave or (lambda c: originales.conexion.firmar(EMPRESA, c))
		return documento | {"firmaElectronica": firmar(contenido), "selloRecibido": None}

	def firmado_por_otro(self, bueno):
		privada = sintetico.llave_privada(sintetico.OTRA_LLAVE)
		return self.firmado(bueno, lambda c: originales.conexion.firma.firmar(privada, c))

	def test_solo_sube_quien_administra_los_dte(self):
		with como(usuario_con_roles("vendedor.dte@example.com", "Sales User")):
			self.assertRaises(frappe.PermissionError, self.subir, b"{}")

	def test_si_el_mh_no_responde_queda_por_comprobar(self):
		with mh(sin_esperas=True) as falso:
			ana, contenido = self.perdida(copiar=False)
			falso.consulta_caida = True
			self.assertEqual(self.subir(contenido)["situacion"], ro.POR_COMPROBAR)
			self.assertEqual(
				self.dte(ana, "estado", "motivo_espera", "sello"), ("Pendiente", reglas.NUM_05, None)
			)
			enviados = len(falso.recibidos)
			emision.emitir(ana.dte)
			emision.revisar_pendientes()
			originales.revisar_por_comprobar()
			self.assertEqual((self.dte(ana)[0], len(falso.recibidos)), ("Pendiente", enviados))
			falso.consulta_caida = False
			originales.revisar_por_comprobar()
			self.assertEqual(self.dte(ana)[0], "Procesado")

	def test_por_comprobar_que_el_mh_no_tenia(self):
		"""De un mes anterior: el contador revisa si ya se declaró antes de facturarla de nuevo."""
		frappe.get_doc("User", self.administrador).add_roles("Accounts Manager")
		with mh(sin_esperas=True) as falso:
			ana, contenido = self.perdida(copiar=False)
			falso.consulta_caida = True
			self.subir(contenido)
			falso.consulta_caida = False
			del falso.sellados[ana.dte]
			frappe.db.set_value(DT, ana.dte, "fecha_emision", datetime.date(2020, 11, 30))
			frappe.db.commit()
			originales.revisar_por_comprobar()
			self.assertEqual(self.dte(ana, "estado", "motivo_espera"), ("Descartado", None))
			self.assertIn(self.administrador, avisos("Revisar si ya se declaró"))

	def test_la_nube_recupera_los_perdidos(self):
		with s3() as cliente, mh(sin_esperas=True) as falso:
			self.emitida()
			ana = self.emitida()
			contenido = self.json_de(ana)
			self.restaurar(1, [ana])
			falso.horas[ana.dte] = "01/01/2027 08:00:00"  # la respuesta no es idéntica a la primera
			self.detener()
			horas = {
				"restaurado": "1",
				"hora_respaldo": "2020-01-05 01:00:00",
				"hora_dano": "2020-01-05 17:00:00",
			}
			self.reanudar(falso, 2, margen=10, perdido=json.dumps(horas))
			serie = frappe.get_doc(CORRELATIVO, self.serie)
			self.assertEqual((serie.ultimo_numero, serie.ultimo_encontrado, serie.margen), (12, 2, 10))
			self.assertEqual(str(serie.hora_dano), horas["hora_dano"])
			self.assertEqual(
				(self.dte(ana)[0], self.numero(ana), self.correlativo()), ("Procesado", 2, (12, 0))
			)
			self.assertEqual(self.json_de(ana), contenido)
			self.assertEqual(frappe.db.count("Notification Log", {"subject": ["like", "%Recuperación%"]}), 1)
			# Su respuesta del MH es otra: se copia con otro nombre y la primera no se toca.
			antes = {o["Key"]: o["ETag"] for o in cliente.list_objects_v2(Bucket="dte-prueba")["Contents"]}
			conservacion.copiar(ana.dte)
			despues = {o["Key"]: o["ETag"] for o in cliente.list_objects_v2(Bucket="dte-prueba")["Contents"]}
			self.assertEqual({c: despues[c] for c in antes}, antes)
			copias = frappe.get_all("DTE Archivo", {"parent": ana.dte}, pluck="copia")
			self.assertEqual(set(copias), {"Copiado"})

	def test_la_factura_del_respaldo_que_cambio_no_se_une(self):
		"""El respaldo tiene la venta con otro total: se corrigió y se selló después."""
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			carla = self.emitida(copiar=False)
			contenido = self.json_de(carla)
			self.restaurar(1, [], [carla])
			copia = json.loads(frappe.db.get_value(DT, carla.dte, "documento_validado"))
			copia["resumen"]["totalPagar"] = 999
			frappe.db.set_value(DT, carla.dte, "documento_validado", json.dumps(copia))
			self.detener()
			self.reanudar(falso, 2, sin_nube=1)
			self.sin_original(carla)
			self.subir(contenido)
			self.assertEqual(self.dte(carla, "estado", "documento"), ("Procesado", None))
			self.assertTrue(avisos(f"Cancela {carla.name}"))
			carla.reload()
			self.assertFalse(carla.dte)
			carla.cancel()  # ya no lo impide DTE-ORIGEN-02

	def test_carla_conserva_su_factura(self):
		with mh(sin_esperas=True) as falso:
			self.emitida(copiar=False)
			carla = self.emitida(copiar=False)
			contenido = self.json_de(carla)
			self.restaurar(1, [], [carla])
			self.detener()
			self.reanudar(falso, 2, sin_nube=1)
			self.sin_original(carla)
			self.assertEqual(self.subir(contenido)["situacion"], ro.RECUPERADO)
			self.assertEqual((self.dte(carla, "documento"), self.numero(carla)), (carla.name, 2))
			self.assertEqual(frappe.db.get_value("Sales Invoice", carla.name, "dte_estado"), "Procesado")

	def test_una_contingencia_del_respaldo_espera_al_mh(self):
		"""Se regularizó después del respaldo: el MH ya la tiene y no se le manda otra vez."""
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			nombre = self.dte(si, "contingencia")
			falso.caido = False
			contingencia.revisar()
			self.detener()
			falso.sellar(si.dte)
			falso.consulta_caida = True
			self.reanudar(falso, 1, sin_nube=1)
			regularizacion.regularizar(nombre)
			self.assertEqual((self.dte(si)[0], falso.eventos, falso.lotes), ("Contingencia", {}, {}))
			falso.consulta_caida = False
			originales.revisar_por_comprobar()
			self.sin_original(si)

	def test_sin_sello_sigue_como_antes(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			self.detener()
			emision.emitir(si.dte)
			self.reanudar(falso, 0, margen=10, sin_nube=1)
			self.assertIn(si.dte, [kw.get("nombre") for _, kw in falso.cola])
			emision.emitir(si.dte)
			self.assertEqual((self.dte(si)[0], self.numero(si)), ("Procesado", 11))

	def test_la_respuesta_que_se_perdio_sin_restaurar_un_respaldo(self):
		"""El archivo de ERPNext es el único: el sello es suyo."""
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))
			emision.emitir(si.dte)
			self.assertEqual(self.dte(si)[0], "Transmitiendo")
			self.detener()
			self.reanudar(falso, 1, sin_nube=1)
			self.assertEqual(
				self.dte(si, "estado", "motivo_espera", "recuperado", "sello"),
				("Procesado", None, 0, falso.sellados[si.dte]),
			)

	def test_la_respuesta_que_se_perdio_antes_del_dano(self):
		with mh(sin_esperas=True) as falso:
			si = self.validada()
			falso.perder.add(("recepcion", si.dte))
			emision.emitir(si.dte)
			self.detener()
			for contesta, falta in (
				({}, "Indica si"),
				({"restaurado": "true"}, "Indica si"),
				({"restaurado": "1"}, "Escribe la hora"),
			):
				with self.assertRaisesRegex(frappe.ValidationError, falta):
					self.reanudar(falso, 1, sin_nube=1, perdido=json.dumps(contesta))
			self.assertEqual(self.correlativo()[1], 1)
			horas = {
				"restaurado": "1",
				"hora_respaldo": str(now_datetime()),
				"hora_dano": str(now_datetime()),
			}
			self.reanudar(falso, 1, sin_nube=1, perdido=json.dumps(horas))
			self.sin_original(si)

	def test_no_toca_el_que_erpnext_todavia_envia(self):
		with mh(sin_esperas=True) as falso:
			falso.caido = True
			si = self.validada()
			emision.emitir(si.dte)
			antes = self.dte(si, "estado", "etapa_contingencia", "motivo_espera", "recuperado")
			self.assertEqual(antes[0], "Contingencia")
			jws = archivos.leer(si.dte, f"{si.dte}.jws").decode()
			contenido = json.loads(archivos.contenido_firmado(jws)) | {"firmaElectronica": jws}
			for caido in (True, False):
				falso.caido = falso.consulta_caida = caido
				r = self.subir(json.dumps(contenido).encode())
				self.assertEqual(r["situacion"], ro.NO_SE_GUARDO)
				self.assertIn("No hay que facturar esa venta de nuevo", r["texto"])
				self.assertEqual(
					self.dte(si, "estado", "etapa_contingencia", "motivo_espera", "recuperado"), antes
				)

	def test_un_archivo_de_la_nube_que_firmo_otro(self):
		with mh(sin_esperas=True):
			ana, contenido = self.perdida(copiar=False)
			ajeno = ro.de_firmado(self.firmado_por_otro(json.loads(contenido))["firmaElectronica"])
			self.assertEqual(originales.recuperar(ajeno, EMPRESA, "nube/ana.jws"), ro.NO_SE_GUARDO)
			self.assertFalse(frappe.db.exists(DT, ana.dte))
