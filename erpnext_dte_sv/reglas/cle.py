"""Comprobante de Liquidación Electrónico (CLE, tipo 08, versión 2): qué DTE liquida, el renglón de cada uno, los totales, el
armado del JSON y sus mensajes (ESP-014). El signo y los montos siguen los campos 80 a 159 del Anexo IV de la Normativa."""

import datetime

from erpnext_dte_sv.reglas import ccf, documento, montos, plazos, turismo
from erpnext_dte_sv.reglas.configuracion import (
	AJUSTES,
	EXPORTACION,
	LIQUIDACION,
	NOTA_CREDITO,
	RETORNO,
	VENTAS,
	VERSIONES,
	plural,
)
from erpnext_dte_sv.reglas.documento import (
	CERO,
	NOMBRE_IVA,
	TRIBUTO_IVA,
	enumerar,
	fecha_sv,
	miles,
	r,
)
from erpnext_dte_sv.reglas.estados import INVALIDADO, PROCESADO
from erpnext_dte_sv.reglas.fex import NOMBRE_TRIBUTO, TRIBUTO_EXPORTACION
from erpnext_dte_sv.reglas.formatos import TIPO_NIT
from erpnext_dte_sv.reglas.relacionados import GENERACION_ELECTRONICA
from erpnext_dte_sv.reglas.tercero import DOMICILIADO

MAXIMO = 500  # renglones por comprobante, del esquema
MAX_OBSERVACIONES = 3000
OBSERVACION = "DOCUMENTO INVALIDADO"
# Los que se liquidan (Anexo IV, campo 81, regla 5); la nota de remisión lleva el mandante y no se liquida.
LIQUIDABLES = (*VENTAS, *AJUSTES)
# Los que restan mientras valen (campos 90 a 93); invalidados, suman.
RESTAN = (NOTA_CREDITO, RETORNO)
# Valores fijos del CLE v2. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[LIQUIDACION], "Versión 2 del esquema fe-cl-v2.json."),
	"tipoDte": (LIQUIDACION, "Comprobante de liquidación."),
	"tipoModelo": documento.FIJOS["tipoModelo"],
	"tipoOperacion": (1, "Transmisión normal: este documento no admite contingencia."),
	"tipoMoneda": documento.FIJOS["tipoMoneda"],
	"fusion": (None, "Sin fusión de empresas."),
	"codDomiciliado": (DOMICILIADO, "Receptor: mandante domiciliado (CAT-032)."),
	"nombreComercial": ccf.FIJOS["nombreComercial"],
	"tipoGeneracion": (GENERACION_ELECTRONICA, "Por renglón: un DTE electrónico."),
	"apendice": documento.FIJOS["apendice"],
}
SOLO_EN_EL_RESUMEN = ("turismo", "ivaPerci")  # el esquema no los tiene en cada renglón
MONTOS = ("ventaNoSuj", "ventaExenta", "ventaGravada", "exportaciones")


# --- Montos ---


def _resta(tipo, *, invalidado):
	return (tipo in RESTAN) != invalidado


def renglon(d):
	"""El renglón de un DTE. d: documento (su JSON), codigo, fecha (de emisión) e invalidado. Trae además lo que el
	comprobante solo lleva en el resumen."""
	resumen = d["documento"]["resumen"]
	tipo = documento.tipo(d["documento"])
	resta = _resta(tipo, invalidado=d["invalidado"])

	def con_signo(monto):
		return -r(monto) if resta else r(monto)

	exporta = montos.es_de_exportacion(d["documento"])
	if exporta:
		# La exportación ya trae su seguro y su flete; al liquidar su retorno, va sin ellos (campo 93).
		total = "montoTotalOperacion" if tipo == EXPORTACION else "subTotalVentas"
		valores = {
			"ventaNoSuj": CERO,
			"ventaExenta": CERO,
			"ventaGravada": CERO,
			"exportaciones": resumen[total],
		}
	else:
		valores = {
			"ventaNoSuj": montos.vendido(resumen, "NoSuj"),
			"ventaExenta": montos.vendido(resumen, "Exenta"),
			"ventaGravada": montos.vendido(resumen, "Gravada"),
			"exportaciones": CERO,
		}
	cobrados = [TRIBUTO_IVA] if valores["ventaGravada"] else []
	if any(t["codigo"] == turismo.TRIBUTO for t in resumen.get("tributos") or []):
		cobrados.append(turismo.TRIBUTO)
	return {
		"tipoDte": tipo,
		"tipoGeneracion": FIJOS["tipoGeneracion"][0],
		"numeroDocumento": d["codigo"],
		"fechaEmision": str(d["fecha"]),
		**{campo: con_signo(monto) for campo, monto in valores.items()},
		"tributos": [TRIBUTO_EXPORTACION] if exporta else cobrados or None,
		"ivaItem": con_signo(montos.iva(resumen)),
		"observaciones": OBSERVACION if d["invalidado"] else None,
		"turismo": con_signo(montos.tributo(resumen, turismo.TRIBUTO)),
		"ivaPerci": con_signo(resumen.get("ivaPerci") or CERO),
	}


