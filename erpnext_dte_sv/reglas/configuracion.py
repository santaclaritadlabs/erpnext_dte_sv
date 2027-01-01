"""Reglas de la configuración del emisor, sus establecimientos, puntos de venta y direcciones."""

from erpnext_dte_sv.reglas import plazos

FACTURA, CREDITO_FISCAL, REMISION, NOTA_CREDITO, NOTA_DEBITO, RETORNO = "01", "03", "04", "05", "06", "18"
EXPORTACION, RETENCION, LIQUIDACION, SUJETO_EXCLUIDO, DONACION = "11", "07", "08", "14", "15"
# Tipos que esta versión del conector sabe emitir, con la versión de su esquema del MH.
VERSIONES = {
	FACTURA: 2,
	CREDITO_FISCAL: 4,
	REMISION: 4,
	NOTA_CREDITO: 4,
	NOTA_DEBITO: 4,
	RETENCION: 2,
	LIQUIDACION: 2,
	EXPORTACION: 3,
	SUJETO_EXCLUIDO: 2,
	DONACION: 2,
	RETORNO: 1,
}
TIPOS_SOPORTADOS = frozenset(VERSIONES)
# Como se nombra cada tipo en el asunto del correo y en los listados del conector.
NOMBRES = {
	FACTURA: "Factura electrónica",
	CREDITO_FISCAL: "Comprobante de crédito fiscal electrónico",
	REMISION: "Nota de remisión electrónica",
	NOTA_CREDITO: "Nota de crédito electrónica",
	NOTA_DEBITO: "Nota de débito electrónica",
	RETENCION: "Comprobante de retención electrónico",
	LIQUIDACION: "Comprobante de liquidación electrónico",
	"09": "Documento contable de liquidación electrónico",
	EXPORTACION: "Factura de exportación electrónica",
	SUJETO_EXCLUIDO: "Factura de sujeto excluido electrónica",
	DONACION: "Comprobante de donación electrónico",
	RETORNO: "Evento de Retorno",
}
SIGLAS = {
	FACTURA: "FE",
	CREDITO_FISCAL: "CCFE",
	REMISION: "NRE",
	NOTA_CREDITO: "NCE",
	NOTA_DEBITO: "NDE",
	RETENCION: "CRE",
	"07": "CRE",
	LIQUIDACION: "CLE",
	EXPORTACION: "FEXE",
	SUJETO_EXCLUIDO: "FSEE",
	DONACION: "CDE",
	RETORNO: "ER",
}
PLURALES = {
	"01": "facturas",
	"03": "comprobantes de crédito fiscal",
	REMISION: "notas de remisión",
	NOTA_CREDITO: "notas de crédito",
	NOTA_DEBITO: "notas de débito",
	RETENCION: "comprobantes de retención",
	LIQUIDACION: "comprobantes de liquidación",
	"09": "documentos contables de liquidación",
	EXPORTACION: "facturas de exportación",
	SUJETO_EXCLUIDO: "facturas de sujeto excluido",
	DONACION: "comprobantes de donación",
	RETORNO: "eventos de retorno",
}
# Los documentos de origen que ERPNext no tiene y crea el conector.
LIQUIDACION_A_MANDANTE, DONACION_RECIBIDA = "Liquidacion a Mandante DTE", "Donacion recibida DTE"
DEL_CONECTOR = {
	LIQUIDACION_A_MANDANTE: LIQUIDACION,
	DONACION_RECIBIDA: DONACION,
}  # y el tipo de DTE que da cada uno
ENTREGA = "Delivery Note"
TRANSFERENCIA = "Stock Entry"
# Los que sacan bienes de una bodega y no los cobran: su DTE no lleva condición de la operación ni pagos.
ENTREGAS = (ENTREGA, TRANSFERENCIA)
DOCUMENTOS = {
	"Sales Invoice": "factura de venta",
	"POS Invoice": "factura de punto de venta",
	"Purchase Invoice": "factura de compra",
	ENTREGA: "nota de entrega",
	TRANSFERENCIA: "transferencia de material",
	LIQUIDACION_A_MANDANTE: "liquidación a mandante",
	DONACION_RECIBIDA: "Donación recibida DTE",
}
# Como los llama la pantalla de ERPNext en español.
EN_ERPNEXT = {
	"Sales Invoice": "Factura de Venta",
	"POS Invoice": "Factura PdV",
	"Purchase Invoice": "Factura de Compra",
	ENTREGA: "Nota de entrega",
	TRANSFERENCIA: "Entradas de inventario",
}
VENTA, COMPRA, DEVOLUCION, DEBITO = "venta", "compra", "devolución", "nota de débito"
PRIMERAS = (VENTA, COMPRA)  # las condiciones de un documento que no ajusta a otro
VENTAS_LOCALES = (FACTURA, CREDITO_FISCAL)
VENTAS = (*VENTAS_LOCALES, EXPORTACION)  # los tipos que documentan una venta y admiten documentos asociados
# Una venta de caja también puede ser una Sales Invoice: estos tipos solo salen de la hecha fuera de la caja (ESP-011).
NUNCA_EN_CAJA = (EXPORTACION,)
SIN_RETENCION = (EXPORTACION, REMISION)  # una exportación no lleva IVA y una entrega no se cobra
COMPRAS = (SUJETO_EXCLUIDO, RETENCION)  # los que documentan una compra; los emite quien compra
# Los tipos por los que un cliente o un proveedor lleva los datos del MH: sin una empresa que los emita, no se muestran.
TIPOS_POR_PERSONA = {"Customer": (*VENTAS, REMISION), "Supplier": COMPRAS}
# Los campos del proveedor que solo sirven a un tipo de DTE: sin una empresa que lo emita, tampoco se muestran.
CAMPOS_DE_UN_TIPO = {
	SUJETO_EXCLUIDO: ("dte_domiciliado", "dte_sujeto_excluido"),
	RETENCION: ("dte_gran_contribuyente",),
}
NOTAS = (NOTA_CREDITO, NOTA_DEBITO)
AJUSTES = (*NOTAS, RETORNO)  # los tipos que ajustan otro DTE, el de la factura de «Return Against»
SIN_NUMERO_DE_CONTROL = (RETORNO,)  # un evento se identifica solo con su código de generación
# De qué documento de ERPNext, y en qué condición, sale cada tipo de DTE (RF-175). La factura de punto de venta solo
# existe si POS Settings guarda así las ventas de caja. De aquí salen los hooks, los campos y «Formato del MH».
ORIGENES = (
	("Sales Invoice", VENTA, FACTURA),
	("POS Invoice", VENTA, FACTURA),
	("Sales Invoice", VENTA, CREDITO_FISCAL),
	("POS Invoice", VENTA, CREDITO_FISCAL),
	("Sales Invoice", VENTA, EXPORTACION),
	("Sales Invoice", DEVOLUCION, NOTA_CREDITO),
	("POS Invoice", DEVOLUCION, NOTA_CREDITO),
	("Sales Invoice", DEBITO, NOTA_DEBITO),
	("Sales Invoice", DEVOLUCION, RETORNO),
	("POS Invoice", DEVOLUCION, RETORNO),
	(ENTREGA, VENTA, REMISION),
	(TRANSFERENCIA, VENTA, REMISION),
	("Purchase Invoice", COMPRA, RETENCION),
	("Purchase Invoice", COMPRA, SUJETO_EXCLUIDO),
	("Purchase Invoice", DEVOLUCION, RETORNO),
	("Purchase Invoice", DEVOLUCION, NOTA_CREDITO),
	(LIQUIDACION_A_MANDANTE, VENTA, LIQUIDACION),
	(DONACION_RECIBIDA, VENTA, DONACION),
)
DOCTYPES_DE_ORIGEN = tuple(dict.fromkeys(doctype for doctype, _, _ in ORIGENES))
# Los de ERPNext reciben los campos y los eventos del conector; los del conector ya los traen.
DOCTYPES_DE_ERPNEXT = tuple(d for d in DOCTYPES_DE_ORIGEN if d not in DEL_CONECTOR)
# El campo con el cliente o el proveedor de cada documento de origen; su nombre está en <campo>_name.
CONTRAPARTE = {
	"Sales Invoice": "customer",
	"POS Invoice": "customer",
	"Purchase Invoice": "supplier",
	ENTREGA: "customer",
	TRANSFERENCIA: "dte_cliente",  # vacío si los bienes van a otro establecimiento de la empresa
	LIQUIDACION_A_MANDANTE: "customer",
	DONACION_RECIBIDA: "customer",
}
NOMBRE_DE_CONTRAPARTE = {"customer": "cliente", "supplier": "proveedor", "dte_cliente": "destinatario"}

