"""Genera el archivo de datos de los catálogos del MH a partir del Excel oficial (MH-ST-003).

Uso, con el Python del bench:
	python scripts/generar_catalogos.py <MH-ST-003.xlsx> <archivo anterior.json> <archivo nuevo.json> <versión>

El catálogo del MH no dice a qué municipio pertenece cada distrito ni a qué departamento cada municipio.
Esa jerarquía se toma del archivo anterior; si el MH agrega un municipio o un distrito, el script se
detiene y lo nombra, para asignarle su padre a mano en el archivo nuevo.
"""

import hashlib
import json
import re
import sys

import openpyxl

XLSX, ANTERIOR, SALIDA, VERSION = sys.argv[1:5]

rows = [r for r in openpyxl.load_workbook(XLSX, read_only=True).worksheets[0].iter_rows(values_only=True)]
secciones = {}
actual = None
for a, b in rows:
	if isinstance(a, str) and re.match(r"CAT-\d{3}", a.strip()):
		actual = a.strip()[:7]
		secciones[actual] = []
		continue
	if actual is None or (a is None and b is None):
		continue
	if isinstance(a, str) and a.strip().upper() in ("CÓDIGO", "CODIGO"):
		continue
	secciones[actual].append((a, b))


def cod(a, ancho=None):
	s = str(a).strip()
	return s.zfill(ancho) if ancho and s.isdigit() else s


def simples(cat, ancho=None):
	out = []
	for a, b in secciones[cat]:
		if a is None or b is None:
			continue
		out.append({"codigo": cod(a, ancho), "nombre": " ".join(str(b).split())})
	return out


datos = {}
datos["Tipo de documento MH"] = simples("CAT-002", 2)
datos["Tipo de establecimiento MH"] = simples("CAT-009", 2)
datos["Tipo de item MH"] = simples("CAT-011")
datos["Departamento MH"] = simples("CAT-012", 2)
datos["Unidad de medida MH"] = [r for r in simples("CAT-014") if re.fullmatch(r"\d+", r["codigo"])]
for r in datos["Unidad de medida MH"]:
	r["nombre"] = re.sub(r"(\s+\d+,?)+$", "", r["nombre"])  # quita llamadas a notas («Yarda 1», «Galón 1, 4»)
datos["Condicion de la operacion MH"] = simples("CAT-016")
datos["Forma de pago MH"] = simples("CAT-017", 2)
datos["Tipo de documento de identificacion MH"] = simples("CAT-022", 2)
datos["Motivo de invalidacion MH"] = simples("CAT-024")

# Tributos: grupo = encabezado numerado; códigos repetidos se cargan una vez (primer grupo).
tributos, grupo, vistos = [], None, set()
for a, b in secciones["CAT-015"]:
	if b is None and isinstance(a, str) and re.match(r"\d-", a):
		grupo = " ".join(a.split("-", 1)[1].split())
		continue
	if a is None or b is None:
		continue
	c = cod(a)
	if c in vistos:
		continue
	vistos.add(c)
	tributos.append({"codigo": c, "nombre": " ".join(str(b).split()), "grupo": grupo})
datos["Tributo MH"] = tributos

# Actividad económica: las filas sin código son sector (primera) y subsector.
act, sector = [], None
filas = secciones["CAT-019"]
for i, (a, b) in enumerate(filas):
	if a is None and b:
		# Dos encabezados seguidos = sector y subsector; uno solo = subsector del mismo sector.
		previo_es_codigo = i == 0 or filas[i - 1][0] is not None
		siguiente_es_encabezado = i + 1 < len(filas) and filas[i + 1][0] is None and filas[i + 1][1]
		if previo_es_codigo and siguiente_es_encabezado:
			sector = " ".join(str(b).split()).capitalize()
		continue
	if a is None or b is None:
		continue
	act.append({"codigo": cod(a, 5), "nombre": " ".join(str(b).split()), "grupo": sector})
datos["Actividad economica MH"] = act

