"""ESP-018: un agente que se conecta por el MCP recibe la dirección de su guía."""

from erpnext_dte_sv.install import anunciar_guia


def execute():
	anunciar_guia()