PRUEBAS, PRODUCCION = "Pruebas", "Producción"
AMBIENTES = {PRUEBAS: "00", PRODUCCION: "01"}
CENTRALIZADO = "Uno para toda la empresa"
POR_ESTABLECIMIENTO = "Uno por establecimiento"
ZONA_SV = "America/El_Salvador"
MSG_BORRAR_EMISOR = "Un Emisor DTE no se borra. Para dejar de emitir, desmarca «Activo»."


def plural(tipo):
	return PLURALES.get(tipo, f"documentos de tipo {tipo}")


def titulo(tipo, numero, receptor):
	"""El título del registro DTE en los listados. numero: su número de control, «Pendiente», o None en un tipo que no lo
	tiene."""
	return " · ".join(p for p in (SIGLAS[tipo], numero, receptor) if p)[:140]


def documento(doctype):
	return DOCUMENTOS.get(doctype, doctype)


def en_corto(doctype):
	"""Como lo llaman los mensajes: «esta factura», «esta entrega», «esta transferencia», «esta liquidación» o «esta donación»."""
	return {
		ENTREGA: "entrega",
		TRANSFERENCIA: "transferencia",
		LIQUIDACION_A_MANDANTE: "liquidación",
		DONACION_RECIBIDA: "donación",
	}.get(doctype, "factura")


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
	if ambiente == PRODUCCION and ambiente_antes != PRODUCCION:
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


