"""Impresión normal de ERPNext con la leyenda «Documento interno» y la sección «Formato del MH» del Emisor DTE
(RNF-097): los valores del MH que usa esta versión del conector, a la vista y de solo lectura."""

import datetime
import hashlib
import os
import platform
import re
import shutil
import subprocess

import frappe
from markupsafe import Markup, escape

import erpnext_dte_sv
from erpnext_dte_sv import asuetos, bitacora, contingencia, datos, renta_configuracion
from erpnext_dte_sv.conexion import ESPERA_MAXIMA, ESPERA_POR_OMISION
from erpnext_dte_sv.reglas import (
	archivo,
	autenticacion,
	ccf,
	cde,
	cle,
	cre,
	descarga,
	factura,
	fe,
	fex,
	fse,
	nota_retencion,
	notas,
	nre,
	panel,
	plazos,
	recibidos,
	relacionados,
	renta,
	respuesta,
	retorno,
	tercero,
	tipos,
)
from erpnext_dte_sv.reglas import configuracion as conf
from erpnext_dte_sv.reglas import contingencia as rc
from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import evento_de_invalidacion as rei
from erpnext_dte_sv.reglas import invalidacion as ri
from erpnext_dte_sv.reglas import representacion as rg
from erpnext_dte_sv.reglas.traslados import DEL_ALMACEN
from erpnext_dte_sv.regularizacion import RUTA_CONSULTA_LOTE, RUTA_EVENTO, RUTA_LOTE
from erpnext_dte_sv.transmision import RUTA_CONSULTA, RUTA_RECEPCION

LEYENDA = (
	'<div style="border:3px solid #000;padding:8px;margin:0 0 12px;text-align:center;font-size:16px;'
	'font-weight:700">Documento interno, no es comprobante fiscal. Use "Imprimir DTE"</div>'
)
ESTE_HOOK = "erpnext_dte_sv.impresion.pdf_body_html"
CARPETA = os.path.dirname(__file__)

# Documentos del MH con que se construyó esta versión (SHA-256 del archivo publicado en factura.gob.sv).
DOCUMENTOS_MH = (
	(
		"Normativa de Cumplimiento de los DTE",
		"2.0",
		"89b275140f8090d9641925ad3c66951e91318d357cda6d42a7451529ab840abf",
	),
	("Manual Tecnológico (MT)", "2.0", "fb98db437c6867db00149ce52ce0147a9e1c7a8f80ecd05325cf2ebc7cf7cbbb"),
	(
		"Manual Funcional (MF)",
		"2.0, archivo del 04/11/2026",
		"48db018059138c9ed1bae70a736740f46eb0698e986fd768a4b20ea0cfbd9910",
	),
	(
		"Catálogos del sistema de transmisión (PDF)",
		"1.1",
		"aeb51e3983bb5ab9c6729c0944b5d88410018ee9b0e0af9f7d1b48ad3e013064",
	),
	(
		"Catálogos del sistema de transmisión (XLSX)",
		"1.1",
		"e86d7edc503d876564cd2bf9b251fb100f838199330c0c513048f4075669b2c6",
	),
)
PAGINA_MH = "https://factura.gob.sv"
# Las dos versiones de Chrome que admite esta versión del conector para generar el PDF; el técnico elige una.
# Admitir otra versión es sacar otra versión del conector.
CHROME_ADMITIDOS = {
	"133.0.6943.35": "la que trae ERPNext (la única en Frappe Cloud); la FE de referencia pesa unos 150 KB",
	"158.0.8127.88": "Chrome for Testing declarado en chromium_path; la FE de referencia pesa unos 55 KB",
}

