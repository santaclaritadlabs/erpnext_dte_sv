"""Los Excel que suben las pruebas de la carga masiva."""

import io

from openpyxl import Workbook


def excel(hoja, *filas):
	libro = Workbook()
	libro.active.title = hoja
	columnas = list(dict.fromkeys(c for f in filas for c in f))
	for fila in (columnas, *([f.get(c) for c in columnas] for f in filas)):
		libro.active.append(fila)
	salida = io.BytesIO()
	libro.save(salida)
	return salida.getvalue()
