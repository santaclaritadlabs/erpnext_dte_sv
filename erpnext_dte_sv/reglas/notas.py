"""Notas de crédito (NCE, tipo 05) y de débito (NDE, tipo 06), versión 4: cuándo se emiten, armado del JSON, y el valor de
la factura con sus notas (ESP-010). La nota ajusta un crédito fiscal: su cliente, su retención y su percepción salen de él.
Lo propio de la nota de débito está en reglas/nde.py."""

from decimal import Decimal

from erpnext_dte_sv.reglas import calculo, documento, estados, turismo
from erpnext_dte_sv.reglas.ccf import BIEN, TASA_PERCEPCION
from erpnext_dte_sv.reglas.configuracion import (
	DEBITO,
	EXPORTACION,
	FACTURA,
	NOTA_CREDITO,
	NOTA_DEBITO,
	NOTAS,
	RETORNO,
	VERSIONES,
)
from erpnext_dte_sv.reglas.documento import (
	CERO,
	DOS,
	OCHO,
	TASA_RETENCION,
	TRIBUTO_IVA,
	fecha_sv,
	miles,
	r,
)
from erpnext_dte_sv.reglas.plazos import mas_meses
from erpnext_dte_sv.reglas.relacionados import GENERACION_ELECTRONICA, Relacionado

MESES = 3  # RF-050 y RF-060: desde la fecha de emisión del crédito fiscal
# Valores fijos de la nota de crédito v4. La sección «Formato del MH» del Emisor DTE muestra este mismo diccionario (RNF-097).
FIJOS = {
	"version": (VERSIONES[NOTA_CREDITO], "Versión 4 del esquema fe-nc-v4.json."),
	"tipoDte": (NOTA_CREDITO, "Nota de crédito."),
	**{
		campo: documento.FIJOS[campo]
		for campo in (
			"tipoModelo",
			"tipoOperacion",
			"tipoContingencia",
			"motivoContin",
			"tipoMoneda",
			"codDomiciliado",
			"apendice",
			"noGravado",
			"totalNoGravado",
			"observaciones",
		)
	},
	"fusion": (None, "Sin fusión de empresas."),
	"tipoGeneracion": (GENERACION_ELECTRONICA, "Documento relacionado: un crédito fiscal electrónico."),
	"codTributo": (None, "Por ítem: solo lo lleva un ítem de tipo 4."),
	"tributos": (
		TRIBUTO_IVA,
		f"Por ítem gravado y en el resumen: el IVA va aparte del precio. El alojamiento agrega {turismo.TRIBUTO}, el {turismo.TASA} % de turismo.",
	),
	"totalIva": (0, "Por ítem y en el resumen: el MH pide el IVA solo en tributos."),
	"codigoRetencionMH": (None, "Resumen."),
}
EMISOR = (
	"nit",
	"nrc",
	"nombre",
	"codActividad",
	"descActividad",
	"nombreComercial",
	"direccion",
	"telefono",
	"correo",
)
RECEPTOR = ("tipoDocumento", "numDocumento", *EMISOR[1:])
RESUMEN = (
	"totalNoSuj",
	"totalExenta",
	"totalGravada",
	"subTotalVentas",
	"totalDescu",
	"tributos",
	"montoTotalOperacion",
	"ivaPerci",
	"totalIva",
	"ivaRete",
	"totalNoGravado",
	"totalPagar",
	"totalLetras",
	"condicionOperacion",
	"observaciones",
	"codigoRetencionMH",
)


# --- Armado ---

IVA = documento.TASA_IVA / 100
# Por columna de ventas: sus campos en las líneas, su total en el resumen y su descuento de la factura. La compra a un sujeto
# excluido se calcula como una venta exenta.
COLUMNAS = (
	(("ventaNoSuj",), ("totalNoSuj",), ("descuNoSuj",)),
	(
		("ventaExenta", "compra"),
		("totalExenta", "totalCompraExcluidos", "totalCompra"),
		("descuExenta", "descu"),
	),
	(("ventaGravada",), ("totalGravada",), ("descuGravada",)),
)
VENTAS, TOTALES, DESCUENTOS = ([campo for columna in COLUMNAS for campo in columna[n]] for n in range(3))