ARCHIVOS_APP = (
	("Esquema de la Factura", "fe-f-v2.json", "2", "esquemas/fe-f-v2.json"),
	(
		"Esquema del Comprobante de Crédito Fiscal",
		"fe-ccf-v4.json",
		conf.VERSIONES[conf.CREDITO_FISCAL],
		"esquemas/fe-ccf-v4.json",
	),
	(
		"Esquema de la Nota de Remisión",
		"fe-nr-v4.json",
		conf.VERSIONES[conf.REMISION],
		"esquemas/fe-nr-v4.json",
	),
	(
		"Esquema de la Nota de Crédito",
		"fe-nc-v4.json",
		conf.VERSIONES[conf.NOTA_CREDITO],
		"esquemas/fe-nc-v4.json",
	),
	(
		"Esquema de la Nota de Débito",
		"fe-nd-v4.json",
		conf.VERSIONES[conf.NOTA_DEBITO],
		"esquemas/fe-nd-v4.json",
	),
	(
		"Esquema del Comprobante de Retención",
		"fe-cr-v2.json",
		conf.VERSIONES[conf.RETENCION],
		"esquemas/fe-cr-v2.json",
	),
	(
		"Esquema de la Factura de Exportación",
		"fe-fex-v3.json",
		conf.VERSIONES[conf.EXPORTACION],
		"esquemas/fe-fex-v3.json",
	),
	(
		"Esquema de la Factura de Sujeto Excluido",
		"fe-fse-v2.json",
		conf.VERSIONES[conf.SUJETO_EXCLUIDO],
		"esquemas/fe-fse-v2.json",
	),
	(
		"Esquema del Comprobante de Liquidación",
		"fe-cl-v2.json",
		conf.VERSIONES[conf.LIQUIDACION],
		"esquemas/fe-cl-v2.json",
	),
	(
		"Esquema del Comprobante de Donación",
		"fe-cd-v2.json",
		conf.VERSIONES[conf.DONACION],
		"esquemas/fe-cd-v2.json",
	),
	(
		"Esquema del Evento de Retorno",
		"fe-eret-v1.json",
		conf.VERSIONES[conf.RETORNO],
		"esquemas/fe-eret-v1.json",
	),
	("Catálogos del MH (convertidos a JSON)", "mh-st-003-v1.1.json", "1.1", "catalogos/mh-st-003-v1.1.json"),
	(
		"Esquema del Evento de Contingencia",
		"contingencia-schema-v4.json",
		"4",
		"esquemas/contingencia-schema-v4.json",
	),
	(
		"Esquema del Evento de Invalidación",
		rei.ESQUEMA,
		str(rei.VERSION),
		f"esquemas/{rei.ESQUEMA}",
	),
)


def _anterior():
	"""El hook pdf_body_html registrado antes que el del conector, o la función de Frappe."""
	hooks = frappe.get_hooks("pdf_body_html")
	i = hooks.index(ESTE_HOOK) if ESTE_HOOK in hooks else 0
	return frappe.get_attr(hooks[i - 1]) if i > 0 else frappe.get_attr("frappe.utils.pdf.pdf_body_html")


def lleva_leyenda(doc):
	if not doc or doc.get("doctype") not in conf.DOCTYPES_DE_ORIGEN:
		return False
	return bool(doc.get("dte") or datos.aplica(doc))


def pdf_body_html(template, args, **kwargs):
	html = _anterior()(template=template, args=args, **kwargs)
	return LEYENDA + html if lleva_leyenda(args.get("doc")) else html


def otra_app_controla_la_impresion():
	hooks = frappe.get_hooks("pdf_body_html")
	if hooks and hooks[-1] != ESTE_HOOK:
		return hooks[-1].split(".")[0]
	return None


def _sha(ruta):
	with open(os.path.join(CARPETA, ruta), "rb") as f:
		return hashlib.sha256(f.read()).hexdigest()


