"""Compara un sitio creado con «dte-copiar-configuracion» con el original, y comprueba que no trajo datos.

Uso en CI: bench --site COPIA execute erpnext_dte_sv.tests.comparar_copia.comparar --kwargs "{'origen': 'SITIO'}" """

import frappe

from erpnext_dte_sv.reglas import copia_configuracion as reglas

IGUALES = (
	"Account|Client Script|Company|Cost Center|Custom DocPerm|Custom Field|Customer Group|Distrito MH|Fiscal Year|Holiday|"
	"Holiday List|Item Tax Template|Letter Head|Mode of Payment|Mode of Payment Account|POS Payment Method|Payment Term|"
	"Price List|Print Format|Property Setter|Punto de Venta DTE|Report|Role|Role Profile|Sales Taxes and Charges|"
	"Sales Taxes and Charges Template|Terms and Conditions|Territory|Tipo DTE Emisor|Tributo MH|UOM|Warehouse|Workspace"
).split("|")
VACIOS = (
	"Customer|Supplier|Contact|Employee|Sales Invoice|Purchase Invoice|Payment Entry|GL Entry|DTE|Correlativo DTE|"
	"Bitacora DTE|Email Account|Communication|Email Queue"
).split("|")
SIN_COMPARAR = {"owner", "modified_by", "creation", "modified", *reglas.VALORES["Company"]}


def _filas(doctype):
	"""La tabla, sin las columnas que la copia cambia a propósito."""
	filas = frappe.db.sql(f"select * from `tab{doctype}`", as_dict=True)
	if frappe.get_meta(doctype).istable:
		padres = reglas.permitidos((), con_productos=True)
		filas = [f for f in filas if f.parenttype in padres]
	return {
		f.name: {k: str(v) for k, v in f.items() if k not in SIN_COMPARAR and not k.startswith("_")}
		for f in filas
	}


def _leer(sitio):
	frappe.init(sitio, force=True)
	frappe.connect()
	return {d: _filas(d) for d in IGUALES}


def comparar(origen):
	copia = frappe.local.site
	original, copiado = _leer(origen), _leer(copia)
	errores = []
	for doctype in IGUALES:
		antes, ahora = original[doctype], copiado[doctype]
		distintas = {n: [c for c in f if f[c] != ahora[n].get(c)] for n, f in antes.items() if n in ahora}
		distintas = {n: campos for n, campos in distintas.items() if campos}
		if antes.keys() != ahora.keys() or distintas:
			errores.append(
				f"{doctype}: {sorted(antes.keys() ^ ahora.keys())[:5]} {list(distintas.items())[:5]}"
			)
	errores += [f"{d}: trajo {n}" for d in VACIOS if (n := frappe.db.count(d))]
	if frappe.db.sql("select count(*) from `__Auth` where doctype != 'User' or name != 'Administrator'")[0][
		0
	]:
		errores.append("__Auth: trajo contraseñas")
	frappe.set_user("Administrator")
	for doctype in reglas.UNICOS:
		frappe.get_doc(doctype).save()
	frappe.db.rollback()
	assert not errores, "\n".join(errores)
	print("La copia tiene la misma configuración y ningún dato.")
