import base64
import os
import time

import frappe
from frappe.model.document import Document
from frappe.utils import get_fullname, get_link_to_form, getdate, today
from frappe.utils.password import get_decrypted_password

from erpnext_dte_sv import (
	ambiente_del_sitio,
	aprobadores,
	asuetos,
	bitacora,
	cargos,
	conexion,
	conservacion,
	datos,
	impresion,
	llaves,
	renta_configuracion,
	resumen,
)
from erpnext_dte_sv.dte_sv.doctype.correlativo_dte.correlativo_dte import exigir_respuesta
from erpnext_dte_sv.reglas import ambiente as ra
from erpnext_dte_sv.reglas import aprobacion, archivo, cde, constancia_renta, firma, invalidacion, renta
from erpnext_dte_sv.reglas import configuracion as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import proteccion as prot
from erpnext_dte_sv.reglas.correlativo import ejercicio
from erpnext_dte_sv.reglas.formatos import solo_digitos

AMBIENTES = ("Pruebas", "Producción")
CREDENCIALES = ("contrasena_api", "contrasena_llave")
# Los escribe el conector, nunca el formulario ni la API: al guardar se conserva lo que hay en la base de datos.
CAMPOS_DEL_CONECTOR = (
	"activo_desde",
	"sitio_autorizado",
	"riesgo_aceptado",
	"certificado_cargado",
	"certificado_cargado_produccion",
	"huella_llave",
	"llave_de_datos_cifrada",
	"fallos_correo_respaldo",
	"error_correo_respaldo",
	"correo_probado",
	*(
		f"{c}_{a}"
		for a in ("pruebas", "produccion")
		for c in ("estado", "token_vence", "bloqueo", "certificado_vence", "aviso_vencimiento")
	),
)
SOLO_SYSTEM_MANAGER = set(prot.CAMPOS_PROTECCION)


def _escrita(valor):
	"""Frappe deja asteriscos en un campo de contraseña que nadie cambió."""
	return bool(valor) and not set(valor) <= {"*"}


