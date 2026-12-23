"""Nota de crédito (NCE, tipo 05) sobre un comprobante de retención (ESP-012; CT art. 162, inciso 11; NCT 13.1.1.2): el IVA
retenido que se revierte cuando la empresa devuelve una compra. El JSON es el de reglas/notas.py, con lo retenido como total."""

from erpnext_dte_sv.reglas import cre, documento, estados, notas
from erpnext_dte_sv.reglas.ccf import BIEN
from erpnext_dte_sv.reglas.documento import CERO, CONTADO, fecha_sv, miles, r
from erpnext_dte_sv.reglas.relacionados import GENERACION_ELECTRONICA

UNIDAD = 59  # CAT-014: unidad
# Valores fijos de esta nota. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	**notas.FIJOS,
	"tipoGeneracion": (
		GENERACION_ELECTRONICA,
		"Documento relacionado: un comprobante de retención electrónico.",
	),
	"cantidad": (1, "La nota tiene una sola línea, por la venta gravada que se devuelve."),
	"tipoItem": (BIEN, "Por ítem."),
	"uniMedida": (UNIDAD, "Por ítem: unidad."),
	"codigo": (None, "Por ítem: la línea no es un artículo."),
	"tributos": (None, "Por ítem y en el resumen: la nota ajusta la retención, no el IVA."),
	"condicionOperacion": (CONTADO, "Resumen: contado; un comprobante de retención no tiene condición."),
	"codigoRetencionMH": (cre.UNO, "El del comprobante de retención: del 13 % es C4."),
}


# --- Cuánto se revierte y cuándo se emite ---


def codigo(comprobante):
	"""El código de CAT-006 de un comprobante de retención. comprobante: su JSON."""
	return comprobante["cuerpoDocumento"][0]["codigoRetencionMH"]


def ajuste(codigo_, base, queda):
	"""El IVA retenido que revierte una devolución. codigo_: el del comprobante de retención; base: la venta gravada que se
	devuelve; queda: lo retenido que las demás notas dejan sin revertir (NCT Anexo IV, campo 101, regla 3)."""
	return min(r(base * cre.TASAS[codigo_]), queda)


def fuera_de_plazo(emision, fecha):
	return fecha > notas.limite(emision)


def sin_nota(emision, fecha, codigo_, base):
	"""Una devolución no lleva nota fuera del plazo ni cuando no revierte retención, por ejemplo la de un producto exento."""
	return fuera_de_plazo(emision, fecha) or not r(base * cre.TASAS[codigo_])


def montos(resumen):
	"""(IVA retenido,) del comprobante de retención o de una de sus notas."""
	return (documento.total(resumen),)


def por_acreditar(comprobante, notas_):
	"""(IVA retenido,) que las notas vigentes dejan sin revertir. comprobante: su resumen; notas_: [(tipo, estado, resumen)]."""
	return notas.lo_que_queda(comprobante, notas_, montos)


# --- Armado ---


def calcular(d):
	"""Cuerpo y resumen. d: base, la venta gravada que se devuelve; quedan, el por_acreditar sin contar esta nota; compra, el nombre
	de la compra que se devuelve; y original: el JSON del comprobante de retención."""
	codigo_ = codigo(d["original"])
	fijo = {campo: valor for campo, (valor, _) in FIJOS.items()} | {"codigoRetencionMH": codigo_}
	retenido = ajuste(codigo_, d["base"], d["quedan"][0])
	ventas = {"ventaNoSuj": CERO, "ventaExenta": CERO, "ventaGravada": d["base"]}
	linea = {
		"numItem": 1,
		**{campo: fijo[campo] for campo in ("tipoItem", "cantidad", "codigo", "codTributo", "uniMedida")},
		"descripcion": f"Devolución de la compra {d['compra']}: retención de IVA que se revierte",
		"precioUni": d["base"],
		"montoDescu": CERO,
		**ventas,
		**{campo: fijo[campo] for campo in ("tributos", "noGravado", "totalIva")},
		"ivaPerci": CERO,
		"ivaRete": retenido,
	}
	return [linea], {
		"totalNoSuj": CERO,
		"totalExenta": CERO,
		"totalGravada": d["base"],
		"subTotalVentas": d["base"],
		"totalDescu": CERO,
		"ivaPerci": CERO,
		**dict.fromkeys(("montoTotalOperacion", "ivaRete"), retenido),
		**{
			campo: fijo[campo]
			for campo in ("tributos", "totalIva", "totalNoGravado", "observaciones", "codigoRetencionMH")
		},
	}