def valores(empresa=None):
	"""Los grupos de la sección, armados con las mismas constantes que usa el conector."""
	espera = frappe.db.get_value("Emisor DTE", empresa, "espera_mh") if empresa else None
	instalado = frappe.db.get_value("Installed Application", {"app_name": "erpnext_dte_sv"}, "modified")
	grupos = [
		(
			"Versión del conector",
			[
				(
					f"Conector {erpnext_dte_sv.__version__}",
					f"instalado el {frappe.utils.formatdate(instalado, 'dd/MM/yyyy')}" if instalado else "",
				)
			],
		),
		(
			"Archivos del MH que trae el conector",
			[(f"{n} · {a} · versión {v}", f"SHA-256 {_sha(r)}") for n, a, v, r in ARCHIVOS_APP],
		),
		(
			"Documentos del MH en que se basa",
			[(f"{n} · versión {v}", f"SHA-256 {h} · {PAGINA_MH}") for n, v, h in DOCUMENTOS_MH],
		),
		*(
			(
				f"Valores fijos del JSON · {conf.NOMBRES[tipo]}",
				_fijos(regla.FIJOS),
			)
			for tipo, regla in tipos.REGLAS.items()
		),
		(
			f"Valores fijos del JSON · {conf.NOMBRES[conf.RETENCION]} del 13 %, los que cambian",
			_fijos(cre.FIJOS_DEL_TRECE),
		),
		(
			f"Valores fijos del JSON · {conf.NOMBRES[conf.NOTA_CREDITO]} sobre un comprobante de retención",
			_fijos(nota_retencion.FIJOS),
		),
		(
			"Documento de origen",
			[
				*(
					(f"{tipo} · {conf.plural(tipo)}", ", ".join(documentos))
					for tipo, documentos in conf.documentos_por_tipo().items()
				),
				(
					"Ventas de caja de este sitio (Configuración de PdV)",
					conf.documento(datos.doc_ventas_caja()),
				),
			],
		),
		(
			"Impuestos",
			[
				(
					f"Tributo {rd.TRIBUTO_IVA} · IVA {rd.TASA_IVA} %",
					"incluido en el precio en la factura; aparte, en el resumen, en el crédito fiscal",
				),
				(
					"Retención de IVA 1 %",
					f"desde una base de USD {rd.UMBRAL_RETENCION} sin IVA, si retiene el cliente: gran contribuyente y la empresa no, o "
					"agente de retención designado por el MH",
				),
				(
					"Retención de IVA 1 % a un proveedor (comprobante de retención)",
					f"código {cre.UNO}, {cre.TASAS[cre.UNO]:.0%} de la venta gravada sin IVA, desde una base "
					f"de USD {rd.UMBRAL_RETENCION}, si la empresa es gran contribuyente y el proveedor no, o si es agente de retención "
					"designado por el MH. Una empresa mediana solo retiene por los artículos marcados con la retención del 13 % de una "
					"persona natural con NRC",
				),
				(
					"Retención de IVA 13 % a no inscritos (comprobante de retención)",
					f"código {cre.TRECE}, {cre.TASAS[cre.TRECE]:.0%} de los artículos marcados con esa retención, desde una base de USD "
					f"{rd.UMBRAL_RETENCION} en la compra, si la empresa es gran o mediano contribuyente y el proveedor, una persona natural "
					"sujeto excluido y sin NRC (CT art. 162, inciso 7). Acompaña a la factura de sujeto excluido, cuyo total a pagar no la "
					f"resta: va en sus pagos con la forma {fse.FORMA_DEL_IVA_RETENIDO} y la referencia «{fse.REFERENCIA_DEL_IVA_RETENIDO}»",
				),
				(
					"Dos DTE en una compra o en su devolución",
					"; ".join(
						f"el tipo {segundo} espera el sello del tipo {primero}"
						for primero, segundo in factura.SEGUNDO.items()
					),
				),
				(
					"Documento del proveedor en el comprobante de retención",
					f"{'; '.join(f'{nombre}: tipo {tipo}' for nombre, tipo in cre.TIPOS.items())}; tipo de generación "
					f"{cre.ELECTRONICO} si su número es un código de generación y {cre.EN_PAPEL} si no",
				),
				(
					"Percepción de IVA 1 %",
					f"solo en el crédito fiscal, sobre los bienes (nunca los servicios) y desde una base de USD "
					f"{ccf.UMBRAL_PERCEPCION} sin IVA, si la empresa es gran contribuyente y el cliente no",
				),
				(
					f"Retención de renta {fse.TASA_RENTA:.0%}",
					"solo en la factura de sujeto excluido: la que ERPNext calculó en la compra. El conector advierte, sin bloquear, si no "
					f"es ese porcentaje de los ítems de tipo {' y '.join(fse.CON_RENTA)} de una persona natural (CT art. 156). En un "
					"retorno, el porcentaje que se le retuvo a cada línea, sin pasar de la renta de la factura",
				),
				(
					"Retención y percepción en una nota o un retorno",
					"las que llevó el documento que ajusta, sobre su propia venta gravada y sin base mínima",
				),
				(
					"Nota de crédito sobre un comprobante de retención",
					f"{' o '.join(f'{tasa:.0%}' for tasa in cre.TASAS.values())} de la venta gravada que se devuelve, sin pasar de lo retenido; ese IVA es su monto total y "
					"su total a pagar",
				),
				(
					f"Tributo {fex.TRIBUTO_EXPORTACION} · {fex.NOMBRE_TRIBUTO}",
					"en cada línea y en el resumen de la factura de exportación y de su retorno, con valor "
					f"{fex.TASA_EXPORTACION}.00; sin retención ni percepción",
				),
			],
		),
		("Exportación", _exportacion()),
		("Ventas por cuenta de terceros", _terceros()),
		("Liquidación a mandantes", _liquidacion()),
		("Donación", _donacion()),
		("Remisión", _remision()),
		(
			"Catálogos que la app no sincroniza",
			[
				("CAT-003 Modelo de facturación", _lista(rg.MODELOS)),
				("CAT-004 Tipo de transmisión", _lista(rg.TRANSMISIONES)),
				("CAT-007 Tipo de generación", _lista(rg.GENERACIONES)),
				("CAT-018 Plazo", _lista(rg.PLAZOS)),
			],
		),
		(
			"Direcciones del MH",
			[
				*(
					(f"{amb}: {servicio}", base + ruta)
					for amb, base in autenticacion.URLS.items()
					for servicio, ruta in _servicios()
				),
				("Consulta pública del código QR", rg.CONSULTA.split("?")[0]),
			],
		),
		(
			"Tiempos y límites",
			[
				(
					"Espera de respuesta del MH",
					f"{espera or ESPERA_POR_OMISION} s (campo «Espera de respuesta del MH», de {ESPERA_POR_OMISION} a "
					f"{ESPERA_MAXIMA} s)",
				),
				("Trabajo de emisión", f"menos de {respuesta.TIEMPO_DE_EMISION} s"),
				("Planificador", f"cada {respuesta.REVISION_CADA} min"),
				(
					"Tolerancia de fecha",
					f"{rd.TOLERANCIA.days} día; {int(rd.TOLERANCIA_FIN_DE_PERIODO.seconds / 60)} min el último "
					"día del período",
				),
				("Corrección de un rechazo", f"{int(respuesta.PLAZO_CORRECCION.total_seconds() // 3600)} h"),
				(
					"Máximo de ítems",
					f"{rd.MAX_ITEMS} en carta; en ticket, el de cada punto de venta ({rd.TOPE_TICKET} por omisión, "
					f"de 1 a {rd.TOPE_TICKET_MAXIMO})",
				),
				(
					"Aviso de reloj desfasado (DTE-HORA-01)",
					f"{int(respuesta.DESFASE_RELOJ.total_seconds() // 60)} min",
				),
				("Plazo máximo de un crédito", f"{rd.MAX_DIAS} días"),
				(
					"Espera del sello en la pantalla de punto de venta",
					f"{respuesta.ESPERA_DEL_SELLO_EN_CAJA} s",
				),
				(
					"Copia en la nube",
					f"reintento cada hora, aviso a las {int(archivo.AVISO_ARCH_01.total_seconds() // 3600)} h",
				),
				(
					"Correo de respaldo",
					f"reintento cada hora, aviso a los {archivo.FALLOS_PARA_AVISAR} fallos seguidos",
				),
				("Bitácora", "verificación diaria"),
				(
					"Plazo para emitir una nota",
					f"{notas.MESES} meses desde la fecha de emisión del crédito fiscal o del comprobante de retención",
				),
				(
					"Plazo para emitir un retorno",
					f"{retorno.MESES} meses desde la fecha de emisión de la factura y {retorno.MESES} desde su sello, el que venza antes; "
					f"{retorno.MESES_MEDICAMENTOS} meses desde la emisión si la actividad del emisor en la factura es "
					f"{', '.join(plazos.MEDICAMENTOS)}, menos sobre una factura de sujeto excluido",
				),
				("Identificación obligatoria del receptor", f"desde USD {fe.UMBRAL_IDENTIFICACION:,}"),
			],
		),
	]
	grupos.append(("Contingencia", _contingencia(espera or ESPERA_POR_OMISION)))
	grupos.append(("Invalidación", _invalidacion(empresa)))
	grupos.append(("Retención de renta", renta_configuracion.formato_del_mh()))
	grupos.append(
		(
			"Administración DTE",
			[
				("Rango de fechas de un reporte", f"{panel.MAX_MESES} meses como máximo"),
				("Filas que muestra la Conciliación", f"{panel.MAX_FILAS:,} como máximo"),
				("Documentos por ZIP en Archivos del mes", f"{descarga.DOCUMENTOS_POR_ZIP:,} como máximo"),
				("El ZIP se borra", f"A las {descarga.HORAS_DEL_ZIP} horas; quedan su detalle y su índice"),
			],
		)
	)
	grupos.append(
		(
			"Lo que el conector no hace",
			[
				(f"{', '.join(conf.NOMBRES[t] for t in de)}: {que}", en_su_lugar)
				for de, que, en_su_lugar in conf.NO_SE_HACE
			]
			+ [(f"Retención de renta: {que}", en_su_lugar) for que, en_su_lugar in renta.NO_SE_HACE]
			+ [(f"Documentos recibidos: {que}", en_su_lugar) for que, en_su_lugar in recibidos.NO_SE_HACE],
		)
	)
	impresion = [("Chrome que genera los PDF", texto_chrome(version_chrome()))]
	otra = otra_app_controla_la_impresion()
	if otra:
		impresion.append(
			(
				"Leyenda de documento interno",
				f"Otra app ({otra}) controla la impresión: la "
				"leyenda de documento interno no aparece. Reinstale el conector después de esa app.",
			)
		)
	impresion += [
		(f"Formato «{n}»", "Este formato no lleva la leyenda de documento interno.") for n in sin_leyenda()
	]
	grupos.append(("Impresión", impresion))
	return grupos


