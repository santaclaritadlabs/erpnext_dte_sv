"""Lo que entrega un proveedor, para las pruebas de Documentos recibidos y de las pantallas que los usan."""

import base64
import io
import json

from pypdf import PdfWriter

CODIGO, OTRO = "AAAAAAAA-1111-4222-8333-BBBBBBBBBBBB", "CCCCCCCC-1111-4222-8333-DDDDDDDDDDDD"
SELLO = "2027" + "A1B2C3D4E5F6" * 3
NIT, NIT_2, NIT_PROVEEDOR = "06140101901011", "06140101901099", "06140101901012"


def pdf(titulo="factura"):
	salida, escritor = io.BytesIO(), PdfWriter()
	escritor.add_blank_page(100, 100)
	escritor.add_metadata({"/Title": titulo})
	escritor.write(salida)
	return salida.getvalue()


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
