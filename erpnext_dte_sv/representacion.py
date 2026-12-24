"""Representación gráfica del DTE (RF-012, NCT 11.3): PDF en carta o en ticket de 80 mm, generado con Chromium a
partir del Archivo DTE guardado. Los ajustes de impresión de Frappe no cuentan: solo los copiados al DTE."""

import base64
import io
import json
import os

import frappe
import jinja2
from markupsafe import Markup
from pypdf import PdfReader

from erpnext_dte_sv import conservacion
from erpnext_dte_sv.registro import INVALIDACION
from erpnext_dte_sv.reglas import representacion as reglas

CARPETA = os.path.join(os.path.dirname(__file__), "plantillas")
COLOR = "#2F3338"
MM = 96 / 25.4
PAPEL_TICKET = 80
FUENTES = (
	("IBM Plex Sans", 400, "ibm-plex-sans-regular"),
	("IBM Plex Sans", 500, "ibm-plex-sans-medium"),
	("IBM Plex Sans", 600, "ibm-plex-sans-semibold"),
	("IBM Plex Sans", 700, "ibm-plex-sans-bold"),
	("IBM Plex Mono", 400, "ibm-plex-mono-400"),
	("IBM Plex Mono", "500 700", "ibm-plex-mono-500"),
)
CATALOGOS = {
	"distrito": "Distrito MH",
	"municipio": "Municipio MH",
	"departamento": "Departamento MH",
	"unidad": "Unidad de medida MH",
	"forma_pago": "Forma de pago MH",
	"documento": "Tipo de documento de identificacion MH",
	"condicion": "Condicion de la operacion MH",
	"documento_asociado": "Documento asociado MH",
	"recinto": "Recinto fiscal MH",
	"regimen": "Regimen MH",
	"tipo_regimen": "Tipo de regimen MH",
	"transporte": "Medio de transporte MH",
	"servicio_medico": "Tipo de servicio medico MH",
	"motivo": "Motivo de invalidacion MH",
	"tipo_donacion": "Tipo de donacion MH",
	"titulo_de_bienes": "Titulo de remision MH",
	"pais": "Pais MH",
}
AJUSTES = ("margen_carta", "ancho_ticket", "letra_ticket", "qr_ticket", "corte_ticket")
POR_OMISION = {
	"tamano_rg": "Carta",
	"margen_carta": "10",
	"ancho_ticket": "72",
	"letra_ticket": "100",
	"qr_ticket": "35",
	"corte_ticket": "10",
}

entorno = jinja2.Environment(loader=jinja2.FileSystemLoader(CARPETA), autoescape=True, trim_blocks=False)


def nombres(catalogo, codigo):
	"""Nombre del catálogo del MH tal como viene (las direcciones, en mayúsculas)."""
	doctype = CATALOGOS[catalogo]
	nombre = frappe.get_cached_value(doctype, codigo, "nombre") if frappe.db.exists(doctype, codigo) else None
	return nombre.upper() if nombre and catalogo in ("distrito", "municipio", "departamento") else nombre


def _fuentes():
	css = []
	for familia, peso, archivo in FUENTES:
		with open(os.path.join(CARPETA, "fuentes", f"{archivo}.woff2"), "rb") as f:
			datos = base64.b64encode(f.read()).decode()
		css.append(
			f'@font-face{{font-family:"{familia}";src:url(data:font/woff2;base64,{datos}) format("woff2");'
			f"font-weight:{peso};font-display:block}}"
		)
	return Markup("\n".join(css))


def qr_svg(texto):
	"""QR vectorial con PyQRCode (dependencia de Frappe), corrección M y margen de 4 módulos."""
	import pyqrcode

	matriz = pyqrcode.create(texto, error="M").code  # ya trae el margen de 4 módulos
	lado = len(matriz)
	trazos = "".join(f"M{x} {y}h1v1h-1z" for y, fila in enumerate(matriz) for x, v in enumerate(fila) if v)
	return Markup(
		f'<svg class="qr" viewBox="0 0 {lado} {lado}" shape-rendering="crispEdges" role="img" '
		f'aria-label="Código QR de consulta pública"><rect width="{lado}" height="{lado}" fill="#fff"/>'
		f'<path d="{trazos}" fill="#000"/></svg>'
	)


