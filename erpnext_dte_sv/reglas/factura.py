"""Sección «Facturación electrónica (MH)» del documento de origen: cuándo aplica, valores
propuestos y validaciones."""

from erpnext_dte_sv.reglas import estados
from erpnext_dte_sv.reglas.configuracion import (
	COMPRA,
	CREDITO_FISCAL,
	DEBITO,
	DEVOLUCION,
	ENTREGAS,
	EXPORTACION,
	FACTURA,
	NOTA_CREDITO,
	NOTA_DEBITO,
	NUNCA_EN_CAJA,
	ORIGENES,
	RETENCION,
	RETORNO,
	SIGLAS,
	SUJETO_EXCLUIDO,
	VENTA,
	plural,
)
from erpnext_dte_sv.reglas.correlativo import NUM_04, NUM_05

CONTADO = "1"
A_CREDITO = "2"
CAMPOS = (
	("dte_tipo_dte", "el tipo de DTE"),
	("dte_establecimiento", "el establecimiento"),
	("dte_punto_venta", "el punto de venta"),
	("dte_condicion_operacion", "la condición de la operación"),
)
# Una entrega no se cobra: en vez de la condición lleva el título.
CAMPOS_DE_LA_ENTREGA = (*CAMPOS[:3], ("dte_titulo_bienes", "el título al que se remiten los bienes"))


# Los documentos que no emiten DTE, por el campo de ERPNext que los marca. Una devolución de esta lista tampoco pasa por
# las revisiones de una nota (ESP-010, «Devoluciones que no emiten DTE»).
# El cierre de caja junta ventas o devoluciones que ya emitieron cada una su DTE; la devolución de «Corregir venta de caja
# cerrada» deshace una venta que el MH nunca aceptó.
CONSOLIDADA = "is_consolidated"
CORRECCION_NO_ACEPTADA = "dte_correccion_no_aceptada"
# La entrega que hace el conector al reemplazar una factura repite una salida que ya ocurrió.
ENTREGA_DEL_REEMPLAZO = "dte_entrega_de_reemplazo_de"
SIN_DTE = (CONSOLIDADA, CORRECCION_NO_ACEPTADA, ENTREGA_DEL_REEMPLAZO)
# La factura con «Es una entrada de apertura» carga lo que se debía al empezar a usar ERPNext: su documento ya se entregó.
SALDO_INICIAL = "Sin DTE: saldo inicial"
SALDO_01 = "DTE-SALDO-01"
SALDO_CON_INVENTARIO = (
	f"{SALDO_01}: Una factura de saldo inicial no emite DTE y no puede mover inventario. Quita «Actualizar el Inventario»; las "
	"existencias iniciales se cargan con una reconciliación de inventarios."
)
SALDO_CON_IMPUESTOS = (
	f"{SALDO_01}: Una factura de saldo inicial no lleva impuestos ni cargos: el saldo ya los incluye, y el IVA se declaró con el "
	"documento original. Borra las filas de la tabla de impuestos y pon en la línea el total que quedó por cobrar o por pagar."
)
SALDO_SIN_ROL = (
	f"{SALDO_01}: Una factura de saldo inicial no emite DTE, y por eso solo la valida quien lleva la contabilidad o la facturación "
	"electrónica. Pide que la valide un usuario con el rol Accounts Manager, Administrador DTE o System Manager."
)
SALDO_YA_VALIDADO = (
	f"{SALDO_01}: «Es una entrada de apertura» decide si la factura emite DTE y no se cambia después de validarla. Si está mal, "
	"cancela la factura y crea otra."
)
# El DTE que ajusta otro, según el tipo del original y la condición del documento nuevo.
AJUSTE = {
	(CREDITO_FISCAL, DEVOLUCION): NOTA_CREDITO,
	(CREDITO_FISCAL, DEBITO): NOTA_DEBITO,
	(FACTURA, DEVOLUCION): RETORNO,
	(EXPORTACION, DEVOLUCION): RETORNO,
	(SUJETO_EXCLUIDO, DEVOLUCION): RETORNO,
	(RETENCION, DEVOLUCION): NOTA_CREDITO,
}


# El segundo DTE de un mismo documento, por el tipo del primero: el comprobante de la retención del 13 % que acompaña a una
# factura de sujeto excluido y, si se devuelve la compra, la nota sobre ese comprobante que acompaña al retorno.
SEGUNDO = {SUJETO_EXCLUIDO: RETENCION, RETORNO: NOTA_CREDITO}


def campos(doctype):
	"""Los campos obligatorios de la sección en ese documento."""
	return CAMPOS_DE_LA_ENTREGA if doctype in ENTREGAS else CAMPOS


