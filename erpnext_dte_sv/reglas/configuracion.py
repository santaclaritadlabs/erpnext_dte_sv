"""Reglas de la configuración del emisor, sus establecimientos, puntos de venta y direcciones."""

FACTURA = "01"
# Tipos que esta versión del conector sabe emitir. Crece con cada entrega.
TIPOS_SOPORTADOS = {FACTURA}
PLURALES = {
	"01": "facturas",
	"03": "comprobantes de crédito fiscal",
	"04": "notas de remisión",
	"05": "notas de crédito",
	"06": "notas de débito",
	"07": "comprobantes de retención",
	"08": "comprobantes de liquidación",
	"09": "documentos contables de liquidación",
	"11": "facturas de exportación",
	"14": "facturas de sujeto excluido",
	"15": "comprobantes de donación",
}
DOCUMENTOS = {"Sales Invoice": "factura de venta", "POS Invoice": "factura de punto de venta"}

AMBIENTES = {"Pruebas": "00", "Producción": "01"}
CENTRALIZADO = "Uno para toda la empresa"
POR_ESTABLECIMIENTO = "Uno por establecimiento"
TAMANO_MAXIMO_CERTIFICADO = 32 * 1024
ZONA_SV = "America/El_Salvador"
MSG_BORRAR_EMISOR = "Un Emisor DTE no se borra. Para dejar de emitir, desmarca «Activo»."


def plural(tipo):
	return PLURALES.get(tipo, f"documentos de tipo {tipo}")


def documento(doctype):
	return DOCUMENTOS.get(doctype, doctype)


def codigo_ambiente(ambiente):
	return AMBIENTES[ambiente]


# --- Emisor ---


def error_empresa_con_emisor(empresa, ya_tiene):
	if not ya_tiene:
		return None
	return f"La empresa {empresa} ya tiene configuración DTE. Ábrela en lugar de crear otra."


def aviso_datos_de_empresa(empresa, nit, nrc, nombre, actividad):
	etiquetas = (("NIT", nit), ("NRC", nrc), ("nombre", nombre), ("actividad económica", actividad))
	faltan = [etiqueta for etiqueta, valor in etiquetas if not valor]
	if not faltan:
		return None
	return f"A la empresa {empresa} le falta: {', '.join(faltan)}. Complétalo en la empresa."


def error_confirmacion(empresa, ambiente_antes, ambiente, activo_antes, activo, confirmado):
	if confirmado:
		return None
	if ambiente == "Producción" and ambiente_antes != "Producción":
		return (
			"[DTE-EMISOR-01] Pasar a Producción hace que los DTE tengan validez tributaria. "
			"Confirma el cambio para guardarlo."
		)
	if activo_antes and not activo:
		return (
			f"[DTE-EMISOR-02] Si desactivas la facturación electrónica de {empresa}, sus ventas "
			"dejarán de generar DTE. Confirma el cambio para guardarlo."
		)
	return None


def error_tipo_no_soportado(tipo):
	if tipo in TIPOS_SOPORTADOS:
		return None
	return f"Esta versión del conector todavía no emite {plural(tipo)}."


def error_filas_repetidas(filas):
	"""filas: lista de (tipo, doctype)."""
	vistas = set()
	for fila in filas:
		if fila in vistas:
			return f"La fila «{fila[0]} desde {documento(fila[1])}» está repetida en Tipos de DTE."
		vistas.add(fila)
	return None


def filas_propuestas(doc_ventas_caja):
	filas = [(FACTURA, "Sales Invoice")]
	if doc_ventas_caja == "POS Invoice":
		filas.append((FACTURA, "POS Invoice"))
	return filas


def emite_desde(filas, doctype):
	return (FACTURA, doctype) in filas


def aviso_sin_factura_de_venta(empresa, activo, filas):
	if not activo or any(doctype == "Sales Invoice" for _, doctype in filas):
		return None
	return (
		f"La empresa {empresa} no emite DTE desde la factura de venta. "
		"Sus facturas de oficina no generarán DTE."
	)


def error_cambio_numeracion(antes, despues, hay_numeros_en_el_ano):
	if antes is None or antes == despues or not hay_numeros_en_el_ano:
		return None
	return (
		"Ya se emitieron DTE este año con la numeración actual. Solo se puede cambiar entre "
		"el 1 de enero y el primer DTE del año siguiente."
	)


def error_certificado_publico(url):
	if not (url and url.startswith("/files/")):
		return None
	return "Sube el certificado como archivo privado."


def aviso_zona_horaria(zona, tecnicos):
	if zona == ZONA_SV:
		return None
	return (
		f"La zona horaria del sitio es {zona or 'otra'}, no la de El Salvador: la numeración cambiaría de año "
		f"a otra hora que la del MH. Pide al técnico (System Manager: {_usuarios(tecnicos)}) que la cambie a "
		f"{ZONA_SV} en la configuración del sistema."
	)


