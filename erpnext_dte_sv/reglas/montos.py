"""Los montos de un DTE que se copian al registro al firmarlo, y cómo suman en el «Resumen del período» (ESP-017). Salen del JSON
que se firma, siempre en positivo: el signo lo da el grupo."""

from erpnext_dte_sv.reglas import documento, turismo
from erpnext_dte_sv.reglas.configuracion import (
	CREDITO_FISCAL,
	DONACION,
	EXPORTACION,
	FACTURA,
	LIQUIDACION,
	NOTA_CREDITO,
	NOTA_DEBITO,
	REMISION,
	RETENCION,
	RETORNO,
	SUJETO_EXCLUIDO,
	plural,
)
from erpnext_dte_sv.reglas.documento import CERO, TRIBUTO_IVA

# Los campos del registro DTE. Los cinco primeros son el valor sin IVA.
VALORES = ("monto_gravado", "monto_exento", "monto_no_sujeto", "monto_exportacion", "monto_otro")
# Se muestran solo si hay. Ni el turismo ni los cargos son valor de la venta ni IVA.
APARTE = (
	"monto_turismo",
	"monto_cargos",
	"monto_iva_percibido",
	"monto_iva_retenido",
	"monto_renta_retenida",
)
CAMPOS = (*VALORES, "monto_iva", *APARTE)

CONTRIBUYENTES, CONSUMIDOR = "Ventas a contribuyentes", "Ventas a consumidor final"
EXPORTACIONES, EXCLUIDOS = "Exportaciones", "Compras a sujetos excluidos"
RETENCIONES, OTROS = "Retenciones hechas a proveedores", "Otros documentos"
TERCEROS, CONSIGNACION = "Ventas por cuenta de terceros", "Ventas en consignación liquidadas"
VENTAS_PROPIAS = (CONTRIBUYENTES, CONSUMIDOR, EXPORTACIONES)
GRUPOS = (*VENTAS_PROPIAS, EXCLUIDOS, RETENCIONES, TERCEROS, CONSIGNACION, OTROS)
# Lo que documentan no es una venta ni una compra que se cobre: solo se dice su valor, sin total.
SOLO_VALOR = (RETENCIONES, OTROS)
SIN_SUMA = (
	OTROS,
	TERCEROS,
)  # suman cosas distintas: los de terceros son las ventas y el comprobante que las liquida
GRUPO_DE = {
	FACTURA: CONSUMIDOR,
	CREDITO_FISCAL: CONTRIBUYENTES,
	NOTA_DEBITO: CONTRIBUYENTES,
	NOTA_CREDITO: CONTRIBUYENTES,
	EXPORTACION: EXPORTACIONES,
	SUJETO_EXCLUIDO: EXCLUIDOS,
	RETENCION: RETENCIONES,
	LIQUIDACION: TERCEROS,
	REMISION: OTROS,
	DONACION: OTROS,
	RETORNO: CONSUMIDOR,
}
# Los que ajustan documentos de varios grupos: el monto que solo tienen los de cada uno.
SEGUN_SU_MONTO = {
	NOTA_CREDITO: (("monto_otro", RETENCIONES),),
	RETORNO: (("monto_exportacion", EXPORTACIONES), ("monto_otro", EXCLUIDOS)),
}
RESTAN = (NOTA_CREDITO, RETORNO)
CLE_RECIBIDO, SIN_CLE = "Comprobantes de liquidación recibidos", "Facturas liquidadas, falta su CLE"
INVALIDADOS = "Invalidados"
DESPUES_DEL_CIERRE, SIN_SELLO = "Sellados después del cierre", "Sin sello todavía"


# --- Los montos de un JSON ---


def es_de_exportacion(json):
	"""La exportación o su retorno, el único que relaciona una."""
	relacionados = json.get("documentoRelacionado") or [{}]
	return EXPORTACION in (documento.tipo(json), relacionados[0].get("tipoDocumento"))


def vendido(resumen, clase):
	"""La venta de esa clase (NoSuj, Exenta o Gravada) sin sus descuentos y sin el IVA que la factura y su retorno llevan dentro."""
	valor = resumen[f"total{clase}"] - resumen.get(f"descu{clase}", CERO)
	return valor - (resumen.get("totalIva") or CERO) if clase == "Gravada" else valor


def tributo(resumen, codigo):
	"""El valor de ese tributo, de los que el resumen lista aparte."""
	return sum(t["valor"] for t in resumen.get("tributos") or [] if t["codigo"] == codigo)


