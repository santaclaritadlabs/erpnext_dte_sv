"""La liquidación a un mandante (ESP-014): qué DTE se le deben liquidar, los renglones y los totales del documento, el armado del
comprobante de liquidación y sus avisos. Las decisiones están en reglas/cle.py; el envío es el de cualquier DTE (emision.py)."""

from collections import Counter

import frappe
from frappe.utils import getdate

from erpnext_dte_sv import asuetos, datos, emision_validar, lectura
from erpnext_dte_sv import invalidacion_base as base
from erpnext_dte_sv.bitacora import ahora_sv
from erpnext_dte_sv.registro import DE_ORIGEN, DT, INVALIDACION, INVALIDADO, PROCESADO
from erpnext_dte_sv.reglas import cle, montos, plazos, tercero, turismo, validacion
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas.configuracion import LIQUIDACION, LIQUIDACION_A_MANDANTE
from erpnext_dte_sv.reglas.representacion import TIPOS_DTE

RENGLON = "Documento Liquidado DTE"
COLUMNAS = {  # campo de la fila: campo del renglón del DTE
	"no_sujetas": "ventaNoSuj",
	"exentas": "ventaExenta",
	"gravadas": "ventaGravada",
	"exportacion": "exportaciones",
	"iva": "ivaItem",
	"turismo": "turismo",
}
TOTALES = {
	"total_no_sujetas": "totalNoSuj",
	"total_exentas": "totalExenta",
	"total_gravadas": "totalGravada",
	"total_exportacion": "exportacion",
	"iva_percibido": "ivaPerci",
	"total": "total",
}


# --- Los DTE de un mandante ---


def ya_liquidados(dtes, *, bloquear=False):
	"""{DTE: {invalidado (0 o 1): liquidación}} de las liquidaciones vigentes: validadas y sin invalidar. Con bloquear, la lectura
	ve lo último confirmado."""
	if not dtes:
		return {}
	fila, doc = frappe.qb.DocType(RENGLON), frappe.qb.DocType(LIQUIDACION_A_MANDANTE)
	consulta = (
		frappe.qb.from_(fila)
		.join(doc)
		.on(doc.name == fila.parent)
		.select(fila.dte, fila.invalidado, doc.name)
		.where(fila.dte.isin(dtes) & (doc.docstatus == 1) & (doc.dte_estado != INVALIDADO))
	)
	salida = {}
	for dte, invalidado, nombre in (consulta.for_update() if bloquear else consulta).run():
		salida.setdefault(dte, {})[invalidado] = nombre
	return salida


def la_que_resta(nombre):
	"""La liquidación vigente que ya informa como invalidado un documento que esta informó activo, o None. Mientras exista, esta no
	se invalida: al mandante le quedaría solo el renglón que resta."""
	activos = frappe.get_all(RENGLON, filters={"parent": nombre, "invalidado": 0}, pluck="dte")
	otras = {por_estado.get(1) for por_estado in ya_liquidados(activos).values()} - {None, nombre}
	return min(otras, default=None)


def _se_invalida(nombre):
	return bool(base.en_curso(frappe.db.get_value(LIQUIDACION_A_MANDANTE, nombre, "dte")))


def _leer(empresa, filtros, *, bloquear=False, or_filters=None):
	"""Los registros DTE de la empresa en su ambiente, como los piden las reglas de cle."""
	dtes = frappe.get_all(
		DT,
		filters={
			"empresa": empresa,
			"ambiente": frappe.db.get_value("Emisor DTE", empresa, "ambiente"),
			"clase": ["in", DE_ORIGEN],
			**filtros,
		},
		or_filters=or_filters,
		fields=["name", "tipo_dte", "estado", "fecha_emision", "mandante", "invalidado_por"],
		order_by="fecha_emision, creation",
	)
	eventos = dict(
		frappe.get_all(
			DT,
			filters={"name": ["in", [d.invalidado_por for d in dtes if d.invalidado_por]]},
			fields=["name", "fecha_emision"],
			as_list=True,
		)
	)
	liquidados = ya_liquidados([d.name for d in dtes], bloquear=bloquear)
	activos = {d.name: liquidados.get(d.name, {}).get(0) for d in dtes}
	invalidandose = {
		nombre
		for nombre in {activos[d.name] for d in dtes if d.estado == INVALIDADO} - {None}
		if _se_invalida(nombre)
	}
	return [
		{
			"codigo": d.name,
			"tipo": d.tipo_dte,
			"estado": d.estado,
			"fecha": getdate(d.fecha_emision),
			"invalidado_el": eventos.get(d.invalidado_por),
			"mandante": d.mandante,
			"activo_en": activos[d.name],
			"invalidado_en": liquidados.get(d.name, {}).get(1),
			"se_invalida": activos[d.name] in invalidandose,
		}
		for d in dtes
	]


