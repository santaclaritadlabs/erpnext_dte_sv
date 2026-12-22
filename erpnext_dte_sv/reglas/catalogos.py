"""Identificador, título y comparación de los catálogos del MH para sincronizarlos."""

from pathlib import Path

CARPETA = Path(__file__).parent.parent / "catalogos"
GEOGRAFICOS = ("Municipio MH", "Distrito MH")
CAMPOS = ("codigo", "nombre", "titulo", "grupo", "padre", "vigente", "version_catalogo")


def archivo_vigente():
	"""El archivo de datos de la versión más reciente del MH."""
	return max(
		CARPETA.glob("mh-st-003-v*.json"),
		key=lambda p: tuple(int(x) for x in p.stem.split("-v")[1].split(".")),
	)


def nombre_registro(valor):
	"""Municipio y distrito repiten códigos entre departamentos: su identificador lleva el del padre."""
	return f"{valor['padre']}-{valor['codigo']}" if valor.get("padre") else valor["codigo"]


def titulo(doctype, valor):
	return valor["nombre"] if doctype in GEOGRAFICOS else f"{valor['codigo']} · {valor['nombre']}"


def registros(doctype, valores, version):
	"""Convierte los valores del archivo de datos en registros completos, por identificador."""
	return {
		nombre_registro(v): {
			"codigo": v["codigo"],
			"nombre": v["nombre"],
			"titulo": titulo(doctype, v),
			"grupo": v.get("grupo"),
			"padre": v.get("padre"),
			"vigente": 1,
			"version_catalogo": version,
		}
		for v in valores
	}


def comparar(archivo, cargados):
	"""Devuelve (nuevos, cambiados, retirados). Nunca se borra un valor: el retirado queda no vigente.

	archivo y cargados: {identificador: registro}. Solo se comparan los campos de CAMPOS.
	"""
	nuevos = {k: v for k, v in archivo.items() if k not in cargados}
	cambiados = {
		k: v
		for k, v in archivo.items()
		if k in cargados and any((v.get(c) or None) != (cargados[k].get(c) or None) for c in CAMPOS)
	}
	retirados = [k for k, v in cargados.items() if k not in archivo and v.get("vigente")]
	return nuevos, cambiados, retirados
