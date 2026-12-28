"""Validación local del JSON de un DTE antes de firmar (RF-001): esquema del MH y reglas del Anexo IV.

El esquema del MH es solo referencial (MT 6.1); por eso las reglas del Anexo IV se revisan aparte.
"""

import json
import re
from decimal import Decimal
from functools import cache
from pathlib import Path

import jsonschema

from erpnext_dte_sv.reglas import cde, cle, montos, turismo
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
)
from erpnext_dte_sv.reglas.cre import TASAS
from erpnext_dte_sv.reglas.documento import (
	CERO,
	CONTADO,
	CREDITO,
	DOS,
	OTRO,
	TASA_IVA,
	TRIBUTO_IVA,
	ajusta_retencion,
)
from erpnext_dte_sv.reglas.documento import r as redondear
from erpnext_dte_sv.reglas.documento import tipo as tipo_de
from erpnext_dte_sv.reglas.fe import UMBRAL_IDENTIFICACION, identificado
from erpnext_dte_sv.reglas.fex import BIENES, TRIBUTO_EXPORTACION, tipo_de_regimen
from erpnext_dte_sv.reglas.retorno import CARGOS

CARPETA = Path(__file__).parent.parent / "esquemas"
# El esquema del MH de cada tipo de DTE.
ESQUEMAS = {
	FACTURA: "fe-f-v2.json",
	CREDITO_FISCAL: "fe-ccf-v4.json",
	REMISION: "fe-nr-v4.json",
	NOTA_CREDITO: "fe-nc-v4.json",
	NOTA_DEBITO: "fe-nd-v4.json",
	RETENCION: "fe-cr-v2.json",
	LIQUIDACION: "fe-cl-v2.json",
	EXPORTACION: "fe-fex-v3.json",
	SUJETO_EXCLUIDO: "fe-fse-v2.json",
	DONACION: "fe-cd-v2.json",
	RETORNO: "fe-eret-v1.json",
}
# El nombre de cada campo en los mensajes. La factura tiene casi todos; cada archivo siguiente, solo los propios de su tipo.
ETIQUETAS = {
	ruta: nombre
	for archivo in (
		"rutas-fe-v2.json",
		"rutas-ccf-v4.json",
		"rutas-nr-v4.json",
		"rutas-nc-v4.json",
		"rutas-fex-v3.json",
		"rutas-cd-v2.json",
		"rutas-eret-v1.json",
		"rutas-fse-v2.json",
		"rutas-cr-v2.json",
		"rutas-cl-v2.json",
	)
	for ruta, nombre in json.loads((CARPETA / archivo).read_text(encoding="utf-8")).items()
}
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@cache
def _validador(archivo):
	esquema = json.loads((CARPETA / archivo).read_text(encoding="utf-8"), parse_float=Decimal)
	return jsonschema.Draft7Validator(esquema, format_checker=jsonschema.Draft7Validator.FORMAT_CHECKER)


def contra_esquema(archivo, documento):
	"""[(ruta, problema)] del documento contra un esquema del MH de la carpeta esquemas/."""
	return [
		(".".join(map(str, e.absolute_path)), e.message)
		for e in sorted(
			_validador(archivo).iter_errors(documento), key=lambda e: list(map(str, e.absolute_path))
		)
	]


def ruta_generica(ruta):
	"""cuerpoDocumento.3.cantidad → cuerpoDocumento.cantidad, para buscar la etiqueta."""
	return re.sub(r"\.\d+", "", ruta)


def etiqueta(ruta):
	generica = ruta_generica(ruta)
	while generica and generica not in ETIQUETAS:
		generica = generica.rpartition(".")[0]
	nombre = ETIQUETAS.get(generica)
	linea = re.search(r"cuerpoDocumento\.(\d+)", ruta)
	if linea and nombre:
		nombre = f"{nombre} {int(linea.group(1)) + 1}"
	return nombre


def esquema(documento):
	"""[(ruta, problema)] contra el esquema del MH de su tipo de DTE."""
	return contra_esquema(ESQUEMAS[tipo_de(documento)], documento)


def _cerca(a, b):
	return abs(Decimal(a) - Decimal(b)) <= DOS


def _textos(nodo, ruta=""):
	if isinstance(nodo, dict):
		for k, v in nodo.items():
			yield from _textos(v, f"{ruta}.{k}" if ruta else k)
	elif isinstance(nodo, list):
		for i, v in enumerate(nodo):
			yield from _textos(v, f"{ruta}.{i}")
	elif isinstance(nodo, str):
		yield ruta, nodo