def _del_mes(empresa, fecha, **filtros):
	"""Los candidatos: los emitidos en el mes y los que tienen en él su evento de invalidación."""
	mes = ["between", [fecha.replace(day=1), plazos.fin_de_mes(fecha)]]
	eventos = frappe.get_all(
		DT, filters={"empresa": empresa, "clase": INVALIDACION, "fecha_emision": mes}, pluck="name"
	)
	return _leer(
		empresa,
		{"estado": ["in", (PROCESADO, INVALIDADO)], "tipo_dte": ["in", cle.LIQUIDABLES], **filtros},
		or_filters=[["fecha_emision", *mes], *([["invalidado_por", "in", eventos]] if eventos else [])],
	)


# --- El documento ---


def traer_documentos(doc):
	"""Llena la tabla con lo que falta liquidar del mandante en el mes, hasta el máximo del MH. Devuelve el aviso, o None."""
	codigos = cle.por_liquidar(
		_del_mes(doc.company, doc.posting_date, mandante=doc.customer), doc.customer, doc.posting_date
	)
	doc.documentos = []
	caben = cle.los_que_caben(codigos)
	for codigo in caben:
		doc.append("documentos", {"dte": codigo})
	completar(doc)
	return cle.aviso_de_maximo(len(codigos), len(caben)) if codigos else cle.NADA_POR_LIQUIDAR


def completar(doc):
	"""Las filas y los totales, siempre desde los DTE: nadie los escribe. Se detiene en el primer documento que no se puede
	liquidar. Al validar bloquea al mandante: dos liquidaciones a la vez no se llevan el mismo documento."""
	codigos, al_validar = [f.dte for f in doc.documentos], doc.docstatus == 1
	datos.error(cle.error_de_maximo(len(codigos)))
	if al_validar:
		frappe.db.get_value("Customer", doc.customer, "name", for_update=True)
	dtes = {d["codigo"]: d for d in _leer(doc.company, {"name": ["in", codigos]}, bloquear=al_validar)}
	for codigo, cuantos in Counter(codigos).items():
		dte = dtes.get(codigo) or {"codigo": codigo, "mandante": None, "tipo": None, "estado": None}
		datos.error(cle.error_de_documento(dte, doc.customer, doc.posting_date))
		datos.error(cle.error_de_renglones(dte, cuantos))
	renglones = _renglones(dtes, codigos)
	for fila, l in zip(doc.documentos, renglones, strict=True):
		fila.update({campo: l[del_dte] for campo, del_dte in COLUMNAS.items()})
		fila.update(
			{
				"tipo": TIPOS_DTE[l["tipoDte"]],
				"fecha": l["fechaEmision"],
				"tributos": ", ".join(l["tributos"] or []),
				"invalidado": int(bool(l["observaciones"])),
			}
		)
	resumen = cle.calcular(renglones)
	doc.update({campo: resumen[del_dte] for campo, del_dte in TOTALES.items()})
	doc.total_iva = montos.tributo(resumen, rd.TRIBUTO_IVA)
	doc.total_turismo = montos.tributo(resumen, turismo.TRIBUTO)
	if codigos:
		doc.dte_condicion_operacion = cle.condicion(doc.dte_condicion_operacion, resumen["total"])
	return renglones


def _renglones(dtes, codigos):
	"""Un renglón por código; si uno está dos veces, la primera es activo y la segunda, invalidado."""
	invalidado = {codigo: iter(cle.estados_por_informar(dtes[codigo])) for codigo in dtes}
	documentos = dict(
		frappe.get_all(
			DT, filters={"name": ["in", codigos]}, fields=["name", "documento_validado"], as_list=True
		)
	)
	return [
		cle.renglon(
			{
				"documento": rd.leer(documentos[codigo]),
				"codigo": codigo,
				"fecha": dtes[codigo]["fecha"],
				"invalidado": next(invalidado[codigo]),
			}
		)
		for codigo in codigos
	]


def armar(doc, renglones):
	"""Al validar: las revisiones y la copia con que se firmará el comprobante, como en una factura (emision_validar)."""
	if not renglones:
		frappe.throw(cle.SIN_DOCUMENTOS)
	datos.error(
		rd.error_moneda(doc.company, frappe.get_cached_value("Company", doc.company, "default_currency"))
	)
	receptor, avisos = lectura.receptor_de_la_ficha(doc.customer)
	datos.error(tercero.error_datos(doc.customer_name, receptor, "liquidación"))
	if error := cle.error_negativo(doc.customer_name, cle.saldo(renglones)):
		asunto = f"Liquidación de {doc.customer_name}"
		datos.fallar_con_copia(doc.company, cle.CLE_05, asunto, error, datos.administradores())
	ambiente = frappe.db.get_value("Emisor DTE", doc.company, "codigo_ambiente")
	contenido = rd.compacto(
		cle.armar(
			{
				"identificacion": emision_validar.identificacion_de_muestra(
					LIQUIDACION, ambiente, doc.posting_date, "00:00:00"
				),
				"emisor": lectura.emisor(doc.company, doc.dte_establecimiento, doc.dte_punto_venta),
				"receptor": receptor,
				"renglones": renglones,
				"condicion": lectura.codigo_de_condicion(doc),
				"observaciones": doc.observaciones,
			}
		)
	)
	if problemas := validacion.revisar(contenido, lectura.catalogos()):
		frappe.throw(validacion.mensaje(problemas), lectura.FaltaDato, title="Facturación electrónica (MH)")
	doc.flags.dte_documento_validado = contenido.decode()
	for aviso in avisos:
		datos.aviso(aviso)