def iva(resumen):
	"""La factura y su retorno lo llevan dentro de la venta; el crédito fiscal y sus notas, aparte."""
	return (resumen.get("totalIva") or CERO) + tributo(resumen, TRIBUTO_IVA)


def del_documento(json):
	"""{campo: monto} de un DTE. json: el que se firma, con los números como Decimal."""
	resumen, tipo = json["resumen"], documento.tipo(json)
	montos = dict.fromkeys(CAMPOS, CERO)
	if tipo == RETENCION:
		propios = {
			"monto_otro": resumen["totalSujetoRetencion"],
			"monto_iva_retenido": resumen["totalIvaRetenido"],
		}
	elif documento.ajusta_retencion(json):
		propios = {"monto_otro": resumen["totalGravada"], "monto_iva_retenido": resumen["ivaRete"]}
	elif tipo == LIQUIDACION:
		propios = {
			"monto_otro": resumen["subTotalVentas"],
			"monto_iva": sum(c["ivaItem"] for c in json["cuerpoDocumento"]),
			"monto_turismo": tributo(resumen, turismo.TRIBUTO),
			"monto_iva_percibido": resumen["ivaPerci"],
		}
	elif tipo == DONACION:
		propios = {"monto_otro": resumen["valorTotal"]}
	elif tipo == REMISION:
		propios = {"monto_otro": resumen["montoTotalOperacion"]}
	elif tipo == SUJETO_EXCLUIDO:
		propios = {"monto_otro": resumen["subTotal"], "monto_renta_retenida": resumen["reteRenta"]}
	elif es_de_exportacion(json):
		# Con su seguro y su flete, también en su retorno (Normativa, Evento de Retorno, campo 98).
		propios = {"monto_exportacion": resumen["montoTotalOperacion"]}
	else:
		propios = _de_una_venta(resumen)
	return montos | propios


def _de_una_venta(resumen):
	"""Una factura, un crédito fiscal, sus notas o un retorno. Solo el retorno de una compra a un sujeto excluido lleva compra y
	renta."""
	return {
		"monto_gravado": vendido(resumen, "Gravada"),
		"monto_exento": vendido(resumen, "Exenta"),
		"monto_no_sujeto": vendido(resumen, "NoSuj"),
		"monto_otro": resumen.get("totalCompraExcluidos") or CERO,
		"monto_iva": iva(resumen),
		"monto_turismo": tributo(resumen, turismo.TRIBUTO),
		"monto_cargos": resumen.get("totalNoGravado") or CERO,
		"monto_iva_percibido": resumen.get("ivaPerci") or CERO,
		"monto_iva_retenido": resumen.get("ivaRete") or CERO,
		"monto_renta_retenida": resumen.get("reteRenta") or CERO,
	}


# --- El «Resumen del período» ---


def grupo(tipo, montos, *, con_mandante):
	"""En qué parte del resumen va un DTE sellado."""
	propio = next((g for campo, g in SEGUN_SU_MONTO.get(tipo, ()) if montos[campo]), GRUPO_DE[tipo])
	return TERCEROS if con_mandante and propio in VENTAS_PROPIAS else propio


def signo(tipo, *, invalidado=False):
	"""Una invalidación deshace lo que hizo su DTE: la de una nota de crédito suma."""
	return (-1 if tipo in RESTAN else 1) * (-1 if invalidado else 1)


def filtros(tipo, grupo):
	"""Con qué se encuentran en la lista los DTE de ese tipo que van en ese grupo."""
	de_su_monto = {
		campo: [">" if g == grupo else "=", 0]
		for campo, g in SEGUN_SU_MONTO.get(tipo, ())
		if grupo != TERCEROS
	}
	if grupo in VENTAS_PROPIAS or (grupo == TERCEROS and tipo != LIQUIDACION):
		de_su_monto["mandante"] = ["is", "set" if grupo == TERCEROS else "not set"]
	return {"tipo_dte": tipo, **de_su_monto}


def _fila(texto, cantidad, montos, grupo, **resto):
	valor = _valor(montos)
	return {
		"documento": texto,
		"cantidad": cantidad,
		"valor": valor,
		**{campo: montos[campo] or None for campo in CAMPOS},
		"total": None if grupo in SOLO_VALOR else valor + montos["monto_iva"],
		**resto,
	}


def _valor(montos):
	return sum(montos[campo] for campo in VALORES)


