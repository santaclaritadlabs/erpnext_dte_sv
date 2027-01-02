"""Reglas de calidad que se comprueban solas, sin sitio de Frappe.

Cada lista HEREDADAS nombra los incumplimientos que ya existían cuando se escribió la regla. Quien corrige uno lo
borra de su lista; las listas no crecen."""

import ast
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from erpnext_dte_sv.reglas import agentes, aprobacion, estados, recibidos

RAIZ = Path(__file__).parent.parent
APP = RAIZ / "erpnext_dte_sv"
PAQUETE = APP.name
ARCHIVOS = sorted(p for p in APP.rglob("*.py") if "tests" not in p.parts)


def _nombre(ruta):
	"""erpnext_dte_sv/reglas/fe.py -> reglas.fe"""
	return (
		".".join(ruta.relative_to(APP).with_suffix("").parts)
		.removesuffix(".__init__")
		.removesuffix("__init__")
	)


MODULOS = {_nombre(p) for p in ARCHIVOS} - {""}


def _importados(ruta):
	"""[(módulo de la app, dentro de una función)] que importa el archivo."""
	salida = []

	def visitar(nodo, en_funcion):
		for hijo in ast.iter_child_nodes(nodo):
			if isinstance(hijo, ast.ImportFrom) and (hijo.module or "").split(".")[0] == PAQUETE:
				base = hijo.module.removeprefix(PAQUETE).removeprefix(".")
				for alias in hijo.names:
					completo = f"{base}.{alias.name}".removeprefix(".")
					modulo = completo if completo in MODULOS else base
					if modulo:
						salida.append((modulo, en_funcion))
			visitar(hijo, en_funcion or isinstance(hijo, ast.FunctionDef | ast.AsyncFunctionDef))

	visitar(ast.parse(ruta.read_text(encoding="utf-8")), en_funcion=False)
	return salida


def _comparar(encontradas, heredadas, regla):
	nuevas, corregidas = sorted(encontradas - heredadas), sorted(heredadas - encontradas)
	assert not nuevas, f"{regla}. Incumplimientos nuevos: {nuevas}"
	assert not corregidas, f"Ya no incumplen: bórralas de la lista HEREDADAS de esta regla: {corregidas}"


def test_reglas_no_importa_frappe():
	for ruta in ARCHIVOS:
		if "reglas" in ruta.parts:
			for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
				nombres = (
					[a.name for a in nodo.names]
					if isinstance(nodo, ast.Import)
					else ([nodo.module or ""] if isinstance(nodo, ast.ImportFrom) else [])
				)
				assert not any(n.split(".")[0] == "frappe" for n in nombres), f"{ruta.name} importa frappe"
				assert not any(
					n.startswith(PAQUETE) and not n.startswith(f"{PAQUETE}.reglas") for n in nombres
				), f"{ruta.name} importa un módulo de la app que no es una regla"


def test_no_se_importa_la_app_dentro_de_una_funcion():
	"""Una importación dentro de una función esconde que dos módulos se necesitan mutuamente."""
	encontradas = {(_nombre(p), m) for p in ARCHIVOS for m, en_funcion in _importados(p) if en_funcion}
	assert not encontradas, f"Los módulos de la app se importan al inicio del archivo: {sorted(encontradas)}"


def test_los_modulos_no_se_importan_en_circulo():
	grafo = {m: set() for m in MODULOS}
	for p in ARCHIVOS:
		if _nombre(p):
			grafo[_nombre(p)] |= {m for m, _ in _importados(p)}
	terminados = set()

	def recorrer(modulo, camino):
		assert modulo not in camino, f"Importación en círculo: {' -> '.join([*camino, modulo])}"
		if modulo not in terminados:
			for siguiente in sorted(grafo[modulo]):
				recorrer(siguiente, [*camino, modulo])
			terminados.add(modulo)

	for modulo in sorted(grafo):
		recorrer(modulo, [])


# (archivo, código) de los mensajes que todavía están fuera de reglas/
MENSAJES_HEREDADOS = set()


def test_los_mensajes_con_codigo_estan_en_reglas():
	"""El texto de un mensaje DTE-XXX-00 se define en reglas/, donde tiene su prueba de texto exacto. Una descripción
	de función que empieza por el código no cuenta."""
	encontradas = {
		(_nombre(p), codigo)
		for p in ARCHIVOS
		if "reglas" not in p.parts
		for codigo in re.findall(r"""(?<!["'])["'](DTE-[A-Z]+-\d+): """, p.read_text(encoding="utf-8"))
	}
	_comparar(encontradas, MENSAJES_HEREDADOS, "Los mensajes con código DTE- se definen en reglas/")


