"""Lee de una entrega o de una transferencia de material de ERPNext los datos de su nota de remisión (reglas/nre.py). Sin
decisiones de negocio."""

from types import SimpleNamespace

import frappe
from frappe import _dict

from erpnext_dte_sv import datos as base
from erpnext_dte_sv import lectura, relacionados, traslados
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import nre
from erpnext_dte_sv.reglas.configuracion import TRANSFERENCIA
from erpnext_dte_sv.reglas.formatos import TIPO_NIT


def datos(doc, identificacion, empresa, establecimiento, punto_de_venta):
	"""Lo que pide nre.armar."""
	es_transferencia = doc.doctype == TRANSFERENCIA
	return {
		"identificacion": identificacion,
		"emisor": lectura.emisor(empresa, establecimiento, punto_de_venta),
		"receptor": _receptor(doc)[0],
		"titulo": frappe.db.get_value("Titulo de remision MH", doc.dte_titulo_bienes, "codigo"),
		"transporte": {campo: doc.get(campo) for campo in nre.TRANSPORTE},
		"relacionados": [None] * len(doc.items) if es_transferencia else relacionados.de_la_entrega(doc),
		**(_al_costo(doc) if es_transferencia else _de_la_entrega(doc)),
	}


def revisar(doc):
	"""DTE-NRE-01: los datos de quien recibe los bienes. Devuelve los avisos sobre él."""
	receptor, avisos = _receptor(doc)
	if base.contraparte(doc):  # los de la propia empresa los revisa lectura.emisor
		base.error(nre.error_cliente({"receptor": receptor, "cliente": base.nombre_de_contraparte(doc)}))
	return avisos


def _de_la_entrega(entrega):
	sin_iva = nre.sin_iva(
		[t.rate for t in lectura.filas_de_iva(entrega)],
		con_precio=bool(entrega.base_grand_total),
		en_el_salvador=base.direccion_en_el_salvador(base.contraparte(entrega)),
	)
	return lectura.ventas(entrega, None if sin_iva else lectura.fila_de_iva(entrega))


def _al_costo(transferencia):
	"""Las líneas de una transferencia, al costo de valoración y no sujetas: los bienes siguen siendo de la empresa."""
	filas = [
		_dict(
			it.as_dict(),
			base_amount=it.amount,
			base_rate=lectura.D(it.amount) / lectura.D(it.qty),
			base_price_list_rate=0,
		)
		for it in transferencia.items
	]
	lineas = lectura.lineas(SimpleNamespace(doctype=transferencia.doctype, items=filas), None)
	return {"lineas": [{**l, "no_sujeta": True} for l in lineas], "iva_incluido": False}


def _receptor(doc):
	"""(receptor, avisos) de la nota: ver documento.receptor."""
	if doc.doctype != TRANSFERENCIA:
		return lectura.receptor(doc)
	if doc.dte_cliente:
		return lectura.receptor_de_la_ficha(doc.dte_cliente)
	destino = traslados.envio(doc).llega_a.establecimiento
	return _la_empresa(doc.company, destino)


def _la_empresa(empresa, destino):
	"""La propia empresa, con la dirección del establecimiento al que llegan los bienes."""
	e = lectura.emisor(empresa, destino, None)
	return rd.receptor(
		{
			"nombre": e["nombre"],
			"tipo_documento": TIPO_NIT,
			"numero": e["nit"],
			"nrc": e["nrc"],
			"cod_actividad": e["codActividad"],
			"desc_actividad": e["descActividad"],
			"direccion": e["direccion"],
			"telefono": e["telefono"],
			"correo": e["correo"],
		}
	)