def _suma(filas, campos):
	return sum(fila.get(campo, CERO) for fila in filas for campo in campos)


def _quedan(resumen, previas):
	"""(ventas ya con sus descuentos, IVA aparte) del resumen de un DTE, menos los de sus ajustes previos."""
	ventas = _suma([resumen], TOTALES) - _suma([resumen], DESCUENTOS) - _suma(previas, TOTALES)
	return ventas, tributo([resumen], TRIBUTO_IVA) - tributo(previas, TRIBUTO_IVA)


def tributo(resumenes, codigo):
	"""Lo que suman en esos resúmenes las filas de un tributo."""
	return sum(
		t["valor"] for resumen in resumenes for t in resumen.get("tributos") or [] if t["codigo"] == codigo
	)


def _total_de_erpnext(d, parte):
	"""El total sin signo del documento de ERPNext, con IVA. parte: la que rebaja el descuento de la factura."""
	return calculo.suma_de_erpnext(d, con_iva=True) * (1 - parte)


def _parte_de_las_lineas(d):
	"""La parte del descuento que llevan las líneas. ERPNext la redondea en cada devolución, y varias juntas pasarían del
	original: vale la que rebajó el original si da el mismo total salvo esos redondeos. Si alguien cambió el descuento, vale el suyo."""
	parte = calculo.parte_del_descuento(d)
	if d.get("previas") is None:
		return parte
	del_original = _parte_del_original(d["original"])
	cerca = abs(_total_de_erpnext(d, del_original) - _total_de_erpnext(d, parte)) <= 2 * DOS
	return del_original if cerca else parte


def lineas_sin_signo(d):
	"""Las líneas del documento de ERPNext sin signo, con el precio de la línea y su parte del descuento de la factura: la nota no
	tiene descuentos globales."""
	parte = _parte_de_las_lineas(d)
	return [
		{
			**l,
			"cantidad": _cantidad(l),
			"precio": abs(l["importe"]) / _cantidad(l),
			"importe": abs(l["importe"]) * (1 - parte),
			"descuento": abs(l["importe"]) * parte,
		}
		for l in d["lineas"]
	]


def _cantidad(l):
	"""La cantidad sin signo. ERPNext admite cantidad 0 para ajustar solo el precio, y la cobra como una unidad."""
	return abs(l["cantidad"]) or Decimal(1)


def ajustar_totales(cuerpo, resumen, d):
	"""Pone en el resumen los totales que, sumados a los de las previas, dan el redondeo de lo ajustado hasta ahora. Si cada
	ajuste redondeara por su cuenta, varios parciales pasarían del original. Las líneas no cambian. d: lo que pide calcular, con
	original y previas, los JSON de los demás ajustes vigentes; sin previas no hay tope y no hace nada."""
	if d.get("previas") is None:
		return
	_ajustar_turismo(cuerpo, resumen, d)
	_ajustar_ventas(cuerpo, resumen, d)
	resumen["subTotalVentas"] = _ventas(resumen)
	resumen["montoTotalOperacion"] = resumen["subTotalVentas"] + sum(
		t["valor"] for t in resumen["tributos"] or []
	)


def _fila(resumen, codigo):
	return next((t for t in resumen["tributos"] or [] if t["codigo"] == codigo), None)


