"""Datos de la representación gráfica (NCT 11.3, Anexo II), tomados solo del Archivo DTE: el JSON transmitido con su
sello. Nada sale de la factura. Funciones puras: los nombres de los catálogos llegan en `nombres`."""

from decimal import Decimal

from erpnext_dte_sv.reglas import documento as rd

# Catálogos que la app no sincroniza (se muestran en «Formato del MH»).
MODELOS = {1: "Modelo Facturación previo", 2: "Modelo Facturación diferido"}  # CAT-003
TRANSMISIONES = {1: "Transmisión normal", 2: "Transmisión por contingencia"}  # CAT-004
PLAZOS = {"01": "Días", "02": "Meses", "03": "Años"}  # CAT-018
TIPOS_DTE = {"01": "Factura"}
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
	return f"{codigo} · {nombre}" if nombre else str(codigo)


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


def codigos_mh(numero_control):
	"""Establecimiento y punto de venta del MH, que van en el número de control (DTE-01-M001P001-…)."""
	parte = numero_control.split("-")[2]
	return parte[:4], parte[4:]


def documento_del_receptor(tipo, numero):
	if not numero:
		return GUION
	return rd.dui_con_guion(numero) if tipo == "13" else numero


def _monto(valor):
	return rd.miles(Decimal(str(valor)))


def _negativo(valor):
	return "−" + _monto(valor)


def resumen(r):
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
	filas += [
		("Total de descuentos (informativo, ya restados)", _monto(r["totalDescu"])),
		("Sub total", _monto(r["subTotal"])),
	]
	for t in r.get("tributos") or []:
		filas.append((t["descripcion"], _monto(t["valor"])))
	if con_dato(r.get("totalNoGravado")):
		filas.append(("Total cargos/abonos que no afectan la base imponible", _monto(r["totalNoGravado"])))
	filas += [
		("Monto total de la operación", _monto(r["montoTotalOperacion"])),
		("IVA 13% (incluido en ventas gravadas)", _monto(r["totalIva"])),
	]
	if con_dato(r.get("ivaRete")):
		filas.append(("IVA retenido", _negativo(r["ivaRete"])))
	return filas


def pagos(r, nombres):
	filas = []
	for p in r.get("pagos") or []:
		plazo = GUION
		if p.get("plazo"):
			plazo = f"{codigo_y_nombre(p['plazo'], PLAZOS.get(p['plazo']))} · {p.get('periodo')}"
		filas.append(
			{
				"forma": codigo_y_nombre(p["codigo"], nombres("forma_pago", p["codigo"]))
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


def item(i, nombres):
	return {
		"n": i["numItem"],
		"cantidad": rd.cifra(i["cantidad"]),
		"unidad": codigo_y_nombre(i["uniMedida"], nombres("unidad", str(i["uniMedida"]))),
		"codigo": i.get("codigo") or GUION,
		"descripcion": i["descripcion"],
		"precio": rd.cifra(i["precioUni"], 2),
		"descuento": _monto(i["montoDescu"]),
		"no_sujeta": _monto(i["ventaNoSuj"]),
		"exenta": _monto(i["ventaExenta"]),
		"gravada": _monto(i["ventaGravada"]),
		"no_gravado": _monto(i["noGravado"]) if con_dato(i.get("noGravado")) else None,
	}


def iniciales(nombre):
	palabras = [p for p in nombre.replace(",", " ").split() if p[:1].isalpha() and p[:1].isupper()]
	return "".join(p[0] for p in palabras[:2]) or nombre[:2].upper()


def modelo(archivo_dte, nombres):
	"""archivo_dte: el Archivo DTE (JSON + firmaElectronica + selloRecibido). nombres(catalogo, codigo) → nombre."""
	ident, em, rec, r = (
		archivo_dte["identificacion"],
		archivo_dte["emisor"],
		archivo_dte["receptor"],
		archivo_dte["resumen"],
	)
	est_mh, pdv_mh = codigos_mh(ident["numeroControl"])
	internos = " · ".join(c for c in (em.get("codEstable"), em.get("codPuntoVenta")) if c)
	receptor = [
		("Nombre", rec["nombre"], False),
		(
			"Tipo de documento de identificación",
			codigo_y_nombre(rec["tipoDocumento"], nombres("documento", rec["tipoDocumento"]))
			if rec.get("tipoDocumento")
			else GUION,
			False,
		),
		(
			"Número de documento de identificación",
			documento_del_receptor(rec.get("tipoDocumento"), rec.get("numDocumento")),
			False,
		),
	]
	if con_dato(rec.get("nrc")):
		receptor.append(("NRC", rec["nrc"], False))
	if con_dato(rec.get("telefono")):
		receptor.append(("Teléfono", rec["telefono"], False))
	if con_dato(rec.get("correo")):
		receptor.append(("Correo electrónico", rec["correo"], True))
	if rec.get("direccion"):
		receptor.append(("Dirección", direccion(rec["direccion"], nombres), True))
	return {
		"prueba": ident["ambiente"] == "00",
		"tipo": codigo_y_nombre(ident["tipoDte"], TIPOS_DTE.get(ident["tipoDte"])),
		"codigo": ident["codigoGeneracion"],
		"numero_control": ident["numeroControl"],
		"sello": archivo_dte["selloRecibido"] or GUION,  # sin sello en contingencia (Anexo II: guion)
		"identificacion": [
			("Fecha de generación", fecha_dmy(ident["fecEmi"])),
			("Hora de generación", ident["horEmi"]),
			("Modelo de facturación", codigo_y_nombre(ident["tipoModelo"], MODELOS.get(ident["tipoModelo"]))),
			(
				"Tipo de transmisión",
				codigo_y_nombre(ident["tipoOperacion"], TRANSMISIONES.get(ident["tipoOperacion"])),
			),
			("Tipo de moneda", ident["tipoMoneda"]),
			("Versión", str(ident["version"])),
		],
		"emisor": {
			"nombre": em["nombre"],
			"comercial": em.get("nombreComercial") if con_dato(em.get("nombreComercial")) else None,
			"iniciales": iniciales(em.get("nombreComercial") or em["nombre"]),
			"nit": em["nit"],
			"nrc": em["nrc"] if con_dato(em.get("nrc")) else None,
			"actividad": codigo_y_nombre(em["codActividad"], em["descActividad"]),
			"direccion": direccion(em["direccion"], nombres),
			"telefono": em["telefono"],
			"correo": em["correo"],
			"establecimiento": f"{est_mh} · punto de venta {pdv_mh}"
			+ (f" (internos: {internos})" if internos else ""),
		},
		"receptor": receptor,
		"items": [item(i, nombres) for i in archivo_dte["cuerpoDocumento"]],
		"cargos": any(con_dato(i.get("noGravado")) for i in archivo_dte["cuerpoDocumento"]),
		"condicion": codigo_y_nombre(
			r["condicionOperacion"], nombres("condicion", str(r["condicionOperacion"]))
		),
		"pagos": pagos(r, nombres),
		"credito": credito(r),
		"letras": r["totalLetras"],
		"resumen": resumen(r),
		"total": _monto(r["totalPagar"]),
		"url": url_consulta(ident),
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
		("Número de control", doc["numeroControl"]),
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