def se_retorna(tipo):
	"""Si las devoluciones sobre un DTE de este tipo son un Evento de Retorno."""
	return AJUSTE.get((tipo, DEVOLUCION)) == RETORNO


def condicion(*, es_devolucion, es_nota_de_debito, es_compra, sin_dte):
	"""La condición del documento en ORIGENES. None si no da un DTE (SIN_DTE)."""
	if sin_dte:
		return None
	if es_devolucion:
		return DEVOLUCION
	if es_compra:
		return COMPRA
	return DEBITO if es_nota_de_debito else VENTA


def es_saldo_inicial(apertura, *, en_caja, ajusta_otra):
	"""apertura: «Es una entrada de apertura» de ERPNext. Una venta de caja y una nota no cargan saldos: emiten como siempre."""
	return apertura == "Yes" and not en_caja and not ajusta_otra


def error_saldo_inicial(tipos_de_cuenta, *, mueve_inventario, con_impuestos):
	"""La barrera para que una operación nueva no se registre como saldo inicial y quede sin DTE. tipos_de_cuenta: el de la
	cuenta de cada línea."""
	if mueve_inventario:
		return SALDO_CON_INVENTARIO
	if con_impuestos:
		return SALDO_CON_IMPUESTOS
	linea = next((i for i, tipo in enumerate(tipos_de_cuenta, 1) if tipo != "Temporary"), None)
	if linea is None:
		return None
	return (
		f"{SALDO_01}: Una factura de saldo inicial no emite DTE: solo carga lo que quedó por cobrar o por pagar de un documento que ya "
		f"se entregó. La línea {linea} no usa la cuenta temporal de apertura. Elige una cuenta de tipo «Temporal», por ejemplo "
		"«Apertura temporal». Si es una operación nueva, regístrala en una factura que no sea de apertura."
	)


def corresponde(tipo, condicion_, tipo_del_original, del_proveedor=()):
	"""Si el tipo es uno que ese documento puede emitir: una venta, el que elija la persona; una compra, los de su proveedor
	(proveedores.tipos_de_la_compra); una devolución o una nota de débito, solo el que fija su factura original."""
	if condicion_ == COMPRA:
		return tipo in del_proveedor
	return condicion_ == VENTA or tipo == AJUSTE.get((tipo_del_original, condicion_))


def ajustes(tipo_del_original, doctype):
	"""Los tipos de DTE que pueden ajustar una factura: por el tipo de su DTE y por lo que ERPNext crea de ese DocType."""
	return [
		tipo
		for (original, condicion_), tipo in AJUSTE.items()
		if original == tipo_del_original and (doctype, condicion_, tipo) in ORIGENES
	]


def sujeta(emisor_activo, doctype, condicion_):
	"""Documento que el conector revisa: tiene una fila en ORIGENES con esa condición."""
	return bool(emisor_activo) and any((d, c) == (doctype, condicion_) for d, c, _ in ORIGENES)


def aplica(sujeta, habilitados):
	"""La sección y sus cuatro campos: solo si algún tipo del emisor sale de este documento."""
	return bool(sujeta) and bool(habilitados)


def tipo_propuesto(habitual, habilitados, *, en_caja=False, es_venta=True):
	"""En una venta, el habitual del cliente; si no tiene, o si la caja no lo emite, factura; vacío si el propuesto no está
	habilitado. En una compra o en una entrega, el primero de los que admite."""
	if not es_venta:
		return next(iter(habilitados), "")
	propuesto = FACTURA if not habitual or (en_caja and habitual in NUNCA_EN_CAJA) else habitual
	return propuesto if propuesto in habilitados else ""


def punto_de_venta_propuesto(del_perfil, del_usuario, activos):
	"""En orden: el del perfil de punto de venta, el predeterminado del usuario, el único activo."""
	if del_perfil:
		return del_perfil
	if del_usuario:
		return del_usuario
	return activos[0] if len(activos) == 1 else ""


def condicion_propuesta(fecha, vencimiento):
	return A_CREDITO if vencimiento and vencimiento > fecha else CONTADO


def error_falta_campo(doc):
	"""Devuelve el mensaje del primer campo vacío."""
	for campo, nombre in campos(doc.get("doctype")):
		if not doc.get(campo):
			return f"Falta {nombre}. Elige {'uno' if nombre.startswith('el ') else 'una'} en la sección Facturación electrónica (MH)."
	return None


def error_tipo_del_punto_de_venta(punto_de_venta, tipo, permitidos):
	if not tipo or tipo in permitidos:
		return None
	return f"El punto de venta {punto_de_venta} no emite {plural(tipo)}."


