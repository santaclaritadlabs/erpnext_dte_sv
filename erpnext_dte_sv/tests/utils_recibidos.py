"""Lo que entrega un proveedor, para las pruebas de Documentos recibidos y de las pantallas que los usan."""

import base64
import io
import json

import frappe
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from erpnext_dte_sv import recibidos
from erpnext_dte_sv.reglas.recibidos import DOCTYPE
from erpnext_dte_sv.tests.utils import EMPRESA, PruebaCompraConRenta

CODIGO, OTRO = "AAAAAAAA-1111-4222-8333-BBBBBBBBBBBB", "CCCCCCCC-1111-4222-8333-DDDDDDDDDDDD"
SELLO = "2027" + "A1B2C3D4E5F6" * 3
NIT, NIT_2, NIT_PROVEEDOR = "06140101901011", "06140101901099", "06140101901012"


def pdf(titulo="factura", renglones=()):
	"""Un PDF con esos renglones impresos."""
	salida, escritor = io.BytesIO(), PdfWriter()
	pagina = escritor.add_blank_page(600, 400)
	if renglones:
		letra = DictionaryObject(
			{
				NameObject("/Type"): NameObject("/Font"),
				NameObject("/Subtype"): NameObject("/Type1"),
				NameObject("/BaseFont"): NameObject("/Helvetica"),
			}
		)
		pagina[NameObject("/Resources")] = DictionaryObject(
			{NameObject("/Font"): DictionaryObject({NameObject("/F1"): letra})}
		)
		texto = DecodedStreamObject()
		lineas = "".join(f"({r}) Tj 0 -16 Td " for r in renglones)
		texto.set_data(f"BT /F1 11 Tf 40 360 Td {lineas}ET".encode("latin-1"))
		pagina[NameObject("/Contents")] = escritor._add_object(texto)
	escritor.add_metadata({"/Title": titulo})
	escritor.write(salida)
	return salida.getvalue()


def pdf_del_dte(codigo, numero):
	"""Como lo imprimen muchos proveedores: el código partido en dos renglones."""
	return pdf(renglones=["Código de generación:", codigo[:24], codigo[24:], f"Número de control: {numero}"])


PDF = pdf()


def dte(ident=None, **kw):
	return {
		"identificacion": {
			"ambiente": "00",
			"tipoDte": "03",
			"numeroControl": "DTE-03-M001P001-000000000000123",
			"codigoGeneracion": CODIGO,
			"fecEmi": "2027-01-12",
			"horEmi": "10:15:30",
			**(ident or {}),
		},
		"emisor": {"nit": NIT_PROVEEDOR, "nombre": "Ferretería El Clavo"},
		"receptor": {"nit": NIT},
		"resumen": {"totalPagar": 100.00},
		"selloRecibido": SELLO,
		**kw,
	}


def con_firma(documento):
	"""El archivo que entrega el proveedor: el documento con la copia firmada de sus datos."""
	firmado = json.dumps({k: v for k, v in documento.items() if k != "selloRecibido"}).encode()
	parte = base64.urlsafe_b64encode(firmado).decode().rstrip("=")
	return json.dumps(documento | {"firmaElectronica": f"eyJhbGciOiJSUzUxMiJ9.{parte}.Zmlyb-Fk"}).encode()


def invalidacion(nit=NIT_PROVEEDOR, **kw):
	return {
		"identificacion": {"ambiente": "00", "codigoGeneracion": OTRO, "fecEmi": "2027-01-20"},
		"emisor": {"nit": nit, "nombre": "Ferretería El Clavo"},
		"documento": {"codigoGeneracion": CODIGO, "numDocumento": NIT},
		"motivo": {"tipoAnulacion": 2},
		"selloRecibido": SELLO,
		**kw,
	}


class CasoDeRecibidos(PruebaCompraConRenta):
	def setUp(self):
		super().setUp()
		self.clavo = self.proveedor("El Clavo", empresa=True)

	def subir(self, contenido, compra=None, archivo="compra.json"):
		contenido = contenido if isinstance(contenido, bytes) else con_firma(contenido)
		return recibidos.recibir(EMPRESA, archivo, contenido, compra)

	def guardado(self, contenido, **kw):
		r = self.subir(contenido, **kw)
		self.assertEqual(r["situacion"], "guardado", r)
		return frappe.get_doc(DOCTYPE, r["documento"])

	def rechazado(self, codigo, contenido, **kw):
		cuantos = frappe.db.count(DOCTYPE)
		r = self.subir(contenido, **kw)
		self.assertEqual((r["situacion"], r["documento"]), ("rechazado", None))
		self.assertTrue(r["texto"].startswith(codigo), r["texto"])
		self.assertEqual(frappe.db.count(DOCTYPE), cuantos)

	def compra_de(self, proveedor=None, **kw):
		return self.compra(proveedor or self.clavo, ("Asesoría sin tipo", 1, 100), **kw).insert()

	def en_la_compra(self, compra):
		return frappe.db.get_value("Purchase Invoice", compra, "dte_documento_recibido")