def _revisar_textos(documento, catalogos):
	return [
		(ruta, "tiene espacios al inicio o al final, o caracteres de control")
		for ruta, valor in _textos(documento)
		if valor != valor.strip() or CONTROL.search(valor)
	]


def _revisar_emisor_y_receptor(documento, catalogos):
	p = []
	for parte in ("emisor", "receptor"):
		d = documento.get(parte) or {}
		if d.get("codActividad") and d["codActividad"] not in catalogos["actividades"]:
			p.append(
				(
					f"{parte}.codActividad",
					f"el código {d['codActividad']} no está en el catálogo de actividades",
				)
			)
		dir_ = d.get("direccion")
		if dir_ and (dir_["departamento"], dir_["municipio"], dir_["distrito"]) not in catalogos["distritos"]:
			p.append(
				(
					f"{parte}.direccion.distrito",
					"el distrito no pertenece al municipio o el municipio no pertenece al departamento",
				)
			)
	rec = documento.get("receptor") or {}
	if rec.get("tipoDocumento") and rec["tipoDocumento"] not in catalogos["documentos"]:
		p.append(("receptor.tipoDocumento", f"el código {rec['tipoDocumento']} no está en el catálogo"))
	return p


def _revisar_unidades(documento, catalogos):
	return [
		(f"cuerpoDocumento.{i}.uniMedida", f"el código {c['uniMedida']} no está en el catálogo de unidades")
		for i, c in enumerate(documento["cuerpoDocumento"])
		if c["uniMedida"] not in catalogos["unidades"]
	]


def _revisar_lineas(documento, catalogos):
	p = _revisar_unidades(documento, catalogos)
	for i, c in enumerate(documento["cuerpoDocumento"]):
		base = f"cuerpoDocumento.{i}"
		venta = sum(c.get(campo, CERO) for campo in ("ventaNoSuj", "ventaExenta", "ventaGravada", "compra"))
		if not _cerca(c["cantidad"] * c["precioUni"] - c["montoDescu"], venta):
			p.append((f"{base}.precioUni", "cantidad × precio − descuento no da el monto de la línea"))
	return p


def _revisar_iva_incluido(documento, catalogos):
	"""El IVA de la factura: dentro del precio, en ivaItem de cada línea y en totalIva."""
	p = []
	for i, c in enumerate(documento["cuerpoDocumento"]):
		base = f"cuerpoDocumento.{i}"
		if not _cerca(c["ivaItem"], c["ventaGravada"] * TASA_IVA / (100 + TASA_IVA)):
			p.append((f"{base}.ivaItem", "el IVA de la línea no es el 13 % incluido en la venta gravada"))
		if c["ventaGravada"] == 0 and c["ivaItem"] != 0:
			p.append((f"{base}.ivaItem", "una venta exenta o no sujeta no lleva IVA"))
	r = documento["resumen"]
	iva = sum(c["ivaItem"] for c in documento["cuerpoDocumento"]) - r.get("descuGravada", CERO) * TASA_IVA / (
		100 + TASA_IVA
	)
	if not _cerca(r["totalIva"], iva):
		p.append(("resumen.totalIva", "no es el IVA de las líneas menos el del descuento de la factura"))
	return p


def _revisar_iva_aparte(documento, catalogos):
	"""El IVA del crédito fiscal: fuera del precio, en resumen.tributos, y el tributo 20 en cada línea gravada."""
	p = [
		(f"cuerpoDocumento.{i}.tributos", "solo una línea gravada lleva el tributo 20, y siempre lo lleva")
		for i, c in enumerate(documento["cuerpoDocumento"])
		if (TRIBUTO_IVA in (c["tributos"] or [])) != (c["ventaGravada"] > 0)
	]
	r = documento["resumen"]
	iva = montos.tributo(r, TRIBUTO_IVA)
	if not _cerca(iva, (r["totalGravada"] - r.get("descuGravada", CERO)) * TASA_IVA / 100):
		p.append(("resumen.tributos", "el IVA no es el 13 % de las ventas gravadas menos su descuento"))
	return p


