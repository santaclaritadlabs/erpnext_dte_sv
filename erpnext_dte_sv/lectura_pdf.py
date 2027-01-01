"""Leer el PDF que entregó un proveedor: si se abre y qué DTE dice ser."""

import io
import time

from frappe.utils.pdf import pdf_contains_js
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from erpnext_dte_sv.reglas import recibidos, union_pdf


def se_abre(contenido):
	"""Si es un PDF que se puede leer: Frappe no guarda uno dañado."""
	try:
		pdf_contains_js(contenido)
	except PyPdfError:
		return False
	return recibidos.es_pdf(contenido)


def leer(contenido):
	"""Los códigos y números de control que trae impresos."""
	try:
		paginas = PdfReader(io.BytesIO(contenido)).pages[: union_pdf.MAX_PAGINAS]
		limite = time.monotonic() + union_pdf.MAX_SEGUNDOS
		texto = "\n".join(_texto(pagina, limite) for pagina in paginas)
	except Exception:  # con contraseña o mal hecho: se une por su nombre, o la persona escoge su DTE
		return union_pdf.DelPdf()
	return union_pdf.del_texto(texto)


def _texto(pagina, limite):
	"""El texto de la página. Un PDF pequeño puede traer comprimido un contenido que tomaría minutos: de ese no se lee."""

	def revisar_tiempo(*_):
		if time.monotonic() > limite:
			raise TimeoutError

	dibujo = pagina.get_contents()
	if dibujo is None or len(dibujo.get_data()) > union_pdf.MAX_CONTENIDO:
		return ""
	return pagina.extract_text(visitor_operand_before=revisar_tiempo)