def saldo(renglones):
	"""Lo que suman los renglones, con sus tributos y su percepción. Puede ser negativo; el comprobante no."""
	return sum(l[campo] for l in renglones for campo in (*MONTOS, "ivaItem", *SOLO_EN_EL_RESUMEN))


def calcular(renglones):
	"""Resumen del comprobante, sin la condición ni las observaciones. La suma de operaciones y el valor de un tributo van en 0.00
	cuando los documentos que restan pasan a los que suman (campos 129 y 138)."""

	def suma(campo):
		return sum(l[campo] for l in renglones)

	operaciones = max(CERO, sum(suma(campo) for campo in MONTOS))
	codigos = {codigo for l in renglones for codigo in l["tributos"] or []}
	tributos = [
		{"codigo": codigo, "descripcion": nombre, "valor": valor}
		for codigo, nombre, valor in (
			(TRIBUTO_IVA, NOMBRE_IVA, max(CERO, suma("ivaItem"))),
			(turismo.TRIBUTO, turismo.NOMBRE, max(CERO, suma("turismo"))),
			(TRIBUTO_EXPORTACION, NOMBRE_TRIBUTO, CERO),
		)
		if codigo in codigos
	]
	monto = operaciones + sum(t["valor"] for t in tributos)
	total = monto + suma("ivaPerci")
	return {
		"totalNoSuj": suma("ventaNoSuj"),
		"totalExenta": suma("ventaExenta"),
		"totalGravada": suma("ventaGravada"),
		"exportacion": suma("exportaciones"),
		"subTotalVentas": operaciones,
		"tributos": tributos or None,
		"montoTotalOperacion": monto,
		"ivaPerci": suma("ivaPerci"),
		"total": total,
		"totalLetras": documento.total_en_letras(total),
	}


def condicion(elegida, total):
	"""El código de la condición de la operación: un comprobante en 0.00 solo puede ser de contado (campo 159, regla 2)."""
	return elegida if total else documento.CONTADO


# --- Armado ---


def receptor(c):
	"""El mandante, del que arma documento.receptor. Quien tiene NRC se identifica con su NIT (Anexo II, campo 38)."""
	datos = ccf.receptor(c)
	return {
		"tipoDocumento": TIPO_NIT,
		"numDocumento": datos.pop("nit"),
		"codDomiciliado": FIJOS["codDomiciliado"][0],
		**datos,
	}


def armar(d):
	"""El JSON del CLE v2. d: identificacion, emisor, receptor (el de documento.receptor), renglones, condicion y observaciones."""
	fijo = {campo: valor for campo, (valor, _) in FIJOS.items()}
	resumen = calcular(d["renglones"])
	return {
		"identificacion": {
			**d["identificacion"],
			**{campo: fijo[campo] for campo in ("version", "tipoDte", "tipoModelo", "tipoOperacion")},
			**{campo: fijo[campo] for campo in ("tipoMoneda", "fusion")},
		},
		"emisor": d["emisor"],
		"receptor": receptor(d["receptor"]),
		"cuerpoDocumento": [
			{"numItem": i, **{campo: valor for campo, valor in l.items() if campo not in SOLO_EN_EL_RESUMEN}}
			for i, l in enumerate(d["renglones"], 1)
		],
		"resumen": {
			**resumen,
			"condicionOperacion": int(condicion(d["condicion"], resumen["total"])),
			"observaciones": documento.texto(d.get("observaciones"), MAX_OBSERVACIONES) or None,
		},
		"apendice": fijo["apendice"],
	}