# (archivo, nombre) que todavía cuenta cómo se construyó el conector
def test_los_nombres_no_cuentan_la_historia_de_la_construccion():
	"""Un nombre dice qué hace el código, no en qué etapa se escribió."""
	historia = re.compile(r"_entrega_[a-h]\b|\bparte \(?[a-h]\)?(?![\wáéíóú])|DeLaRevision")
	encontradas = {
		(str(p.relative_to(RAIZ)), texto)
		for p in sorted(APP.rglob("*.py"))
		for texto in historia.findall(p.read_text(encoding="utf-8"))
	}
	assert not encontradas, f"Los nombres no mencionan entregas, partes ni revisiones: {sorted(encontradas)}"


def test_las_pruebas_comparten_utilidades_no_modulos_de_prueba():
	"""El simulador del MH y las clases base viven en tests/simulador_mh.py y tests/utils.py: un módulo de pruebas
	no importa de otro, para que no nazca un segundo simulador."""
	prestadas = {
		str(p.relative_to(RAIZ))
		for p in sorted((APP / "tests").glob("test_*.py"))
		if re.search(
			r"^from erpnext_dte_sv\.tests\.test_|^class \w*(Simulador|Falso)\w*MH",
			p.read_text(encoding="utf-8"),
			re.M,
		)
	}
	assert not prestadas, f"Mover lo compartido a tests/utils.py o tests/simulador_mh.py: {sorted(prestadas)}"


def test_los_estados_se_escriben_una_sola_vez():
	"""Los estados del DTE viven en reglas/estados.py y los de un lote en reglas/contingencia.py: el resto del código
	usa esas constantes (un estado mal escrito no da error, deja un registro que nadie encuentra)."""
	propios = {
		"reglas.estados": r'"(Transmitiendo|Procesado|Descartado)"',
		"reglas.contingencia": r'"(Recibido por el MH|Envío sin respuesta|Rechazado completo|Consultado)"',
	}
	sueltos = {
		(_nombre(p), texto)
		for p in ARCHIVOS
		for dueno, patron in propios.items()
		if _nombre(p) != dueno
		for texto in re.findall(patron, p.read_text(encoding="utf-8"))
	}
	assert not sueltos, f"Usar la constante en vez del texto: {sorted(sueltos)}"


def test_los_tipos_de_linea_de_la_bitacora_estan_definidos():
	"""Cada tipo que el código anota en la bitácora está en reglas.bitacora.TIPOS (anotar() rechaza los demás)."""
	from erpnext_dte_sv.reglas.bitacora import TIPOS

	patron = re.compile(r'(?:anotar|anotar_aparte|_anotar_error)\(\s*"([^"]+)"')
	usados = {t for p in ARCHIVOS for t in patron.findall(p.read_text(encoding="utf-8"))}
	assert usados and usados <= TIPOS, f"Agregar a reglas.bitacora.TIPOS: {sorted(usados - TIPOS)}"


def test_la_funcion_que_hace_commit_lo_dice_en_su_docstring():
	"""Quien la llama dentro de una operación que debe guardarse entera necesita saberlo sin leer el cuerpo."""
	sin_decirlo = []
	for ruta in ARCHIVOS:
		arbol = ast.parse(ruta.read_text(encoding="utf-8"))
		funciones = [n for n in arbol.body if isinstance(n, ast.FunctionDef)]
		for clase in arbol.body:
			if isinstance(clase, ast.ClassDef):
				funciones += [n for n in clase.body if isinstance(n, ast.FunctionDef)]
		for f in funciones:
			confirma = any(
				isinstance(n, ast.Call) and ast.unparse(n.func) == "frappe.db.commit" for n in ast.walk(f)
			)
			if confirma and "commit" not in (ast.get_docstring(f) or "").lower():
				sin_decirlo.append(f"{_nombre(ruta)}.{f.name}")
	assert not sin_decirlo, f"Hacen commit y su docstring no lo dice: {sin_decirlo}"


def test_la_espera_del_sello_en_caja_es_la_que_muestra_formato_del_mh():
	from erpnext_dte_sv.reglas.respuesta import ESPERA_DEL_SELLO_EN_CAJA

	pantalla = (APP / "public" / "js" / "punto_de_venta.js").read_text(encoding="utf-8")
	assert f"const ESPERA_SELLO = {ESPERA_DEL_SELLO_EN_CAJA * 1000};" in pantalla