def fecha_atrasada(empresa):
	"""El último día del mes pasado si la empresa todavía puede fechar así una liquidación, o None."""
	return cle.fecha_atrasada(ahora_sv().date(), asuetos.del_emisor(empresa))


@frappe.whitelist()
def ofrece_el_mes_anterior(empresa, mandante):
	"""Para el formulario: si quedó algo por liquidar del mes pasado y todavía se puede."""
	frappe.has_permission(LIQUIDACION_A_MANDANTE, "create", throw=True)
	fecha = fecha_atrasada(empresa)
	return bool(fecha and cle.por_liquidar(_del_mes(empresa, fecha, mandante=mandante), mandante, fecha))


def copia_para_corregir(nombre):
	"""El borrador de la liquidación correcta, sin documentos: siguen en la original hasta que el MH selle su invalidación. None si
	su mes ya no se puede liquidar."""
	original = frappe.get_doc(LIQUIDACION_A_MANDANTE, nombre)
	fecha, hoy = getdate(original.posting_date), ahora_sv().date()
	if not cle.se_puede_repetir(fecha, hoy=hoy, atrasada=fecha_atrasada(original.company)):
		return None
	copia = frappe.copy_doc(original, ignore_no_copy=False)
	copia.mes_anterior = int(cle.periodo(fecha) != cle.periodo(hoy))
	copia.dte_reemplaza_a, copia.flags.dte_reemplazo = nombre, True
	copia.docstatus = 0  # copy_doc lo conserva cuando corren pruebas
	copia.insert()
	return copia.name


# --- Avisos ---


def aviso_al_invalidar(dte):
	"""DTE-CLE-06, o None. dte: el que se va a invalidar (name, tipo_dte, fecha_emision, empresa y documento)."""
	fecha = getdate(dte.fecha_emision)
	meses = {"hoy": ahora_sv().date(), "atrasada": fecha_atrasada(dte.empresa)}
	if dte.tipo_dte == LIQUIDACION:
		return cle.aviso_al_invalidar_liquidacion(dte.documento, fecha, **meses)
	activo_en = ya_liquidados([dte.name]).get(dte.name, {}).get(0)
	return cle.aviso_al_invalidar(
		{"codigo": dte.name, "tipo": dte.tipo_dte, "fecha": fecha, "activo_en": activo_en}, **meses
	)


def avisar_lo_que_falta():
	"""Un aviso por mandante con documentos por liquidar: DTE-CLE-04 cinco días hábiles antes de fin de mes y el último día, y
	DTE-CLE-06 cuando venció el plazo del mes anterior."""
	hoy = ahora_sv().date()
	for empresa in frappe.get_all("Emisor DTE", filters={"activo": 1}, pluck="name"):
		if not datos.emite(empresa, LIQUIDACION):
			continue
		lista = asuetos.del_emisor(empresa)
		if cle.toca_avisar(hoy, lista):
			_avisar_por_mandante(empresa, hoy, cle.CLE_04, cle.msg_por_liquidar)
		if vencido := cle.mes_que_vencio(hoy, lista):
			_avisar_por_mandante(empresa, vencido, cle.CLE_06, cle.msg_mes_sin_liquidar)


def sin_liquidar(empresa, fecha):
	"""{mandante: el tipo de cada DTE suyo por liquidar} en el mes de esa fecha."""
	por_mandante = {}
	for d in _del_mes(empresa, fecha, mandante=["is", "set"]):
		if not cle.error_de_documento(d, d["mandante"], fecha):
			por_mandante.setdefault(d["mandante"], []).append(d["tipo"])
	return por_mandante


def _avisar_por_mandante(empresa, fecha, codigo, mensaje):
	for mandante, tipos in sin_liquidar(empresa, fecha).items():
		nombre = frappe.get_cached_value("Customer", mandante, "customer_name")
		datos.avisar(
			datos.administradores(),
			f"[{codigo}] Falta liquidar a {nombre}: {plazos.periodo(fecha)}",
			mensaje(nombre, tipos, fecha),
			nombre=empresa,
		)
