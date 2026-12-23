import json
from pathlib import Path

from erpnext_dte_sv.reglas import catalogos as c

ARCHIVO = Path(__file__).parents[1] / "erpnext_dte_sv" / "catalogos" / "mh-st-003-v1.1.json"


def test_nombre_y_titulo():
	assert c.nombre_registro({"codigo": "01"}) == "01"
	assert c.nombre_registro({"codigo": "23", "padre": "06"}) == "06-23"
	assert c.titulo("Tipo de documento MH", {"codigo": "01", "nombre": "Factura"}) == "01 · Factura"
	assert c.titulo("Municipio MH", {"codigo": "14", "nombre": "AHUACHAPAN CENTRO"}) == "AHUACHAPAN CENTRO"
	assert c.titulo("Distrito MH", {"codigo": "02", "nombre": "APANECA"}) == "APANECA"


def test_registros():
	r = c.registros(
		"Municipio MH", [{"codigo": "14", "nombre": "X", "padre": "01", "grupo": "Ahuachapán"}], "1.1"
	)
	assert r == {
		"01-14": {
			"codigo": "14",
			"nombre": "X",
			"titulo": "X",
			"grupo": "Ahuachapán",
			"padre": "01",
			"vigente": 1,
			"version_catalogo": "1.1",
		}
	}
	assert c.registros("Pais MH", [{"codigo": "SV", "nombre": "El Salvador"}], "1.1")["SV"]["padre"] is None


def _reg(nombre, vigente=1, version="1.1"):
	return {
		"codigo": "01",
		"nombre": nombre,
		"titulo": f"01 · {nombre}",
		"grupo": None,
		"padre": None,
		"vigente": vigente,
		"version_catalogo": version,
	}


def test_comparar():
	archivo = {"01": _reg("Factura"), "03": _reg("CCF"), "05": _reg("Nota")}
	cargados = {
		"01": _reg("Factura"),
		"03": _reg("Credito"),
		"09": _reg("Viejo"),
		"10": _reg("Ya retirado", 0),
	}
	nuevos, cambiados, retirados = c.comparar(archivo, cargados)
	assert list(nuevos) == ["05"]
	assert list(cambiados) == ["03"]
	assert retirados == ["09"]


def test_comparar_detecta_cada_campo_y_reactiva():
	base = _reg("Factura")
	for campo, valor in (
		("codigo", "02"),
		("titulo", "x"),
		("grupo", "g"),
		("padre", "01"),
		("vigente", 0),
		("version_catalogo", "1.2"),
	):
		assert list(c.comparar({"01": base}, {"01": {**base, campo: valor}})[1]) == ["01"], campo
	# vacío y None son lo mismo: no es un cambio
	assert c.comparar({"01": base}, {"01": {**base, "grupo": ""}}) == ({}, {}, [])


def test_archivo_vigente(tmp_path, monkeypatch):
	assert c.archivo_vigente() == ARCHIVO
	for version in ("1.10", "1.9", "1.2"):
		(tmp_path / f"mh-st-003-v{version}.json").touch()
	monkeypatch.setattr(c, "CARPETA", tmp_path)
	assert c.archivo_vigente().name == "mh-st-003-v1.10.json"


def test_archivo_de_datos_tiene_los_conteos_de_la_especificacion():
	datos = json.loads(ARCHIVO.read_text(encoding="utf-8"))
	conteos = {k: len(v) for k, v in datos["catalogos"].items()}
	assert conteos == {
		"Tipo de documento MH": 13,
		"Tipo de establecimiento MH": 4,
		"Tipo de item MH": 4,
		"Departamento MH": 15,
		"Unidad de medida MH": 40,
		"Condicion de la operacion MH": 3,
		"Forma de pago MH": 12,
		"Tipo de documento de identificacion MH": 5,
		"Motivo de invalidacion MH": 3,
		"Tributo MH": 47,
		"Actividad economica MH": 774,
		"Pais MH": 249,
		"Municipio MH": 45,
		"Distrito MH": 263,
		"Tipo de servicio medico MH": 6,
		"Documento asociado MH": 4,
		"Recinto fiscal MH": 48,
		"Regimen MH": 90,
		"Tipo de regimen MH": 4,
		"Medio de transporte MH": 6,
		"Tipo de donacion MH": 3,
		"Titulo de remision MH": 5,
	}
	assert len(datos["sha256_fuente"]) == 64


def test_jerarquia_completa_en_el_archivo():
	cat = json.loads(ARCHIVO.read_text(encoding="utf-8"))["catalogos"]
	deptos = {d["codigo"] for d in cat["Departamento MH"]}
	munis = {c.nombre_registro(m) for m in cat["Municipio MH"]}
	assert all(m["padre"] in deptos for m in cat["Municipio MH"])
	assert all(d["padre"] in munis for d in cat["Distrito MH"])
	# todo municipio tiene al menos un distrito
	assert munis == {d["padre"] for d in cat["Distrito MH"]}
	# los identificadores no se repiten
	for nombre, valores in cat.items():
		assert len({c.nombre_registro(v) for v in valores}) == len(valores), nombre