def test_un_codigo_con_constante_no_se_escribe_como_literal():
	"""Fuera de reglas/, el código DTE- que tiene constante (NOMBRE = "DTE-XXX-00") se usa por su nombre."""
	patron = re.compile(r'^[A-Z_0-9]+ = "(DTE-[A-Z]+-\d+)"$', re.M)
	con_constante = {
		c for p in ARCHIVOS if "reglas" in p.parts for c in patron.findall(p.read_text(encoding="utf-8"))
	}
	assert con_constante
	literales = sorted(
		(_nombre(p), c)
		for p in ARCHIVOS
		if "reglas" not in p.parts
		for c in con_constante
		if f'"{c}"' in p.read_text(encoding="utf-8")
	)
	assert not literales, f"Usa la constante de reglas/ en vez del literal: {literales}"


def test_ninguna_exencion_de_ruff_sobra():
	"""Cada regla exenta para un archivo en pyproject.toml calla al menos un aviso en ese archivo; si no, se borra."""
	exenciones = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"][
		"per-file-ignores"
	]
	salida = subprocess.run(
		[
			sys.executable,
			"-m",
			"ruff",
			"check",
			".",
			"--config",
			"lint.per-file-ignores = {}",
			"--output-format",
			"json",
			"--no-cache",
		],
		cwd=RAIZ,
		capture_output=True,
		text=True,
		check=False,
	).stdout
	avisos = {(Path(a["filename"]).relative_to(RAIZ).as_posix(), a["code"]) for a in json.loads(salida)}
	assert avisos
	sobran = sorted(
		(archivo, regla)
		for archivo, reglas in exenciones.items()
		if "*" not in archivo
		for regla in reglas
		if (archivo, regla) not in avisos
	)
	assert not sobran, f"Exenciones de ruff que ya no callan nada: bórralas de pyproject.toml: {sobran}"


def test_ningun_modulo_pasa_de_800_lineas():
	"""Un módulo que crece más se parte por responsabilidad."""
	largos = sorted(
		(_nombre(p), n) for p in ARCHIVOS if (n := len(p.read_text(encoding="utf-8").splitlines())) > 800
	)
	assert not largos, f"Módulos de más de 800 líneas: {largos}"


def test_cada_documento_de_origen_esta_conectado():
	"""Una fila nueva en reglas.configuracion.ORIGENES trae sola los hooks y los campos; estos tres lugares se
	escriben a mano y una omisión no daría error."""
	from erpnext_dte_sv.reglas.configuracion import (
		CONTRAPARTE,
		DOCTYPES_DE_ERPNEXT,
		DOCTYPES_DE_ORIGEN,
		DOCUMENTOS,
	)

	formulario = (APP / "public" / "js" / "documento_de_origen.js").read_text(encoding="utf-8")
	for doctype in DOCTYPES_DE_ORIGEN:
		assert doctype in CONTRAPARTE and doctype in DOCUMENTOS, doctype
	for doctype in DOCTYPES_DE_ERPNEXT:  # los del conector tienen su propio formulario
		assert re.search(rf'form\.on\("{doctype}", (dte_eventos|{{ \.\.\.dte_eventos)', formulario), doctype


def test_la_lista_de_asuetos_se_muestra_con_los_tipos_que_la_piden():
	"""La condición del formulario repite la constante: si cambia una, cambia la otra."""
	from erpnext_dte_sv.reglas.plazos import EN_DIAS_HABILES

	doctype = json.loads((APP / "dte_sv" / "doctype" / "emisor_dte" / "emisor_dte.json").read_text("utf-8"))
	campo = next(c for c in doctype["fields"] if c["fieldname"] == "lista_asuetos")
	assert tuple(re.findall(r'"(\d\d)"', campo["depends_on"])) == EN_DIAS_HABILES


