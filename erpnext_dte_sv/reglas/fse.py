"""Factura de Sujeto Excluido Electrónica (FSEE, tipo 14, versión 2): lo que emite la empresa cuando compra a quien no está
inscrito en IVA (ESP-012). La empresa es el emisor y el proveedor, el receptor. Lo que comparte con los demás tipos está en
reglas/documento.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento
from erpnext_dte_sv.reglas.configuracion import SUJETO_EXCLUIDO, VERSIONES
from erpnext_dte_sv.reglas.documento import CERO, DOS, miles, r
from erpnext_dte_sv.reglas.formatos import PERSONA_NATURAL

# Valores fijos de la FSEE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[SUJETO_EXCLUIDO], "Versión 2 del esquema fe-fse-v2.json."),
	"tipoDte": (SUJETO_EXCLUIDO, "Factura de sujeto excluido."),
	**{
		campo: documento.FIJOS[campo]
		for campo in (
			"tipoModelo",
			"tipoOperacion",
			"tipoContingencia",
			"motivoContin",
			"tipoMoneda",
			"observaciones",
			"apendice",
		)
	},
}
EMISOR = (
	"nit",
	"nrc",
	"nombre",
	"codActividad",
	"descActividad",
	"direccion",
	"telefono",
	"codEstable",
	"codPuntoVenta",
	"correo",
)
RECEPTOR = (
	"tipoDocumento",
	"numDocumento",
	"nombre",
	"codActividad",
	"descActividad",
	"direccion",
	"telefono",
	"correo",
)
ITEM = (
	"numItem",
	"tipoItem",
	"cantidad",
	"codigo",
	"uniMedida",
	"descripcion",
	"precioUni",
	"montoDescu",
)
CON_RENTA = ("2", "3")  # tipos de ítem (CAT-011) con servicios, que incluyen arrendamiento e intereses
TASA_RENTA = Decimal("0.10")  # Código Tributario art. 156


def calcular(d):
	"""Cuerpo y resumen sin pagos. d: lineas, descuento de la compra y renta, la de la operación que calculó ERPNext. Un sujeto
	excluido no cobra IVA: la compra se calcula como una venta que no lo lleva, y va en una sola columna."""
	lineas = [{**l, "tasa": CERO} for l in d["lineas"]]
	cuerpo, venta = documento.calcular({**d, "lineas": lineas, "iva_incluido": False}, con_iva=True)
	return [{campo: c[campo] for campo in ITEM} | {"compra": c["ventaExenta"]} for c in cuerpo], {
		"totalCompra": venta["totalExenta"],
		"descu": venta["descuExenta"],
		"totalDescu": venta["totalDescu"],
		"subTotal": venta["subTotal"],
		"reteRenta": r(d["renta"]),
		"totalPagar": venta["subTotal"] - r(d["renta"]),
		"totalLetras": None,
		"condicionOperacion": None,
		"pagos": None,
		"observaciones": FIJOS["observaciones"][0],
	}


def armar(d):
	"""El JSON de la FSEE v2. d: lo que pide calcular, identificacion, emisor, receptor y lo que pide documento.cerrar_resumen."""
	cuerpo, resumen = calcular(d)
	documento.cerrar_resumen(d, resumen)
	return {
		"identificacion": documento.identificacion(
			d["identificacion"], {campo: valor for campo, (valor, _) in FIJOS.items()}
		),
		"emisor": {campo: d["emisor"][campo] for campo in EMISOR},
		"receptor": {campo: d["receptor"][campo] for campo in RECEPTOR},
		"cuerpoDocumento": cuerpo,
		"resumen": resumen,
		"apendice": FIJOS["apendice"][0],
	}


# --- Revisiones al validar la compra (mensajes DTE-FSE) ---

FSE_03 = "DTE-FSE-03"
SIN_CUENTA_DE_RENTA = (
	f"{FSE_03}: Esta compra lleva retención de renta y falta la «Cuenta de renta retenida por pagar» del Emisor DTE. Pide al "
	"técnico que la configure."
)
DATOS_DEL_PROVEEDOR = (
	("nombre", "su nombre", "el proveedor"),
	("tipoDocumento", "su tipo de documento de identificación", "el proveedor"),
	("numDocumento", "su número de documento (Tax ID)", "el proveedor"),
	("direccion", "el distrito de su dirección", "la dirección del proveedor"),
)


def error_proveedor(receptor, proveedor):
	"""DTE-FSE-01: a la factura de sujeto excluido le falta un dato del proveedor, o está inscrito en IVA y el MH la rechaza con
	007. receptor: el de documento.receptor; proveedor: su nombre."""
	if receptor["nrc"]:
		return (
			f"DTE-FSE-01: El proveedor {proveedor} tiene NRC: está inscrito en IVA y el MH no acepta una factura de sujeto "
			"excluido a su nombre. Desmarca «Sujeto excluido del IVA» en el proveedor o corrige su NRC."
		)
	faltan = [(nombre, donde) for campo, nombre, donde in DATOS_DEL_PROVEEDOR if not receptor[campo]]
	if not faltan:
		return None
	falta, llenar = documento.datos_que_faltan([nombre for nombre, _ in faltan])
	donde = " y en ".join(dict.fromkeys(donde for _, donde in faltan))
	return (
		f"DTE-FSE-01: Para emitir la factura de sujeto excluido a {proveedor} {falta}. {llenar} en {donde}."
	)


def error_iva(lleva_iva):
	"""DTE-FSE-02."""
	if not lleva_iva:
		return None
	return (
		"DTE-FSE-02: Un sujeto excluido no cobra IVA. Quita la fila de IVA de la compra o revisa si el proveedor está inscrito "
		"en IVA."
	)


def aviso_renta(proveedor, tipo_de_persona, servicios, renta):
	"""Lo que se advierte, sin bloquear, si la renta de una compra a una persona natural no es el 10 % de sus servicios.
	servicios: el neto de las líneas de CON_RENTA."""
	pide = r(servicios * TASA_RENTA)
	if tipo_de_persona != PERSONA_NATURAL or abs(pide - renta) <= DOS:
		return None
	return (
		f"La compra a {proveedor} tiene servicios por ${miles(servicios)} y una retención de renta de ${miles(renta)}. El "
		f"Código Tributario, art. 156, pide 10 %: ${miles(pide)}. Puede validar igual."
	)