# --- Qué DTE entran ---


def periodo(fecha):
	return fecha.year, fecha.month


def _del_periodo(dte):
	"""La fecha que decide en qué mes se liquida: la de emisión o, invalidado, la de su evento (campo 81, regla 3)."""
	return dte["invalidado_el"] if dte["estado"] == INVALIDADO else dte["fecha"]


def _ya_esta_en(dte):
	"""La liquidación vigente que ya lo informa como está hoy: una vez activo y una vez invalidado (campo 80)."""
	return dte["invalidado_en"] if dte["estado"] == INVALIDADO else dte["activo_en"]


def _fin_del_mes_pasado(hoy):
	return hoy.replace(day=1) - datetime.timedelta(days=1)


def fecha_atrasada(hoy, asuetos):
	"""La única fecha anterior a hoy que admite un comprobante: el último día del mes pasado, para los documentos que quedaron sin
	liquidar en él, y hasta el décimo día hábil de este mes. None si ya pasó. asuetos: la lista del emisor o None."""
	ultimo = _fin_del_mes_pasado(hoy)
	return ultimo if hoy <= plazos.limite(ultimo, asuetos)[0] else None


def error_mes_anterior(hoy, atrasada):
	"""«Liquidar el mes anterior» se ofrece solo en su plazo; este mensaje es para un borrador que se quedó atrás. atrasada: la
	fecha_atrasada de hoy."""
	if atrasada:
		return None
	anterior = plazos.periodo(_fin_del_mes_pasado(hoy))
	return (
		f"DTE-CLE-03: Ya no se puede liquidar {anterior}: el plazo es el décimo día hábil del mes siguiente. Quita la marca "
		"«Liquidar el mes anterior» y consulta con tu contador cómo informar esos documentos al mandante."
	)


def estados_por_informar(dte):
	"""Un valor por renglón: si informa al documento como invalidado. El que se invalidó en su mismo mes sin haberse liquidado va
	en dos renglones, uno activo y otro invalidado (campos 90 y 91, regla 11; 92, regla 12, y 93, regla 8)."""
	if dte["estado"] != INVALIDADO:
		return (False,)
	return (True,) if dte["activo_en"] else (False, True)


def _no_se_informa(dte):
	"""Invalidado fuera del conector, o en un mes posterior al suyo sin que se haya informado activo."""
	if dte["estado"] != INVALIDADO:
		return False
	evento = dte["invalidado_el"]
	return not evento or not (dte["activo_en"] or periodo(evento) == periodo(dte["fecha"]))


def error_de_documento(dte, mandante, fecha):
	"""Por qué un DTE no entra en la liquidación de ese mandante y esa fecha; None si entra. dte: {codigo, tipo, estado, fecha,
	invalidado_el, mandante, activo_en, invalidado_en, se_invalida}; activo_en e invalidado_en, la liquidación vigente que ya lo
	trae; se_invalida, si la primera tiene una invalidación en curso."""
	if (
		dte["mandante"] != mandante
		or dte["tipo"] not in LIQUIDABLES
		or dte["estado"] not in (PROCESADO, INVALIDADO)
		or _no_se_informa(dte)
	):
		return (
			f"DTE-CLE-01: El documento {dte['codigo']} no se puede liquidar: tiene que ser una venta por cuenta de este "
			"mandante, con sello del MH. Pulsa otra vez «Traer documentos»."
		)
	if _ya_esta_en(dte):
		return (
			f"DTE-CLE-01: El documento {dte['codigo']} ya está en la liquidación {_ya_esta_en(dte)}. Pulsa otra vez «Traer "
			"documentos»."
		)
	if dte["estado"] == INVALIDADO and dte["se_invalida"]:
		return (
			f"DTE-CLE-01: El documento {dte['codigo']} está en la liquidación {dte['activo_en']}, que tiene una invalidación en "
			"curso. Espera a que termine y pulsa otra vez «Traer documentos»."
		)
	if periodo(_del_periodo(dte)) != periodo(fecha):
		return (
			f"DTE-CLE-03: El documento {dte['codigo']} es de {plazos.periodo(_del_periodo(dte))} y esta liquidación es de "
			f"{plazos.periodo(fecha)}. El MH no acepta documentos de otro mes. Pulsa otra vez «Traer documentos»; si el "
			"documento es del mes pasado y se ofrece «Liquidar el mes anterior», marca antes esa casilla."
		)
	return None