def error_tipo_repetido(tipos):
	vistos = set()
	for tipo in tipos:
		if tipo in vistos:
			return f"El tipo de DTE {tipo} está repetido en Tipos de DTE."
		vistos.add(tipo)
	return None


def error_sin_tipos(empresa, activo, tipos):
	"""Un emisor activo sin tipos dejaría sus ventas sin DTE."""
	if not activo or tipos:
		return None
	return f"Agrega al menos un tipo de DTE para activar la facturación electrónica de {empresa}."


def error_sin_asuetos(tipos, lista):
	"""DTE-EMISOR-09: los plazos de invalidación de esos tipos se cuentan en días hábiles."""
	tipos = plazos.en_dias_habiles(tipos)
	if not tipos or lista:
		return None
	return (
		f"DTE-EMISOR-09: Para emitir {' y '.join(plural(t) for t in tipos)} elige la «Lista de asuetos del MH»: sus plazos "
		"de invalidación se cuentan en días hábiles."
	)


def error_tipo_en_punto_de_venta(tipo, punto_de_venta):
	"""Un tipo que un punto de venta tiene en su lista no se quita del emisor."""
	if not punto_de_venta:
		return None
	return f"El punto de venta {punto_de_venta} emite {plural(tipo)}. Quítalo primero de sus Tipos de DTE."


def error_empresa_no_emite(empresa, tipo, tipos_del_emisor):
	if not tipo or tipo in tipos_del_emisor:
		return None
	return f"La empresa {empresa} no emite {plural(tipo)}."


def sale_de(tipo, doctype, condicion, *, en_caja=False):
	return (doctype, condicion, tipo) in ORIGENES and not (en_caja and tipo in NUNCA_EN_CAJA)


