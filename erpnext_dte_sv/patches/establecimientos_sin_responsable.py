"""Al actualizar a la entrega de contingencia (ESP-008): DTE-CONT-09 una vez si hay establecimientos sin responsable."""

from erpnext_dte_sv import contingencia


def execute():
	contingencia.avisar_sin_responsable()