def version_chrome():
	"""Versión del Chrome que usa Frappe para los PDF: el de chromium_path o el que descarga ERPNext en el bench."""
	from frappe.utils.print_utils import EXECUTABLE_PATHS

	ruta = shutil.which(frappe.get_common_site_config().get("chromium_path", "")) or os.path.join(
		frappe.utils.get_bench_path(), "chromium", *EXECUTABLE_PATHS.get(platform.system().lower(), [])
	)
	try:
		salida = subprocess.run([ruta, "--version"], capture_output=True, text=True, timeout=10).stdout
	except OSError, subprocess.SubprocessError:
		return None
	encontrada = re.search(r"\d+\.\d+\.\d+\.\d+", salida)
	return encontrada.group() if encontrada else None


def texto_chrome(version):
	if not version:
		return (
			"No se encontró el Chrome que genera los PDF. Revise chromium_path en la configuración del bench."
		)
	if version in CHROME_ADMITIDOS:
		return f"{version}: admitida, {CHROME_ADMITIDOS[version]}."
	return (
		f"{version}: NO admitida por este conector; los PDF pueden salir distintos o más pesados. "
		f"Use una de las dos admitidas: {' o '.join(CHROME_ADMITIDOS)}."
	)


def sin_leyenda():
	"""Formatos de factura que no pasan por pdf_body_html: constructor nuevo (beta) u otro generador de PDF."""
	return frappe.get_all(
		"Print Format",
		filters={"doc_type": ["in", conf.DOCTYPES_DE_ERPNEXT], "disabled": 0},
		or_filters={"print_format_builder_beta": 1, "pdf_generator": ["in", ("WeasyPrint", "Typst")]},
		pluck="name",
		order_by="name",
	)