# Lo que esta versión del conector no hace: (tipos de DTE, qué no se hace, qué pasa en su lugar). «Formato del MH» lo
# muestra, para que un técnico, un contador o un auditor lo vea sin leer el código.
NO_SE_HACE = (
	(
		(FACTURA, CREDITO_FISCAL, EXPORTACION, SUJETO_EXCLUIDO, RETENCION),
		"Enviar las facturas de saldo inicial («Es una entrada de apertura»).",
		"Cargan lo que se debía al empezar a usar ERPNext, de documentos ya entregados. La factura dice «Sin DTE: saldo inicial» en "
		"«Situación», y todas sus líneas usan la cuenta temporal de apertura.",
	),
	(
		VENTAS_LOCALES,
		"Ítems de tipo 4 («otros tributos») y tributos distintos del IVA y del 5 % de turismo por alojamiento.",
		"La factura no se valida, con un mensaje que dice por qué.",
	),
	(
		VENTAS,
		"Documentos relacionados distintos de la nota de remisión y del comprobante de liquidación.",
		"documentoRelacionado lleva las notas de remisión de las entregas que factura, o el comprobante de «Liquidación que se cobra»; nunca los dos.",
	),
	(
		VENTAS + AJUSTES,
		"Venta por cuenta de un mandante no domiciliado.",
		"La casilla «Mandante» solo aparece en clientes de El Salvador; ventaTercero lleva siempre el código 1.",
	),
	(
		VENTAS_LOCALES,
		"Precio sugerido de venta y abonos que no afectan la base imponible.",
		"psv va en 0.00 en cada línea. Un abono se registra como descuento, porque un cargo sin impuesto negativo no se valida "
		"(DTE-CARGO-03).",
	),
	(
		(NOTA_DEBITO,),
		"Cargos sin impuesto, como la propina.",
		"«Crear» › «Nota de débito» no los copia, y la nota no se valida con uno (DTE-CARGO-06). Se cobran en una factura nueva.",
	),
	(
		(NOTA_CREDITO, RETORNO),
		"Devolver solo la propina u otro cargo sin impuesto, sin ningún artículo.",
		"La devolución no se valida (DTE-CARGO-04): el MH pide una venta mayor que cero. Se invalida la factura y se emite otra.",
	),
	(
		(LIQUIDACION,),
		"La propina y los cargos sin impuesto de las ventas que liquida.",
		"El comprobante no tiene ese dato. La empresa los acuerda aparte con el mandante.",
	),
	(
		VENTAS,
		"Saldo a favor y número de pago electrónico.",
		"saldoFavor va en 0.00 y numPagoElectronico vacío (null).",
	),
	(
		VENTAS,
		"Rehacer solo un cierre de caja de 10 ventas o más, si «Configuración de PdV» guarda las ventas de caja como «Factura PdV», para "
		"cancelar una factura que ese cierre tomó.",
		"La invalidación espera con DTE-INV-07: una persona cancela el cierre, la invalidación sale y la persona crea el "
		"cierre de nuevo.",
	),
	((*VENTAS, *AJUSTES, *COMPRAS), "Apéndice.", "apendice va vacío (null)."),
	((*AJUSTES, RETENCION), "Fusiones.", "fusion va vacío (null)."),
	(
		(REMISION,),
		"Emitir desde una devolución de entrega o desde la orden de venta.",
		"Sale solo de la entrega (Delivery Note) y de la transferencia de material (Stock Entry) a otro establecimiento o al almacén "
		"de un cliente.",
	),
	(
		(REMISION,),
		"Juntar varias entregas en una nota o partir una entrega en varias. Tampoco una transferencia con varios destinos.",
		"Una nota por entrega y por transferencia. La que junta destinos no se valida (DTE-NRE-09).",
	),
	(
		(REMISION,),
		"Subir una cantidad con «Corregir NRE», bajar parte de una línea con lotes o números de serie, o corregir así la nota de una "
		"transferencia.",
		"Lo que salió de más va en otra entrega con su nota. Una transferencia se invalida con el motivo 2 y se hace de nuevo.",
	),
	(
		(REMISION,),
		"Declarar varios vehículos en una nota: el esquema no tiene sección de transporte.",
		"Una entrega por vehículo. Transportista, placa y conductor van en el apéndice.",
	),
	((REMISION,), "Venta por cuenta de terceros.", "ventaTercero va vacío (null)."),
	((REMISION,), "Traslados dentro de un mismo establecimiento.", "La transferencia no da una nota."),
	(
		(REMISION,),
		"El regreso de bienes en consignación o en depósito.",
		"La transferencia de regreso no da una nota, como las devoluciones.",
	),
	(
		(REMISION,),
		"Relacionar la nota de consignación en la factura de la venta posterior.",
		"La factura no la relaciona ni le corre el plazo de tres días (Código Tributario, art. 109: la referencia es para la entrega "
		"de una venta).",
	),
	(
		(REMISION,),
		"Enviar la venta de los bienes en consignación que el consignatario ya liquidó.",
		"El documento de esa venta es el comprobante de liquidación que entrega el consignatario. La factura de ERPNext la registra "
		"con «Operación» = «Venta en consignación liquidada» y el código de ese comprobante, y no da un DTE.",
	),
	(
		(SUJETO_EXCLUIDO,),
		"Compras a proveedores que venden desde el exterior (CT art. 161).",
		"Solo se emite a sujetos excluidos domiciliados en El Salvador (CT art. 53), de cualquier nacionalidad.",
	),
	(
		(SUJETO_EXCLUIDO,),
		"Calcular la renta que se retiene, si el Emisor DTE no tiene marcado «Calcular la retención de renta».",
		"reteRenta lleva la que ERPNext calculó en la compra con su «Categoría de Retención de Impuestos».",
	),
	(
		(RETENCION,),
		"Comprobante de retención mensual que junte varias compras.",
		"Se emite uno por cada compra, al validarla.",
	),
	(
		(RETENCION,),
		"Nota de débito sobre un comprobante de retención.",
		"Una retención que aumenta se documenta con otro comprobante de retención.",
	),
	(
		(RETENCION,),
		"Retención de IVA de los casos especiales (código C9 del CAT-006).",
		"Solo se hacen las del 1 % (código 22) y del 13 % a personas no inscritas (código C4).",
	),
	(
		AJUSTES,
		"Varios documentos relacionados en una nota o un retorno.",
		"Lleva uno: la factura de «Devolución contra». Para ajustar dos documentos se emite una nota o un retorno por cada uno.",
	),
	(
		AJUSTES,
		"Notas y retornos sobre un documento que no emitió el conector, en papel o desde el Sitio de Emisores del MH.",
		"El botón no aparece; ese documento se ajusta desde el Sitio de Emisores del MH.",
	),
	(
		(NOTA_CREDITO,),
		"Nota sobre un comprobante de retención de más de tres meses.",
		"La devolución de la compra se valida sin DTE y el conector avisa a los administradores DTE (DTE-CRE-06).",
	),
	(
		NOTAS,
		"Cargos o abonos que no afectan la base imponible.",
		"noGravado y totalNoGravado van en 0.00.",
	),
	(
		NOTAS,
		"Código de retención del MH en una nota sobre un crédito fiscal.",
		"codigoRetencionMH va vacío (null); solo lo lleva la nota sobre un comprobante de retención.",
	),
	((NOTA_DEBITO,), "Número de pago electrónico.", "numPagoElectronico va vacío (null)."),
	(
		(NOTA_DEBITO,),
		"Nota de débito sobre una factura o una factura de exportación.",
		"El botón no aparece; la factura se invalida con motivo 3 y se emite otra.",
	),
	(
		(NOTA_DEBITO,),
		"Nota de débito sobre una factura de punto de venta (Factura PdV).",
		"ERPNext no la tiene y el botón no aparece; ese cargo se documenta con un crédito fiscal nuevo.",
	),
	(
		(RETORNO,),
		"Compra por cuenta de terceros.",
		"compraTercero va vacío (null), y psv y noGravado van en 0.00.",
	),
	(
		(RETORNO,),
		"Retorno sobre un crédito fiscal.",
		"El crédito fiscal no muestra «Retorno»; la devolución se documenta con una nota de crédito.",
	),
	(
		(EXPORTACION,),
		"Emitir desde una venta de caja.",
		"«Factura de exportación» no aparece en la lista «Tipo de DTE» de la caja; se factura desde la factura de venta.",
	),
	((EXPORTACION,), "Compra por cuenta de terceros.", "compraTercero va siempre vacía (null)."),
	((EXPORTACION,), "Tributos especiales por ítem.", "Cada línea lleva solo C3 en 0.00."),
	(
		(EXPORTACION,),
		"Cargos o abonos que no afectan la base imponible.",
		"noGravado va siempre en 0.00.",
	),
	((EXPORTACION,), "Fusiones.", "fusion va vacío (null)."),
	(("09",), "Emitirlo.", "El tipo no se ofrece en el Emisor DTE."),
	(
		(LIQUIDACION,),
		"Asientos de la comisión y del pago al mandante.",
		"El comprobante solo informa; la contabilidad la hace la empresa en ERPNext.",
	),
	(
		(LIQUIDACION,),
		"Informar un documento invalidado fuera del conector, por ejemplo desde el Sitio de Emisores del MH.",
		"«Traer documentos» no lo trae: el conector no tiene la fecha de ese evento.",
	),
	((LIQUIDACION,), "Fusiones y apéndice.", "fusion y apendice van vacíos (null)."),
	((DONACION,), "Donaciones anónimas.", "Todo CDE lleva los datos del donante."),
	(
		(DONACION,),
		"Asiento de los bienes donados y su alta como activo o inventario.",
		"Lo hace la entidad y lo enlaza en «Registrado en» de la línea. El efectivo sí se contabiliza solo.",
	),
)