def _revisar_turismo(documento, catalogos):
	"""El 5 % del alojamiento sin IVA y con su parte de los descuentos de la factura, sumado al monto total con los demás tributos."""
	r, base = documento["resumen"], CERO
	for c in documento["cuerpoDocumento"]:
		if turismo.TRIBUTO in (c["tributos"] or []):
			for clase in ("NoSuj", "Exenta", "Gravada"):
				descuento = Decimal(r.get(f"descu{clase}", 0)) / (r[f"total{clase}"] or 1)
				base += (c[f"venta{clase}"] - (c.get("ivaItem", CERO) if clase == "Gravada" else 0)) * (
					1 - descuento
				)
	p = []
	if not _cerca(montos.tributo(r, turismo.TRIBUTO), base * turismo.TASA / 100):
		p.append(
			("resumen.tributos", f"el turismo no es el {turismo.TASA} % del alojamiento menos su descuento")
		)
	tributos = sum(t["valor"] for t in r["tributos"] or [])
	if not _cerca(r["montoTotalOperacion"], r.get("subTotal", r["subTotalVentas"]) + tributos):
		p.append(("resumen.montoTotalOperacion", "no es el subtotal más los tributos"))
	return p


def _revisar_totales(documento, catalogos):
	r = documento["resumen"]
	cuerpo = documento["cuerpoDocumento"]

	def suma(campo):
		return sum(c.get(campo, CERO) for c in cuerpo)

	# Una nota no tiene descuentos de la factura ni subtotal: van repartidos en sus líneas.
	globales = sum(r.get(campo, CERO) for campo in ("descuNoSuj", "descuExenta", "descuGravada"))
	return [
		(f"resumen.{campo}", problema)
		for campo, calculado, problema in (
			("totalNoSuj", suma("ventaNoSuj"), "no es la suma de las líneas"),
			("totalExenta", suma("ventaExenta"), "no es la suma de las líneas"),
			("totalGravada", suma("ventaGravada"), "no es la suma de las líneas"),
			(
				"totalCompraExcluidos",
				suma("compra"),
				"no es la suma de las líneas",
			),
			(
				"subTotalVentas",
				sum(
					r.get(campo, CERO)
					for campo in ("totalNoSuj", "totalExenta", "totalGravada", "totalCompraExcluidos")
				),
				"no es la suma de los totales",
			),
			(
				"totalDescu",
				suma("montoDescu") + globales,
				"no suma los descuentos de las líneas y los de la factura",
			),
			(
				"subTotal",
				r.get("subTotalVentas", CERO) - globales,
				"no es la suma de las ventas menos los descuentos de la factura",
			),
			(
				"totalPagar",
				r["montoTotalOperacion"]
				+ r.get("ivaPerci", CERO)
				- r.get("ivaRete", CERO)
				- r.get("reteRenta", CERO)
				+ r.get("totalNoGravado", CERO),
				"no es el monto total más el IVA percibido y los cargos sin impuesto, menos el IVA y la renta retenidos",
			),
			("totalNoGravado", suma("noGravado"), "no es la suma de las líneas"),
		)
		if campo in r and not _cerca(r[campo], calculado)
	]


def _revisar_totales_de_compra(documento, catalogos):
	r, cuerpo = documento["resumen"], documento["cuerpoDocumento"]
	return [
		(f"resumen.{campo}", problema)
		for campo, calculado, problema in (
			("totalCompra", sum(c["compra"] for c in cuerpo), "no es la suma de las líneas"),
			(
				"totalDescu",
				sum(c["montoDescu"] for c in cuerpo) + r["descu"],
				"no suma los descuentos de las líneas y el de la compra",
			),
			(
				"subTotal",
				r["totalCompra"] - r["descu"],
				"no es el total de compras menos el descuento de la compra",
			),
			("totalPagar", r["subTotal"] - r["reteRenta"], "no es el subtotal menos la retención de renta"),
		)
		if not _cerca(r[campo], calculado)
	]


def _tasa_en_palabras(codigo):
	return f"{TASAS[codigo]:.0%}".replace("%", " %")


def _revisar_retencion(documento, catalogos):
	"""El MH comprueba que cada retención con el código 22 sea exactamente el 1 % de su base (020); con el C4 es el 13 %."""
	r, cuerpo = documento["resumen"], documento["cuerpoDocumento"]
	p = [
		(
			f"cuerpoDocumento.{i}.ivaRetenido",
			f"no es el {_tasa_en_palabras(c['codigoRetencionMH'])} del monto sujeto a retención",
		)
		for i, c in enumerate(cuerpo)
		if c["ivaRetenido"] != redondear(c["montoSujetoGrav"] * TASAS[c["codigoRetencionMH"]])
	]
	for campo, de_la_linea in (
		("totalSujetoRetencion", "montoSujetoGrav"),
		("totalIvaRetenido", "ivaRetenido"),
	):
		if r[campo] != sum(c[de_la_linea] for c in cuerpo):
			p.append((f"resumen.{campo}", "no es la suma de las líneas"))
	return p