def _terceros():
	"""ESP-014, valores del MH a la vista."""
	return [
		(
			"Mandante",
			"uno por documento, el de sus ítems («Se vende por cuenta de»); una venta no mezcla ítems propios con ítems de un "
			"mandante ni ítems de dos mandantes",
		),
		(
			"Domicilio fiscal (CAT-032)",
			f"siempre {tercero.DOMICILIADO}, domiciliado: el conector solo acepta mandantes de El Salvador",
		),
		("Notas y retornos", "repiten el mandante del documento que ajustan"),
	]


def _liquidacion():
	"""ESP-014, valores del MH a la vista: las mismas constantes de reglas/cle."""
	return [
		(
			"Documentos por comprobante",
			f"hasta {cle.MAXIMO} renglones, de los tipos {', '.join(cle.LIQUIDABLES)}; todos del mes de la fecha del comprobante",
		),
		(
			"Mes de un documento invalidado",
			"el de su evento de invalidación, si una liquidación vigente ya lo informó activo; si se invalidó en su mismo mes "
			"antes de liquidarse, va en dos renglones que suman cero, uno activo y otro invalidado",
		),
		(
			"Signo de los montos",
			f"negativo en los tipos {', '.join(cle.RESTAN)}; un documento invalidado cambia de signo y lleva la observación "
			f"«{cle.OBSERVACION}»",
		),
		(
			"Fecha del comprobante",
			"la del día o, si quedaron documentos del mes anterior, la de su último día, hasta el día hábil número "
			f"{plazos.DIAS_HABILES} de este mes",
		),
		("Contingencia", "no la admite: si el MH no responde, el comprobante espera en la cola"),
		(
			f"Aviso {cle.CLE_04}",
			f"{cle.DIAS_DE_AVISO} días hábiles antes de fin de mes y el último día, si quedan documentos por liquidar",
		),
	]