def resumen(movimientos, sin_sello):
	"""(filas, cifras) de «Montos con sello». movimientos: [{tipo, con_mandante, cuantos, tarde (si se selló después de terminar el
	período) y los montos}]; los de una invalidación llevan además nombre, el de su evento, y de, la fecha de su DTE si es de
	otro período. Los de la venta que liquidó un consignatario van sin tipo, con
	linea: CLE_RECIBIDO o SIN_CLE. sin_sello: cuántos DTE no lo tienen."""
	lineas, tarde, totales = {}, {}, {}
	for m in movimientos:
		tipo, invalidado = m["tipo"], "nombre" in m
		g = grupo(tipo, m, con_mandante=m["con_mandante"]) if tipo else CONSIGNACION
		veces = signo(tipo, invalidado=invalidado)
		clave = (invalidado, bool(m.get("de"))) if invalidado else (False, tipo or m["linea"])
		linea = lineas.setdefault(g, {}).setdefault(clave, _vacia())
		for suma in (
			linea,
			totales.setdefault(g, _vacia()),
			*([tarde.setdefault(g, _vacia())] if m["tarde"] else []),
		):
			suma["cuantos"] += m["cuantos"]
			for campo in CAMPOS:
				suma[campo] += veces * m[campo]
		if invalidado:
			linea["nombres"].append(m["nombre"])
			linea["fechas"].append(m.get("de"))
	filas = [f for g in GRUPOS if g in lineas for f in _del_grupo(g, lineas[g], totales[g])]
	if tarde:
		cuantos = sum(t["cuantos"] for t in tarde.values())
		filas.append({"documento": DESPUES_DEL_CIERRE, "nivel": 0, "cantidad": cuantos})
		filas += [_fila(g, tarde[g]["cuantos"], tarde[g], g, nivel=1) for g in GRUPOS if g in tarde]
	if sin_sello:
		filas.append({"documento": SIN_SELLO, "nivel": 0, "cantidad": sin_sello})
	return filas, _cifras(totales)


def _vacia():
	return {"cuantos": 0, "nombres": [], "fechas": [], **dict.fromkeys(CAMPOS, CERO)}


def _del_grupo(g, lineas, total):
	filas = [{"documento": g, "nivel": 0}]
	# Primero lo que se generó, en el orden de los tipos; después lo que se invalidó.
	for (invalidado, tipo), linea in sorted(lineas.items()):
		if invalidado:
			texto, cuales = _invalidados(linea), {"name": ["in", linea["nombres"]]}
		elif g == CONSIGNACION:
			texto, cuales = tipo, None
		else:
			texto, cuales = plural(tipo).capitalize(), filtros(tipo, g)
		filas.append(_fila(texto, linea["cuantos"], linea, g, nivel=1, filtros=cuales))
	if len(lineas) > 1 and g not in SIN_SUMA:
		# Un monto que sus líneas anulan entre sí se ve como 0.00, no vacío.
		con_monto = {campo: total[campo] for campo in CAMPOS if any(l[campo] for l in lineas.values())}
		filas.append(_fila("Total", None, total, g, nivel=0, **con_monto))
	return filas


def _invalidados(linea):
	if not linea["fechas"][0]:
		return INVALIDADOS
	if len(linea["fechas"]) == 1:
		return f"Invalidado, generado el {documento.fecha_sv(linea['fechas'][0])}"
	return "Invalidados, generados en otro período"


def _cifras(totales):
	de = {g: totales.get(g) or _vacia() for g in VENTAS_PROPIAS}
	con_iva = {g: _valor(t) + t["monto_iva"] for g, t in de.items()}
	de_turismo = de[CONTRIBUYENTES]["monto_turismo"] + de[CONSUMIDOR]["monto_turismo"]
	return (
		("Contribuyentes, con IVA", con_iva[CONTRIBUYENTES]),
		("Consumidor final, con IVA", con_iva[CONSUMIDOR]),
		("IVA de las dos", de[CONTRIBUYENTES]["monto_iva"] + de[CONSUMIDOR]["monto_iva"]),
		(EXPORTACIONES, con_iva[EXPORTACIONES]),
		*([("Turismo", de_turismo)] if de_turismo else []),
	)


def cantidades(cuentas):
	"""La tabla «Cantidades»: una fila por tipo de DTE y por clase de evento, que va al final. cuentas: [(clase, tipo o None, estado, cuántos)],
	sin repetir."""
	filas = {}
	for clase, tipo, estado, cuantos in cuentas:
		fila = filas.setdefault(
			(str(tipo), clase),
			{
				"documento": f"{tipo} · {plural(tipo).capitalize()}" if tipo and tipo != RETORNO else clase,
				"filtros": {"clase": clase, **({"tipo_dte": tipo} if tipo else {})},
				"total": 0,
			},
		)
		fila[estado] = cuantos
		fila["total"] += cuantos
	return [filas[clave] for clave in sorted(filas)]