def _revisar_nota_de_retencion(documento, catalogos):
	"""La nota sobre un comprobante de retención lleva como total el IVA retenido que revierte."""
	r, cuerpo = documento["resumen"], documento["cuerpoDocumento"]
	codigo = r["codigoRetencionMH"]
	p = [
		(
			f"cuerpoDocumento.{i}.ivaRete",
			f"pasa del {_tasa_en_palabras(codigo)} de la venta gravada de la línea",
		)
		for i, c in enumerate(cuerpo)
		if c["ivaRete"] > redondear(c["ventaGravada"] * TASAS[codigo])
	]
	retenido = sum(c["ivaRete"] for c in cuerpo)
	return p + [
		(f"resumen.{campo}", "no es el IVA retenido de las líneas")
		for campo in ("ivaRete", "montoTotalOperacion", "totalPagar")
		if r[campo] != retenido
	]


def _revisar_formas_de_pago(documento, catalogos):
	return [
		(f"resumen.pagos.{i}.codigo", f"el código {pago['codigo']} no está en el catálogo de formas de pago")
		for i, pago in enumerate(documento["resumen"].get("pagos") or [])
		if pago["codigo"] and pago["codigo"] not in catalogos["formas_pago"]
	]


def _revisar_pagos(documento, catalogos):
	p = _revisar_formas_de_pago(documento, catalogos)
	r = documento["resumen"]
	condicion = str(r["condicionOperacion"])
	if condicion in (CONTADO, OTRO) and r.get("pagos") is not None:
		if not _cerca(sum(x["montoPago"] for x in r["pagos"]), r["totalPagar"]):
			p.append(("resumen.pagos", "los pagos no suman el total a pagar"))
	if condicion == CREDITO and any(x["codigo"] for x in r.get("pagos") or []):
		p.append(("resumen.pagos", "un crédito no lleva una forma de pago de contado"))
	return p


def _revisar_identificacion_del_cliente(documento, catalogos):
	if documento["resumen"]["montoTotalOperacion"] >= UMBRAL_IDENTIFICACION and not identificado(
		documento.get("receptor") or {}
	):
		return [("receptor.numDocumento", "desde USD 25,000 hace falta el NIT o DUI del cliente")]
	return []


def _revisar_ajuste(documento, catalogos):
	"""Lo propio de una nota o un retorno: cada línea cita el documento relacionado, y la retención y la percepción van por
	línea."""
	cita = "codigoGeneracion" if tipo_de(documento) == RETORNO else "numeroDocumento"
	relacionados = {d[cita] for d in documento["documentoRelacionado"]}
	cuerpo, r = documento["cuerpoDocumento"], documento["resumen"]
	p = [
		(f"cuerpoDocumento.{i}.{cita}", "no es el documento relacionado")
		for i, c in enumerate(cuerpo)
		if c[cita] not in relacionados
	]
	for campo in ("ivaPerci", "ivaRete", "reteRenta"):
		if campo in r and not _cerca(r[campo], sum(c[campo] for c in cuerpo)):
			p.append((f"resumen.{campo}", "no es la suma de las líneas"))
	return p


