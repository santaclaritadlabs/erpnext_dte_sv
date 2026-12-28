"""Factura de Exportación Electrónica (FEXE, tipo 11, versión 3): lo propio de una exportación, armado del JSON y sus
revisiones al validar (ESP-011). Lo que comparte con los demás tipos está en reglas/documento.py."""

import json

from erpnext_dte_sv.reglas import asociados, calculo, catalogos, documento
from erpnext_dte_sv.reglas.configuracion import EXPORTACION, VERSIONES
from erpnext_dte_sv.reglas.documento import CERO, SERVICIO, msg_json_01, r, texto
from erpnext_dte_sv.reglas.formatos import NOMBRES, PERSONA_JURIDICA, PERSONA_NATURAL

TRIBUTO_EXPORTACION = "C3"
NOMBRE_TRIBUTO = "Impuesto al Valor Agregado (exportaciones) 0%"  # CAT-015
TASA_EXPORTACION = 0
# Valores fijos de la FEXE v3. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[EXPORTACION], "Versión 3 del esquema fe-fex-v3.json."),
	"tipoDte": (EXPORTACION, "Factura de exportación."),
	**{campo: valor for campo, valor in documento.FIJOS.items() if campo != "psv"},
	"compraTercero": (None, "Sin compras por cuenta de terceros."),
	"codTributo": (None, "Por ítem: sin tributos especiales."),
	"tributos": (
		TRIBUTO_EXPORTACION,
		"Por ítem y en el resumen: IVA de exportaciones, siempre con valor 0.00.",
	),
	"nombreComercial": (None, "Receptor: ERPNext no guarda el nombre comercial del cliente."),
	"totalNoOnerosas": (0, "Resumen: sin operaciones no onerosas."),
}
# CAT-011. El MH no acepta en una FEXE el 3, «ambos».
BIENES, SERVICIOS, AMBOS = 1, SERVICIO, 3
# CAT-033, por el primer dígito del régimen (CAT-028).
TIPOS_DE_REGIMEN = {"1": "EX-1", "2": "EX-2", "3": "EX-3", "0": "TA-1"}
TIPOS_DE_PERSONA = {PERSONA_NATURAL: 1, PERSONA_JURIDICA: 2}  # CAT-029
NOMBRES_DE_PERSONA = {1: "Persona natural", 2: "Persona jurídica"}
SEGURO, FLETE = "Seguro", "Flete"
CONCEPTOS = (SEGURO, FLETE)  # «Concepto en la exportación» de una cuenta
# {término de ERPNext: (código, descripción)} de CAT-031, cuyas descripciones empiezan con el mismo término.
INCOTERMS = {
	i["nombre"][:3]: (i["codigo"], i["nombre"])
	for i in json.loads(catalogos.archivo_vigente().read_text(encoding="utf-8"))["incoterms"]
}
MAX_DIRECCION = 200
ACTIVIDAD_MINIMA, ACTIVIDAD_MAXIMA = 5, 150
# --- Otros documentos asociados: documentos y transportes (Anexo IV, campos 58 a 68) ---
MAX_ASOCIADOS = 20
TRANSPORTE = 4  # CAT-021
TABLA_DE_TRANSPORTES = "Transportes para el MH"
# Los campos de la tabla «Transportes para el MH»; modo es el código de CAT-030.
CAMPOS_DEL_TRANSPORTE = ("modo", "identificacion", "conductor_documento", "conductor_nombre")
TEXTOS_DEL_TRANSPORTE = (
	("identificacion", "la identificación del transporte", 5, 70),
	("conductor_documento", "el documento del conductor", 5, 100),
	("conductor_nombre", "el nombre del conductor", 5, 200),
)


# --- Armado ---


def tipo_de_exportacion(lineas):
	"""BIENES o SERVICIOS según el tipo de ítem de sus líneas; None si mezcla los dos. lineas: [{nombre, tipo}]."""
	tipos = {l["tipo"] for l in lineas}
	return tipos.pop() if tipos in ({BIENES}, {SERVICIOS}) else None


def con_bienes(lineas):
	return any(l["tipo"] in (BIENES, AMBOS) for l in lineas)


def tipo_de_regimen(regimen):
	"""El código de CAT-033 de un régimen de CAT-028."""
	return TIPOS_DE_REGIMEN.get((regimen or "")[:1])