def armar(d):
	"""El JSON de la nota. d: lo que pide calcular, identificacion y emisor."""
	cuerpo, resumen = calcular(d)
	return notas.armar_con(
		{**d, "condicion": CONTADO, "total_a_pagar": resumen["ivaRete"]}, FIJOS, cuerpo, resumen
	)


# --- Revisiones al validar la devolución (mensajes DTE-NOTA y DTE-CRE-06) ---


def error_original(o):
	"""DTE-NOTA-02. o: lo mismo que pide notas.error_original."""
	razones = (
		(
			not o["mismo_cliente"],
			"es de otro proveedor o de otra empresa. Usa el proveedor y la empresa de la compra original",
		),
		(
			not o["mismo_ambiente"],
			"tiene su comprobante de retención en otro ambiente del MH: una nota se emite en el mismo ambiente",
		),
		(
			o["estado"] == estados.RECHAZADO,
			"tiene un comprobante de retención que el MH rechazó. Corrige primero la compra",
		),
		(
			o["estado"] in (estados.INVALIDADO, estados.DESCARTADO),
			"ya no tiene un comprobante de retención vigente. Consulta con tu contador cómo documentar la devolución",
		),
	)
	razon = next((razon for falla, razon in razones if falla), None)
	return razon and f"DTE-NOTA-02: La compra {o['factura']} {razon}."


def error_plazo(factura, emision, fecha, hasta):
	"""Ninguno: fuera de plazo la devolución se valida sin nota (sin_nota) y sale aviso_sin_nota."""


def error_tope(compra, nota, quedan):
	"""DTE-NOTA-04. nota: su resumen; quedan: por_acreditar sin contar esta nota."""
	if nota["ivaRete"] > 0:
		return None
	return (
		f"DTE-NOTA-04: Las notas de crédito de la compra {compra} ya revirtieron todo el IVA que se le retuvo al proveedor, y "
		"esta devolución revertiría más. Revisa las cantidades y los precios de las devoluciones."
	)


CRE_06 = "DTE-CRE-06"


def aviso_sin_nota(d):
	"""DTE-CRE-06. d: devolucion, compra, emision (la del comprobante de retención) y retenido, lo que se revierte."""
	return (
		f"{CRE_06}: La devolución {d['devolucion']} no lleva nota de crédito: el comprobante de retención de la compra {d['compra']} "
		f"es del {fecha_sv(d['emision'])} y admitía notas hasta el {fecha_sv(notas.limite(d['emision']))}. La retención de "
		f"${miles(d['retenido'])} que se revierte se declara fuera del conector: consulta con tu contador."
	)


ORIGINAL_RECHAZADO = notas.ORIGINAL_RECHAZADO


def msg_original_rechazado(nota, compra, estado):
	"""DTE-NOTA-05. estado: el del comprobante de retención."""
	que_hacer = (
		"Cancela la devolución, corrige la compra y crea la devolución de nuevo desde ella."
		if estado == estados.RECHAZADO
		else "Cancela la devolución: ese comprobante ya no se ajusta."
	)
	return (
		f"{ORIGINAL_RECHAZADO}: La nota {nota} esperaba el sello del comprobante de retención de la compra {compra}, y ese "
		f"comprobante quedó {estado}. {que_hacer}"
	)


# --- Lo que la compra muestra de sus notas ---

SECCION = {
	"titulo": "Notas sobre este comprobante de retención",
	"vacia": "Este comprobante de retención no tiene notas.",
	"referencia": "Número de control",
	"documento": "Devolución",
}


def queda_la_devolucion_de_erpnext(hoy, limite, quedan):
	"""Si la compra conserva el botón de devolución de ERPNext, porque lo que se devuelva ya no lleva nota."""
	return hoy > limite or quedan[0] <= 0