def por_liquidar(dtes, mandante, fecha):
	"""El código de cada renglón de los que entran, en el orden en que llegan."""
	return [
		d["codigo"]
		for d in dtes
		if not error_de_documento(d, mandante, fecha)
		for _ in estados_por_informar(d)
	]


def los_que_caben(codigos):
	"""Los primeros, hasta el máximo del MH, sin separar los dos renglones de un documento."""
	parte = len(codigos) > MAXIMO and codigos[MAXIMO - 1] == codigos[MAXIMO]
	return codigos[: MAXIMO - 1 if parte else MAXIMO]


SIN_DOCUMENTOS = "DTE-CLE-01: Esta liquidación no tiene documentos. Pulsa «Traer documentos»."
NADA_POR_LIQUIDAR = "No hay documentos de este mandante por liquidar en el mes."


def aviso_de_maximo(cuantos, traidos):
	"""DTE-CLE-02. cuantos: los renglones por liquidar."""
	if cuantos <= MAXIMO:
		return None
	return (
		f"DTE-CLE-02: Hay {cuantos:,} renglones por liquidar y el MH acepta {MAXIMO} por comprobante. Esta liquidación trae los "
		f"primeros {traidos}: valídala y crea otra del mismo mes para los demás."
	)


def error_de_maximo(cuantos):
	if cuantos <= MAXIMO:
		return None
	return f"DTE-CLE-02: Esta liquidación tiene {cuantos:,} renglones y el MH acepta {MAXIMO}. Pulsa otra vez «Traer documentos»."


def error_de_renglones(dte, cuantos):
	"""cuantos: los renglones de la liquidación que son de ese documento."""
	deben = len(estados_por_informar(dte))
	if cuantos > deben:
		return f"DTE-CLE-01: El documento {dte['codigo']} está repetido. Pulsa otra vez «Traer documentos»."
	if cuantos < deben:
		return (
			f"DTE-CLE-01: El documento {dte['codigo']} se invalidó antes de liquidarse y va en dos renglones, uno activo y otro "
			"invalidado. Pulsa otra vez «Traer documentos»."
		)
	return None


CLE_05 = "DTE-CLE-05"


def error_negativo(mandante, total):
	"""DTE-CLE-05. total: el de saldo()."""
	if total >= 0:
		return None
	return (
		f"{CLE_05}: La liquidación de {mandante} quedaría en USD {miles(total)}: los documentos que restan pasan a las ventas, y "
		"el MH no acepta un comprobante de liquidación negativo. Espera a tener más ventas del mes o consulta con tu contador "
		"cómo informarlo al mandante."
	)


def error_liquidacion_que_se_cobra(nombre, *, corresponde, estado):
	"""La lista de «Liquidación que se cobra» solo ofrece las que sirven; este mensaje es para lo que llega por la API o una
	importación. corresponde: si es de la misma empresa y del mismo cliente. estado: el de su DTE."""
	if corresponde and estado == PROCESADO:
		return None
	return (
		f"La liquidación {nombre} no se puede relacionar con esta factura: tiene que ser de la misma empresa y del mismo cliente, y "
		"tener el sello del MH. Elige otra en «Liquidación que se cobra»."
	)


# --- Avisos ---

CLE_04, CLE_06 = "DTE-CLE-04", "DTE-CLE-06"
DIAS_DE_AVISO = 5  # hábiles, antes de fin de mes


def toca_avisar(hoy, asuetos):
	"""Si hoy se avisa de lo que falta liquidar: cinco días hábiles antes de fin de mes, y el último día."""
	return hoy in (plazos.habiles_antes_de_fin_de_mes(hoy, DIAS_DE_AVISO, asuetos), plazos.fin_de_mes(hoy))