def _ajustar_turismo(cuerpo, resumen, d):
	"""El turismo con el método del IVA: el que le toca a lo devuelto hasta ahora menos el ya ajustado, a no más de un centavo del 5 %
	de sus líneas. Cede un centavo si con él las ventas no podrían cuadrar con lo que devolvió ERPNext."""
	fila, original = _fila(resumen, turismo.TRIBUTO), d["original"]
	if not fila:
		return
	previos = tributo([p["resumen"] for p in d["previas"]], turismo.TRIBUTO)
	llevo = tributo([original["resumen"]], turismo.TRIBUTO)
	exacto = turismo.base(cuerpo) * turismo.TASA / 100
	if exacto - (llevo - previos) > DOS:
		return  # No es por redondeo: el tope lo detiene.
	alojado = turismo.base(original["cuerpoDocumento"]) * (1 - _parte_del_original(original))
	devuelto = turismo.base([c for p in d["previas"] for c in p["cuerpoDocumento"]] + cuerpo)
	meta = r(llevo * devuelto / alojado) - previos if alojado else CERO
	iva = _suma(cuerpo, ["ventaGravada"]) * IVA if _fila(resumen, TRIBUTO_IVA) else CERO
	menos, mas = calculo.holgura(_suma(cuerpo, VENTAS) + iva)
	for desde, hasta in ((d["total"] - DOS - mas, d["total"] + DOS - menos), calculo.holgura(exacto)):
		meta = calculo.entre(desde, meta, hasta)
	fila["valor"] = max(min(meta, llevo - previos), CERO)


def _ajustar_ventas(cuerpo, resumen, d):
	iva_aparte = _fila(resumen, TRIBUTO_IVA)
	resumenes = [p["resumen"] for p in d["previas"]]
	original, todas = d["original"], [c for p in d["previas"] for c in p["cuerpoDocumento"]] + cuerpo
	meta, meta_iva = _metas(original, todas, resumenes)
	quedan, queda_iva = _quedan(original["resumen"], resumenes)
	exacto = _total_de_erpnext(d, calculo.parte_del_descuento(d))
	if exacto - quedan - queda_iva > 3 * DOS:
		return  # No es por redondeo: error_tope lo detiene y muestra los montos sin ajustar.
	total = r(meta + meta_iva)
	# Cerca de lo que cobró ERPNext, sin alejarse de las líneas: con el IVA incluido y un descuento sobre el neto suma centavos de más.
	for desde, hasta in (
		calculo.holgura(d["total"] - tributo([resumen], turismo.TRIBUTO)),
		calculo.holgura(r(exacto)),
	):
		total = calculo.entre(desde, total, hasta)
	total = min(total, quedan + queda_iva)
	desde, hasta = calculo.holgura(_suma(cuerpo, ["ventaGravada"]) * IVA) if iva_aparte else (CERO, CERO)
	hasta = min(hasta, queda_iva)
	iva = calculo.entre(desde, r(meta_iva + (total - meta - meta_iva) / 2), hasta)
	_repartir(min(total - iva, quedan), cuerpo, resumen)
	if iva_aparte:
		# Si el IVA no cuadra con el total gravado del resumen, ese centavo pasa de las ventas al IVA, o al revés, sin cambiar
		# el total.
		iva = _iva_que_cuadra(resumen, total, queda_iva)
		_repartir(min(total - iva, quedan), cuerpo, resumen)
		iva_aparte["valor"] = _iva_que_cuadra(resumen, total, queda_iva)


def _iva_que_cuadra(resumen, total, queda_iva):
	"""Lo que falta para el total, a no más de un centavo del 13 % del total gravado del resumen: así lo compara el MH."""
	desde, hasta = calculo.holgura(resumen["totalGravada"] * IVA)
	return calculo.entre(desde, total - _ventas(resumen), min(hasta, queda_iva))


def _metas(original, todas, resumenes):
	"""(ventas, IVA) sin redondear que le tocan a este ajuste: la parte de los totales del original que corresponde a todas las
	líneas ajustadas hasta ahora, menos lo que ya llevan los ajustes previos."""
	(ventas, iva), (ajustadas, iva_ajustado) = _quedan(original["resumen"], []), _quedan({}, resumenes)
	dejo = 1 - _parte_del_original(original)

	def parte(campos):
		vendido = _suma(original["cuerpoDocumento"], campos) * dejo
		return _suma(todas, campos) / vendido if vendido else CERO

	return ventas * parte(VENTAS) + ajustadas, iva * parte(["ventaGravada"]) + iva_ajustado


def _parte_del_original(original):
	"""Qué parte de las líneas del original rebajó su descuento de la factura, con el redondeo de sus totales."""
	if not _suma([original["resumen"]], DESCUENTOS):
		return CERO
	return 1 - _quedan(original["resumen"], [])[0] / _suma(original["cuerpoDocumento"], VENTAS)