def error_ambiente_sin_credenciales(ambiente):
	"""DTE-EMISOR-03."""
	return (
		f"[DTE-EMISOR-03] Para pasar a {ambiente} carga antes, en «Credenciales de {ambiente.lower()}», la "
		"contraseña de la API, el certificado y la contraseña de la llave de ese ambiente. Son distintos en "
		"cada ambiente del MH."
	)


def error_nit_fijo(empresa, cambio, tiene_certificado):
	"""DTE-EMISOR-04: con un certificado cargado, el NIT de la compañía no cambia."""
	if not (cambio and tiene_certificado):
		return None
	return (
		f"[DTE-EMISOR-04] El NIT de {empresa} no se puede cambiar: es el NIT con que el MH identifica a la empresa "
		"y el de su certificado. Si la empresa cambió de razón social, cambia solo el nombre de la compañía."
	)


def error_nit_de_empresa_que_emitio(empresa, nit_anterior, cambio, emitio):
	"""DTE-EMISOR-06: si la empresa ya emitió DTE con número de control, su NIT no cambia."""
	if not (cambio and emitio):
		return None
	return (f"DTE-EMISOR-06: La empresa {empresa} ya emitió DTE con el NIT {nit_anterior}. El NIT de una empresa no "
		"cambia; si es otra empresa, créala aparte.")


def error_solo_tecnico(campo, tecnicos):
	"""DTE-EMISOR-05."""
	return f"[DTE-EMISOR-05] Solo el técnico (System Manager) puede cambiar {campo}. Pídeselo a {_usuarios(tecnicos)}."


def error_fusionar_empresas(fusionar, anterior, nuevo, alguna_tiene_emisor):
	if not (fusionar and alguna_tiene_emisor):
		return None
	return f"No se puede fusionar {anterior} con {nuevo}: una de las dos tiene configuración DTE."


def error_borrar(que, codigo, usos):
	"""que: «El establecimiento» o «El punto de venta». usos: {«facturas»: cuántas, ...}."""
	usados = [f"{cuantos:,} {donde}" for donde, cuantos in usos.items() if cuantos]
	if not usados:
		return None
	return f"{que} {codigo} lo usan {', '.join(usados)}. Desactívalo en lugar de borrarlo."


def aviso_establecimiento_sin_puntos_de_venta(codigo, tiene_puntos_de_venta):
	if tiene_puntos_de_venta:
		return None
	return (
		f"El establecimiento {codigo} no tiene puntos de venta. "
		"Agrega al menos uno para poder emitir desde él."
	)


# --- Ventas de caja sin DTE ---


def _usuarios(usuarios):
	return ", ".join(usuarios) or "ninguno asignado"


def error_caja_01(emisor_activo, tiene_cajas, doc_ventas_caja, filas):
	if not emisor_activo or not tiene_cajas or emite_desde(filas, doc_ventas_caja):
		return None
	doc = documento(doc_ventas_caja)
	return (
		f"[DTE-CAJA-01] Las ventas de caja de este sitio se guardan como {doc}. "
		f"Agrega en Tipos de DTE la fila «01 · Factura desde {doc}»."
	)


def error_caja_02(empresa, emisor_activo, doc_ventas_caja, filas, tecnicos):
	if not emisor_activo or emite_desde(filas, doc_ventas_caja):
		return None
	doc = documento(doc_ventas_caja)
	return (
		f"[DTE-CAJA-02] La empresa {empresa} emite DTE pero no desde {doc}, que es como este sitio "
		f"guarda las ventas de caja. Pide al técnico (System Manager: {_usuarios(tecnicos)}) que "
		f"agregue esa fila en el Emisor DTE de {empresa} antes de crear cajas."
	)


def error_caja_03(doc_ventas_caja, emisores, tecnicos):
	"""emisores: lista de (empresa, filas) de los emisores activos con cajas."""
	afectadas = [empresa for empresa, filas in emisores if not emite_desde(filas, doc_ventas_caja)]
	if not afectadas:
		return None
	return (
		f"[DTE-CAJA-03] Este cambio dejaría sin DTE las ventas de caja de: {', '.join(afectadas)}. "
		f"Pide al técnico (System Manager: {_usuarios(tecnicos)}) que agregue "
		f"«01 · Factura desde {documento(doc_ventas_caja)}» en sus Emisor DTE y vuelve a intentarlo."
	)


def es_venta_de_caja(doctype, pos_profile):
	return doctype == "POS Invoice" or bool(pos_profile)