def _exportacion():
	"""ESP-011, valores del MH a la vista: las mismas constantes de reglas/fex."""
	return [
		(
			"Tipo de exportación (CAT-011)",
			f"{fex.BIENES} si todos los artículos son bienes, {fex.SERVICIOS} si todos son servicios, por su «Tipo de ítem». Una "
			f"factura no mezcla los dos: el MH no acepta el tipo {fex.AMBOS}, «ambos», en una factura de exportación",
		),
		(
			"Tipo de régimen (CAT-033)",
			"por el primer dígito del régimen (CAT-028): "
			+ ", ".join(f"{digito} → {tipo}" for digito, tipo in fex.TIPOS_DE_REGIMEN.items()),
		),
		(
			"Incoterm de ERPNext → CAT-031",
			", ".join(
				f"{termino} → {codigo} ({nombre})" for termino, (codigo, nombre) in fex.INCOTERMS.items()
			),
		),
		("Tipo de persona (CAT-029)", ", ".join(f"{k} → {v}" for k, v in fex.TIPOS_DE_PERSONA.items())),
		(
			"Monto total de la operación",
			"ventas gravadas, menos el descuento de la factura, más seguro y flete",
		),
		(
			"Seguro y flete",
			"la suma de los cargos de la factura en cuentas con ese «Concepto en la exportación»; en 0.00 si son servicios",
		),
		(
			"Retorno sobre una factura de exportación",
			f"repite {', '.join(retorno.DE_EXPORTACION)}, codPais y nombrePais de la factura firmada; el seguro y el flete son los de "
			"los cargos de la devolución, repartidos por el valor de cada línea, y la última lleva el centavo del redondeo",
		),
		(
			"Otros documentos asociados",
			f"hasta {fex.MAX_ASOCIADOS} entre documentos y transportes; el transporte va con el código {fex.TRANSPORTE} de CAT-021",
		),
	]


def _remision():
	"""ESP-013, valores del MH a la vista: las mismas constantes de reglas/nre."""
	titulos = frappe.get_all("Titulo de remision MH", fields=["codigo", "nombre"], order_by="codigo")
	return [
		("Bienes remitidos a título de (CAT-025)", "; ".join(f"{t.codigo} · {t.nombre}" for t in titulos)),
		(
			"Títulos que ofrece una entrega",
			f"{' y '.join(nre.DE_LA_ENTREGA)}; propone {nre.PROPIEDAD}",
		),
		(
			"Títulos de una transferencia de material",
			f"{nre.TRASLADO} si va a otro establecimiento de la empresa, sin correo; si va al almacén de un cliente, el del almacén: "
			+ " o ".join(f"{codigo} ({titulo})" for titulo, codigo in DEL_ALMACEN.items())
			+ ". Las líneas van al costo de valoración, no sujetas",
		),
		(
			"Transporte, en el apéndice",
			", ".join(etiqueta for _, etiqueta in nre.TRANSPORTE.values())
			+ f"; hasta {nre.MAX_VALOR} caracteres cada uno",
		),
		(
			"Documentos relacionados",
			f"la factura lleva las notas de sus entregas, y la nota de una entrega ya facturada, sus facturas; hasta "
			f"{relacionados.MAXIMO}, todos del mismo tipo",
		),
		(
			"Plazo para facturar una entrega con nota",
			f"el mes de la nota más {relacionados.DIAS_PARA_FACTURAR} días hábiles (Código Tributario, arts. 109 y 10); aviso "
			f"{relacionados.AVISO_ANTES} días hábiles antes. Después, la factura se emite con una advertencia",
		),
	]


def _donacion():
	"""ESP-015, valores del MH a la vista: las mismas constantes de reglas/cde."""

	def columnas(tipo):
		fijas = ", ".join(f"{columna} {valor}" for columna, valor in cde.COLUMNAS_FIJAS[tipo].items())
		return f"fijo: {fijas}" if fijas else "cantidad, unidad y depreciación las escribe la persona"

	tipos_de_donacion = frappe.get_all("Tipo de donacion MH", fields=["codigo", "nombre"], order_by="codigo")
	return [
		*(
			(f"Tipo de donación (CAT-026) {t.codigo} · {t.nombre}", columnas(int(t.codigo)))
			for t in tipos_de_donacion
		),
		("Valor donado", "cantidad × valor unitario − depreciación"),
		(
			"Otros documentos asociados",
			"la resolución de donatario del Emisor DTE en el primer renglón, siempre, y hasta "
			f"{cde.MAX_DEL_DONANTE} documentos del donante",
		),
		("Descripción de la resolución, si el Emisor DTE no tiene detalle", cde.DETALLE_DE_LA_RESOLUCION),
		("Pagos", "solo los del efectivo; null si no hay efectivo"),
		(
			"Domicilio fiscal del donante (CAT-032)",
			f"{cde.DOMICILIADO} si su dirección es de El Salvador o no tiene, y entonces país {cde.EL_SALVADOR}; "
			f"{cde.NO_DOMICILIADO} si es de otro país",
		),
	]