def _revisar_exportacion(documento, catalogos):
	"""Lo propio de una exportación o de su retorno: los datos aduaneros, el país, el tributo C3 y el monto total."""
	em, r = documento["emisor"], documento["resumen"]
	bienes = em["tipoItemExpor"] == BIENES
	es_retorno = tipo_de(documento) == RETORNO
	cliente, seguro, flete = (
		("documento", "totalSeguro", "totalFlete") if es_retorno else ("receptor", "seguro", "flete")
	)
	codigos = (
		("emisor.recintoFiscal", em["recintoFiscal"], "recintos"),
		("emisor.regimen", em["regimen"], "regimenes"),
		(f"{cliente}.codPais", documento[cliente]["codPais"], "paises"),
	)
	p = [
		(ruta, f"el código {codigo} no está en el catálogo")
		for ruta, codigo, catalogo in codigos
		if codigo and codigo not in catalogos[catalogo]
	]
	for campo in ("recintoFiscal", "regimen", "tipoRegimen"):
		if bool(em[campo]) != bienes:
			p.append((f"emisor.{campo}", "lo lleva una exportación de bienes, y nunca una de servicios"))
	if em["tipoRegimen"] != tipo_de_regimen(em["regimen"]):
		p.append(("emisor.tipoRegimen", "no es el del régimen de exportación"))
	p += [
		(f"cuerpoDocumento.{i}.tributos", f"cada línea lleva solo el tributo {TRIBUTO_EXPORTACION}")
		for i, c in enumerate(documento["cuerpoDocumento"])
		if c["tributos"] != [TRIBUTO_EXPORTACION]
	]
	if [(t["codigo"], t["valor"]) for t in r["tributos"] or []] != [(TRIBUTO_EXPORTACION, 0)]:
		p.append(("resumen.tributos", f"lleva solo el tributo {TRIBUTO_EXPORTACION}, con valor 0.00"))
	if not bienes and (r[seguro] or r[flete]):
		p.append((f"resumen.{flete}", "una exportación de servicios no lleva seguro ni flete"))
	descuento = r.get("descuGravada", CERO)  # un retorno lo reparte en sus líneas
	if not _cerca(r["montoTotalOperacion"], r["totalGravada"] - descuento + r[seguro] + r[flete]):
		p.append(
			("resumen.montoTotalOperacion", "no es la venta gravada menos su descuento, más seguro y flete")
		)
	return p


def _revisar_retorno(documento, catalogos):
	"""Las de una exportación o las de una factura, según el documento que se retorna, y su seguro y su flete por línea."""
	r = documento["resumen"]
	p = [
		(f"resumen.{total}", "no es la suma de las líneas")
		for campo, total in CARGOS.items()
		if not _cerca(r[total], sum(c[campo] for c in documento["cuerpoDocumento"]))
	]
	exporta = documento["documentoRelacionado"][0]["tipoDocumento"] == EXPORTACION
	propias = (_revisar_exportacion,) if exporta else (_revisar_iva_incluido, _revisar_turismo)
	return p + [problema for revision in propias for problema in revision(documento, catalogos)]


def _revisar_liquidacion(documento, catalogos):
	"""Los totales de un comprobante de liquidación son los de sus renglones, y su percepción, la de los DTE que liquida."""
	r = documento["resumen"]
	renglones = [{**c, **dict.fromkeys(cle.SOLO_EN_EL_RESUMEN, CERO)} for c in documento["cuerpoDocumento"]]
	# El esquema no tiene el turismo de cada renglón: se toma el del resumen, que solo vale si algún renglón lleva el tributo.
	renglones[0]["turismo"] = montos.tributo(r, turismo.TRIBUTO)
	esperado = cle.calcular(renglones)
	problemas = [
		(f"resumen.{campo}", "no es la suma de los renglones")
		for campo in (
			"totalNoSuj",
			"totalExenta",
			"totalGravada",
			"exportacion",
			"subTotalVentas",
			"tributos",
		)
		if r[campo] != esperado[campo]
	]
	if r["montoTotalOperacion"] != esperado["montoTotalOperacion"]:
		problemas.append(("resumen.montoTotalOperacion", "no es la suma de operaciones más los tributos"))
	if r["total"] != r["montoTotalOperacion"] + r["ivaPerci"]:
		problemas.append(("resumen.total", "no es el monto total más el IVA percibido"))
	return problemas


def _revisar_donacion(documento, catalogos):
	"""Lo propio de una donación (Anexo IV): el valor de cada línea y sus columnas fijas, el total y los pagos del efectivo,
	y el país del donante."""
	cuerpo, r, rec = documento["cuerpoDocumento"], documento["resumen"], documento["receptor"]
	p = []
	for i, c in enumerate(cuerpo):
		base = f"cuerpoDocumento.{i}"
		if c["tipoDonacion"] not in cde.COLUMNAS_FIJAS:
			p.append((f"{base}.tipoDonacion", f"el código {c['tipoDonacion']} no está en el catálogo"))
			continue
		if abs(c["valorUni"] * c["cantidad"] - c["tipoDepreciacion"] - c["valor"]) > cde.OCHO:
			p.append((f"{base}.valor", "no es la cantidad por el valor unitario menos la depreciación"))
		fijas = cde.COLUMNAS_FIJAS[c["tipoDonacion"]]
		p += [
			(f"{base}.{campo}", "no es el valor fijo de su tipo de donación")
			for campo, columna in (
				("cantidad", "cantidad"),
				("uniMedida", "unidad"),
				("tipoDepreciacion", "depreciacion"),
			)
			if columna in fijas and c[campo] != fijas[columna]
		]
	if r["valorTotal"] <= 0:
		p.append(("resumen.valorTotal", "tiene que ser mayor que cero"))
	if not _cerca(r["valorTotal"], sum(c["valor"] for c in cuerpo)):
		p.append(("resumen.valorTotal", "no es la suma de las líneas"))
	en_efectivo = sum(c["valor"] for c in cuerpo if c["tipoDonacion"] == cde.EFECTIVO)
	if not _cerca(sum(x["montoPago"] for x in r["pagos"] or []), en_efectivo):
		p.append(("resumen.pagos", "los pagos no suman el efectivo donado"))
	if rec["codPais"] not in catalogos["paises"]:
		p.append(("receptor.codPais", f"el código {rec['codPais']} no está en el catálogo"))
	return p


