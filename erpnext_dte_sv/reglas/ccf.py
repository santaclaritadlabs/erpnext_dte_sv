"""Comprobante de Crédito Fiscal Electrónico (CCFE, tipo 03, versión 4): lo propio del crédito fiscal, armado del JSON y
sus revisiones al validar (ESP-010). Lo que comparte con los demás tipos está en reglas/documento.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento
from erpnext_dte_sv.reglas.configuracion import CREDITO_FISCAL, VERSIONES
from erpnext_dte_sv.reglas.documento import CERO, TRIBUTO_IVA, r
from erpnext_dte_sv.reglas.formatos import TIPO_DUI, TIPO_NIT

# Valores fijos del CCF v4. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[CREDITO_FISCAL], "Versión 4 del esquema fe-ccf-v4.json."),
	"tipoDte": (CREDITO_FISCAL, "Comprobante de crédito fiscal."),
	**documento.FIJOS,
	"codTributo": (None, "Por ítem: solo lo lleva un ítem de tipo 4."),
	"tributos": (TRIBUTO_IVA, "Por ítem gravado y en el resumen: el IVA va aparte del precio."),
	"nombreComercial": (None, "Receptor: ERPNext no guarda el nombre comercial del cliente."),
}
UMBRAL_PERCEPCION = Decimal(100)  # Código Tributario art. 163, inciso 2
TASA_PERCEPCION = Decimal("0.01")
BIEN, AMBOS = 1, 3  # CAT-011


def calcular(d):
	"""Cuerpo y resumen con el IVA aparte, y con su retención y su percepción. d: lo que pide documento.calcular, más
	agente_retencion (el cliente retiene) y percibe (la empresa percibe)."""
	cuerpo, resumen = documento.calcular(d, con_iva=False)
	resumen["ivaRete"] = documento.retencion(resumen, d.get("agente_retencion"))
	resumen["ivaPerci"] = percepcion(cuerpo, resumen, d.get("percibe"))
	return cuerpo, resumen


def armar(d):
	"""El JSON del CCF v4. d: lo que piden calcular y documento.armar."""
	return documento.armar({**d, "receptor": receptor(d["receptor"])}, FIJOS, *calcular(d))


def receptor(c):
	"""El receptor del CCF, del que arma documento.receptor: en lugar de tipo y número de documento lleva el NIT, que en una
	persona natural es su DUI homologado."""
	return {
		"nit": c["numDocumento"] if c["tipoDocumento"] in (TIPO_NIT, TIPO_DUI) else None,
		"nrc": c["nrc"],
		"nombre": c["nombre"],
		"codActividad": c["codActividad"],
		"descActividad": c["descActividad"],
		"nombreComercial": FIJOS["nombreComercial"][0],
		"direccion": c["direccion"],
		"telefono": c["telefono"],
		"correo": c["correo"],
	}


def empresa_percibe(*, emisor_gran_contribuyente, gran_contribuyente):
	"""Si la empresa percibe el 1 % de IVA a este cliente (art. 163 CT, inciso 1): ella es gran contribuyente y él no."""
	return bool(emisor_gran_contribuyente and not gran_contribuyente)


def percepcion(cuerpo, resumen, percibe, tipos=(BIEN,)):
	"""IVA percibido del 1 % (art. 163 CT): solo sobre los bienes, nunca sobre los servicios, y desde una base de USD 100
	sin IVA, ya con su parte del descuento de la factura."""
	bienes = sum(c["ventaGravada"] for c in cuerpo if c["tipoItem"] in tipos)
	if not (percibe and bienes):
		return CERO
	base = r(bienes - resumen["descuGravada"] * bienes / resumen["totalGravada"])
	return r(base * TASA_PERCEPCION) if base >= UMBRAL_PERCEPCION else CERO


def aviso_ambos(cuerpo, resumen, percibe):
	"""DTE-CCF-04, sin bloquear: las líneas de bienes y servicios juntos no llevan percepción, y con sus bienes aparte la venta
	podría llevarla o llevar más. cuerpo y resumen: los de calcular."""
	if percepcion(cuerpo, resumen, percibe, (BIEN, AMBOS)) == resumen["ivaPerci"]:
		return None
	lineas = ", ".join(f"{c['numItem']} ({c['codigo']})" for c in cuerpo if c["tipoItem"] == AMBOS)
	return (
		"DTE-CCF-04: Estas líneas son de tipo «Ambos (Bienes y Servicios)» y no llevan la percepción del 1 % de IVA, que solo va "
		f"sobre los bienes: {lineas}. Si los bienes y el servicio tienen cada uno su precio, divide la línea en dos: una con "
		"un artículo de tipo «Bienes» y otra con uno de tipo «Servicios»."
	)


# --- Revisiones al validar la factura (mensajes DTE-CCF) ---

DATOS_DEL_CLIENTE = (
	("nit", "su NIT"),
	("nrc", "su NRC"),
	("codActividad", "su actividad económica"),
	("direccion", "su dirección con distrito"),
)


def error_cliente(v):
	"""DTE-CCF-01 y DTE-CCF-03: un crédito fiscal es para otro contribuyente inscrito en IVA. v: receptor (el de
	documento.receptor), cliente (su nombre) y nit_emisor."""
	datos = receptor(v["receptor"])
	faltan = [nombre for campo, nombre in DATOS_DEL_CLIENTE if not datos[campo]]
	if faltan:
		lista = " y ".join(filter(None, (", ".join(faltan[:-1]), faltan[-1])))
		donde = "el cliente" if datos["direccion"] else "el cliente y en su dirección"
		return (
			f"DTE-CCF-01: Para emitir un crédito fiscal a {v['cliente']} {'faltan' if len(faltan) > 1 else 'falta'} "
			f"{lista}. {'Llénalos' if len(faltan) > 1 else 'Llénalo'} en {donde}, sección Facturación electrónica (MH), "
			"o cambia el tipo de DTE a Factura."
		)
	if datos["nit"] == v["nit_emisor"]:
		return (
			f"DTE-CCF-03: El cliente {v['cliente']} tiene el mismo NIT que tu empresa. El MH no acepta un crédito fiscal "
			"a nombre de quien lo emite: elige otro cliente."
		)
	return None


CCF_02 = "DTE-CCF-02"
SIN_CUENTA_DE_PERCEPCION = (
	f"{CCF_02}: Esta venta lleva la percepción del 1 % de IVA y falta la «Cuenta de IVA percibido a clientes» del Emisor "
	"DTE. Pide al técnico que la configure."
)