def _ventas(resumen):
	return sum(resumen[totales[0]] for _, totales, _ in COLUMNAS)


def _repartir(ventas, cuerpo, resumen):
	"""Lleva las ventas del resumen a esa suma, con cada columna a no más de un centavo de sus líneas."""
	for campos, (total, *_), _ in COLUMNAS:
		exacto = _suma(cuerpo, campos)
		if exacto:
			desde, hasta = calculo.holgura(exacto)
			resumen[total] = calculo.entre(desde, resumen[total] + ventas - _ventas(resumen), hasta)


def calcular(d):
	"""Cuerpo y resumen de la nota. d: lo que pide calculo.calcular, con los signos de ERPNext; agente_retencion y
	percibe: si el crédito fiscal llevó retención o percepción; y original y previas: ver ajustar_totales. Si las llevó, la nota
	aplica el 1 % sin mínimo de USD 100 (art. 162, inciso 11, y art. 163, inciso 8, del Código Tributario)."""
	ventas = {
		"lineas": lineas_sin_signo(d),
		"iva_incluido": d["iva_incluido"],
		"cargos": d.get("cargos"),
		"total": d["total"],
	}
	cuerpo, resumen = calculo.calcular(ventas, con_iva=False)
	ajustar_totales(cuerpo, resumen, d)
	for c in cuerpo:
		del c["psv"]
		percibe = d.get("percibe") and c["tipoItem"] == BIEN
		c["ivaPerci"] = r(c["ventaGravada"] * TASA_PERCEPCION, OCHO) if percibe else CERO
		c["ivaRete"] = r(c["ventaGravada"] * TASA_RETENCION, OCHO) if d.get("agente_retencion") else CERO
		c["totalIva"] = FIJOS["totalIva"][0]
	for campo in ("ivaPerci", "ivaRete"):
		resumen[campo] = r(sum(c[campo] for c in cuerpo))
	resumen |= {campo: FIJOS[campo][0] for campo in ("totalIva", "codigoRetencionMH")}
	return cuerpo, resumen


def armar(d, fijos=FIJOS):
	"""El JSON de la nota. d: lo que piden calcular y documento.armar, más original: el JSON del crédito fiscal. fijos: los
	valores fijos del tipo de nota."""
	condicion = str(d["original"]["resumen"]["condicionOperacion"])
	return armar_con({**d, "condicion": condicion}, fijos, *calcular(d))


def armar_con(d, fijos, cuerpo, resumen):
	"""El JSON de una nota con su cuerpo y su resumen ya calculados. d: lo que pide armar, y condicion."""
	original = d["original"]["identificacion"]
	ajustado = Relacionado(original["tipoDte"], original["codigoGeneracion"], original["fecEmi"])
	receptor = documento.receptor_con_documento(d["original"]["receptor"])
	nota = documento.armar(
		{
			**d,
			"emisor": {campo: d["emisor"][campo] for campo in EMISOR},
			"receptor": {campo: receptor[campo] for campo in RECEPTOR},
			"relacionados": [ajustado] * sum(not c["noGravado"] for c in cuerpo),
			"tercero": d["original"].get("ventaTercero"),
		},
		fijos,
		cuerpo,
		resumen,
	)
	for c in cuerpo:
		c["numeroDocumento"] = ajustado.codigo  # también los cargos sin impuesto
	nota["identificacion"] |= {"fusion": FIJOS["fusion"][0]}
	nota["resumen"] = {campo: resumen[campo] for campo in RESUMEN}
	del nota["otrosDocumentos"]
	return nota


# --- Cuándo se emite una nota (mensajes DTE-NOTA) ---


def _nota_02(texto):
	return f"DTE-NOTA-02: {texto}"


SIN_NOTA_DE_DEBITO = {FACTURA: "factura", EXPORTACION: "factura de exportación"}