def a_tasa_cero(d, *, con_iva):
	"""Lo que da calculo.calcular, con todo como venta gravada a tasa cero y su tributo."""
	# Sin IVA, calculo.calcular da los mismos montos como venta exenta.
	lineas = [{**l, "tasa": CERO, "no_sujeta": False} for l in d["lineas"]]
	cuerpo, resumen = calculo.calcular({**d, "lineas": lineas}, con_iva=con_iva)
	for c in cuerpo:
		c |= {"ventaGravada": c["ventaExenta"], "ventaExenta": CERO, "tributos": [TRIBUTO_EXPORTACION]}
	tributo = {"codigo": TRIBUTO_EXPORTACION, "descripcion": NOMBRE_TRIBUTO, "valor": r(TASA_EXPORTACION)}
	return cuerpo, resumen | {
		"totalGravada": resumen["totalExenta"],
		"totalExenta": CERO,
		"descuGravada": resumen["descuExenta"],
		"tributos": [tributo],
	}


def calcular(d):
	"""Cuerpo y resumen de la exportación. d: lo que pide calculo.calcular, más seguro y flete."""
	cuerpo, ventas = a_tasa_cero(d, con_iva=False)
	for c in cuerpo:
		del c["ventaNoSuj"], c["ventaExenta"], c["psv"]
	seguro, flete = r(d.get("seguro") or 0), r(d.get("flete") or 0)
	resumen = {
		"totalGravada": ventas["totalGravada"],
		"descuGravada": ventas["descuGravada"],
		"porcentajeDescuento": ventas["porcentajeDescuento"],
		"totalDescu": ventas["totalDescu"],
		"seguro": seguro,
		"flete": flete,
		"tributos": ventas["tributos"],
		"montoTotalOperacion": ventas["subTotal"] + seguro + flete,
		"totalNoGravado": CERO,
		"totalNoOnerosas": CERO,
		"totalPagar": None,
		"totalLetras": None,
		"saldoFavor": CERO,
		"condicionOperacion": None,
		"pagos": None,
		"codIncoterms": None,
		"descIncoterms": None,
		"numPagoElectronico": None,
		"observaciones": None,
	}
	return cuerpo, resumen


def armar(d):
	"""El JSON de la FEXE v3. d: lo que piden calcular y documento.armar, con asociados como filas de su tabla, más recinto,
	regimen (sus códigos), incoterm (el término de ERPNext) y transportes."""
	cuerpo, resumen = calcular(d)
	tipo, bienes = tipo_de_exportacion(d["lineas"]), con_bienes(d["lineas"])
	if bienes:
		resumen["codIncoterms"], resumen["descIncoterms"] = INCOTERMS[d["incoterm"]]
	aduana = {
		"tipoItemExpor": tipo,
		"recintoFiscal": d["recinto"] if bienes else None,
		"tipoRegimen": tipo_de_regimen(d["regimen"]) if bienes else None,
		"regimen": d["regimen"] if bienes else None,
	}
	otros = otros_documentos(d.get("asociados") or [], d.get("transportes") or [] if bienes else [])
	fexe = documento.armar({**d, "emisor": d["emisor"] | aduana, "asociados": otros}, FIJOS, cuerpo, resumen)
	return fexe | {"compraTercero": FIJOS["compraTercero"][0]}


def receptor(c):
	"""(receptor, avisos). c: lo que pide documento.receptor, más actividad_texto, cod_pais, nombre_pais, en_el_salvador,
	complemento y tipo_de_persona."""
	base, avisos = documento.receptor(c)
	de_catalogo, escrita = base["descActividad"], texto(c.get("actividad_texto"), ACTIVIDAD_MAXIMA)
	actividades = (de_catalogo, escrita) if c["en_el_salvador"] else (escrita, de_catalogo)
	return {
		"nombre": base["nombre"],
		"tipoDocumento": base["tipoDocumento"],
		"numDocumento": base["numDocumento"],
		"descActividad": next(filter(None, actividades), None),
		"nombreComercial": FIJOS["nombreComercial"][0],
		"codPais": c["cod_pais"],
		"nombrePais": c["nombre_pais"],
		"complemento": texto(c["complemento"], MAX_DIRECCION) or None,
		"tipoPersona": TIPOS_DE_PERSONA.get(c["tipo_de_persona"]),
		"telefono": base["telefono"],
		"correo": base["correo"],
	}, avisos


def otros_documentos(filas, transportes):
	"""otrosDocumentos: un elemento por documento y, después, uno por transporte; [] sin ninguno."""
	vacio = dict.fromkeys(
		("descDocumento", "detalleDocumento", "placaTrans", "modoTransp", "numConductor", "nombreConductor")
	)
	documentos = [
		vacio
		| {
			campo: valor
			for campo, valor in asociados.elemento(f).items()
			if campo in ("codDocAsociado", "descDocumento", "detalleDocumento")
		}
		for f in filas
	]
	return documentos + [
		vacio
		| {
			"codDocAsociado": TRANSPORTE,
			"placaTrans": texto(t["identificacion"]),
			"modoTransp": int(t["modo"]),
			"numConductor": texto(t["conductor_documento"]),
			"nombreConductor": texto(t["conductor_nombre"]),
		}
		for t in transportes
	]


