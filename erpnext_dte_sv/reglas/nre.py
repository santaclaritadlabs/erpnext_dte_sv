"""Nota de Remisión Electrónica (NRE, tipo 04, versión 4): lo que ampara los bienes que salen de una bodega sin cobrarse
(ESP-013). Sus líneas y su IVA son los del crédito fiscal; no lleva condición, pagos, retención ni percepción. Lo que comparte
con los demás tipos está en reglas/documento.py."""

from erpnext_dte_sv.reglas import calculo, documento, relacionados
from erpnext_dte_sv.reglas.configuracion import REMISION, VERSIONES
from erpnext_dte_sv.reglas.documento import TRIBUTO_IVA, texto

DEPOSITO, PROPIEDAD, CONSIGNACION, TRASLADO, OTROS = "01", "02", "03", "04", "05"  # CAT-025
# Los que ofrece una entrega. Los demás salen de un movimiento de inventario.
DE_LA_ENTREGA = (PROPIEDAD, OTROS)
# Valores fijos de la NRE v4. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[REMISION], "Versión 4 del esquema fe-nr-v4.json."),
	"tipoDte": (REMISION, "Nota de remisión."),
	**{
		campo: documento.FIJOS[campo]
		for campo in ("tipoModelo", "tipoOperacion", "tipoContingencia", "motivoContin", "tipoMoneda")
	},
	"documentoRelacionado": (None, "Antes de facturar; una entrega ya facturada lleva sus facturas."),
	"ventaTercero": (None, "Una nota de remisión no ampara ventas por cuenta de terceros."),
	"codTributo": (None, "Por ítem: solo lo lleva un ítem de tipo 4."),
	"tributos": (
		TRIBUTO_IVA,
		"Por ítem gravado y en el resumen: el IVA va aparte del precio. Un ítem en 0.00 no lo lleva.",
	),
	"numeroDocumento": (None, "Por ítem: sin documento relacionado; con él, su código."),
	"nombreComercial": (None, "Receptor: ERPNext no guarda el nombre comercial del cliente."),
	"observaciones": documento.FIJOS["observaciones"],
}
# Los campos de transporte de la entrega que van en el apéndice, uno por fila: {campo de ERPNext: (campo, etiqueta)}.
TRANSPORTE = {
	"transporter_name": ("transportista", "Transportista"),
	"vehicle_no": ("placa", "Placa"),
	"driver_name": ("conductor", "Conductor"),
}
MAX_VALOR = 150
# Lo que calculo.calcular trae y el esquema de la NRE no tiene, porque no se cobra.
SIN_COBRO_POR_ITEM = ("psv", "noGravado")
RESUMEN = (
	"totalNoSuj",
	"totalExenta",
	"totalGravada",
	"subTotalVentas",
	"descuNoSuj",
	"descuExenta",
	"descuGravada",
	"porcentajeDescuento",
	"totalDescu",
	"tributos",
	"subTotal",
	"montoTotalOperacion",
	"totalLetras",
	"observaciones",
)


def calcular(d):
	"""Cuerpo y resumen de las líneas de una entrega, con el IVA aparte. d: lo que pide calculo.calcular."""
	cuerpo, resumen = calculo.calcular(d, con_iva=False)
	for item in cuerpo:
		for campo in SIN_COBRO_POR_ITEM:
			del item[campo]
	resumen["totalLetras"] = documento.total_en_letras(resumen["montoTotalOperacion"])
	return cuerpo, {campo: resumen[campo] for campo in RESUMEN}


def sin_iva(tasas, *, con_precio, en_el_salvador):
	"""Si la entrega no necesita la fila de IVA del 13 %: la que va sin precios y la de una exportación. tasas: las de sus filas de
	IVA."""
	return (not any(tasas) and not en_el_salvador) or (not tasas and not con_precio)


def armar(d):
	"""El JSON de la NRE v4. d: identificacion, emisor, receptor (el de documento.receptor), titulo (CAT-025), transporte (los
	campos de TRANSPORTE de la entrega), relacionados (la factura de cada línea, o None) y lo que pide calcular."""
	fijo = {campo: valor for campo, (valor, _) in FIJOS.items()}
	cuerpo, resumen = calcular(d)
	relacionados.citar(cuerpo, d["relacionados"])
	return {
		"identificacion": documento.identificacion(d["identificacion"], fijo),
		"documentoRelacionado": relacionados.seccion(d["relacionados"]),
		"emisor": d["emisor"],
		"receptor": {
			**d["receptor"],
			"nombreComercial": fijo["nombreComercial"],
			"bienTitulo": d["titulo"],
		},
		"ventaTercero": fijo["ventaTercero"],
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		"apendice": apendice(d["transporte"]),
	}


def apendice(transporte):
	"""Una fila por cada dato de transporte que tenga la entrega; None si no tiene ninguno."""
	filas = [
		{"campo": campo, "etiqueta": etiqueta, "valor": valor}
		for de_erpnext, (campo, etiqueta) in TRANSPORTE.items()
		if (valor := texto(transporte.get(de_erpnext), MAX_VALOR))
	]
	return filas or None


# --- Revisiones al validar la entrega (mensajes DTE-NRE) ---

DATOS_DEL_CLIENTE = (
	("tipoDocumento", "su tipo de documento de identificación"),
	("numDocumento", "su número de documento (NIT o DUI)"),
	("nombre", "su nombre"),
	("codActividad", "su actividad económica"),
)


def error_cliente(v):
	"""DTE-NRE-01: el MH pide quién recibe los bienes, con su actividad económica. v: receptor (el de documento.receptor) y
	cliente (su nombre)."""
	faltan = [nombre for campo, nombre in DATOS_DEL_CLIENTE if not v["receptor"][campo]]
	if not faltan:
		return None
	falta, llenar = documento.datos_que_faltan(faltan)
	sin_actividad = (
		" Si no tiene una actividad económica, elige la que le corresponda: «Empleados», «Estudiante» u «Otros»."
		if not v["receptor"]["codActividad"]
		else ""
	)
	return (
		f"DTE-NRE-01: Para emitir la nota de remisión de una entrega a {v['cliente']} {falta}. {llenar} en el cliente, sección "
		f"Facturación electrónica (MH).{sin_actividad}"
	)