def error_caja_04(empresa, doctype, pos_profile, filas):
	"""Devuelve (mensaje para el cajero, detalle para el encargado) o None."""
	if not es_venta_de_caja(doctype, pos_profile) or emite_desde(filas, doctype):
		return None
	return (
		"[DTE-CAJA-04] No se puede completar esta venta porque la factura electrónica de esta "
		"caja no está configurada. Llama a tu encargado.",
		f"Detalle: la empresa {empresa} no emite DTE desde {documento(doctype)}. "
		"El técnico (System Manager) debe revisar el Emisor DTE.",
	)


# --- Establecimiento y punto de venta ---


def error_codigo_repetido(codigo, donde, repetido):
	if not repetido:
		return None
	return f"El código {codigo} ya está en uso en {donde}."


def error_direccion_incompleta(direccion, departamento, municipio, distrito):
	for etiqueta, valor in (("departamento", departamento), ("municipio", municipio), ("distrito", distrito)):
		if not valor:
			return f"A la dirección {direccion} le falta el {etiqueta}. Complétala para usarla en un establecimiento."
	return None


def error_perfil_en_otro_punto_de_venta(perfil, punto_de_venta):
	if not punto_de_venta:
		return None
	return f"El perfil {perfil} ya está ligado al punto de venta {punto_de_venta}."


def error_perfil_de_otra_empresa(perfil, empresa_del_perfil, empresa):
	if not perfil or empresa_del_perfil == empresa:
		return None
	return f"El perfil {perfil} no es de la empresa {empresa}."


def error_usuario_en_otro_punto_de_venta(usuario, punto_de_venta):
	if not punto_de_venta:
		return None
	return f"{usuario} ya factura por defecto en {punto_de_venta} de esta empresa."


def error_direccion_de_otra_empresa(direccion, empresas_de_la_direccion, empresa):
	if empresa in empresas_de_la_direccion:
		return None
	return f"La dirección {direccion} no es de la empresa {empresa}. Elige una dirección de la empresa."


def usuarios_a_revisar(activo, usuarios):
	"""Un punto de venta inactivo no es el predeterminado de nadie."""
	return usuarios if activo else []


def error_usuario_repetido(filas):
	vistos = set()
	for usuario in filas:
		if usuario in vistos:
			return f"{usuario} está repetido en la tabla de usuarios."
		vistos.add(usuario)
	return None


def tipo_de_item_propuesto(actual, maneja_inventario):
	"""1 · Bienes si el artículo maneja inventario, 2 · Servicios si no."""
	return actual or ("1" if maneja_inventario else "2")


# --- Dirección ---


def error_jerarquia(distrito_nombre, municipio_del_distrito, nombre_municipio_del_distrito, municipio):
	if not municipio or municipio == municipio_del_distrito:
		return None
	return (
		f"El distrito {distrito_nombre} pertenece al municipio {nombre_municipio_del_distrito}. "
		"Cambia el municipio o el distrito."
	)


def error_municipio_de_otro_departamento(municipio_nombre, departamento_del_municipio, departamento):
	if not departamento or departamento == departamento_del_municipio:
		return None
	return f"El municipio {municipio_nombre} no pertenece al departamento elegido. Cambia el departamento o el municipio."


# --- Campos agregados ---

SEPARADORES = ("Tab Break", "Section Break", "Column Break", "HTML")


def campo_antes_de_la_seccion(campos):
	"""campos: [(fieldname, fieldtype)] del formulario, sin los de la app. Devuelve el campo tras el que va
	la sección: al final de la primera pestaña que tiene datos (no la de resumen)."""
	pestanas = [[]]
	for campo in campos:
		if campo[1] == "Tab Break":
			pestanas.append([])
		pestanas[-1].append(campo)
	pestana = next(p for p in pestanas if any(tipo not in SEPARADORES for _, tipo in p))
	if pestana is pestanas[-1]:
		return pestana[-1][0]
	# Frappe corre una sección nueva hasta la siguiente sección, saltando pestañas: se ancla antes de la última sección.
	secciones = [i for i, (_, tipo) in enumerate(pestana) if tipo == "Section Break" and i > 1]
	return pestana[secciones[-1] - 1][0] if secciones else pestana[-1][0]


MSG_EMISOR_07 = ("DTE-EMISOR-07: Antes de pasar a Producción elige la «Copia externa de los DTE»: un almacenamiento "
	"probado con «Probar archivo», o «Sin copia externa» con «Acepto este riesgo».")


def error_destinatarios_del_resumen(activo, filas):
	"""Con la casilla marcada hace falta al menos un destinatario con correo."""
	if activo and not any(f.get("correo") for f in filas):
		return "Agrega al menos un destinatario con su correo para enviar el resumen diario de integridad."
	return None
