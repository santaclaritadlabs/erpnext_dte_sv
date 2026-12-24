"""ESP-005: el distrito va junto a la ciudad, así que la sección «Facturación electrónica (MH)» de la dirección queda vacía."""

import frappe


def execute():
	frappe.delete_doc("Custom Field", "Address-dte_seccion", ignore_missing=True)