def error_sin_nota_de_debito(condicion, factura, tipo):
	"""DTE-NOTA-01: el MH solo relaciona una nota de débito con un crédito fiscal (RF-024). tipo: el del DTE de la factura."""
	if condicion != DEBITO or tipo not in SIN_NOTA_DE_DEBITO:
		return None
	return (
		f"DTE-NOTA-01: La factura {factura} tiene un DTE de tipo {SIN_NOTA_DE_DEBITO[tipo]}, que no admite notas de débito. Si se cobró de menos, "
		"invalida esa factura con el motivo 3 y emite otra con el valor correcto."
	)


def error_original(o):
	"""DTE-NOTA-02. o: condicion (la del documento que ajusta), factura (la de «Return Against»), tipo y estado (los de su
	DTE, None si no tiene), mismo_cliente (y empresa) y mismo_ambiente."""
	factura, que = o["factura"], o["condicion"]
	if not factura:
		boton = "«Nota de débito»" if que == DEBITO else "«Nota de crédito» o «Retorno»"
		return _nota_02(
			f"Esta {que} no dice a qué factura corresponde. Créala desde la factura original, con el botón {boton}."
		)
	if o["estado"] in (None, estados.DESCARTADO):
		return _nota_02(
			f"La factura {factura} no tiene un DTE emitido por el conector, y una {que} solo ajusta uno. Documenta el "
			"ajuste desde el Sitio de Emisores del MH o consulta con tu contador."
		)
	if o["tipo"] in NOTAS:
		return _nota_02(
			f"La factura {factura} es una nota, y una nota solo ajusta un crédito fiscal. Haz el ajuste desde el crédito "
			"fiscal, o invalida esa nota."
		)
	if o["tipo"] == RETORNO:
		return _nota_02(
			f"La factura {factura} es un retorno, que no se ajusta. Si está mal, invalida ese retorno."
		)
	if not o["mismo_cliente"]:
		return _nota_02(
			f"La factura {factura} es de otro cliente o de otra empresa. Usa el cliente y la empresa de la factura original."
		)
	if not o["mismo_ambiente"]:
		return _nota_02(
			f"El DTE de la factura {factura} es de otro ambiente del MH: una nota se emite en el mismo ambiente."
		)
	return {
		estados.RECHAZADO: _nota_02(
			f"El MH rechazó el crédito fiscal de la factura {factura}. Corrige primero el crédito fiscal."
		),
		estados.INVALIDADO: _nota_02(
			f"El crédito fiscal de la factura {factura} está invalidado: ya no se ajusta con una nota."
		),
	}.get(o["estado"])


def limite(emision):
	"""El último día para emitir una nota sobre un crédito fiscal de esa fecha."""
	return mas_meses(emision, MESES)


def error_plazo(factura, emision, fecha, hasta):
	if fecha <= hasta:
		return None
	return (
		f"DTE-NOTA-03: El crédito fiscal de la factura {factura} es del {fecha_sv(emision)}, y una nota se emite como máximo "
		f"tres meses después: el plazo venció el {fecha_sv(hasta)}. Consulta con tu contador cómo documentar este "
		"ajuste."
	)


def montos(resumen):
	"""(ventas sin IVA ya con sus descuentos, IVA, turismo) del resumen de un crédito fiscal o de una nota."""
	return (
		Decimal(resumen.get("subTotal", resumen["subTotalVentas"])),
		tributo([resumen], TRIBUTO_IVA),
		tributo([resumen], turismo.TRIBUTO),
	)


def tiene_efecto(estado):
	"""Una nota cuenta desde que se valida, salvo que el MH la rechace, se descarte o se invalide."""
	return estado not in (estados.RECHAZADO, estados.DESCARTADO, estados.INVALIDADO)


def por_acreditar(credito_fiscal, notas):
	"""(ventas, IVA, turismo) que las notas de crédito vigentes dejan sin acreditar. credito_fiscal: su resumen; notas: [(tipo,
	estado, resumen)]."""
	return lo_que_queda(credito_fiscal, [n for n in notas if n[0] == NOTA_CREDITO], montos)


def lo_que_queda(original, ajustes, montos_):
	"""Los montos del DTE original menos los de sus ajustes con efecto. ajustes: [(tipo, estado, resumen)]; montos_: la función
	que da los montos de un resumen."""
	restan = [montos_(resumen) for _, estado, resumen in ajustes if tiene_efecto(estado)]
	return tuple(total - sum(ajuste[n] for ajuste in restan) for n, total in enumerate(montos_(original)))


