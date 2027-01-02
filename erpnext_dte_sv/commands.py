"""Comandos de bench del conector."""

import click
import frappe
from frappe.commands import get_site, pass_context

from erpnext_dte_sv import copia_configuracion


@click.command("dte-copiar-configuracion")
@click.option("--con-productos", is_flag=True, help="Incluye los productos y sus precios generales.")
@pass_context
def dte_copiar_configuracion(context, con_productos):
	"""Saca la configuración del sitio, sin clientes, facturas ni contraseñas, para crear otro sitio."""
	with frappe.init_site(get_site(context)):
		frappe.connect()
		rutas, textos, fuera = copia_configuracion.copiar(con_productos=con_productos)
	click.secho("Textos que pasaron. Revisa que no tengan datos personales:", bold=True)
	for linea in textos:
		click.echo(f"  {linea}")
	click.secho("\nLo que no pasó:", bold=True)
	for nombre, cantidad in sorted(fuera.items()):
		click.echo(f"  {nombre}: {cantidad}")
	click.secho("\nArchivos. Descárgalos con un usuario System Manager y bórralos al terminar:", bold=True)
	for ruta in rutas:
		click.echo(f"  {ruta}  (en el navegador: /backups/{ruta.name})")


commands = [dte_copiar_configuracion]
