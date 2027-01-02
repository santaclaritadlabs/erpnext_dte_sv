"""Lo que la nube guarda de una empresa y no está en la lista de números: las invalidaciones y los Eventos de Retorno que ERPNext perdió al
restaurar un respaldo (ESP-022). Los demás DTE se buscan por su número, en numeracion_botones."""

import frappe

from erpnext_dte_sv import conexion, conservacion, datos, invalidados, originales
from erpnext_dte_sv.registro import DT
from erpnext_dte_sv.reglas import archivo
from erpnext_dte_sv.reglas import originales as reglas
from erpnext_dte_sv.reglas.configuracion import AMBIENTES, RETORNO


def recuperar(empresa, ambiente, respaldo, dano):
	"""Los retornos de los meses entre el respaldo y el daño, si se conocen esas horas, y todas las invalidaciones que falten. Devuelve
	(situaciones de los retornos, de las invalidaciones, códigos que no se pudieron recuperar). Hace commit."""
	s3, bucket = conservacion.cliente(empresa)
	nit, codigo_ambiente = datos.nit(empresa), AMBIENTES[ambiente]
	retornos, invalidaciones, fallidos = [], [], []
	for mes in archivo.meses(respaldo, dano) if dano else ():
		carpeta = f"{nit}/{codigo_ambiente}/{mes}/"
		for codigo in _sin_terminar(conservacion.codigos_copiados(s3, bucket, carpeta, ".json")):
			retornos.append(_intentar(codigo, fallidos, _retorno, (s3, bucket, carpeta, codigo), empresa))
	marcas = archivo.ruta_invalidado(nit, codigo_ambiente, "")
	for codigo in _sin_invalidar(conservacion.codigos_copiados(s3, bucket, marcas)):
		invalidaciones.append(
			_intentar(codigo, fallidos, _invalidacion, (s3, bucket, marcas + codigo), empresa)
		)
	return [s for s in retornos if s], invalidaciones, fallidos


def _intentar(codigo, fallidos, recuperar_uno, donde, empresa):
	"""La situación de uno. El que falla va a fallidos y no detiene a los demás. Hace commit."""
	try:
		situacion = recuperar_uno(*donde, empresa)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(f"DTE {codigo}: no se pudo recuperar de la nube")
		frappe.db.commit()
		situacion = reglas.NO_SE_GUARDO
	if situacion == reglas.NO_SE_GUARDO:
		fallidos.append(codigo)
	return situacion


def _sin_terminar(codigos):
	tiene = {"name": ["in", codigos or [""]], "estado": ["in", reglas.FINALES]}
	return sorted(set(codigos) - set(frappe.get_all(DT, tiene, pluck="name")))


def _sin_invalidar(codigos):
	tiene = {"name": ["in", codigos or [""]], "invalidado_por": ["is", "set"]}
	return sorted(set(codigos) - set(frappe.get_all(DT, tiene, pluck="name")))


def _retorno(s3, bucket, carpeta, codigo, empresa):
	"""None si el archivo es de otro tipo: los eventos de invalidación y de contingencia están en la misma carpeta."""
	clave, firmado, _ = conservacion.firmado_copiado(s3, bucket, carpeta, codigo)
	if not firmado or reglas.tipo_firmado(firmado) != RETORNO:
		return None
	return originales.recuperar(reglas.de_firmado(firmado), empresa, clave)


def _invalidacion(s3, bucket, marca, empresa):
	"""La marca lleva la ruta del evento."""
	ruta = conservacion.leer_copia(s3, bucket, marca).decode()
	ev = reglas.leer_invalidacion(conservacion.leer_copia(s3, bucket, ruta))
	if not ev or not conexion.lo_firmo(empresa, ev.ambiente, ev.jws):
		return reglas.NO_SE_GUARDO
	return invalidados.guardar(ev, empresa, ruta)
