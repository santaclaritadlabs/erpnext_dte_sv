"""Venta por cuenta de terceros (ventaTercero del JSON; ESP-014 y MF XVII): de quién es una venta, según el mandante de sus
ítems, y los datos del mandante que van en el DTE."""

from erpnext_dte_sv.reglas import ccf, clientes, documento

DOMICILIADO = documento.FIJOS["codDomiciliado"][0]
CASILLA = "Mandante (vendemos por su cuenta)"


def mandante(lineas):
	"""El mandante de la venta; None si es propia o si mezcla. lineas: [{nombre, mandante, nombre_mandante}], con mandante en
	None en un ítem propio."""
	mandantes = {l["mandante"] for l in lineas}
	return mandantes.pop() if len(mandantes) == 1 else None


def error_mezcla(lineas):
	"""DTE-TER-01, con el mismo texto en el borrador."""
	grupos = {}
	for l in lineas:
		de_quien = f"de {l['nombre_mandante']}" if l["mandante"] else "venta propia"
		grupos.setdefault((l["mandante"], de_quien), []).append(l["nombre"])
	if len(grupos) < 2:
		return None
	detalle = documento.enumerar(
		[f"{', '.join(dict.fromkeys(nombres))} ({de})" for (_, de), nombres in grupos.items()]
	)
	return (
		f"DTE-TER-01: Esta venta mezcla ítems de distintos dueños: {detalle}. El MH no acepta en un mismo documento ventas "
		"propias y ventas por cuenta de un mandante, ni ventas de dos mandantes. Haz un documento para cada uno."
	)


def error_datos(nombre, receptor, documento_de_origen="venta"):
	"""DTE-TER-02. receptor: los datos del mandante, como los arma documento.receptor."""
	datos = ccf.receptor(receptor)
	faltan = [que for campo, que in (("nombre", "su nombre"), *ccf.DATOS_DEL_CLIENTE) if not datos[campo]]
	if not faltan:
		return None
	donde = "el cliente" if datos["direccion"] else "el cliente y en su dirección principal"
	return (
		f"DTE-TER-02: Esta {documento_de_origen} es por cuenta de {nombre} y {'faltan' if len(faltan) > 1 else 'falta'} "
		f"{documento.enumerar(faltan)}. {'Llénalos' if len(faltan) > 1 else 'Llénalo'} en {donde}, sección Facturación "
		"electrónica (MH)."
	)


def armar(receptor):
	"""La sección ventaTercero, de los mismos datos que revisa error_datos."""
	return {
		"nit": receptor["numDocumento"],
		"nombre": receptor["nombre"],
		"codDomiciliado": DOMICILIADO,
	}


def error_fuera_del_pais(cliente, pais, *, es_mandante):
	"""DTE-TER-03. pais: el de la dirección principal del cliente."""
	if not es_mandante or clientes.esta_en_el_salvador(pais):
		return None
	return (
		f"DTE-TER-03: {cliente} está marcado como «{CASILLA}» y su dirección principal es de {pais}. El conector solo acepta "
		"mandantes de El Salvador, porque el comprobante de liquidación lleva una dirección del país. Quita la marca o corrige "
		"la dirección."
	)


def error_no_es_mandante(cliente, *, es_mandante):
	"""«Se vende por cuenta de» solo ofrece mandantes; este mensaje es para lo que llega por la API o una importación."""
	if es_mandante:
		return None
	return f"{cliente} no está marcado como «{CASILLA}». Marca la casilla en el cliente o elige otro en «Se vende por cuenta de»."