pais = []
for a, b in secciones["CAT-020"]:
	if a and b:
		pais.append({"codigo": str(a).strip(), "nombre": " ".join(str(b).split())})
datos["Pais MH"] = pais

# --- Jerarquía geográfica, tomada del archivo anterior ---
anterior = json.load(open(ANTERIOR, encoding="utf-8"))["catalogos"]
padre_municipio = {
	m["nombre"]: m["padre"] for m in anterior["Municipio MH"]
}  # el código se repite entre departamentos
padre_distrito = {(d["padre"][:2], d["codigo"]): d["padre"] for d in anterior["Distrito MH"]}
dep_orden = [d["codigo"] for d in datos["Departamento MH"] if d["codigo"] != "00"]
faltan = []

OTRO = "Otro (Para extranjeros)"
departamento = {d["codigo"]: d["nombre"] for d in datos["Departamento MH"]}
municipios = [{"codigo": "00", "nombre": OTRO, "padre": "00", "grupo": OTRO}]
for a, b in secciones["CAT-013"]:
	nombre = " ".join(str(b).split())
	if a is None or b is None or cod(a, 2) == "00":
		continue
	if nombre not in padre_municipio:
		faltan.append(f"municipio {cod(a, 2)} {nombre}")
		continue
	dep = padre_municipio[nombre]
	municipios.append({"codigo": cod(a, 2), "nombre": nombre, "padre": dep, "grupo": departamento[dep]})
datos["Municipio MH"] = municipios

# CAT-008 viene agrupado por departamento; el código vuelve a 01 en cada uno.
municipio = {f"{m['padre']}-{m['codigo']}": m["nombre"] for m in municipios}
distritos = [{"codigo": "00", "nombre": OTRO, "padre": "00-00", "grupo": OTRO}]
dep_i, previo = -1, 999
for a, b in secciones["CAT-008"]:
	c = cod(a, 2)
	if c == "00":
		continue
	if int(c) <= previo:
		dep_i += 1
	previo = int(c)
	dep = dep_orden[dep_i]
	if (dep, c) not in padre_distrito:
		faltan.append(f"distrito {dep}-{c} {b}")
		continue
	padre = padre_distrito[(dep, c)]
	distritos.append(
		{"codigo": c, "nombre": " ".join(str(b).split()), "padre": padre, "grupo": municipio[padre]}
	)
distritos.sort(key=lambda d: (d["padre"][:2], d["codigo"]))
datos["Distrito MH"] = distritos

if faltan:
	sys.exit("Sin padre en el archivo anterior: " + "; ".join(faltan))

datos["Tipo de servicio medico MH"] = simples("CAT-010")
datos["Documento asociado MH"] = simples("CAT-021")
datos["Recinto fiscal MH"] = simples("CAT-027", 2)
datos["Regimen MH"] = simples("CAT-028")
datos["Tipo de regimen MH"] = simples("CAT-033")
datos["Medio de transporte MH"] = simples("CAT-030")
datos["Tipo de donacion MH"] = simples("CAT-026")
datos["Titulo de remision MH"] = simples("CAT-025", 2)

salida = {
	"version": VERSION,
	"fuente": f"MH-ST-003 Catálogos del Sistema de Transmisión v{VERSION}",
	"sha256_fuente": hashlib.sha256(open(XLSX, "rb").read()).hexdigest(),
	"jerarquia_geografica": (
		"Catálogo de municipios y distritos de la Superintendencia del Sistema Financiero, "
		"conforme al Decreto Legislativo 762 (2023)"
	),
	"catalogos": datos,
	# Sin DocType: ERPNext ya tiene los Incoterms, y reglas/fex.py los convierte a los del MH.
	"incoterms": simples("CAT-031", 2),
}
with open(SALIDA, "w", encoding="utf-8") as f:
	json.dump(salida, f, ensure_ascii=False, indent=1)
	f.write("\n")
for k, v in datos.items():
	print(k, len(v))
