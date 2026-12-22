"""Quita de la descripción del PR la atribución automática de Claude y falla si queda en otra parte del PR.

La de otras herramientas (Cursor, Codex, Copilot...) no la quita: solo falla.

Uso en CI: PR=<número> python tests_calidad/revisar_atribucion.py
Lee GITHUB_REPOSITORY."""

import json
import os
import re
import subprocess
import sys

HERRAMIENTA = (
	r"(?:Cursor(?: Agent)?|Grok Build|(?:OpenAI )?Codex|(?:GitHub )?Copilot|Devin(?: AI)?|Aider|Gemini CLI)"
)

# Las demás herramientas se buscan como línea completa, trailer o enlace de sesión: mencionarlas en una frase no falla.
ATRIBUCION = re.compile(
	r"claude-projects-attribution"
	r"|Generated (?:by|with) \[?Claude Code"
	r"|Requested by \*\*.+\*\* · \[project thread\]\(https://claude\.ai/code/"
	r"|Co-Authored-By:.*(?:Claude|@anthropic\.com)"
	r"|Claude-Session:"
	r"|https://claude\.ai/code/session_"
	r"|^[> \t_*🤖]*(?:This pull request was )?(?:Generated|Made|Created) (?:by|with) "
	rf"(?:{HERRAMIENTA}|\[{HERRAMIENTA}\]\([^)\s]*\))[ \t._*]*\r?$"
	rf"|^(?:Generated-by|Made-with|Assisted-by):[ \t]*{HERRAMIENTA}\b"
	# Devin también es nombre de persona: como coautor se reconoce por el correo de su bot.
	rf"|^Co-Authored-By:[ \t]*(?!Devin <){HERRAMIENTA}(?: \([^)]*\))? <"
	r"|^Co-Authored-By:.*(?:cursoragent@cursor\.com|@openai\.com|@aider\.chat"
	r"|\+Copilot@users\.noreply|devin-ai-integration)"
	r"|^[> \t_*]*Link to Devin (?:session|run)\b"
	r"|https://(?:chatgpt\.com/codex/tasks/|cursor\.com/(?:agents/|background-agent)|app\.devin\.ai/sessions/)",
	re.I | re.M,
)

# Solo líneas que son atribución de principio a fin, con la raya que las separa: una frase que la mencione no se borra.
LINEAS = re.compile(
	r"(?:^---+\s*)?^(?:"
	r"<!-- claude-projects-attribution:.*-->"
	r"|_?(?:🤖 )?Generated (?:by|with) (?:Claude Code|\[Claude Code\]\([^)\s]*\))_?"
	r"|_?Requested by \*\*.+\*\* · \[project thread\]\([^)\s]*\)_?"
	r"|Co-Authored-By:.*(?:Claude|@anthropic\.com).*"
	r"|Claude-Session:.*"
	r"|https://claude\.ai/code/session_\S*"
	r")\s*$",
	re.I | re.M,
)


def hallada(texto):
	"""El fragmento de atribución, o None si el texto está limpio."""
	m = ATRIBUCION.search(texto or "")
	return m.group(0) if m else None


def limpiar(texto):
	"""El texto sin las líneas de atribución; si no trae ninguna, el mismo texto."""
	limpio, quitadas = LINEAS.subn("", texto)
	return limpio.strip() if quitadas else texto


def _gh_json(ruta):
	salida = subprocess.check_output(["gh", "api", ruta, "--paginate"], text=True)
	return json.loads(salida) if salida.strip() else []


def main():
	repo = os.environ["GITHUB_REPOSITORY"]
	numero = os.environ["PR"]
	pr = _gh_json(f"repos/{repo}/pulls/{numero}")
	descripcion = pr.get("body") or ""
	limpia = limpiar(descripcion)
	if limpia != descripcion:
		orden = [
			"gh",
			"api",
			"-X",
			"PATCH",
			f"repos/{repo}/pulls/{numero}",
			"--silent",
			"-f",
			f"body={limpia}",
		]
		# Sin permiso de escritura (PR desde un fork) la descripción sigue igual y la revisión de abajo la rechaza.
		if subprocess.run(orden, check=False).returncode == 0:
			descripcion = limpia
			print("Se quitó la atribución automática de Claude de la descripción.")
	partes = [("título", pr.get("title")), ("descripción", descripcion)]
	partes += [
		(f"commit {c['sha'][:7]}", c["commit"]["message"])
		for c in _gh_json(f"repos/{repo}/pulls/{numero}/commits")
	]
	partes += [("comentario", c.get("body")) for c in _gh_json(f"repos/{repo}/issues/{numero}/comments")]
	partes += [("revisión", r.get("body")) for r in _gh_json(f"repos/{repo}/pulls/{numero}/reviews")]
	partes += [
		("comentario de revisión", c.get("body")) for c in _gh_json(f"repos/{repo}/pulls/{numero}/comments")
	]
	hallados = [(donde, texto) for donde, cuerpo in partes if (texto := hallada(cuerpo))]
	if not hallados:
		return 0
	print("Quita la atribución automática del PR:")
	for donde, texto in hallados:
		print(f"  {donde}: {texto}")
	return 1


if __name__ == "__main__":
	sys.exit(main())