def error_tope(factura, nota, quedan):
	"""DTE-NOTA-04: todas las notas de crédito juntas no pasan de lo que documentó el crédito fiscal (RF-052). nota: su
	resumen; quedan: por_acreditar sin contar esta nota."""
	acredita = montos(nota)
	if all(monto <= quedan[i] for i, monto in enumerate(acredita)):
		return None
	con_turismo = bool(acredita[2])
	return (
		f"DTE-NOTA-04: Esta nota acredita {_en_palabras(acredita, con_turismo=con_turismo)}, y al crédito fiscal de la "
		f"factura {factura} le quedan por acreditar {_en_palabras(quedan, con_turismo=con_turismo)}. Reduce "
		"las cantidades o los precios de la nota."
	)


def _en_palabras(montos_, *, con_turismo):
	ventas, iva, de_turismo = (f"USD {miles(monto)}" for monto in montos_)
	if con_turismo:
		return f"{ventas} de ventas, {iva} de IVA y {de_turismo} de turismo"
	return f"{ventas} de ventas y {iva} de IVA"


def se_ofrecen(c):
	"""Los tipos de nota o el retorno con botón en la factura. c: estado (del DTE), habilitadas (los ajustes que el emisor
	emite sobre esa factura), puede_crear, en_invalidacion, limite, hoy y quedan (por_acreditar). Una nota de débito no tiene tope."""
	if (
		c["estado"] != estados.PROCESADO
		or not c["puede_crear"]
		or c["en_invalidacion"]
		or c["hoy"] > c["limite"]
	):
		return []
	return [t for t in c["habilitadas"] if t == NOTA_DEBITO or c["quedan"][0] > 0]


# --- La nota espera el sello de su original (NCT 9.2: primero el documento afectado) ---

ESPERA_ORIGINAL = "Esperando el sello del documento original"
NO_HABRA_SELLO = "El documento original no tendrá sello"
ORIGINAL_RECHAZADO = "DTE-NOTA-05"


def espera(estado_del_original):
	"""ESPERA_ORIGINAL mientras el original puede recibir su sello, NO_HABRA_SELLO si ya no, y None si lo tiene."""
	if estado_del_original == estados.PROCESADO:
		return None
	en_camino = (estados.PENDIENTE, estados.TRANSMITIENDO, estados.CONTINGENCIA)
	return ESPERA_ORIGINAL if estado_del_original in en_camino else NO_HABRA_SELLO


def msg_original_rechazado(nota, factura, estado):
	"""DTE-NOTA-05. estado: el del crédito fiscal."""
	que_hacer = (
		"Cancela la nota, corrige el crédito fiscal y crea la nota de nuevo desde él."
		if estado == estados.RECHAZADO
		else "Cancela la nota: ese crédito fiscal ya no se ajusta."
	)
	return (
		f"{ORIGINAL_RECHAZADO}: La nota {nota} esperaba el sello del crédito fiscal de la factura {factura}, y ese crédito "
		f"fiscal quedó {estado}. {que_hacer}"
	)


# --- El valor de la factura con sus notas ---

# Lo que el crédito fiscal muestra de sus notas: el título de la sección, el texto sin filas y dos de sus columnas.
SECCION = {
	"titulo": "Notas sobre este crédito fiscal",
	"vacia": "Este crédito fiscal no tiene notas.",
	"referencia": "Número de control",
	"documento": "Nota",
}

SIGNO = {NOTA_CREDITO: -1, NOTA_DEBITO: 1, RETORNO: -1}


def valor_ajustado(total, notas):
	"""«Valor ajustado (MH)»: el monto total de la operación de la factura, menos sus notas de crédito o sus
	retornos y más sus notas de débito, solo las que tienen efecto.
	notas: [(tipo, estado, monto total de la operación)]."""
	return total + sum(SIGNO[tipo] * monto for tipo, estado, monto in notas if tiene_efecto(estado))