# --- El cliente (mensajes DTE-FEX-01 y DTE-FEX-03) ---

EN_EL_CLIENTE = "el cliente, sección Facturación electrónica (MH)"
EN_SU_DIRECCION = "su dirección de facturación"
DATOS_DEL_CLIENTE = (
	("tipoDocumento", "su tipo de documento de identificación", "Llénalo", EN_EL_CLIENTE),
	("numDocumento", "su número de documento («ID Fiscal»)", "Llénalo", "el cliente"),
	("tipoPersona", "su tipo de persona (Customer Type)", "Llénalo", "el cliente"),
	("descActividad", "la actividad del cliente", "Llénala", EN_EL_CLIENTE),
	("codPais", "su país", "Llénalo", EN_SU_DIRECCION),
	("complemento", "su dirección", "Llénala", EN_SU_DIRECCION),
)


def error_cliente(v):
	"""DTE-FEX-01 y DTE-FEX-03. v: receptor (el de esta sección) y cliente (su nombre)."""
	datos = v["receptor"]
	faltan = [fila for fila in DATOS_DEL_CLIENTE if not datos[fila[0]]]
	if faltan:
		lista = documento.enumerar([nombre for _, nombre, _, _ in faltan])
		donde = " y en ".join(dict.fromkeys(lugar for *_, lugar in faltan))
		return (
			f"DTE-FEX-01: Para emitir una factura de exportación a {v['cliente']} {'faltan' if len(faltan) > 1 else 'falta'} "
			f"{lista}. {'Llénalos' if len(faltan) > 1 else faltan[0][2]} en {donde}."
		)
	if datos["tipoDocumento"] in NOMBRES and datos["codPais"] != "SV":
		return (
			f"DTE-FEX-03: El cliente {v['cliente']} es de {datos['nombrePais']} y se identifica con "
			f"{NOMBRES[datos['tipoDocumento']]}, que el MH solo acepta de un cliente de El Salvador. Cambia su tipo de "
			"documento a «Otro», con el número fiscal de su país, o a «Pasaporte»."
		)
	return None


def error_actividad_del_cliente(actividad):
	"""«Actividad del cliente (texto)» al guardar el cliente. Vacía no es error."""
	if not actividad or ACTIVIDAD_MINIMA <= len(texto(actividad)) <= ACTIVIDAD_MAXIMA:
		return None
	return f"«Actividad del cliente (texto)» lleva de {ACTIVIDAD_MINIMA} a {ACTIVIDAD_MAXIMA} caracteres."


# --- La factura (mensajes DTE-FEX-02 y DTE-FEX-04 a DTE-FEX-10) ---


def error_impuestos(filas, tasas):
	"""DTE-FEX-02. filas: los impuestos y cargos de la factura, [{iva (si su cuenta es la del IVA), concepto (el de su
	cuenta), fija (de tipo «Actual»)}]; tasas: la de IVA de cada línea, distinta de cero también si es «no aplica»."""

	def corresponde(fila):
		if fila["iva"]:
			return not fila["fija"] and not any(tasas)
		return fila["fija"] and fila["concepto"] in CONCEPTOS

	if all(corresponde(fila) for fila in filas):
		return None
	return (
		"DTE-FEX-02: Una factura de exportación no lleva IVA. Usa la plantilla de impuestos de exportación (IVA al 0 %) o "
		"cambia el tipo de DTE."
	)


def error_mezcla(lineas):
	"""DTE-FEX-09, con el mismo texto en el borrador. lineas: [{nombre, tipo}]."""
	bienes = dict.fromkeys(l["nombre"] for l in lineas if l["tipo"] in (BIENES, AMBOS))
	servicios = dict.fromkeys(l["nombre"] for l in lineas if l["tipo"] in (SERVICIOS, AMBOS))
	if not (bienes and servicios):
		return None
	return (
		f"DTE-FEX-09: Esta factura de exportación mezcla bienes ({', '.join(bienes)}) y servicios ({', '.join(servicios)}). "
		"El MH no acepta las dos cosas en una FEXE. Haz una factura con los bienes y otra con los servicios."
	)


def _error_de_aduana(e):
	faltan = [
		nombre
		for campo, nombre in (
			("recinto", "el recinto fiscal"),
			("regimen", "el régimen de exportación"),
			("incoterm", "el Incoterm"),
		)
		if not e[campo]
	]
	if faltan:
		return (
			f"DTE-FEX-04: A esta factura de exportación de bienes le {'faltan' if len(faltan) > 1 else 'falta'} "
			f"{documento.enumerar(faltan)}. El recinto y el régimen están en la declaración de mercancías; el Incoterm es el "
			"término de entrega que acordaste con el cliente."
		)
	if e["incoterm"] not in INCOTERMS:
		return msg_json_01(
			f"El Incoterm {e['incoterm']} no está en el catálogo del MH. Usa uno de estos: {', '.join(INCOTERMS)}."
		)
	return None