def documentos_por_tipo():
	"""{tipo de DTE: [los documentos de ERPNext de los que sale]}, para «Formato del MH»."""
	salida = {}
	for doctype, condicion, tipo in ORIGENES:
		nombre = documento(doctype) if condicion in PRIMERAS else f"{condicion} de una {documento(doctype)}"
		if tipo in NUNCA_EN_CAJA:
			nombre += ", nunca una venta de caja"
		salida.setdefault(tipo, []).append(nombre)
	return salida


def tipos_del_punto_de_venta(del_emisor, del_punto_de_venta):
	"""Los del emisor; si el punto de venta tiene su lista, solo los de esa lista."""
	return [t for t in del_emisor if not del_punto_de_venta or t in del_punto_de_venta]


def error_cambio_numeracion(antes, despues, hay_numeros_de_produccion):
	if antes is None or antes == despues or not hay_numeros_de_produccion:
		return None
	return (
		"La numeración de Producción de este año ya tiene números. Solo se puede cambiar entre el 1 de enero y el "
		"primer DTE del año siguiente. Un punto de partida que no se ha usado se puede volver a 0 para hacer el cambio."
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


EMISOR_03 = "DTE-EMISOR-03"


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
	return (
		f"DTE-EMISOR-06: La empresa {empresa} ya emitió DTE con el NIT {nit_anterior}. El NIT de una empresa no "
		"cambia; si es otra empresa, créala aparte."
	)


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


def error_caja_01(emisor_activo, tiene_cajas, tipos):
	if not emisor_activo or not tiene_cajas or FACTURA in tipos:
		return None
	return (
		"[DTE-CAJA-01] Esta empresa tiene cajas y sus ventas de caja necesitan la factura. "
		"Agrega «01 · Factura» en Tipos de DTE."
	)


def error_caja_02(empresa, emisor_activo, tipos, tecnicos):
	if not emisor_activo or FACTURA in tipos:
		return None
	return (
		f"[DTE-CAJA-02] La empresa {empresa} emite DTE pero no tiene habilitada la factura (01), que necesitan "
		f"las ventas de caja. Pide al técnico (System Manager: {_usuarios(tecnicos)}) que la agregue en el "
		f"Emisor DTE de {empresa} antes de crear cajas."
	)


def es_venta_de_caja(doctype, caja):
	"""caja: el perfil de punto de venta o la marca «is_pos» del documento."""
	return doctype == "POS Invoice" or bool(caja)


def error_caja_04(empresa, doctype, pos_profile, tipos, punto_de_venta):
	"""tipos: los que puede emitir el punto de venta de la venta. Devuelve (mensaje para el cajero, detalle para el
	encargado) o None."""
	if not es_venta_de_caja(doctype, pos_profile) or FACTURA in tipos:
		return None
	return (
		"[DTE-CAJA-04] No se puede completar esta venta porque la factura electrónica de esta "
		"caja no está configurada. Llama a tu encargado.",
		f"Detalle: en la empresa {empresa}, el punto de venta {punto_de_venta} no puede emitir la factura (01). "
		"El técnico (System Manager) debe revisar el Emisor DTE y el punto de venta.",
	)


def error_caja_06(perfil, tipos_del_punto_de_venta):
	if not perfil or not tipos_del_punto_de_venta or FACTURA in tipos_del_punto_de_venta:
		return None
	return (
		f"[DTE-CAJA-06] Este punto de venta es de la caja «{perfil}», y las ventas de caja necesitan la factura. "
		"Agrega «01 · Factura» a sus Tipos de DTE o deja la lista vacía."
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


MSG_EMISOR_07 = (
	"DTE-EMISOR-07: Antes de pasar a Producción elige la «Copia externa de los DTE»: un almacenamiento "
	"probado con «Probar archivo», o «Sin copia externa» con «Acepto este riesgo»."
)


def error_destinatarios_del_resumen(activo, filas):
	"""Con la casilla marcada hace falta al menos un destinatario con correo."""
	if activo and not any(f.get("correo") for f in filas):
		return "Agrega al menos un destinatario con su correo para enviar el resumen diario de integridad."
	return None