def mes_que_vencio(hoy, asuetos):
	"""El último día del mes pasado si ayer venció el plazo para liquidarlo; si no, None."""
	ayer = hoy - datetime.timedelta(days=1)
	return None if fecha_atrasada(hoy, asuetos) else fecha_atrasada(ayer, asuetos)


def _conteo(tipos):
	return enumerar([f"{plural(t)}: {tipos.count(t)}" for t in sorted(set(tipos))])


def msg_por_liquidar(mandante, tipos, hoy):
	"""DTE-CLE-04. tipos: el tipo de cada DTE sin liquidar."""
	return (
		f"{CLE_04}: Faltan por liquidar documentos de {plazos.periodo(hoy)} vendidos por cuenta de {mandante} ({_conteo(tipos)}). Emite la "
		f"liquidación a más tardar el {fecha_sv(plazos.fin_de_mes(hoy))}: el MH no acepta en un comprobante de liquidación "
		"documentos de un mes anterior."
	)


def msg_mes_sin_liquidar(mandante, tipos, fecha):
	"""DTE-CLE-06: venció el plazo para liquidar el mes que terminó en esa fecha. tipos: el tipo de cada DTE sin liquidar."""
	return (
		f"{CLE_06}: Quedaron sin liquidar documentos de {plazos.periodo(fecha)} vendidos por cuenta de {mandante} ({_conteo(tipos)}), "
		"y ya no se puede emitir un comprobante de liquidación de ese mes. Consulta con tu contador cómo informarlos al mandante."
	)


def msg_atrasada_rechazada(nombre, fecha):
	"""DTE-CLE-06: el MH rechazó un comprobante con la fecha del mes anterior."""
	return (
		f"{CLE_06}: El MH rechazó la liquidación {nombre}, que lleva la fecha {fecha_sv(fecha)} porque sus documentos son de "
		f"{plazos.periodo(fecha)}. Si la rechazó por la fecha, esos documentos quedan sin liquidar: consulta con tu contador cómo "
		"informarlos al mandante."
	)


def aviso_al_invalidar_liquidacion(nombre, fecha, *, hoy, atrasada):
	"""DTE-CLE-06: se invalida un comprobante de un mes que ya no se puede liquidar de nuevo. atrasada: la fecha_atrasada de hoy."""
	if se_puede_repetir(fecha, hoy=hoy, atrasada=atrasada):
		return None
	return (
		f"{CLE_06}: Los documentos de la liquidación {nombre} son de {plazos.periodo(fecha)} y ya no se puede emitir otro comprobante "
		"de ese mes. Al invalidarla quedan sin liquidar: consulta con tu contador cómo informarlos al mandante."
	)


def se_puede_repetir(fecha, *, hoy, atrasada):
	"""Si todavía se puede emitir otro comprobante para el mes de uno con esa fecha."""
	return periodo(fecha) in (periodo(hoy), atrasada and periodo(atrasada))


def aviso_al_invalidar(dte, *, hoy, atrasada):
	"""DTE-CLE-06: se invalida un documento ya liquidado cuando su mes terminó: solo lo puede informar un comprobante con la fecha
	de ese mes, si todavía se puede. Una factura no tiene ese problema: su evento lleva la fecha del día (campo 81, regla 3).
	dte: {codigo, tipo, fecha, activo_en}. atrasada: la fecha_atrasada de hoy."""
	cerrado = periodo(dte["fecha"]) != periodo(hoy) and dte["tipo"] in plazos.EN_DIAS_HABILES
	if not (dte["activo_en"] and cerrado):
		return None
	que_hacer = (
		"Infórmalo invalidado en una liquidación nueva con «Liquidar el mes anterior», que se ofrece hasta el décimo día hábil de "
		"este mes, o consulta con tu contador cómo informarlo al mandante."
		if se_puede_repetir(dte["fecha"], hoy=hoy, atrasada=atrasada)
		else "El MH no acepta un comprobante nuevo que lo informe invalidado. Consulta con tu contador cómo informarlo al mandante."
	)
	return (
		f"{CLE_06}: El documento {dte['codigo']} ya se informó al mandante en la liquidación {dte['activo_en']}, de "
		f"{plazos.periodo(dte['fecha'])}, y ese mes ya terminó. {que_hacer}"
	)