def test_la_atribucion_de_claude_en_un_pr_se_reconoce():
	from tests_calidad.revisar_atribucion import hallada

	assert hallada("## Qué cambia\nEl conector emite la factura.") is None
	assert hallada("_Generated by [Claude Code](https://claude.ai/code)_")
	assert hallada('<!-- claude-projects-attribution: {"github_login":"santaclaritadlabs"} -->')
	assert hallada("_Requested by **Ernan** · [project thread](https://claude.ai/code/project/chan_x)_")
	assert hallada("fix: x\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
	assert hallada("fix: x\n\nClaude-Session: https://claude.ai/code/session_x")


@pytest.mark.parametrize(
	"texto",
	[
		"Made with Cursor",
		"Made with [Cursor](https://cursor.com)",
		"Made-with: Cursor",
		"fix: x\n\nCo-authored-by: Cursor <cursoragent@cursor.com>",
		"Made with Grok Build",
		"## Qué cambia\r\n\r\nGenerated with [Codex](https://openai.com/codex/).\r\n",
		"fix: x\n\nCo-authored-by: Codex <noreply@openai.com>",
		"https://chatgpt.com/codex/tasks/task_x",
		"> This pull request was created with GitHub Copilot",
		"Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>",
		"🤖 Generated with [Devin](https://devin.ai)",
		"Co-Authored-By: Devin <158243242+devin-ai-integration[bot]@users.noreply.github.com>",
		"Link to Devin session: https://app.devin.ai/sessions/x",
		"Co-authored-by: aider (openai/gpt-4o) <aider@aider.chat>",
		"Generated-by: Gemini CLI",
		"Assisted-by: GitHub Copilot",
	],
)
def test_la_atribucion_de_otra_herramienta_se_reconoce(texto):
	from tests_calidad.revisar_atribucion import hallada

	assert hallada(texto)


@pytest.mark.parametrize(
	"texto",
	[
		"Rechaza la atribución de Cursor, Codex, Copilot, Devin, Grok Build, Aider y Gemini CLI.",
		"Quita la línea Made with Cursor de los PR.",
		"Generated with Codex es la firma que se rechaza.",
		"El cursor del formulario queda en el campo NIT.",
		"Co-authored-by: Devin Pérez <devin@example.com>",
		"Co-authored-by: Devin <devin@example.com>",
	],
)
def test_mencionar_otra_herramienta_no_es_atribucion(texto):
	from tests_calidad.revisar_atribucion import hallada

	assert hallada(texto) is None


def test_la_atribucion_de_claude_se_quita_sin_tocar_el_resto():
	from tests_calidad.revisar_atribucion import limpiar

	cuerpo = "## Qué cambia\n\nEl conector emite la factura.\n\n---\n\nOtra sección."
	pie = "_Generated by [Claude Code](https://claude.ai/code)_"
	assert limpiar(cuerpo) == cuerpo
	assert limpiar(f"{cuerpo}\n\n---\n{pie}") == cuerpo
	assert limpiar(f"{cuerpo}\r\n\r\n---\r\n{pie}\r\n") == cuerpo
	encabezado = '<!-- claude-projects-attribution: {"github_login":"x"} -->\n'
	encabezado += "_Requested by **Ernan** · [project thread](https://claude.ai/code/project/chan_x)_\n\n"
	assert limpiar(encabezado + cuerpo) == cuerpo
	frase = "Quita la línea Generated by Claude Code de los PR."
	assert limpiar(frase) == frase


def test_las_pantallas_usan_los_colores_de_erpnext():
	"""Ni un código de color en lo que se ve dentro de ERPNext: así sigue el modo oscuro. Los PDF y las impresiones no cuentan."""
	pantallas = [
		a
		for carpeta in ("public", "dte_sv")
		for a in (APP / carpeta).rglob("*")
		if a.suffix in (".js", ".css", ".html")
	]
	color = re.compile(r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\b|\b(?:rgb|hsl)a?\(", re.IGNORECASE)
	assert pantallas
	assert [f"{a.name}: {m}" for a in pantallas for m in color.findall(a.read_text("utf-8"))] == []


def test_cada_estado_del_dte_tiene_su_color():
	"""La lista y el registro toman el color del DocType: el mismo de reglas/estados.py."""
	doctype = json.loads((APP / "dte_sv" / "doctype" / "dte" / "dte.json").read_text("utf-8"))
	assert {s["title"]: s["color"].lower() for s in doctype["states"]} == estados.COLOR
	assert set(estados.COLOR) == set(estados.ESTADOS)


def test_cada_estado_de_un_documento_recibido_tiene_su_color():
	ruta = APP / "dte_sv" / "doctype" / "documento_recibido" / "documento_recibido.json"
	doctype = json.loads(ruta.read_text("utf-8"))
	assert {s["title"]: s["color"].lower() for s in doctype["states"]} == recibidos.COLOR
	(estado,) = [c for c in doctype["fields"] if c["fieldname"] == "estado"]
	assert set(estado["options"].split("\n")) - {""} == set(recibidos.COLOR)


def _opciones(doctype, campo):
	ruta = APP / "dte_sv" / "doctype" / doctype / f"{doctype}.json"
	campos = json.loads(ruta.read_text("utf-8"))["fields"]
	return next(c["options"] for c in campos if c["fieldname"] == campo).split("\n")


def test_las_listas_de_las_aprobaciones_son_las_de_la_regla():
	r = aprobacion
	assert _opciones("quien_aprueba_dte", "que") == list(r.FILAS)
	assert _opciones("quien_aprueba_dte", "tipo_de_quien") == [r.PERSONA, r.ROL]
	assert _opciones("solicitud_de_aprobacion_dte", "que") == list(r.QUE)
	estados_ = _opciones("solicitud_de_aprobacion_dte", "estado")
	assert estados_ == [r.ESPERA, r.APROBADA, r.RECHAZADA, r.ANULADA]


def test_la_guia_del_agente_nombra_metodos_que_existen():
	guia = (RAIZ / "skills" / "facturar-dte" / "SKILL.md").read_text("utf-8")
	assert "skill://erpnext_dte_sv/facturar-dte/SKILL.md" in agentes.GUIA
	assert guia.startswith("---\nname: facturar-dte\ndescription: ")
	metodos = re.findall(r"`erpnext_dte_sv\.(\w+)\.(\w+)`", guia)
	assert metodos
	for modulo, metodo in metodos:
		assert f"\ndef {metodo}(" in (APP / f"{modulo}.py").read_text("utf-8"), metodo


# Los métodos que un usuario con el rol «Agente DTE» puede usar: leen, o escriben algo que él puede hacer solo.
METODOS_DE_UN_AGENTE = {
	"aprobacion": {"del_documento", "puede_resolver", "hay_en_pruebas"},
	"registros": {"articulos_de_la_caja"},
	"notas": {"de_la_factura", "nota_de_debito"},
	"recuperacion": {"registrar"},
	"entrega": {"del_documento", "acciones_del_dte", "reenviar", "ajustes_cambiaron", "leer_json"},
	"liquidacion": {"ofrece_el_mes_anterior"},
	"renta_cobro": {"del_cobro"},
	"renta_compra": {"del_pago"},
	"descarga": {"meses", "detalle", "bajar_indice", "bajar_zip"},
	"eventos": {
		"con_mandantes",
		"empresas_que_emiten",
		"empresa_exporta",
		"empresa_remite",
		"valores_propuestos",
		"borrador",
		"tope_de_items",
	},
	"retencion": {"submit", "aviso_al_validar", "filas_propuestas"},
	"carga": {"estado"},
	"carga_excel": {"descargar"},
	"deshacer": {"se_puede"},
	"caja": {"facturas_del_turno", "de_la_venta", "datos_del_cuadro"},
	"conexion": {"get_password"},
	"invalidacion": {"de_la_factura", "datos_del_cuadro", "facturas_de_reemplazo"},
	"correccion": {"datos_del_cuadro"},
	"recibidos": {"empresas", "subir", "agregar_pdf", "subir_pdf", "enlazar", "de_la_compra"},
	"recibidos_pdf": {"leer", "proponer", "pasar"},
	"numeracion_botones": {"comparar", "primeros_numeros", "series"},
	"personas": {
		"propuestas",
		"tipos_configurados",
		"se_retiene_a_no_inscritos",
		"se_calcula_la_renta",
		"campos_por_tipo",
	},
	"archivos": {"descargar"},
	"panel": {"por_atender", "inicio", "buscar"},
	"conciliacion": {"cierre"},
	"contingencia_botones": {"resumen_emisor", "resumen_contingencia"},
	"constancia_renta": {"del_documento", "de_la_constancia"},
	"relacionados": {"aviso_al_validar"},
	"dte_sv.doctype.donacion_recibida_dte.donacion_recibida_dte": {"borrador"},
	"dte_sv.doctype.emisor_dte.emisor_dte": {"tipos_propuestos", "tipos_soportados"},
	"dte_sv.doctype.liquidacion_a_mandante_dte.liquidacion_a_mandante_dte": {"traer_documentos"},
	"dte_sv.doctype.punto_de_venta_dte.punto_de_venta_dte": {"tipos_del_emisor"},
}


def test_cada_metodo_dice_si_lo_puede_usar_un_agente():
	"""Un método nuevo empieza por agentes.solo_personas() o agentes.pide_aprobacion(), o se agrega a la lista."""
	abiertos = {}
	for ruta in ARCHIVOS:
		for f in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
			if not isinstance(f, ast.FunctionDef) or "frappe.whitelist" not in " ".join(
				ast.unparse(d) for d in f.decorator_list
			):
				continue
			llamadas = {ast.unparse(n.func) for n in ast.walk(f) if isinstance(n, ast.Call)}
			if not llamadas & {
				"agentes.solo_personas",
				"agentes.pide_aprobacion",
				"solo_personas",
				"frappe.only_for",
			}:
				abiertos.setdefault(_nombre(ruta), set()).add(f.name)
	assert abiertos == METODOS_DE_UN_AGENTE