class EmisorDTE(Document):
	def onload(self):
		vence = self.get(f"certificado_vence_{conexion.amb(self.ambiente)}")
		self.set_onload(
			"aviso_vencimiento", firma.aviso_en_el_formulario(vence and getdate(vence), getdate(today()))
		)
		self.set_onload("sitio_actual", conexion.identidad_actual())
		self.set_onload("formato_mh", impresion.formato_mh_html(self.name))
		self.set_onload("que_se_aprueba", aprobacion.opciones([r.tipo_documento for r in self.tipos_dte]))
		sitio = ambiente_del_sitio.del_sitio()
		self.set_onload("ambiente_fijo", sitio.fijo)
		self.set_onload("mezclado", sitio.mezclado)
		self.set_onload("numeracion_fija", self._hay_numeros_de_produccion())
		self.set_onload("aviso_sin_copia", archivo.AVISO_SIN_COPIA)
		self.set_onload("aviso_contingencia", archivo.AVISO_CONTINGENCIA_SIN_CORREO)

	def validate_higher_perm_levels(self):
		"""DTE-EMISOR-05 antes de que Frappe devuelva en silencio los campos de nivel 1 sin permiso (RNF-096)."""
		antes = None if self.is_new() else self.get_latest()
		tecnicos = None
		for df in self.meta.fields:
			if df.permlevel != 1 or df.read_only or df.fieldtype in ("Section Break", "Column Break"):
				continue
			if not self._cambio(df, antes):
				continue
			sin_nivel = not self.flags.ignore_permissions and 1 not in self.get_permlevel_access()
			# La protección pide además el rol, por si alguien da el nivel 1 a otro rol.
			sin_rol = df.fieldname in SOLO_SYSTEM_MANAGER and datos.TECNICO not in frappe.get_roles()
			if (sin_nivel or sin_rol) and frappe.session.user != "Administrator":
				tecnicos = tecnicos or datos.tecnicos()
				frappe.throw(reglas.error_solo_tecnico(f"«{df.label}»", tecnicos), title="Sin permiso")
		super().validate_higher_perm_levels()

	def _cambio(self, df, antes):
		if df.fieldtype == "Table":
			campos = [
				c.fieldname
				for c in frappe.get_meta(df.options).fields
				if c.fieldtype not in ("Column Break", "Section Break")
			]

			def filas(doc):
				return [tuple(r.get(c) for c in campos) for r in (doc.get(df.fieldname) or [])] if doc else []

			return filas(self) != filas(antes)
		valor = self.get(df.fieldname)
		if df.fieldtype == "Password":
			return _escrita(valor)
		anterior = antes.get(df.fieldname) if antes else (df.default or None)
		if df.fieldtype == "Check":
			return int(valor or 0) != int(anterior or 0)
		return (valor or None) != (anterior or None)

	def validate(self):
		datos.error(
			reglas.error_empresa_con_emisor(
				self.empresa, self.is_new() and frappe.db.exists("Emisor DTE", self.empresa)
			)
		)

		antes = self.get_doc_before_save()
		for campo in CAMPOS_DEL_CONECTOR:
			self.set(campo, antes.get(campo) if antes else None)
		if self.is_new():
			self.sitio_autorizado = conexion.identidad_actual()
			self.estado_pruebas = self.estado_produccion = conexion.ESTADO_SIN_PROBAR
		if self.activo and not self.activo_desde:
			self.activo_desde = bitacora.ahora_sv()

		sitio = ambiente_del_sitio.del_sitio()
		self.ambiente = self.ambiente or (antes and antes.ambiente) or sitio.ambiente
		datos.error(
			reglas.error_confirmacion(
				self.empresa,
				antes.ambiente if antes else sitio.ambiente,
				self.ambiente,
				antes and antes.activo,
				self.activo,
				self.confirmar_cambio,
			)
		)
		self.confirmar_cambio = 0
		self.codigo_ambiente = reglas.codigo_ambiente(self.ambiente)
		self.usuario_api = solo_digitos(self.nit)

		tipos = [r.tipo_documento for r in self.tipos_dte]
		for tipo in tipos:
			datos.error(reglas.error_tipo_no_soportado(tipo))
		datos.error(reglas.error_tipo_repetido(tipos))
		datos.error(reglas.error_sin_tipos(self.empresa, self.activo, tipos))
		datos.error(reglas.error_sin_asuetos(tipos, self.lista_asuetos))
		datos.error(
			cde.error_emisor(
				tipos, self.resolucion_donatario, self.detalle_resolucion, self.cuenta_donaciones
			)
		)
		for tipo in set(datos.tipos(self.name)) - set(tipos):
			datos.error(
				reglas.error_tipo_en_punto_de_venta(tipo, datos.punto_de_venta_con_tipo(self.empresa, tipo))
			)
		datos.error(
			reglas.error_cambio_numeracion(
				antes and antes.numeracion,
				self.numeracion,
				self._hay_numeros_de_produccion(),
			)
		)
		datos.error(reglas.error_caja_01(self.activo, datos.tiene_cajas(self.empresa), tipos))
		datos.error(
			invalidacion.error_responsables(
				[
					(r.usuario, r.nombre, r.tipo_documento, r.numero_documento)
					for r in self.responsables_invalidacion
				]
			)
		)
		aprobadores.revisar_tabla(self)
		self._avisos()
		self._proteccion(antes)
		self._credenciales(antes)
		self._ambiente(antes, sitio)
		if self.calcular_renta and not self.cuenta_renta_retenida:
			datos.error(
				renta.error_sin_cuenta(
					self.empresa,
					self.meta.get_label("cuenta_renta_retenida"),
					"calcular la retención de renta",
				)
			)
		cargos.revisar_cuenta_de_propinas(self.empresa, self.cuenta_propinas)
		self._validar_ajustes(antes)

	def _ambiente(self, antes, sitio):
		anterior = antes.ambiente if antes else sitio.ambiente
		if self.ambiente != anterior:
			datos.error(ambiente_del_sitio.error_al_elegir(sitio, self.ambiente))
			if self.ambiente != (anterior or reglas.PRUEBAS) and not self._completas(self.ambiente):
				frappe.throw(reglas.error_ambiente_sin_credenciales(self.ambiente))
		if not self.activo:
			return
		datos.error(ra.error_sin_elegir(self.empresa, self.ambiente))
		if not (antes and antes.activo):
			datos.error(ambiente_del_sitio.impedimento(self.ambiente)[1])
			exigir_respuesta(self.empresa, self.numeracion, self.ambiente)

	def _hay_numeros_de_produccion(self):
		return datos.hay_numeros_de_produccion(self.empresa, ejercicio(getdate()))

	def _validar_ajustes(self, antes):
		"""Color, espera, moneda, copia externa y resumen diario."""
		datos.error(archivo.error_color(self.color_rg))
		datos.error(constancia_renta.error_firma_publica(self.firma_imagen))
		minima, maxima = conexion.ESPERA_POR_OMISION, conexion.ESPERA_MAXIMA
		if not minima <= (self.espera_mh or minima) <= maxima:
			frappe.throw(f"La espera de respuesta del MH va de {minima} a {maxima} segundos.")
		if self.activo:
			datos.error(
				rd.error_moneda(
					self.empresa, frappe.get_cached_value("Company", self.empresa, "default_currency")
				)
			)
		datos.error(
			reglas.error_destinatarios_del_resumen(
				self.resumen_diario, [r.as_dict() for r in self.destinatarios_resumen]
			)
		)
		self._validar_copias(antes)

	def _validar_copias(self, antes):
		"""Las dos copias externas, o la aceptación de quedarse sin ninguna."""
		if self.copia_nube or self.copia_correo:
			self.acepto_riesgo_copia = 0
		if not self.acepto_riesgo_copia:
			self.riesgo_copia_aceptado = None
		elif not (antes and antes.acepto_riesgo_copia):
			self.riesgo_copia_aceptado = f"Aceptado por {get_fullname()} el {firma.fecha(time.time())}"
			datos.avisar(
				datos.administradores(),
				f"Riesgo aceptado: sin copia externa ({self.name})",
				f"{get_fullname()} aceptó el riesgo de no tener copia externa para {self.name}: los archivos de los DTE "
				"quedan solo en este servidor. Si se pierde, se pierden.",
				"Emisor DTE",
				self.name,
			)
		datos.error(archivo.error_correo_de_respaldo(self.copia_correo, self.correo_respaldo))
		if self.ambiente == "Producción":
			datos.error(
				archivo.error_sin_probar(
					(self.copia_nube, self.copia_correo),
					(
						(self.archivo_probado or "").startswith(
							f"{self.s3_endpoint or ''}|{self.s3_bucket or ''}|"
						),
						self.correo_probado == self.correo_respaldo,
					),
					acepta_el_riesgo=self.acepto_riesgo_copia,
				)
			)
		secreto = self.get("s3_secreto")
		if _escrita(secreto):
			conexion.guardar(
				self.name,
				"s3_secreto",
				secreto,
				self.flags.llave if self.flags.llave is not None else conexion.llave_de_datos(self),
			)
			self.s3_secreto = "*" * 10
		anterior = antes.copia_nube if antes else 0
		destino = [self.s3_endpoint, self.s3_bucket]
		cambiado = bool(antes) and destino != [antes.s3_endpoint, antes.s3_bucket]
		if anterior != self.copia_nube or cambiado:
			self.flags.cambio_de_copia = (anterior, self.copia_nube, cambiado)

	def on_update(self):
		if self.ambiente != ambiente_del_sitio.del_sitio().ambiente and self.has_value_changed("ambiente"):
			ambiente_del_sitio.elegir(self.ambiente)
		for destinatarios, texto in self.flags.get("avisos") or []:
			datos.avisar(destinatarios(), texto, texto, self.doctype, self.name)
		resumen.destinatarios_cambiados(self)
		if self.has_value_changed("lista_asuetos"):
			asuetos.recalcular(self.name)
		renta_configuracion.emisor_guardado(self)
		if self.flags.get("cambio_de_copia"):
			conservacion.cambio_de_opcion(self.empresa, *self.flags.cambio_de_copia)

	def on_trash(self):
		frappe.throw(reglas.MSG_BORRAR_EMISOR)

	def _avisos(self):
		datos.aviso(
			reglas.aviso_datos_de_empresa(
				get_link_to_form("Company", self.empresa),
				self.nit,
				self.nrc,
				self.nombre_empresa,
				self.actividad_economica,
			)
		)
		zona = reglas.aviso_zona_horaria(frappe.utils.get_system_timezone(), datos.tecnicos())
		if zona:
			datos.aviso(zona)
			self._avisar(zona, datos.administradores_y_tecnicos)
		for est in frappe.get_all(
			"Establecimiento DTE", filters={"emisor": self.name, "activo": 1}, fields=["name", "codigo_mh"]
		):
			datos.aviso(
				reglas.aviso_establecimiento_sin_puntos_de_venta(
					est.codigo_mh,
					frappe.db.exists("Punto de Venta DTE", {"establecimiento": est.name, "activo": 1}),
				)
			)

	def _completas(self, ambiente):
		s = conexion.sufijo(ambiente)
		return all(self.get(c + s) for c in CREDENCIALES) and bool(
			self.get("certificado_cargado" + s) or self.get("certificado_archivo" + s)
		)

	# --- Protección adicional (RNF-058) ---

	def _typed(self):
		"""Contraseñas del servicio de llaves recién escritas en el formulario."""
		return {
			c: self.get(c)
			for c in prot.CAMPOS_PROTECCION[2:]
			if self.meta.get_field(c).fieldtype == "Password" and _escrita(self.get(c))
		}

	def _proteccion(self, antes):
		"""Cambiar de opción o sus datos vuelve a cifrar todas las credenciales en el mismo guardado.
		Deja en self.flags.llave la llave con que se cifran las credenciales que se escriban ahora."""
		usuario = get_fullname()
		anterior = antes.proteccion if antes else None
		if self.proteccion != prot.NINGUNA:
			self.acepto_riesgo = 0
		datos.error(prot.error_riesgo(self.proteccion, anterior, self.acepto_riesgo))
		datos.error(
			prot.error_direccion(self.proteccion, self.get(prot.DIRECCIONES.get(self.proteccion, "")))
		)
		aceptada_antes = antes and antes.proteccion == prot.NINGUNA and antes.acepto_riesgo
		if self.proteccion == prot.NINGUNA and self.acepto_riesgo and not aceptada_antes:
			self.riesgo_aceptado = f"Aceptado por {usuario} el {firma.fecha(time.time())}"
			self._avisar(prot.aviso_riesgo_aceptado(usuario, self.empresa))
		elif not self.acepto_riesgo:
			self.riesgo_aceptado = None

		cambio = self.is_new() or any(
			self._cambio(self.meta.get_field(c), antes)
			for c in prot.CAMPOS_PROTECCION
			if c != "acepto_riesgo"
		)
		if not cambio:
			try:
				self.flags.llave = (
					conexion.llave_de_datos(self) if self._hay_credenciales_escritas() else None
				)
			except prot.LlaveNoDisponible as e:
				frappe.throw(str(e))
			return

		self.flags.llave = self._llave_nueva()
		if not self.is_new():
			self._volver_a_cifrar(antes)
			if anterior != self.proteccion:
				self._avisar(prot.aviso_proteccion_cambiada(usuario, self.empresa, anterior, self.proteccion))

	def _llave_nueva(self):
		self.huella_llave = self.llave_de_datos_cifrada = None
		try:
			if self.proteccion == prot.NINGUNA:
				return None
			if self.proteccion == prot.VARIABLE:
				llave = prot.llave_de_variable(os.environ.get(prot.VARIABLE_DE_ENTORNO), None, self.empresa)
				self.huella_llave = prot.huella(llave)
				return llave
			llave = prot.nueva_llave()
			cfg = conexion.config_servicio(self, self._typed())
			self.llave_de_datos_cifrada = llaves.cifrar(self.proteccion, cfg, self.empresa, llave)
			return llave
		except prot.LlaveNoDisponible as e:
			frappe.throw(str(e))

	def _llave_anterior(self, antes):
		"""La llave de datos con los datos guardados del servicio; si fallan y el servicio es el mismo, con los
		datos nuevos (p. ej. el técnico revocó la credencial vieja del servicio y escribió la nueva)."""
		try:
			return conexion.llave_de_datos(antes)
		except prot.LlaveNoDisponible:
			if antes.proteccion != self.proteccion or self.proteccion in (prot.NINGUNA, prot.VARIABLE):
				raise
			return conexion.llave_de_datos(antes, conexion.config_servicio(self, self._typed()))

	def _volver_a_cifrar(self, antes):
		"""Pasa las credenciales de la llave vieja a la nueva. Sin la llave vieja no se guarda el cambio
		(DTE-LLAVE-04): si se perdió para siempre, el técnico descarta antes las credenciales guardadas."""
		campos = [c + conexion.sufijo(a) for a in AMBIENTES for c in (*CREDENCIALES, "certificado")] + [
			"s3_secreto"
		]
		valores = {}
		if any(get_decrypted_password(self.doctype, self.name, c, raise_exception=False) for c in campos):
			try:
				vieja = self._llave_anterior(antes)
				valores = {c: conexion.leer(self.name, c, vieja, self.empresa) for c in campos}
			except prot.LlaveNoDisponible as e:
				frappe.throw(
					prot.msg_llave_04(antes.proteccion, self.proteccion, str(e)),
					title="Protección adicional de las credenciales",
				)
		for c in campos:
			if valores.get(c):
				conexion.guardar(self.name, c, valores[c], self.flags.llave)
			else:
				conexion.remove_encrypted_password(self.doctype, self.name, c)
		for a in AMBIENTES:
			conexion.borrar_token(self.name, a)
			self.set(f"token_vence_{conexion.amb(a)}", None)

	def _avisar(self, texto, destinatarios=datos.administradores):
		"""Se envía en on_update, cuando ya se sabe que el guardado sigue."""
		self.flags.avisos = [*(self.flags.avisos or []), (destinatarios, texto)]

	# --- Credenciales por ambiente ---

	def _hay_credenciales_escritas(self):
		return any(
			_escrita(self.get(c + conexion.sufijo(a))) or self.get("certificado_archivo" + conexion.sufijo(a))
			for a in AMBIENTES
			for c in CREDENCIALES
		)

	def _credenciales(self, antes):
		llave = self.flags.llave
		for ambiente in AMBIENTES:
			s, a = conexion.sufijo(ambiente), conexion.amb(ambiente)
			api, contrasena = self.get("contrasena_api" + s), self.get("contrasena_llave" + s)
			archivo = self._archivo(ambiente)
			if archivo or _escrita(api) or _escrita(contrasena):
				datos.error(ambiente_del_sitio.impedimento(ambiente)[1])
			vaciada = not api and antes and antes.get("contrasena_api" + s)
			if _escrita(api) or vaciada:
				if api:
					conexion.guardar(self.name, "contrasena_api" + s, api, llave)
					self.set("contrasena_api" + s, "*" * 10)
				# Una contraseña nueva, o ninguna, levanta el bloqueo y vale el token (RNF-017).
				conexion.borrar_token(self.name, ambiente)
				self.set(f"token_vence_{a}", None)
				self.set(f"bloqueo_{a}", None)
				self.set(f"codigo_bloqueo_{a}", None)
				self.set(f"estado_{a}", conexion.ESTADO_SIN_PROBAR)
			if not (archivo or _escrita(contrasena)):
				continue
			contenido = (
				archivo[1]
				if archivo
				else base64.b64decode(conexion.leer(self.name, "certificado" + s, llave, self.empresa) or "")
			)
			if not _escrita(contrasena):
				contrasena = conexion.leer(self.name, "contrasena_llave" + s, llave, self.empresa)
			try:
				cert = firma.leer(contenido)
				firma.validar(cert, self.empresa, self.nit, contrasena, time.time())
			except firma.ErrorDeCertificado as e:
				frappe.throw(str(e), title="Certificado de firma")
			conexion.guardar(self.name, "contrasena_llave" + s, contrasena, llave)
			self.set("contrasena_llave" + s, "*" * 10)
			if archivo:
				conexion.guardar(self.name, "certificado" + s, base64.b64encode(contenido).decode(), llave)
				nombre = (
					archivo[0] if len(archivo[0]) <= 40 else archivo[0][:30] + "…" + archivo[0][-9:]
				)  # campo de 140
				self.set("certificado_cargado" + s, firma.resumen(cert, firma.fecha(time.time()), nombre))
				self.set(f"certificado_vence_{a}", firma.fecha_de_vencimiento(cert))
				self.set(f"aviso_vencimiento_{a}", None)

	def _archivo(self, ambiente):
		"""(nombre, contenido) del certificado subido, y borra el archivo (RNF-050). None si no se subió."""
		campo = "certificado_archivo" + conexion.sufijo(ambiente)
		url = self.get(campo)
		if not url:
			return None
		datos.error(reglas.error_certificado_publico(url))
		archivo = frappe.get_doc("File", {"file_url": url})
		contenido = archivo.get_content()
		if isinstance(contenido, str):
			contenido = contenido.encode()
		self.set(campo, None)
		# Subido dos veces, Frappe guarda un solo archivo en disco con varios registros, y solo lo borra
		# del disco (al confirmar la transacción) con el último.
		filtro = (
			{"content_hash": archivo.content_hash} if archivo.content_hash else {"file_url": archivo.file_url}
		)
		for nombre in frappe.get_all("File", filters=filtro, pluck="name"):
			frappe.delete_doc("File", nombre, ignore_permissions=True)
		return archivo.file_name, contenido


@frappe.whitelist()
def valores_propuestos():
	"""Con lo que viene un emisor nuevo: la factura y el ambiente del sitio."""
	frappe.has_permission("Emisor DTE", "create", throw=True)
	sitio = ambiente_del_sitio.del_sitio()
	return {
		"tipos_dte": [{"tipo_documento": reglas.FACTURA}],
		"ambiente": sitio.ambiente,
		"ambiente_fijo": sitio.fijo,
	}


@frappe.whitelist()
def tipos_soportados():
	"""Los tipos que ofrece la tabla «Tipos de DTE»: los que esta versión del conector emite."""
	frappe.has_permission("Emisor DTE", "read", throw=True)
	return sorted(reglas.TIPOS_SOPORTADOS)
