"""Los cambios de precios o de datos fiscales que propone un agente (ESP-018): en ERPNext no tienen borrador, así que esperan en la
solicitud y se guardan con los permisos de quien aprueba. Un cambio es {doctype, name (vacío si es nuevo), valores: {campo: valor}}."""

import frappe
from frappe.model import no_value_fields, numeric_fieldtypes, table_fields

from erpnext_dte_sv.reglas import aprobacion as reglas
from erpnext_dte_sv.reglas.agentes import ROL

PRECIO = "Item Price"


def leer(cambios):
	"""Los que mandó el agente, uno por registro, si se pueden proponer y si puede leer lo que cambian."""
	unidos = {}
	for i, c in enumerate(frappe.parse_json(cambios) or []):
		doctype, name = c["doctype"], c.get("name")
		suyo = unidos.setdefault((doctype, name or i), {"doctype": doctype, "name": name, "valores": {}})
		suyo["valores"] |= c["valores"]
	salida = [c for c in unidos.values() if c["valores"]]
	clase, mensaje = reglas.clase_de_los_cambios([c["doctype"] for c in salida])
	if mensaje:
		frappe.throw(mensaje)
	for c in salida:
		_revisar_lectura(c)
		for campo in c["valores"]:
			_revisar_campo(c["doctype"], campo)
	return clase, salida


def _revisar_lectura(c):
	"""En ERPNext, quien vende o compra ve los precios en sus documentos, pero no puede leer Item Price: vale el permiso de su lista."""
	if c["doctype"] == PRECIO:
		lista = c["valores"].get("price_list") or frappe.db.get_value(PRECIO, c["name"], "price_list")
		frappe.has_permission("Price List", "read", lista, throw=True)
	else:
		frappe.has_permission(c["doctype"], "read", c["name"], throw=True)


@frappe.whitelist()
def precios(price_list, item_code=None):
	"""Los precios de una lista, con el nombre de cada registro, para que un agente proponga cambiarlos."""
	frappe.only_for(ROL)
	frappe.has_permission("Price List", "read", price_list, throw=True)
	return frappe.get_all(
		PRECIO,
		filters={"price_list": price_list, **({"item_code": item_code} if item_code else {})},
		fields=[
			"name",
			"item_code",
			"uom",
			"price_list_rate",
			"currency",
			"valid_from",
			"valid_upto",
			"customer",
			"supplier",
		],
		order_by="item_code",
	)


def _revisar_campo(doctype, campo):
	df = frappe.get_meta(doctype).get_field(campo)
	sirve = df and not df.read_only and (df.fieldtype in table_fields or df.fieldtype not in no_value_fields)
	if not sirve or df.fieldtype == "Password":
		frappe.throw(reglas.msg_no_se_propone(_en_espanol(df.label) if df else campo))


def _documento(c):
	return frappe.get_doc(c["doctype"], c["name"]) if c["name"] else frappe.new_doc(c["doctype"])


def puede_guardarlos(usuario, cambios):
	return all(
		frappe.has_permission(c["doctype"], "write" if c["name"] else "create", c["name"], user=usuario)
		for c in cambios
	)


def aplicar(cambios):
	"""Los guarda con las revisiones y los permisos de siempre."""
	for c in cambios:
		doc = _documento(c)
		for campo in c["valores"]:
			# Frappe descarta sin avisar lo que escribe quien no tiene ese nivel de permiso.
			if not doc.has_permlevel_access_to(campo, permission_type="write"):
				raise frappe.PermissionError(f"{c['doctype']}.{campo}")
		doc.update(c["valores"])
		doc.save()


def anteriores(cambios):
	"""Lo que valen hoy los campos que cambian. Si al aprobar es otra cosa, la solicitud se anula."""
	return [
		[frappe.as_json(doc.get(campo)) for campo in sorted(c["valores"])] if c["name"] else None
		for c in cambios
		for doc in (_documento(c),)
	]


# --- Lo que ve quien aprueba ---


def filas(cambios):
	"""Una por cambio, con los registros que más cambian primero."""
	grupos = []
	for i, c in enumerate(cambios, 1):
		doc = _documento(c)
		propuesto = _documento(c).update(c["valores"])
		registro = _registro(doc) if c["name"] else f"{_en_espanol(c['doctype'])} · nuevo {i}"
		tamano, suyas = 0, []
		for campo, nuevo in c["valores"].items():
			antes = doc.get(campo) if c["name"] else None
			tamano = max(tamano, reglas.variacion(antes, nuevo))
			suyas.append(
				{
					"registro": registro,
					"campo": _en_espanol(doc.meta.get_label(campo)),
					"anterior": _texto(doc, campo) if c["name"] else "",
					"nuevo": _texto(propuesto, campo),
				}
			)
		grupos.append((tamano, suyas))
	return [fila for _, suyas in sorted(grupos, key=lambda g: -g[0]) for fila in suyas]


def _en_espanol(texto):
	"""El usuario del agente puede estar en otro idioma: la solicitud la lee una persona."""
	return frappe._(texto, lang="es")


def _registro(doc):
	if doc.doctype == PRECIO:
		partes = (doc.item_code, doc.price_list, doc.uom)
	else:
		partes = dict.fromkeys((_en_espanol(doc.doctype), doc.get_title(), doc.name))
	return " · ".join(p for p in partes if p)


def _texto(doc, campo):
	df, valor = doc.meta.get_field(campo), doc.get(campo)
	if df.fieldtype in table_fields:
		return "\n".join(_linea(fila) for fila in valor)
	if df.fieldtype == "Check":
		return "Sí" if frappe.utils.cint(valor) else "No"
	if df.fieldtype in numeric_fieldtypes:
		return doc.get_formatted(campo)
	return frappe.utils.cstr(valor)


def _linea(fila):
	campos = [df for df in fila.meta.fields if df.fieldtype not in no_value_fields and fila.get(df.fieldname)]
	return ", ".join(f"{_en_espanol(df.label)}: {_texto(fila, df.fieldname)}" for df in campos)
