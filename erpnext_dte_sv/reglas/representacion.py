"""Datos de la representación gráfica (NCT 11.3, Anexo II), tomados solo del Archivo DTE: el JSON transmitido con su
sello. Nada sale de la factura. Funciones puras: los nombres de los catálogos llegan en `nombres`."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import fex
from erpnext_dte_sv.reglas.asociados import EMISOR, RECEPTOR
from erpnext_dte_sv.reglas.configuracion import (
	CREDITO_FISCAL,
	EXPORTACION,
	FACTURA,
	LIQUIDACION,
	NOTA_CREDITO,
	NOTA_DEBITO,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
)

# Catálogos que la app no sincroniza (se muestran en «Formato del MH»).
MODELOS = {1: "Modelo Facturación previo", 2: "Modelo Facturación diferido"}  # CAT-003
TRANSMISIONES = {1: "Transmisión normal", 2: "Transmisión por contingencia"}  # CAT-004
PLAZOS = {"01": "Días", "02": "Meses", "03": "Años"}  # CAT-018
TIPOS_DTE = {
	FACTURA: "Factura",
	CREDITO_FISCAL: "Comprobante de crédito fiscal",
	NOTA_CREDITO: "Nota de crédito",
	NOTA_DEBITO: "Nota de débito",
	RETENCION: "Comprobante de retención",
	LIQUIDACION: "Comprobante de liquidación",
	EXPORTACION: "Factura de exportación",
	SUJETO_EXCLUIDO: "Factura de sujeto excluido",
	RETORNO: "Evento de Retorno",
}
# Las columnas de montos del detalle: las de una venta, y las propias de la exportación y de la compra (Anexo II).
MONTOS = {
	"ventaNoSuj": "Ventas no sujetas",
	"ventaExenta": "Ventas exentas",
	"ventaGravada": "Ventas gravadas",
}
MONTOS_DE_EXPORTACION = {"noGravado": "Otros montos no afectos", "ventaGravada": "Ventas gravadas"}
MONTOS_DE_COMPRA = {"compra": "Compras"}
MONTOS_POR_TIPO = {EXPORTACION: MONTOS_DE_EXPORTACION, SUJETO_EXCLUIDO: MONTOS_DE_COMPRA}
TIPOS_DE_EXPORTACION = {fex.BIENES: "Bienes", fex.SERVICIOS: "Servicios"}  # CAT-011
# Columnas del detalle que solo aparecen si alguna línea trae el dato (Anexo II, campos 98 a 101, letra B).
COLUMNAS_CON_DATO = {
	"noGravado": "Cargos/abonos que no afectan la base imponible",
	"ivaPerci": "IVA percibido",
	"totalIva": "IVA 13 %",
	"ivaRete": "IVA retenido",
}
# Los nombres del Anexo II.
COLUMNAS_DE_TRANSPORTE = (
	"Modo de transporte",
	"Número de identificación del transporte",
	"Número de documento de identificación del conductor",
	"Nombre y apellidos del conductor",
)
# La columna que un Evento de Retorno lleva siempre (Anexo III, campo 80, letra A).
COMPRAS = "Compras a sujetos excluidos"
SUJETO = "Receptor (sujeto excluido)"
# El detalle de un comprobante de retención, un documento del proveedor por línea.
COLUMNAS_DE_RETENCION = (
	"N.º de ítem",
	"Tipo de documento relacionado",
	"Número de documento relacionado",
	"Fecha de generación del documento relacionado",
	"Descripción",
	"Monto sujeto a retención",
	"IVA retenido",
)
# Cómo dibuja la plantilla una tabla de documentos: su clase, la columna del código de cada documento y la clase de una celda.
TABLA_DE_RETENCION = {"clase": "dr", "columna_del_codigo": 3, "celda": {5: "ds"}}
TABLA_DE_LIQUIDACION = {"clase": "liq", "columna_del_codigo": 4, "celda": {4: "mono"}}
AGENTE, RETENIDO = "Emisor (agente de retención)", "Receptor (sujeto de retención)"
# La que lleva además, aunque sea cero, si se retorna una factura de sujeto excluido.
RENTA = "Retención renta"
# Los nombres del Anexo II para el comprobante de liquidación; las observaciones, solo si algún documento las trae.
GENERACIONES = {1: "Físico", rd.GENERACION_ELECTRONICA: "Electrónico"}  # CAT-007
COLUMNAS_DE_LIQUIDACION = (
	"N.º de ítem",
	"Tipo de documento relacionado",
	"Tipo de generación",
	"N.º de documento relacionado",
	"Fecha de generación",
	"Ventas no sujetas",
	"Ventas exentas",
	"Ventas gravadas",
	"Exportaciones",
)
AMBIENTES = {"00": "Modo prueba", "01": "Modo producción"}  # CAT-001
LEYENDA_PRUEBAS = "DOCUMENTO DE PRUEBA, SIN VALOR LEGAL"
LEYENDA_PAGINA_PRUEBA = "PÁGINA DE PRUEBA DE IMPRESIÓN, SIN VALOR LEGAL"
GUION = "—"
CONSULTA = "https://admin.factura.gob.sv/consultaPublica?ambiente={ambiente}&codGen={codigo}&fechaEmi={fecha}"
CERO = Decimal(0)


def url_consulta(ident):
	return CONSULTA.format(
		ambiente=ident["ambiente"], codigo=ident["codigoGeneracion"], fecha=ident["fecEmi"]
	)


def codigo_y_nombre(codigo, nombre):
	"""Para el Evento de Invalidación; un DTE muestra solo el nombre."""
	return f"{codigo} · {nombre}" if nombre else str(codigo)


def solo_nombre(codigo, nombre):
	"""En un DTE los códigos de catálogo son opcionales (Anexo II, letra C): va el nombre, y el código solo si el catálogo no lo
	tiene."""
	return nombre or str(codigo)


def fecha_dmy(iso):
	a, m, d = iso.split("-")
	return f"{d}/{m}/{a}"


def con_dato(valor):
	"""Regla B: un texto no vacío o un monto distinto de 0.00."""
	if valor is None:
		return False
	if isinstance(valor, (int, float, Decimal)):
		return Decimal(str(valor)) != CERO
	return bool(str(valor).strip())


def direccion(d, nombres):
	"""Complemento y después distrito, municipio y departamento con el nombre del catálogo."""
	if not d:
		return None
	dep, mun, dis = d["departamento"], d["municipio"], d["distrito"]
	return (
		f"{d['complemento']}. Distrito {nombres('distrito', f'{dep}-{mun}-{dis}')}, "
		f"municipio {nombres('municipio', f'{dep}-{mun}')}, departamento {nombres('departamento', dep)}"
	)


def codigos_mh(documento):
	"""Establecimiento y punto de venta del MH: un DTE los lleva en su número de control (DTE-01-M001P001-…) y un Evento de
	Retorno, que no tiene, en su emisor."""
	numero = documento["identificacion"].get("numeroControl")
	if not numero:
		return documento["emisor"]["codEstableMH"], documento["emisor"]["codPuntoVentaMH"]
	parte = numero.split("-")[2]
	return parte[:4], parte[4:]


def documento_del_receptor(tipo, numero):
	if not numero:
		return GUION
	return rd.dui_con_guion(numero) if tipo == "13" else numero


def _monto(valor):
	return rd.miles(Decimal(str(valor)))


def _negativo(valor):
	return "−" + _monto(valor)


def _con_signo(valor):
	return _negativo(-valor) if valor < 0 else _monto(valor)


def _tributos(r):
	return [(t["descripcion"], _monto(t["valor"])) for t in r.get("tributos") or []]


def resumen_de_nota_de_retencion(r):
	"""El de la nota sobre un comprobante de retención: su total es el IVA retenido que revierte, y no lo resta."""
	return [*resumen({**r, "ivaRete": 0}), ("Total IVA retenido", _monto(r["ivaRete"]))]


def resumen(r):
	"""Una nota no tiene «Sub total» ni descuentos globales, y nombra «Total» a la retención y a la percepción."""
	es_nota = "subTotal" not in r
	total = "Total IVA" if es_nota else "IVA"
	filas = [
		("Total de operaciones no sujetas", _monto(r["totalNoSuj"])),
		("Total de operaciones exentas", _monto(r["totalExenta"])),
		("Total de operaciones gravadas", _monto(r["totalGravada"])),
		("Suma de operaciones", _monto(r["subTotalVentas"])),
	]
	for campo, nombre in (
		("descuNoSuj", "Descuento global a ventas no sujetas"),
		("descuExenta", "Descuento global a ventas exentas"),
		("descuGravada", "Descuento global a ventas gravadas"),
	):
		if con_dato(r.get(campo)):
			filas.append((nombre, _negativo(r[campo])))
	filas.append(("Total de descuentos (informativo, ya restados)", _monto(r["totalDescu"])))
	if not es_nota:
		filas.append(("Sub total", _monto(r["subTotal"])))
	filas += _tributos(r)
	if con_dato(r.get("totalNoGravado")):
		filas.append(("Total cargos/abonos que no afectan la base imponible", _monto(r["totalNoGravado"])))
	filas.append(("Monto total de la operación", _monto(r["montoTotalOperacion"])))
	if "totalIva" in r and not es_nota:
		filas.append(("IVA 13% (incluido en ventas gravadas)", _monto(r["totalIva"])))
	if con_dato(r.get("ivaPerci")):
		filas.append((f"{total} percibido", "+" + _monto(r["ivaPerci"])))
	if con_dato(r.get("ivaRete")):
		filas.append((f"{total} retenido", _negativo(r["ivaRete"])))
	return filas


def resumen_del_retorno(r, *, exporta=False):
	"""Anexo III, campos 89 a 108: A siempre y B solo con dato. exporta: si el DTE que se retorna es una exportación."""
	cargos = [("Total seguro", _monto(r["totalSeguro"])), ("Total flete", _monto(r["totalFlete"]))]
	iva = [("IVA 13% (informativo, incluido en ventas gravadas)", _monto(r["totalIva"]))]
	filas = [
		("Total de operaciones no sujetas", _monto(r["totalNoSuj"])),
		("Total de operaciones exentas", _monto(r["totalExenta"])),
		("Total de operaciones gravadas", _monto(r["totalGravada"])),
		("Total compras a sujetos excluidos", _monto(r["totalCompraExcluidos"])),
		("Suma de operaciones", _monto(r["subTotalVentas"])),
		*([*cargos, *_tributos(r)] if exporta else []),
		("Total cargos/abonos que no afectan la base imponible", _monto(r["totalNoGravado"])),
		("Monto total de la operación", _monto(r["montoTotalOperacion"])),
		*([] if exporta else iva),
	]
	if con_dato(r["ivaRete"]):
		filas.append(("Total IVA retenido", _negativo(r["ivaRete"])))
	if con_dato(r["totalCompraExcluidos"]):
		filas.append(("Total retención renta", _monto(r["reteRenta"])))
	return filas


def resumen_de_exportacion(r):
	"""Anexo II, FEXE: todos sus montos se muestran, también en 0.00."""
	descuento = _negativo if con_dato(r["descuGravada"]) else _monto
	return [
		("Total de operaciones gravadas", _monto(r["totalGravada"])),
		("Descuento global a ventas gravadas", descuento(r["descuGravada"])),
		("Seguro", _monto(r["seguro"])),
		("Flete", _monto(r["flete"])),
		*_tributos(r),
		("Monto total de la operación", _monto(r["montoTotalOperacion"])),
		("Total otros montos no afectos", _monto(r["totalNoGravado"])),
	]


def resumen_de_compra(r):
	"""Anexo II, resumen de la FSEE: todos con la letra A."""
	return [
		("Total de operaciones", _monto(r["totalCompra"])),
		("Descuento global al total de operaciones", _monto(r["descu"])),
		("Sub total", _monto(r["subTotal"])),
		("Retención renta", _monto(r["reteRenta"])),
	]


def resumen_de_retencion(r):
	"""Anexo II, resumen del comprobante de retención; el total retenido va al final, como total del documento."""
	return [
		("Total monto sujeto a retención", _monto(r["totalSujetoRetencion"])),
		("IVA generado 13 %", _monto(r["totalIva"])),
	]


def resumen_de_liquidacion(r):
	"""Anexo II, CLE: todos sus montos se muestran, también en 0.00; cada clase de venta puede quedar negativa."""
	return [
		("Total de operaciones no sujetas", _con_signo(r["totalNoSuj"])),
		("Total de operaciones exentas", _con_signo(r["totalExenta"])),
		("Total de operaciones gravadas", _con_signo(r["totalGravada"])),
		("Total de operaciones de exportación", _con_signo(r["exportacion"])),
		("Suma de operaciones", _monto(r["subTotalVentas"])),
		*_tributos(r),
		("Monto total de la operación", _monto(r["montoTotalOperacion"])),
		("IVA percibido", _con_signo(r["ivaPerci"])),
	]


def pagos(r, nombres):
	filas = []
	for p in r.get("pagos") or []:
		plazo = GUION
		if p.get("plazo"):
			plazo = f"{p.get('periodo')} {solo_nombre(p['plazo'], PLAZOS.get(p['plazo'])).lower()}"
		filas.append(
			{
				"forma": solo_nombre(p["codigo"], nombres("forma_pago", p["codigo"]))
				if p.get("codigo")
				else GUION,
				"monto": _monto(p["montoPago"]),
				"referencia": p.get("referencia") or GUION,
				"plazo": plazo,
			}
		)
	return filas


def credito(r):
	"""«A crédito: USD 112.00 a 30 días», junto a la entrada de pago del JSON (NCT 11.3)."""
	condicion = r["condicionOperacion"]
	saldo = sum(
		Decimal(str(p["montoPago"])) for p in r.get("pagos") or [] if p.get("codigo") == rd.CUENTAS_POR_PAGAR
	)
	dias = next((p.get("periodo") for p in r.get("pagos") or [] if p.get("plazo")), None)
	if not dias:
		return None
	return rd.credito_en_palabras(str(condicion), Decimal(str(r["totalPagar"])), saldo, dias)


def item(i, nombres, columnas=(), montos=MONTOS):
	"""columnas: los campos de COLUMNAS_CON_DATO que lleva el detalle; montos: los de sus columnas de montos."""
	return {
		"n": i["numItem"],
		"cantidad": rd.cifra(i["cantidad"]),
		"unidad": solo_nombre(i["uniMedida"], nombres("unidad", str(i["uniMedida"]))),
		"codigo": i.get("codigo") or GUION,
		"descripcion": i["descripcion"],
		"precio": rd.cifra(i["precioUni"], 2),
		"descuento": _monto(i["montoDescu"]),
		"montos": [_monto(i[campo]) for campo in montos],
		"extras": [_monto(i[campo]) for campo in columnas],
	}


def linea_de_retencion(i):
	"""Los textos de COLUMNAS_DE_RETENCION."""
	return {
		"n": i["numItem"],
		"celdas": [
			i["numItem"],
			*(
				(TIPOS_DTE[i["tipoDte"]], i["numeroDocumento"], fecha_dmy(i["fechaEmision"]))
				if i["tipoDte"]
				else (GUION,) * 3
			),
			i["descripcion"],
			_monto(i["montoSujetoGrav"]),
			_monto(i["ivaRetenido"]),
		],
	}


def iniciales(nombre):
	palabras = [p for p in nombre.replace(",", " ").split() if p[:1].isalpha() and p[:1].isupper()]
	return "".join(p[0] for p in palabras[:2]) or nombre[:2].upper()


def _receptor(rec, nombres, *, con_actividad=False):
	"""(rótulo, valor, a todo lo ancho) de los datos del receptor, según los que lleve el esquema del tipo. con_actividad:
	si su actividad económica es obligatoria (Anexo II: en todos menos la factura)."""
	if "nit" in rec:
		filas = [("NIT", rec["nit"], False)]
	else:
		tipo, numero = rec.get("tipoDocumento"), rec.get("numDocumento")
		filas = [
			(
				"Tipo de documento de identificación",
				solo_nombre(tipo, nombres("documento", tipo)) if tipo else GUION,
				False,
			),
			("Número de documento de identificación", documento_del_receptor(tipo, numero), False),
		]
	if con_dato(rec.get("nrc")):
		filas.append(("NRC", rec["nrc"], False))
	if con_actividad:
		filas.append(("Actividad económica", rec["descActividad"] or GUION, True))
	if con_dato(rec.get("telefono")):
		filas.append(("Teléfono", rec["telefono"], False))
	if con_dato(rec.get("correo")):
		filas.append(("Correo electrónico", rec["correo"], True))
	if rec.get("direccion"):
		filas.append(("Dirección", direccion(rec["direccion"], nombres), True))
	return [("Nombre", rec["nombre"] or GUION, False), *filas]


def documentos_relacionados(relacionados):
	"""(tipo, número, fecha de generación) de cada documento que ajusta una nota o un retorno."""
	return [
		(
			solo_nombre(d["tipoDocumento"], TIPOS_DTE.get(d["tipoDocumento"])),
			d.get("numeroDocumento") or d["codigoGeneracion"],
			fecha_dmy(d["fechaEmision"]),
		)
		for d in relacionados or []
	]


def documentos_asociados(otros, nombres):
	"""Las subtablas de «Otros documentos asociados», una por tipo de documento y solo las que tienen filas: la de emisor y
	receptor va primero y sin título (ESP-010, «Documentos asociados»)."""
	otros = otros or []
	documentos = [
		(
			solo_nombre(o["codDocAsociado"], nombres("documento_asociado", str(o["codDocAsociado"]))),
			o["descDocumento"],
			o["detalleDocumento"],
		)
		for o in otros
		if str(o["codDocAsociado"]) in (EMISOR, RECEPTOR)
	]
	medicos = [
		(
			m["nombre"],
			m["nit"] or m["docIdentificacion"],
			solo_nombre(m["tipoServicio"], nombres("servicio_medico", str(m["tipoServicio"]))),
		)
		for m in (o.get("medico") for o in otros)
		if m
	]
	subtablas = (
		(
			None,
			(
				"Documento asociado",
				"Identificación del documento asociado",
				"Descripción de documento asociado",
			),
			documentos,
		),
		(
			"Servicios médicos",
			("Nombre del médico", "NIT o documento de identificación del médico", "Servicio realizado"),
			medicos,
		),
	)
	return [{"titulo": t, "columnas": c, "filas": f} for t, c, f in subtablas if f]


def modelo(archivo_dte, nombres):
	"""archivo_dte: el Archivo DTE (JSON + firmaElectronica + selloRecibido). nombres(catalogo, codigo) → nombre."""
	em, r = archivo_dte["emisor"], archivo_dte["resumen"]
	tipo = rd.tipo(archivo_dte)
	comun = _comun(archivo_dte, nombres)
	if tipo == RETORNO:
		return comun | _del_retorno(archivo_dte, nombres, comun)
	comunes = comun | {
		"receptor": _receptor(archivo_dte["receptor"], nombres, con_actividad=tipo != FACTURA),
		"emisor": comun["emisor"]
		| {
			"comercial": em.get("nombreComercial") if con_dato(em.get("nombreComercial")) else None,
			"iniciales": iniciales(em.get("nombreComercial") or em["nombre"]),
			"nrc": em["nrc"] if con_dato(em.get("nrc")) else None,
			"actividad": em["descActividad"],
			"direccion": direccion(em["direccion"], nombres),
			"telefono": em["telefono"],
			"correo": em["correo"],
		},
	}
	if tipo == RETENCION:
		return comunes | _de_la_retencion(r)
	con_condicion = comunes | {
		"condicion": solo_nombre(r["condicionOperacion"], nombres("condicion", str(r["condicionOperacion"]))),
	}
	if tipo == LIQUIDACION:
		return con_condicion | _de_liquidacion(archivo_dte)
	venta = con_condicion | {
		"admite_asociados": "otrosDocumentos" in archivo_dte,
		"asociados": documentos_asociados(archivo_dte.get("otrosDocumentos"), nombres),
		"pagos": pagos(r, nombres),
		"credito": credito(r),
	}
	if tipo == EXPORTACION:
		return venta | _de_exportacion(archivo_dte, nombres)
	if tipo == SUJETO_EXCLUIDO:
		return venta | _de_la_compra(r)
	if rd.ajusta_retencion(archivo_dte):
		return venta | _de_la_nota_de_retencion(r)
	return venta | {"resumen": resumen(r)}


TITULOS_DE_EXPORTACION = {"titulo_emisor": "Emisor (exportador)", "titulo_receptor": "Receptor (cliente)"}
PAIS_DESTINO = "País destino de la exportación"


def _aduana(em, nombres):
	"""(rótulo, valor) de los datos aduaneros; una exportación de servicios no los lleva."""
	return [
		(rotulo, solo_nombre(em[campo], nombres(catalogo, em[campo])))
		for rotulo, campo, catalogo in (
			("Recinto fiscal", "recintoFiscal", "recinto"),
			("Tipo de régimen", "tipoRegimen", "tipo_regimen"),
			("Régimen de exportación", "regimen", "regimen"),
		)
		if em[campo]
	]


def _de_exportacion(archivo, nombres):
	"""Lo propio de la FEXE (Anexo II): los datos del cliente del extranjero y de la aduana, los transportes y su resumen."""
	em, rec, r = archivo["emisor"], archivo["receptor"], archivo["resumen"]
	receptor = [
		*_receptor(rec, nombres, con_actividad=True),
		("Tipo de persona", fex.NOMBRES_DE_PERSONA[rec["tipoPersona"]], False),
		(PAIS_DESTINO, rec["nombrePais"], False),
		("Dirección", rec["complemento"], True),
		("Tipo de exportación", TIPOS_DE_EXPORTACION[em["tipoItemExpor"]], False),
		*((rotulo, valor, False) for rotulo, valor in _aduana(em, nombres)),
	]
	return TITULOS_DE_EXPORTACION | {
		"receptor": receptor,
		"transportes": [
			(
				(nombres("transporte", str(o["modoTransp"])) or str(o["modoTransp"])).capitalize(),
				o["placaTrans"],
				o["numConductor"],
				o["nombreConductor"],
			)
			for o in archivo["otrosDocumentos"] or []
			if o["codDocAsociado"] == fex.TRANSPORTE
		],
		"columnas_de_transporte": COLUMNAS_DE_TRANSPORTE,
		"incoterm": r["descIncoterms"] or GUION,
		"resumen": resumen_de_exportacion(r),
	}


def _de_la_retencion(r):
	"""Lo propio del comprobante de retención: no tiene pagos, y su detalle son documentos del proveedor."""
	return {
		"titulo_emisor": AGENTE,
		"titulo_receptor": RETENIDO,
		"sin_relacionados": True,
		"columnas": COLUMNAS_DE_RETENCION,
		**TABLA_DE_RETENCION,
		"resumen": resumen_de_retencion(r),
		"titulo_total": "Total IVA retenido",
	}


def _de_la_nota_de_retencion(r):
	return {
		"titulo_emisor": AGENTE,
		"titulo_receptor": RETENIDO,
		"resumen": resumen_de_nota_de_retencion(r),
	}


def _de_la_compra(r):
	"""Lo propio de la factura de sujeto excluido: su esquema no tiene documentos relacionados ni ventas por cuenta de terceros."""
	return {
		"titulo_receptor": SUJETO,
		"sin_relacionados": True,
		"resumen": resumen_de_compra(r),
	}


def _de_liquidacion(archivo):
	"""Lo propio del CLE (Anexo II): cada línea es un documento liquidado, y no hay documentos relacionados, terceros ni pagos."""
	cuerpo, r = archivo["cuerpoDocumento"], archivo["resumen"]
	observadas = any(i["observaciones"] for i in cuerpo)
	return {
		"sin_relacionados": True,
		"titulo_emisor": "Emisor (comisionista)",
		"titulo_receptor": "Receptor (mandante)",
		"columnas": [*COLUMNAS_DE_LIQUIDACION, *(["Observaciones"] if observadas else [])],
		**TABLA_DE_LIQUIDACION,
		"items": [
			{
				"n": i["numItem"],
				"celdas": [
					i["numItem"],
					TIPOS_DTE[i["tipoDte"]],
					GENERACIONES[i["tipoGeneracion"]],
					i["numeroDocumento"],
					fecha_dmy(i["fechaEmision"]),
					*(
						_con_signo(i[c])
						for c in ("ventaNoSuj", "ventaExenta", "ventaGravada", "exportaciones")
					),
					*([i["observaciones"] or GUION] if observadas else []),
				],
			}
			for i in cuerpo
		],
		"observaciones": r["observaciones"] or GUION,
		"resumen": resumen_de_liquidacion(r),
	}


def _del_retorno(archivo, nombres, comun):
	"""Lo propio del Evento de Retorno (Anexo III): el emisor solo con nombre y NIT, sin pagos, y en cada línea la columna de
	compras a sujetos excluidos, la renta retenida si la hay y el código de generación del DTE que se retorna. Sobre una
	exportación, también sus datos aduaneros, el país y el teléfono del cliente, y el seguro y el flete."""
	cliente, cuerpo = archivo["documento"], archivo["cuerpoDocumento"]
	exporta = archivo["documentoRelacionado"][0]["tipoDocumento"] == EXPORTACION
	es_compra = con_dato(archivo["resumen"]["totalCompraExcluidos"])
	campos = ("nombre", "tipoDocumento", "numDocumento", "correo", *(["telefono"] if exporta else []))
	receptor = _receptor({campo: cliente[campo] for campo in campos}, nombres)
	propias = {"compra": COMPRAS}
	propio = {"titulo_receptor": SUJETO} if es_compra else {}
	if exporta:
		receptor.insert(3, (PAIS_DESTINO, cliente["nombrePais"], False))
		propias |= {"seguro": "Seguro", "flete": "Flete"}
		propio = TITULOS_DE_EXPORTACION | {
			"emisor": comun["emisor"] | {"aduana": _aduana(archivo["emisor"], nombres)}
		}
	return propio | {
		"evento": True,
		"receptor": receptor,
		"items": [
			i
			| {
				"extras": [*(_monto(cuerpo[n][campo]) for campo in propias), *i["extras"]]
				+ ([_monto(cuerpo[n]["reteRenta"])] if es_compra else []),
				"codigo_dte": cuerpo[n]["codigoGeneracion"],
			}
			for n, i in enumerate(comun["items"])
		],
		"extras": [*propias.values(), *comun["extras"]] + ([RENTA] if es_compra else []),
		"resumen": resumen_del_retorno(archivo["resumen"], exporta=exporta),
	}


def _comun(archivo_dte, nombres):
	"""Lo que llevan todas las representaciones gráficas."""
	ident, em, tipo = archivo_dte["identificacion"], archivo_dte["emisor"], rd.tipo(archivo_dte)
	de_que = "del evento" if tipo == RETORNO else "de generación"
	est_mh, pdv_mh = codigos_mh(archivo_dte)
	internos = " · ".join(c for c in (em.get("codEstable"), em.get("codPuntoVenta")) if c)
	return {
		"prueba": ident["ambiente"] == "00",
		"tipo": solo_nombre(tipo, TIPOS_DTE.get(tipo)),
		"codigo": ident["codigoGeneracion"],
		"numero_control": ident.get("numeroControl"),
		"sello": archivo_dte["selloRecibido"] or GUION,  # sin sello en contingencia (Anexo II: guion)
		"identificacion": [
			(f"Fecha {de_que}", fecha_dmy(ident["fecEmi"])),
			(f"Hora {de_que}", ident["horEmi"]),
			("Modelo de facturación", solo_nombre(ident["tipoModelo"], MODELOS.get(ident["tipoModelo"]))),
			(
				"Tipo de transmisión",
				solo_nombre(ident["tipoOperacion"], TRANSMISIONES.get(ident["tipoOperacion"])),
			),
			("Tipo de moneda", ident["tipoMoneda"]),
			("Versión", str(ident["version"])),
		],
		"emisor": {
			"nombre": em["nombre"],
			"iniciales": iniciales(em["nombre"]),
			"nit": em["nit"],
			"establecimiento": f"{est_mh} · punto de venta {pdv_mh}"
			+ (f" (internos: {internos})" if internos else ""),
		},
		"relacionados": documentos_relacionados(archivo_dte.get("documentoRelacionado")),
		"tercero": archivo_dte.get("ventaTercero"),
		"titulo_receptor": "Receptor",
		"titulo_total": "Total" if tipo == LIQUIDACION else "Total a pagar",
		**({} if tipo == LIQUIDACION else _detalle(archivo_dte["cuerpoDocumento"], tipo, nombres)),
		"letras": archivo_dte["resumen"]["totalLetras"],
		"total": _monto(rd.total(archivo_dte["resumen"])),
		"url": url_consulta(ident),
	}


def _detalle(cuerpo, tipo, nombres):
	"""Las líneas de productos y servicios, con las columnas que lleva ese tipo de DTE."""
	montos = MONTOS_POR_TIPO.get(tipo, MONTOS)
	columnas = [
		campo
		for campo in COLUMNAS_CON_DATO
		if campo not in montos and any(con_dato(i.get(campo)) for i in cuerpo)
	]
	return {
		"montos": list(montos.values()),
		"items": [
			linea_de_retencion(i) if tipo == RETENCION else item(i, nombres, columnas, montos) for i in cuerpo
		],
		"extras": [COLUMNAS_CON_DATO[campo] for campo in columnas],
	}


def _documento(tipo, numero, nombres):
	"""Tipo y número de documento de identificación (A): con guion si el JSON trae null."""
	tipo_texto = codigo_y_nombre(tipo, nombres("documento", tipo)) if tipo else GUION
	return tipo_texto, documento_del_receptor(tipo, numero)


def modelo_evento(archivo, nombres):
	"""Representación gráfica del Evento de Invalidación (Anexo III; ESP-009): campos A siempre (guion si el JSON trae
	null), B solo con dato, C también. archivo: el Archivo DTE del evento, con su selloRecibido (None si el MH lo
	confirmó sin devolverlo). Cada sección es una lista de (rótulo, valor)."""
	ident, em, doc, mot = (
		archivo["identificacion"],
		archivo["emisor"],
		archivo["documento"],
		archivo["motivo"],
	)
	rec_tipo, rec_numero = _documento(doc.get("tipoDocumento"), doc.get("numDocumento"), nombres)
	receptor = [
		("Nombre", doc.get("nombre") or GUION),
		("Tipo de documento de identificación", rec_tipo),
		("Número de documento de identificación", rec_numero),
	]
	receptor += [
		(r, doc[k])
		for r, k in (("Teléfono", "telefono"), ("Correo electrónico", "correo"))
		if con_dato(doc.get(k))
	]
	aplicacion = [
		("Tipo de DTE", codigo_y_nombre(doc["tipoDte"], TIPOS_DTE.get(doc["tipoDte"]))),
		("Número de control", doc["numeroControl"] or GUION),
		("Código de generación aplicado", doc["codigoGeneracion"]),
		("Sello de recepción", doc["selloRecibido"]),
		("Fecha de generación", fecha_dmy(doc["fecEmi"])),
	]
	if con_dato(doc.get("codigoGeneracionR")):
		aplicacion.append(("Código de generación que reemplaza al invalidado", doc["codigoGeneracionR"]))
	realiza, solicita = (
		_documento(mot[f"tipDoc{q}"], mot[f"numDoc{q}"], nombres) for q in ("Responsable", "Solicita")
	)
	return {
		"prueba": ident["ambiente"] == "00",
		"tipo": codigo_y_nombre(doc["tipoDte"], TIPOS_DTE.get(doc["tipoDte"])),
		"codigo": ident["codigoGeneracion"],
		"sello": archivo.get("selloRecibido") or GUION,
		"evento": [
			("Fecha del evento", fecha_dmy(ident["fecEmi"])),
			("Hora del evento", ident["horEmi"]),
			("Versión", str(ident["version"])),
			("Ambiente de destino", codigo_y_nombre(ident["ambiente"], AMBIENTES.get(ident["ambiente"]))),
			("Fusiones y otros", ident.get("fusion") or GUION),
		],
		"emisor": {"nombre": em["nombre"], "iniciales": iniciales(em["nombre"])},
		"datos_emisor": [
			("Nombre", em["nombre"]),
			("NIT", em["nit"]),
			("Teléfono", em.get("telefono") or GUION),
			("Correo electrónico", em.get("correo") or GUION),
			("Código del establecimiento asignado por el MH", em.get("codEstableMH") or GUION),
			("Código del establecimiento asignado por el contribuyente", em.get("codEstable") or GUION),
			("Código del punto de venta asignado por el MH", em.get("codPuntoVentaMH") or GUION),
			("Código del punto de venta asignado por el contribuyente", em.get("codPuntoVenta") or GUION),
		],
		"aplicacion": aplicacion,
		"receptor": receptor,
		"motivo": [
			(
				"Tipo de invalidación",
				codigo_y_nombre(mot["tipoAnulacion"], nombres("motivo", str(mot["tipoAnulacion"]))),
			),
			("Motivo", mot.get("motivoAnulacion") or GUION),
			("Nombre de quien realiza el evento", mot["nombreResponsable"]),
			("Tipo de documento de identificación de quien realiza el evento", realiza[0]),
			("Número de documento de identificación de quien realiza el evento", realiza[1]),
			("Nombre de quien solicita el evento", mot["nombreSolicita"]),
			("Tipo de documento de identificación de quien solicita el evento", solicita[0]),
			("Número de documento de identificación de quien solicita el evento", solicita[1]),
		],
		# El evento no tiene consulta pública propia: el QR lleva a la del DTE invalidado (NCT 14; PMH-33).
		"url": url_consulta(
			{
				"ambiente": ident["ambiente"],
				"codigoGeneracion": doc["codigoGeneracion"],
				"fecEmi": doc["fecEmi"],
			}
		),
	}


def msg_rg_01(nombre, motivo):
	return (
		f"DTE-RG-01: No se pudo generar la representación gráfica del DTE {nombre}: {motivo[:300]}. El DTE sigue "
		"Procesado y el conector lo reintenta cada 5 minutos. Si no se resuelve, pida al técnico que revise el Chrome "
		"que genera los PDF."
	)


def msg_ent_01(nombre, correo, motivo):
	return (
		f"DTE-ENT-01: No se pudo enviar el DTE {nombre} a {correo}: {motivo[:300]}. El DTE sigue "
		"Procesado. Revisa el correo del cliente y usa «Reenviar DTE por correo»."
	)