def _servicios():
	return (
		("autenticación", "/seguridad/auth"),
		("recepción, también del Evento de Retorno", RUTA_RECEPCION),
		("consulta", RUTA_CONSULTA),
		("evento de contingencia", RUTA_EVENTO),
		("recepción de lote", RUTA_LOTE),
		("consulta de lote", RUTA_CONSULTA_LOTE),
		("invalidación", rei.RUTA),
	)


def _horas(t):
	return int(t.total_seconds() // 3600)


def _minutos(t):
	return int(t.total_seconds() // 60)


def _contingencia(espera):
	"""ESP-008, valores del MH a la vista: las mismas constantes de reglas/contingencia."""
	from frappe.utils.scheduler import is_scheduler_inactive

	ultima = contingencia.ultima_revision()
	return [
		("Tipos de DTE que admiten contingencia", ", ".join(rc.ADMITEN)),
		(
			"Tipos de DTE que emite el conector y no la admiten",
			f"{', '.join(sorted(conf.TIPOS_SOPORTADOS - set(rc.ADMITEN)))}: esperan («{rc.SIN_CONTINGENCIA}») y salen "
			"cuando vuelve el servicio",
		),
		(
			"Valores fijos del DTE en contingencia",
			f"tipoModelo {rc.MODELO_DIFERIDO}, tipoOperacion {rc.TRANSMISION_POR_CONTINGENCIA}",
		),
		("Versión del lote", str(rc.VERSION_LOTE)),
		(
			"Reintentos",
			f"una consulta y {rc.MAX_ENVIOS - 1} reenvíos como máximo ({rc.MAX_ENVIOS} envíos), pausa fija de "
			f"{rc.PAUSA} s entre intentos, trabajo de hasta {rc.TIEMPO_DEL_TRABAJO} s",
		),
		(
			"Tiempo hasta entrar en contingencia",
			f"unos {rc.tiempo_hasta_contingencia(espera)} s con la espera de {espera} s",
		),
		("Revisión de envíos interrumpidos", f"a los {_minutos(rc.INTERRUMPIDO)} min"),
		("Prueba de conexión en una contingencia Activa", f"cada {_minutos(rc.PRUEBA_CADA)} min"),
		("Recordatorio DTE-CONT-08", f"cada {_horas(rc.RECORDATORIO)} h"),
		(
			"Lotes",
			f"primera consulta a los {_minutos(rc.LOTE_PRIMERA_CONSULTA)} min y luego cada {_minutos(rc.LOTE_CONSULTA_CADA)}; "
			f"consulta de un DTE sin resultado a los {_minutos(rc.LOTE_SIN_RESULTADO)} min",
		),
		(
			"Plazos",
			f"{_horas(rc.PLAZO_EVENTO)} h para el evento, {_horas(rc.PLAZO_CORRECCION)} h para corregir un evento rechazado, "
			f"{_horas(rc.PLAZO_LOTES)} h para los lotes; aviso {_horas(rc.AVISO_ANTES)} h antes; informe técnico si pasa de "
			f"{_horas(rc.INFORME_TECNICO)} h",
		),
		("Límites", f"hasta {rc.MAX_POR_EVENTO} DTE por evento y {rc.MAX_POR_LOTE} por lote"),
		(
			"Revisión periódica",
			f"programador de Frappe {'detenido' if is_scheduler_inactive() else 'activo'}; última "
			f"revisión: {ultima or 'nunca'}. Los tiempos que dependen de ella tienen unos minutos de holgura.",
		),
	]


def _invalidacion(empresa):
	"""ESP-009, «Valores del MH a la vista»: la tabla de plazos por tipo y los valores fijos, de reglas/invalidacion."""
	motivos = frappe.get_all("Motivo de invalidacion MH", fields=["codigo", "nombre"], order_by="codigo")
	filas = [
		("Tipos de DTE que el conector invalida", ", ".join(ri.TIPOS)),
		("Motivos (CAT-024)", "; ".join(f"{m.codigo} · {m.nombre}" for m in motivos)),
	]
	filas += [
		(
			f"Plazos del tipo {tipo}",
			ri.texto_de_plazos(tipo),
		)
		for tipo in ri.TIPOS
	]
	return [
		*filas,
		(
			"Plazos en días hábiles",
			f"tipos {', '.join(plazos.EN_DIAS_HABILES)}: hasta el día hábil número {plazos.DIAS_HABILES} del mes siguiente al "
			f"del sello, a las {plazos.FIN_DEL_DIA:%H:%M:%S}",
		),
		("Lista de asuetos del MH", plazos.texto_de_la_lista(empresa and asuetos.del_emisor(empresa))),
		(
			"Después de una contingencia",
			f"{_horas(ri.PLAZO_CONTINGENCIA)} h desde su fin para las que esperaron por ella",
		),
		(
			"Valores fijos del evento",
			f"versión {rei.VERSION}; fusion null; sale desde el establecimiento y punto de venta del DTE",
		),
		(
			"Reintentos",
			f"hasta {ri.REENVIOS} reenvíos seguidos (un {rei.CODIGO_YA_EXISTE} después de un envío sin respuesta lo da "
			f"por recibido), pausa de {rc.PAUSA} s, revisión periódica cada {respuesta.REVISION_CADA} min",
		),
		(
			"Avisos",
			f"a la {_horas(ri.AVISO_SIN_RESPUESTA)} h sin respuesta y {_horas(rc.AVISO_ANTES)} h antes de cada plazo",
		),
	]


def _fijos(fijos):
	"""Los valores fijos de un tipo de DTE, cada uno con su razón."""
	return [(c, f"{'null' if v is None else v}: {razon}") for c, (v, razon) in fijos.items()]


def _lista(d):
	return "; ".join(f"{k} · {v}" for k, v in d.items())


def formato_mh_html(empresa=None):
	filas = []
	for grupo, items in valores(empresa):
		filas.append(f'<tr><th colspan="2" style="padding-top:10px">{escape(grupo)}</th></tr>')
		filas += [
			f"<tr><td>{escape(a)}</td><td style='word-break:break-all'>{escape(b)}</td></tr>"
			for a, b in items
		]
	return f'<table class="table table-condensed table-bordered">{"".join(filas)}</table>'


def ficha_tecnica(doc):
	"""«Ficha técnica del conector» (ESP-007): lo de «Formato del MH» más la configuración del emisor y los hashes de
	la bitácora de los últimos 7 días, para entregar a un auditor. Se llama desde el formato de impresión."""
	frappe.only_for(datos.ROLES_DE_GESTION)
	hoy = bitacora.ahora_sv().date()
	config = [
		("Empresa", doc.name),
		("Ambiente", doc.ambiente or ""),
		("Espera de respuesta del MH", f"{doc.espera_mh or ESPERA_POR_OMISION} s"),
		("Copia en la nube", f"sí, en {doc.s3_bucket}" if doc.copia_nube else "no"),
		("Correo de respaldo", doc.correo_respaldo if doc.copia_correo else "no"),
	]
	if not (doc.copia_nube or doc.copia_correo):
		config.append(("Aceptación del riesgo", doc.riesgo_copia_aceptado or "sin aceptación registrada"))
	config.append(("Resumen diario de integridad", "se envía" if doc.resumen_diario else "no se envía"))
	config += [
		(f"Destinatario: {d.nombre}", f"{d.cargo or ''} · {d.correo}")
		for d in doc.get("destinatarios_resumen")
	]
	dias = [hoy - datetime.timedelta(days=n) for n in range(1, 8)]
	cadena = [
		(f"{dia:%d/%m/%Y}", "línea {} · SHA-256 {}".format(*bitacora.ultima_del_dia(doc.name, dia)))
		for dia in dias
	]
	grupos = [
		("Configuración del emisor", config),
		*valores(doc.name),
		("Bitácora: última línea de cada día", cadena),
	]
	filas = []
	for grupo, items in grupos:
		filas.append(
			f'<tr><th colspan="2" style="padding-top:10px;text-align:left">{escape(grupo)}</th></tr>'
		)
		filas += [
			f"<tr><td>{escape(str(a))}</td><td style='word-break:break-all'>{escape(str(b))}</td></tr>"
			for a, b in items
		]
	pie = (
		f"Impresa el {bitacora.ahora_sv():%d/%m/%Y %H:%M} (hora de El Salvador) por "
		f"{escape(frappe.utils.get_fullname(frappe.session.user))} ({escape(frappe.session.user)})."
	)
	return Markup(
		f"<h2>Ficha técnica del conector</h2><p>{pie}</p>"
		f'<table class="table table-condensed table-bordered" style="font-size:11px">{"".join(filas)}</table>'
	)
