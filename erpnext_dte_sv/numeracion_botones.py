"""«Reanudar numeración» del Correlativo DTE: qué DTE tiene la copia externa y no ERPNext, y desde qué número se sigue."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import frappe
from frappe.utils import cint, now_datetime

from erpnext_dte_sv import agentes, archivos, bitacora, conservacion, datos
from erpnext_dte_sv.numeracion import CORRELATIVO
from erpnext_dte_sv.registro import (
	DT,
	PENDIENTE,
	TRANSMITIENDO,
	del_documento_firmado,
	encolar_emision,
	escribir,
)
from erpnext_dte_sv.reglas import archivo
from erpnext_dte_sv.reglas import correlativo as reglas
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.bitacora import NUMERACION_REANUDADA
from erpnext_dte_sv.reglas.configuracion import AMBIENTES
from erpnext_dte_sv.transmision import encolar_reintentos

LECTURAS_A_LA_VEZ = 16


def _serie_detenida(nombre, *, bloquear=False):
	"""La serie, después de revisar el rol y el permiso sobre la empresa."""
	frappe.only_for(datos.TECNICO)
	c = frappe.db.get_value(
		CORRELATIVO,
		nombre,
		["name", "empresa", "establecimiento", "ejercicio", "ultimo_numero", "detenida", "reanudada_desde"],
		as_dict=True,
		for_update=bloquear,
	)
	if not c:
		frappe.throw("No existe ese correlativo.", frappe.DoesNotExistError)
	frappe.has_permission("Emisor DTE", "read", c.empresa, throw=True)
	if not c.detenida:
		frappe.throw("La numeración ya se reanudó.")
	return c


def _comparar(c):
	"""(el mayor número de la copia externa, los DTE que ERPNext no tiene). Cada DTE: numero, codigo, clave, firmado, sellado, documento, y
	local si ERPNext lo tiene todavía sin emitir."""
	if frappe.db.get_value("Emisor DTE", c.empresa, "copia_externa") != archivo.S3:
		return 0, []
	s3, bucket = conservacion.cliente(c.empresa)
	nit, ambiente = datos.nit(c.empresa), frappe.db.get_value("Emisor DTE", c.empresa, "ambiente")
	carpeta = conservacion.carpeta_de_numeros(nit, ambiente, c.ejercicio, c.establecimiento)
	copiados = conservacion.numeros_copiados(s3, bucket, carpeta, c.reanudada_desde)
	locales = {
		d.name: d
		for d in frappe.get_all(
			DT, {"empresa": c.empresa}, ["name", "estado", "numero_control", "documento_tipo", "documento"]
		)
	}
	faltan = [
		SimpleNamespace(numero=numero, codigo=codigo, mes=mes, local=locales.get(codigo))
		for numero, mes, codigo in copiados
		if codigo not in locales or reglas.sin_emitir(locales[codigo].estado, locales[codigo].numero_control)
	]

	def leer(f):
		meses = f"{nit}/{AMBIENTES[ambiente]}/{c.ejercicio}/{f.mes:02d}/"
		return conservacion.firmado_copiado(s3, bucket, meses, f.codigo)

	with ThreadPoolExecutor(LECTURAS_A_LA_VEZ) as hilos:
		for f, (clave, firmado, sellado) in zip(faltan, hilos.map(leer, faltan), strict=True):
			f.clave, f.firmado, f.sellado = clave, firmado, sellado
			f.documento = rd.leer(archivos.contenido_firmado(firmado)) if firmado else None
	return max((numero for numero, _, _ in copiados), default=0), faltan


def _a_la_vista(f):
	fila = {"numero": f.numero, "codigo": f.codigo, "sellado": f.sellado}
	if f.local:
		fila |= {"documento_tipo": f.local.documento_tipo, "documento": f.local.documento}
	if f.documento:
		ident = f.documento["identificacion"]
		fila |= {
			"numero_control": ident["numeroControl"],
			"fecha": ident["fecEmi"],
			"receptor": rd.receptor_de(f.documento)["nombre"],
			"total": float(rd.total(f.documento["resumen"])),
		}
	return fila


@frappe.whitelist(methods=["POST"])
def comparar(nombre):
	"""Lo que muestra el cuadro."""
	c = _serie_detenida(nombre)
	en_la_copia, faltan = _comparar(c)
	return {
		"faltan": [_a_la_vista(f) for f in faltan],
		"ultimo": max(c.ultimo_numero, en_la_copia),
		"a_mano": reglas.se_escribe_a_mano(c.ultimo_numero, en_la_copia),
	}


@frappe.whitelist(methods=["POST"])
def reanudar(nombre, ultimo):
	"""La serie sigue después de ese número y salen los DTE que esperaban. Un DTE que en ERPNext seguía sin emitir toma el
	documento firmado que ya se envió, en vez de firmarse otra vez con otro número. Hace commit."""
	agentes.solo_personas()
	en_la_copia, faltan = _comparar(_serie_detenida(nombre))
	por_recuperar = [f for f in faltan if f.local]
	for f in por_recuperar:
		if not f.firmado:
			frappe.throw(reglas.msg_sin_firmado(f.numero, f.codigo, f.local.documento))
	frappe.db.commit()  # lo que sigue lee la base como está ahora, no como estaba antes de leer la copia externa
	# Primero los DTE y después la serie, en el mismo orden que la emisión: al revés se bloquearían entre sí.
	for f in por_recuperar:
		frappe.db.get_value(DT, f.codigo, "name", for_update=True)
	c = _serie_detenida(nombre, bloquear=True)
	ultimo = cint(ultimo)
	datos.error(reglas.error_al_reanudar(ultimo, c.ultimo_numero, en_la_copia))
	for f in por_recuperar:
		_recuperar(f)
	frappe.db.set_value(
		CORRELATIVO, nombre, {"ultimo_numero": ultimo, "reanudada_desde": ultimo, "detenida": 0}
	)
	bitacora.anotar(
		NUMERACION_REANUDADA,
		c.empresa,
		detalle={
			"correlativo": nombre,
			"ultimo_numero": [c.ultimo_numero, ultimo],
			"faltan": [[f.numero, f.codigo] for f in faltan if not f.local],
			"recuperados": [f.codigo for f in por_recuperar],
		},
	)
	frappe.get_doc(CORRELATIVO, nombre).add_comment(
		"Info",
		frappe.render_template(
			"erpnext_dte_sv/plantillas/numeracion_reanudada.html",
			{"ultimo": ultimo, "faltan": [_a_la_vista(f) for f in faltan if not f.local]},
		),
	)
	frappe.db.commit()
	for codigo in frappe.get_all(
		DT, {"empresa": c.empresa, "estado": PENDIENTE, "motivo_espera": reglas.NUM_01}, pluck="name"
	):
		encolar_emision(codigo)


def _recuperar(f):
	"""El DTE salió después del respaldo: guarda el mismo documento firmado y lo consulta en el MH."""
	dte = frappe.db.get_value(
		DT,
		f.codigo,
		["empresa", "tipo_dte", "receptor", "estado", "numero_control"],
		as_dict=True,
		for_update=True,
	)
	if not reglas.sin_emitir(dte.estado, dte.numero_control):
		return
	jws = f"{f.codigo}.jws"
	archivos.guardar(f.codigo, jws, f.firmado.encode())
	frappe.db.set_value(
		"DTE Archivo", {"parent": f.codigo, "nombre": jws}, "clave", f.clave, update_modified=False
	)
	escribir(
		f.codigo,
		estado=TRANSMITIENDO,
		envios=1,
		ultimo_envio=now_datetime(),
		situacion="Ya se había enviado al MH: el conector lo consulta.",
		**del_documento_firmado(dte, f.documento["identificacion"]["numeroControl"], f.documento),
	)
	frappe.db.after_commit.add(lambda: encolar_reintentos(f.codigo))