def _error_de_servicios(e):
	if not (e["seguro"] or e["flete"]):
		return None
	return (
		"DTE-FEX-05: Esta factura de exportación solo lleva servicios, y el MH no acepta en ella seguro ni flete. Quita esas "
		"filas de los impuestos y cargos, o revisa el «Tipo de ítem» de los artículos."
	)


def _error_del_transporte(fila):
	if not fila["modo"]:
		return "falta el modo de transporte"
	return next(
		filter(None, (asociados.error_de_largo(fila, regla) for regla in TEXTOS_DEL_TRANSPORTE)), None
	)


def error_asociados(filas, transportes):
	"""DTE-FEX-06 y DTE-FEX-10. filas: las de «Documentos asociados», con los campos de asociados.CAMPOS; transportes: las de
	«Transportes para el MH», con los de CAMPOS_DEL_TRANSPORTE."""
	total = len(filas) + len(transportes)
	if total > MAX_ASOCIADOS:
		return (
			f"DTE-FEX-06: Esta factura tiene {total} filas entre «{asociados.TABLA}» y «{TABLA_DE_TRANSPORTES}». El MH acepta "
			f"{MAX_ASOCIADOS} como máximo entre las dos tablas."
		)
	permitidas = asociados.opciones(None)  # sin «Médico»
	tablas = (
		(asociados.TABLA, [asociados.error_de_la_fila(f, permitidas) for f in filas]),
		(TABLA_DE_TRANSPORTES, [_error_del_transporte(t) for t in transportes]),
	)
	for tabla, errores in tablas:
		for n, error in enumerate(errores, 1):
			if error:
				return f"DTE-FEX-10: En «{tabla}», fila {n}: {error}."
	return None


def error_exportacion(e):
	"""Lo primero que falla en los datos de la exportación, o None. e: lineas, seguro, flete, recinto, regimen, incoterm,
	asociados y transportes, como los pide armar."""
	return (
		error_mezcla(e["lineas"])
		or (_error_de_aduana(e) if con_bienes(e["lineas"]) else _error_de_servicios(e))
		or error_asociados(e["asociados"], e["transportes"])
	)


def error_en_caja(tipo, *, en_caja):
	"""DTE-FEX-08: la lista de la caja no ofrece el tipo; solo llega por la API o una importación."""
	if not en_caja or tipo != EXPORTACION:
		return None
	return (
		"DTE-FEX-08: Una venta de caja no puede ser una factura de exportación. Haz la exportación desde una factura de "
		"venta, sin «Incluir Pago (PdV)»."
	)


# --- El retorno sobre una exportación (mensaje DTE-FEX-07) ---

FEX_07 = "DTE-FEX-07"


def error_aduana_sin_catalogo(factura, emisor, recintos, regimenes):
	"""DTE-FEX-07. emisor: el del JSON de la FEXE; recintos y regimenes: los códigos vigentes de sus catálogos."""
	faltan = [
		f"{nombre} {emisor[campo]}"
		for campo, nombre, vigentes in (
			("recintoFiscal", "el recinto fiscal", recintos),
			("regimen", "el régimen de exportación", regimenes),
		)
		if emisor[campo] and emisor[campo] not in vigentes
	]
	if not faltan:
		return None
	return (
		f"{FEX_07}: La factura de exportación {factura} se emitió con {' y '.join(faltan)}, que ya no "
		f"{'están' if len(faltan) > 1 else 'está'} en los catálogos del MH que trae el conector, y su retorno debe repetir "
		"los mismos datos. Pide al técnico que actualice el conector."
	)


# --- Lo que la sección del MH dice en el borrador ---

SOLO_SERVICIOS = (
	"Esta exportación solo lleva servicios: el recinto fiscal, el régimen, el Incoterm y los transportes no van en el DTE, y el "
	"conector vacía los que estén llenos en esta sección."
)
SUGERENCIA = "Este cliente no está en El Salvador. Si le vendes una exportación, elige «Factura de exportación» en «Tipo de DTE»."


def nota_del_borrador(v):
	"""El aviso de la sección, o None. v: tipo (de DTE), habilitados (los que la factura puede emitir), lineas y
	en_el_salvador (el cliente)."""
	if v["tipo"] == EXPORTACION:
		lineas = v["lineas"]
		return error_mezcla(lineas) or (SOLO_SERVICIOS if tipo_de_exportacion(lineas) == SERVICIOS else None)
	return SUGERENCIA if EXPORTACION in v["habilitados"] and not v["en_el_salvador"] else None