# Las revisiones de cada tipo de DTE, en el orden en que se muestran sus problemas.
COMUNES = (_revisar_textos, _revisar_emisor_y_receptor, _revisar_lineas, _revisar_totales, _revisar_pagos)
REVISIONES = {
	FACTURA: (*COMUNES, _revisar_iva_incluido, _revisar_turismo, _revisar_identificacion_del_cliente),
	CREDITO_FISCAL: (*COMUNES, _revisar_iva_aparte, _revisar_turismo),
	REMISION: (
		_revisar_textos,
		_revisar_emisor_y_receptor,
		_revisar_lineas,
		_revisar_totales,
		_revisar_iva_aparte,
		_revisar_turismo,
	),
	NOTA_CREDITO: (*COMUNES, _revisar_iva_aparte, _revisar_turismo, _revisar_ajuste),
	NOTA_DEBITO: (*COMUNES, _revisar_iva_aparte, _revisar_turismo, _revisar_ajuste),
	LIQUIDACION: (_revisar_textos, _revisar_emisor_y_receptor, _revisar_liquidacion),
	EXPORTACION: (*COMUNES, _revisar_exportacion),
	SUJETO_EXCLUIDO: (
		_revisar_textos,
		_revisar_emisor_y_receptor,
		_revisar_lineas,
		_revisar_totales_de_compra,
		_revisar_pagos,
	),
	RETENCION: (_revisar_textos, _revisar_emisor_y_receptor, _revisar_retencion),
	DONACION: (
		_revisar_textos,
		_revisar_emisor_y_receptor,
		_revisar_unidades,
		_revisar_formas_de_pago,
		_revisar_donacion,
	),
	RETORNO: (_revisar_textos, _revisar_lineas, _revisar_totales, _revisar_retorno, _revisar_ajuste),
}


REVISIONES_DE_LA_NOTA_DE_RETENCION = (
	_revisar_textos,
	_revisar_emisor_y_receptor,
	_revisar_lineas,
	_revisar_nota_de_retencion,
	_revisar_ajuste,
)


def reglas(documento, catalogos):
	"""[(ruta, problema)] según el Anexo IV y los catálogos, con las revisiones de su tipo de DTE.
	catalogos: {unidades, formas_pago, actividades, documentos, recintos, regimenes, paises, distritos: {(dep, mun, dis)}}."""
	revisiones = (
		REVISIONES_DE_LA_NOTA_DE_RETENCION if ajusta_retencion(documento) else REVISIONES[tipo_de(documento)]
	)
	return [problema for revision in revisiones for problema in revision(documento, catalogos)]


def revisar(contenido, catalogos):
	"""contenido: los bytes del JSON compacto. [(ruta, problema)]; vacío si pasa las dos revisiones."""
	documento = json.loads(contenido, parse_float=Decimal)
	problemas = esquema(documento)
	return problemas or reglas(documento, catalogos)


def mensaje(problemas):
	"""DTE-JSON-01 en palabras de quien factura; el nombre técnico del campo va al final, para soporte."""
	lineas = []
	for ruta, problema in problemas[:10]:
		nombre = etiqueta(ruta) or "Un dato del documento"
		lineas.append(f"{nombre}: {problema}. <small>({ruta})</small>")
	resto = f"<br>Y {len(problemas) - 10} problemas más." if len(problemas) > 10 else ""
	return "DTE-JSON-01: El DTE no pasa la revisión del formato del MH.<br>" + "<br>".join(lineas) + resto