def error_establecimiento_de_otra_empresa(codigo, empresa_del_establecimiento, empresa):
	if not codigo or empresa_del_establecimiento == empresa:
		return None
	return f"El establecimiento {codigo} no es de la empresa {empresa}."


def error_punto_de_venta_de_otro_establecimiento(pdv, estab_del_pdv, estab, codigo_pdv, codigo_estab):
	if not pdv or not estab or estab_del_pdv == estab:
		return None
	return f"El punto de venta {codigo_pdv} no pertenece al establecimiento {codigo_estab}."


def error_punto_de_venta_de_la_caja(pdv, pdv_de_la_caja, caja, codigo_pdv_de_la_caja):
	if not pdv_de_la_caja or pdv == pdv_de_la_caja:
		return None
	return f"Este documento es de la caja «{caja}», que emite con el punto de venta {codigo_pdv_de_la_caja}."


def error_inactivo(que, codigo, activo):
	"""que: «El establecimiento» o «El punto de venta»."""
	if not codigo or activo:
		return None
	return f"{que} {codigo} está inactivo. Elige otro."


def error_al_cancelar(estado_del_dte, documento="factura", motivo_espera=None):
	"""Por qué no se cancela una factura o una liquidación según el estado de su DTE; None si se puede cancelar. Solo se cancela una
	factura cuyo DTE el MH no tiene: en camino se espera, y con sello o entregado en contingencia se invalida."""
	if (estado_del_dte, motivo_espera) == (estados.PENDIENTE, NUM_04):
		return f"{NUM_04}: El MH ya tiene sellado el DTE de esta {documento}, pero falta su JSON original. No se cancela hasta tenerlo."
	if motivo_espera == NUM_05:
		return f"{NUM_05}: El MH todavía no dice si tiene el DTE de esta {documento}. No se cancela hasta saberlo."
	return {
		estados.TRANSMITIENDO: f"DTE-ORIGEN-01: El DTE de esta {documento} se envió al MH y todavía no hay respuesta. Espera la "
		"respuesta o pide a un administrador DTE que lo consulte en el MH.",
		estados.CONTINGENCIA: f"DTE-ORIGEN-01: El DTE de esta {documento} se emitió en contingencia y ya se entregó. "
		"No se cancela: cuando tenga sello del MH, se invalida.",
		estados.PROCESADO: f"DTE-ORIGEN-02: Esta {documento} tiene un DTE con sello del MH. No se cancela: se invalida.",
	}.get(estado_del_dte)


def estado_a_la_vista(estado, otros):
	"""El estado que muestra el documento: el de su DTE principal y, si otro necesita que alguien lo atienda, también ese.
	otros: [(tipo, estado, motivo de espera)]."""
	con_problema = [
		f"{SIGLAS[tipo]} {'rechazado' if otro == estados.RECHAZADO else 'fuera de fecha'}"
		for tipo, otro, motivo in otros
		if en_el_cierre_de_caja(otro, motivo) == BLOQUEA_EL_CIERRE
	]
	return " · ".join((estado, *con_problema))


BLOQUEA_EL_CIERRE, ESPERA_AL_MH = "bloquea", "espera"
FUERA_DE_TOLERANCIA = "DTE-FECHA-02"


def en_el_cierre_de_caja(estado_del_dte, motivo_espera=None):
	"""Qué hace una venta con el cierre de caja: lo bloquea si su DTE está rechazado o pendiente fuera de la tolerancia
	de fecha (nadie lo emitirá sin corregir la venta); solo avisa si todavía espera al MH; None si no afecta."""
	if estado_del_dte == estados.RECHAZADO or (estado_del_dte, motivo_espera) == (
		estados.PENDIENTE,
		FUERA_DE_TOLERANCIA,
	):
		return BLOQUEA_EL_CIERRE
	if estado_del_dte in (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA):
		return ESPERA_AL_MH
	return None


def error_original_fuera_de_fecha(factura, estado, motivo_espera):
	"""Una nota o un retorno espera el sello del DTE que ajusta: si ese DTE ya no se puede enviar, esperaría para siempre."""
	if (estado, motivo_espera) != (estados.PENDIENTE, FUERA_DE_TOLERANCIA):
		return None
	return (
		f"{FUERA_DE_TOLERANCIA}: El DTE de la factura {factura} no se envió al MH y ya no se puede enviar con su fecha, así que "
		"no hay un documento que ajustar. Corrige primero la factura."
	)


def msg_caja_05(ventas):
	return (
		"DTE-CAJA-05: No se puede cerrar la caja: estas ventas tienen el DTE rechazado o sin emitir: "
		f"{', '.join(ventas)}. Corrige cada una con «Cancelar» y después «Rectificar» o, si está fuera de fecha, "
		"cancélala y vuelve a registrarla. Después cierra la caja."
	)