def logo(empresa):
	return imagen(frappe.db.get_value("Company", empresa, "company_logo"))


def imagen(url):
	"""Imagen guardada en ERPNext reducida a 300 px de ancho, como data URI; None si no hay o no se puede leer."""
	if not url:
		return None
	try:
		from PIL import Image

		contenido = frappe.get_doc("File", {"file_url": url}).get_content()
		foto = Image.open(io.BytesIO(contenido))
		foto.thumbnail((300, 300))
		salida = io.BytesIO()
		if foto.mode in ("RGBA", "LA", "P"):
			foto.save(salida, "PNG", optimize=True)
			tipo = "png"
		else:
			foto.convert("RGB").save(salida, "JPEG", quality=85, optimize=True)
			tipo = "jpeg"
		return f"data:image/{tipo};base64,{base64.b64encode(salida.getvalue()).decode()}"
	except Exception:
		frappe.log_error(title=f"DTE: no se pudo leer la imagen {url}")
		return None


def html(c, ajustes, empresa, color=None, regla=False):
	tamano = ajustes["tamano_rg"]
	ancho = int(ajustes["ancho_ticket"])
	escala = int(ajustes["letra_ticket"]) / 100
	return entorno.get_template(c.get("plantilla", "representacion.html")).render(
		c=c,
		tamano=tamano,
		fuentes=_fuentes(),
		qr=qr_svg(c["url"]) if c.get("url") else None,
		logo_uri=logo(empresa),
		color=color or COLOR,
		margen_px=round(int(ajustes["margen_carta"]) * MM, 2),
		lado_px=round((PAPEL_TICKET - ancho) / 2 * MM, 2),
		fin_px=round(int(ajustes["corte_ticket"]) * MM, 2),
		qr_mm=int(ajustes["qr_ticket"]),
		escala=escala,
		angosto=ancho * MM / escala < 270,
		regla=(ancho // 10 + 1 if tamano != "Carta" else 20) if regla else 0,
	)


def pdf(contenido_html, tamano):
	from frappe.utils.pdf import get_chrome_pdf

	opciones = {"margin-top": "0mm", "margin-bottom": "0mm", "margin-left": "0mm", "margin-right": "0mm"}
	if tamano == "Carta":
		opciones["page-size"] = "Letter"
	else:
		opciones |= {"page-width": f"{PAPEL_TICKET}mm", "page-height": "297mm", "fit-height": True}
	return get_chrome_pdf(None, contenido_html, opciones, None, pdf_generator="chrome")


def ajustes_de(origen):
	return {k: str(origen.get(k) or POR_OMISION[k]) for k in ("tamano_rg", *AJUSTES)}


def ajustes_del_punto_de_venta(pdv):
	v = (
		frappe.db.get_value("Punto de Venta DTE", pdv, ["impresion_dte", *AJUSTES], as_dict=True)
		if pdv
		else None
	)
	v = v or {}
	return ajustes_de({"tamano_rg": v.get("impresion_dte"), **{k: v.get(k) for k in AJUSTES}})


def generar(nombre, ajustes=None, archivo=None):
	"""PDF del DTE desde su Archivo DTE guardado (revisado contra la bitácora) y con los ajustes copiados al DTE.
	archivo: otro Archivo DTE guardado, como <código>-sin-sello.json en contingencia."""
	dte = frappe.get_doc("DTE", nombre)
	archivo_dte = json.loads(
		conservacion.entregar(nombre, archivo or f"{nombre}.json", "representación gráfica")
	)
	if dte.clase == INVALIDACION:
		c = reglas.modelo_evento(archivo_dte, nombres) | {"plantilla": "invalidacion.html"}
	else:
		c = reglas.modelo(archivo_dte, nombres)
	c["leyenda"] = reglas.LEYENDA_PRUEBAS if c["prueba"] else None
	ajustes = ajustes or ajustes_de(dte.as_dict())
	color = frappe.db.get_value("Emisor DTE", dte.empresa, "color_rg")
	contenido = pdf(html(c, ajustes, dte.empresa, color), ajustes["tamano_rg"])
	if (
		ajustes["tamano_rg"] == "Carta" and "plantilla" not in c
	):  # el ticket y el evento no se reparten en hojas
		hojas = PdfReader(io.BytesIO(contenido)).pages
		if not reglas.carta_completa(hojas[-1].extract_text(), len(hojas)):
			frappe.throw(reglas.INCOMPLETA)
	return contenido


def pagina_de_prueba(pdv):
	"""Factura ficticia de tres ítems con los ajustes guardados del punto de venta. No crea DTE ni llama al MH."""
	empresa = frappe.db.get_value("Punto de Venta DTE", pdv, "empresa")
	ajustes = ajustes_del_punto_de_venta(pdv)
	c = reglas.modelo(ficticio(empresa), nombres)
	c["leyenda"] = reglas.LEYENDA_PAGINA_PRUEBA
	color = frappe.db.get_value("Emisor DTE", empresa, "color_rg")
	return pdf(html(c, ajustes, empresa, color, regla=True), ajustes["tamano_rg"])


def ficticio(empresa):
	nombre = frappe.db.get_value("Company", empresa, "company_name")
	item = lambda n, desc, precio: {
		"numItem": n,
		"tipoItem": 1,
		"cantidad": 1,
		"codigo": f"PRUEBA-{n}",
		"uniMedida": 59,
		"descripcion": desc,
		"precioUni": precio,
		"montoDescu": 0,
		"ventaNoSuj": 0,
		"ventaExenta": 0,
		"ventaGravada": precio,
		"noGravado": 0,
	}
	return {
		"identificacion": {
			"version": 2,
			"ambiente": "00",
			"tipoDte": "01",
			"numeroControl": "DTE-01-M000P000-000000000000000",
			"codigoGeneracion": "00000000-0000-0000-0000-000000000000",
			"tipoModelo": 1,
			"tipoOperacion": 1,
			"fecEmi": frappe.utils.today(),
			"horEmi": "00:00:00",
			"tipoMoneda": "USD",
		},
		"emisor": {
			"nit": "00000000000000",
			"nrc": None,
			"nombre": nombre,
			"codActividad": "00000",
			"descActividad": "Actividad de ejemplo",
			"nombreComercial": None,
			"direccion": None,
			"telefono": "0000-0000",
			"correo": "correo@ejemplo.com",
		},
		"receptor": {"nombre": "Cliente de prueba", "tipoDocumento": None, "numDocumento": None},
		"ventaTercero": None,
		"cuerpoDocumento": [
			item(1, "Artículo de prueba con una descripción larga para ver el corte de renglón", 1.13),
			item(2, "Segundo artículo", 2.26),
			item(3, "Tercer artículo", 3.39),
		],
		"resumen": {
			"totalNoSuj": 0,
			"totalExenta": 0,
			"totalGravada": 6.78,
			"subTotalVentas": 6.78,
			"descuNoSuj": 0,
			"descuExenta": 0,
			"descuGravada": 0,
			"totalDescu": 0,
			"subTotal": 6.78,
			"montoTotalOperacion": 6.78,
			"totalIva": 0.78,
			"ivaRete1": 0,
			"totalPagar": 6.78,
			"totalLetras": "SEIS 78/100 USD",
			"condicionOperacion": 1,
			"pagos": [
				{"codigo": "05", "montoPago": 6.78, "referencia": None, "plazo": None, "periodo": None}
			],
		},
		"selloRecibido": "PAGINADEPRUEBASINSELLO0000000000000000000",
	}
