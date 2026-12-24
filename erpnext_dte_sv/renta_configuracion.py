"""Configuración de la retención de renta (ESP-016): las categorías y los grupos de retención de ERPNext, los convenios y el
grupo de cada proveedor."""

import json

import frappe
from frappe import _dict
from frappe.utils import cint, escape_html, flt, get_link_to_form, getdate, today

from erpnext_dte_sv import datos
from erpnext_dte_sv.reglas import catalogos, formatos, renta

CONVENIO = "Convenio de doble tributacion"
CATEGORIA, GRUPO = "Tax Withholding Category", "Tax Withholding Group"
DOMICILIADO, PARAISO, MOTIVO = "dte_domiciliado", "dte_paraiso_fiscal", "dte_motivo_paraiso"
PROPUESTO, RAZON = "dte_paraiso_propuesto", "dte_razon_paraiso"
CON_CONVENIO, CERTIFICADO = "dte_aplica_convenio", "dte_certificado_residencia"
EMISION, VENCE, GRUPO_DEL_PROVEEDOR = "dte_certificado_emision", "dte_certificado_hasta", "dte_grupo_renta"
# Los que el conector vuelve a escribir en el proveedor cuando cambia su dirección o al activar el cálculo.
CALCULADOS = (PARAISO, MOTIVO, PROPUESTO, RAZON, CON_CONVENIO, GRUPO_DEL_PROVEEDOR)
CARGADOS = "dte_sv_convenios_cargados"
LISTA_REVISADA = "dte_sv_lista_de_paraisos"


def alguna_empresa_calcula():
	return bool(frappe.db.exists("Emisor DTE", {"activo": 1, "calcular_renta": 1}))


def calcula(empresa):
	return bool(
		empresa and frappe.db.exists("Emisor DTE", {"name": empresa, "activo": 1, "calcular_renta": 1})
	)


# --- Países y convenios ---


def codigo_del_pais(pais):
	return ((pais and frappe.get_cached_value("Country", pais, "code")) or "").upper()


def nombre_del_pais(pais):
	"""En español, como lo nombra el catálogo del MH."""
	return frappe.db.get_value("Pais MH", codigo_del_pais(pais), "nombre") or pais


def convenio_vigente(pais, fecha):
	"""El convenio con ese país si rige en la fecha, o None."""
	if not pais or not frappe.db.exists(CONVENIO, pais):
		return None
	convenio = frappe.get_cached_doc(CONVENIO, pais)
	hasta = convenio.hasta and getdate(convenio.hasta)
	rige = getdate(convenio.desde) <= getdate(fecha) and (not hasta or getdate(fecha) <= hasta)
	return convenio if rige else None


def tasas_del_convenio(convenio):
	"""{tipo de renta: (tasa, artículo)} como las pide renta.tasa."""
	return {
		f.tipo_de_renta: (flt(f.tasa), f"convenio con {convenio.nombre}, {f.articulo}")
		for f in convenio.tasas
	}


def cargar_convenios():
	"""Los que trae el conector, una sola vez: después manda lo que edite el técnico."""
	cargados = json.loads(frappe.db.get_default(CARGADOS) or "[]")
	for fila in json.loads((catalogos.CARPETA / "convenios.json").read_text(encoding="utf-8")):
		if fila["pais"] in cargados:
			continue
		if not frappe.db.exists(CONVENIO, fila["pais"]):
			frappe.get_doc({"doctype": CONVENIO, **fila}).insert(ignore_permissions=True)
		cargados.append(fila["pais"])
	frappe.db.set_default(CARGADOS, json.dumps(cargados))


# --- Categorías y grupos de ERPNext ---


def crear_grupo(nombre):
	if not frappe.db.exists(GRUPO, nombre):
		frappe.get_doc({"doctype": GRUPO, "group_name": nombre}).insert(ignore_permissions=True)


def _cuentas():
	"""La de cada empresa que la eligió, aunque ya no calcule: sus compras anteriores se pueden devolver."""
	return frappe.get_all(
		"Emisor DTE",
		filters={"cuenta_renta_retenida": ["is", "set"]},
		fields=["empresa as company", "cuenta_renta_retenida as account"],
		order_by="empresa",
	)


def reponer_categoria(doc, method=None):
	"""Las categorías del conector llevan siempre las tasas de la ley, sin umbrales, y la cuenta del Emisor DTE: con los umbrales
	desactivados por casilla, ERPNext no revierte la renta en una devolución."""
	tipo = next((t for t in renta.TASAS if renta.nombre_de_la_categoria(t) == doc.name), None)
	if not tipo:
		return
	tasas = {g: renta.tasa(tipo, g)[0] for g in renta.GRUPOS}
	for pais in frappe.get_all(CONVENIO, pluck="name", order_by="name"):
		convenio = frappe.get_cached_doc(CONVENIO, pais)
		tasas[convenio.grupo] = renta.tasa(tipo, renta.NO_DOMICILIADO, tasas_del_convenio(convenio))[0]
	desde, hasta = renta.VIGENCIA_DE_LAS_TASAS
	doc.update(
		{
			"category_name": doc.name,
			"tax_deduction_basis": "Net Total",
			"tax_on_excess_amount": 0,
			"round_off_tax_amount": 0,
			"disable_cumulative_threshold": 0,
			"disable_transaction_threshold": 0,
			"rates": [
				{"tax_withholding_group": g, "tax_withholding_rate": t, "from_date": desde, "to_date": hasta}
				for g, t in tasas.items()
			],
			"accounts": _cuentas(),
		}
	)


def preparar():
	"""Crea o pone al día los grupos y las categorías. Sin una empresa con su cuenta no hay nada que preparar."""
	if not _cuentas():
		return
	for nombre in renta.GRUPOS:
		crear_grupo(nombre)
	for nombre in map(renta.nombre_de_la_categoria, renta.TASAS):
		if frappe.db.exists(CATEGORIA, nombre):
			frappe.get_doc(CATEGORIA, nombre).save(ignore_permissions=True)
		else:
			doc = frappe.new_doc(CATEGORIA)
			doc.name = nombre
			doc.insert(ignore_permissions=True)


def emisor_guardado(emisor):
	"""Al activar el cálculo o cambiar su cuenta: las categorías ahora, y los proveedores que ya existían después de guardar."""
	if not (emisor.has_value_changed("calcular_renta") or emisor.has_value_changed("cuenta_renta_retenida")):
		return
	preparar()
	if emisor.calcular_renta and emisor.has_value_changed("calcular_renta"):
		frappe.enqueue(
			"erpnext_dte_sv.renta_configuracion.actualizar_proveedores",
			queue="long",
			enqueue_after_commit=True,
		)


# --- El proveedor ---


def situacion(doc, fecha=None):
	"""Lo que la dirección principal del proveedor dice de su renta, hoy o en esa fecha: si la ficha ofrece cada casilla, lo que se
	propone y por qué."""
	fecha = getdate(fecha or today())
	direccion = datos.direccion_principal(doc)
	pais, estado = (direccion and frappe.db.get_value("Address", direccion, ["country", "state"])) or (
		None,
		None,
	)
	codigo, domiciliado = codigo_del_pais(pais), cint(doc.get(DOMICILIADO))
	convenio = convenio_vigente(pais, fecha)
	ofrece = renta.ofrece_paraiso(codigo, domiciliado=domiciliado, con_convenio=convenio)
	salida = _dict(
		pais=pais and nombre_del_pais(pais),
		codigo=codigo,
		estado=estado,
		convenio=convenio.nombre if convenio and not domiciliado else None,
		ofrece_paraiso=ofrece,
		propuesto=0,
		razon=None,
		lugar=None,
		ano=None,
		en_parte=False,
	)
	if ofrece:
		lista = renta.lista_del_ano(renta.listas(), fecha.year)
		propuesto, salida.razon = renta.paraiso_propuesto(lista, codigo, salida.pais, estado)
		salida.update(
			propuesto=cint(propuesto),
			en_parte=codigo in lista["partes"],
			lugar=renta.lugar_en_la_lista(lista, codigo, estado),
			ano=lista["ano"],
		)
	return salida


def para_retener(proveedor, fecha):
	"""El grupo de ERPNext con que se le retiene en esa fecha (grupo_de_erpnext) y lo que renta_compra.motivo pide de quién es."""
	s, grupo = situacion(proveedor, fecha), _grupo(proveedor)
	quien = _dict(
		s,
		grupo=grupo,
		grupo_de_erpnext=grupo,
		tasas=None,
		hasta=_fecha(proveedor, VENCE),
		motivo=proveedor.get(MOTIVO),
		asistencia=s.codigo in renta.ASISTENCIA,
	)
	vigente = renta.certificado_vigente(
		proveedor.get(CERTIFICADO), _fecha(proveedor, EMISION), quien.hasta, getdate(fecha)
	)
	if s.convenio and cint(proveedor.get(CON_CONVENIO)) and vigente:
		convenio = convenio_vigente(datos.pais(proveedor), fecha)
		quien.update(grupo_de_erpnext=convenio.grupo, tasas=tasas_del_convenio(convenio))
	return quien


def es_grupo_del_conector(nombre):
	return nombre in renta.GRUPOS or bool(nombre and frappe.db.exists(CONVENIO, {"grupo": nombre}))


def validar_proveedor(doc):
	"""La casilla del paraíso fiscal, el certificado del convenio y el grupo."""
	s = situacion(doc)
	_poner_paraiso(doc, s, doc.get_doc_before_save())
	if doc.get(PARAISO) != s.propuesto and not doc.get(MOTIVO):
		datos.error(renta.error_sin_motivo(escape_html(s.razon)))
	if not s.convenio:
		doc.set(CON_CONVENIO, 0)
	if cint(doc.get(CON_CONVENIO)):
		emision, vence = _fecha(doc, EMISION), _fecha(doc, VENCE)
		datos.error(renta.error_certificado(s.convenio, doc.get(CERTIFICADO), emision, vence))
		doc.set(VENCE, vence or renta.vence_propuesto(emision))
	_poner_grupo(doc)


def _fecha(doc, campo):
	return doc.get(campo) and getdate(doc.get(campo))


def _poner_paraiso(doc, s, antes):
	if antes:
		valor = formatos.tras_un_cambio(
			cint(doc.get(PARAISO)),
			guardado=cint(antes.get(PARAISO)),
			propuesto_antes=cint(antes.get(PROPUESTO)),
			propuesto=s.propuesto,
		)
	else:
		# Sin motivo, una casilla vacía es la que nadie tocó.
		valor = cint(doc.get(PARAISO)) or (0 if doc.get(MOTIVO) else s.propuesto)
	if not s.ofrece_paraiso:
		valor = 0
	doc.update({PARAISO: valor, PROPUESTO: s.propuesto, RAZON: s.razon})
	if valor == s.propuesto:
		doc.set(MOTIVO, None)


def _grupo(proveedor):
	return renta.grupo(
		datos.tipo_de_persona(proveedor),
		domiciliado=cint(proveedor.get(DOMICILIADO)),
		paraiso=cint(proveedor.get(PARAISO)),
	)


def _poner_grupo(doc):
	grupo = _grupo(doc)
	doc.set(GRUPO_DEL_PROVEEDOR, grupo if frappe.db.exists(GRUPO, grupo) else None)


def _cambio(doc, antes, *campos):
	return not antes or any((antes.get(c) or None) != (doc.get(c) or None) for c in campos)


def _avisos_de_la_direccion(doc, s, antes):
	if not s.ofrece_paraiso or not _cambio(doc, antes, PARAISO, RAZON, DOMICILIADO):
		return
	nombre = escape_html(doc.supplier_name)
	if antes and antes.get(MOTIVO) and doc.get(MOTIVO) and _cambio(doc, antes, RAZON):
		datos.aviso(renta.aviso_contradice(nombre, escape_html(s.razon), escape_html(doc.get(MOTIVO))))
	if s.en_parte and not doc.get(PARAISO):
		datos.aviso(renta.aviso_constitucion(escape_html(s.estado or ""), s.pais))


def aviso_persona_como_empresa(proveedor):
	return renta.aviso_persona_como_empresa(
		escape_html(proveedor.supplier_name),
		datos.tipo_de_persona(proveedor),
		domiciliado=proveedor.get(DOMICILIADO),
		documento=proveedor.get("dte_tipo_documento_identificacion"),
		nrc=proveedor.get("dte_nrc"),
	)


def _recalcular(doc):
	"""Pone al día un proveedor ya guardado, sin pasar por su guardado, porque cambió su dirección o se activó el cálculo. Lo que
	eligió una persona se queda. Devuelve su situación y cómo estaba."""
	s, antes = situacion(doc), frappe.get_doc(doc.doctype, doc.name)
	doc.update({c: antes.get(c) for c in CALCULADOS})
	_poner_paraiso(doc, s, antes)
	if not s.convenio:
		doc.set(CON_CONVENIO, 0)
	_poner_grupo(doc)
	doc.db_set({c: doc.get(c) for c in CALCULADOS}, update_modified=False)
	return s, antes


def proveedor_guardado(doc):
	"""La dirección de la creación rápida nace después de validar el proveedor: uno nuevo se recalcula."""
	s, antes = _recalcular(doc) if doc.flags.in_insert else (situacion(doc), doc.get_doc_before_save())
	if not alguna_empresa_calcula():
		return
	_avisos_de_la_direccion(doc, s, antes)
	de_la_persona = ("supplier_type", "dte_nrc", "dte_tipo_documento_identificacion", DOMICILIADO)
	if doc.flags.in_insert or _cambio(doc, antes, *de_la_persona):
		datos.aviso(aviso_persona_como_empresa(doc))


def proveedores_de_la_direccion(direccion):
	"""Los proveedores que tienen esta dirección como principal."""
	nombres = {fila.link_name for fila in direccion.links if fila.link_doctype == "Supplier"}
	proveedores = [frappe.get_doc("Supplier", n) for n in sorted(nombres)]
	return [p for p in proveedores if datos.direccion_principal(p) == direccion.name]


def direccion_guardada(proveedor):
	"""La dirección principal de un proveedor se guarda aparte de su ficha."""
	s, antes = _recalcular(proveedor)
	if alguna_empresa_calcula():
		_avisos_de_la_direccion(proveedor, s, antes)


def actualizar_proveedores():
	"""Trabajo en segundo plano, al activar el cálculo: la casilla propuesta y el grupo de los proveedores que ya existían."""
	for nombre in frappe.get_all("Supplier", pluck="name"):
		_recalcular(frappe.get_doc("Supplier", nombre))


# --- Trabajos diarios ---


def revisar_certificados():
	"""DTE-RENTA-15: una vez cuando faltan 30 días o menos y otra cuando ya venció."""
	if not alguna_empresa_calcula():
		return
	for p in frappe.get_all(
		"Supplier", filters={CON_CONVENIO: 1, "disabled": 0, VENCE: ["is", "set"]}, pluck="name"
	):
		proveedor = frappe.get_doc("Supplier", p)
		convenio = situacion(proveedor).convenio
		aviso = convenio and renta.aviso_certificado(
			escape_html(proveedor.supplier_name), convenio, _fecha(proveedor, VENCE), getdate(today())
		)
		if aviso and not frappe.db.exists("Notification Log", {"subject": aviso[0], "document_name": p}):
			datos.avisar(datos.administradores(), *aviso, "Supplier", p)


def revisar_lista_nueva():
	"""DTE-RENTA-12: el primer día en que rige una lista del MH que el conector no había usado en este sitio."""
	ano = getdate(today()).year
	lista = renta.lista_del_ano(renta.listas(), ano)
	revisada = cint(frappe.db.get_default(LISTA_REVISADA))
	if revisada == lista["ano"]:
		return
	frappe.db.set_default(LISTA_REVISADA, lista["ano"])
	if not revisada or not alguna_empresa_calcula():
		return
	cambian, a_mano = [], []
	for nombre in frappe.get_all("Supplier", filters={DOMICILIADO: 0, "disabled": 0}, pluck="name"):
		proveedor = frappe.get_doc("Supplier", nombre)
		enlace = get_link_to_form("Supplier", nombre, escape_html(proveedor.supplier_name))
		if proveedor.get(MOTIVO):
			a_mano.append(enlace)
		elif situacion(proveedor).propuesto != cint(proveedor.get(PROPUESTO)):
			cambian.append(enlace)
	if texto := renta.aviso_lista_nueva(lista, cambian, a_mano):
		datos.avisar(datos.administradores(), renta.ASUNTO_LISTA_NUEVA, texto)


# --- «Formato del MH» ---


def formato_del_mh():
	"""El grupo «Retención de renta», armado con las constantes que usa el conector."""
	lista = renta.lista_del_ano(renta.listas(), getdate(today()).year)
	filas = [
		(
			tipo,
			"; ".join(
				f"{g} {t:g} %{f' ({articulo})' if articulo else ''}" for g, (t, articulo) in por_grupo.items()
			),
		)
		for tipo, por_grupo in renta.TASAS.items()
	]
	filas += [
		(
			f"Paraísos fiscales, lista del MH para {lista['ano']} ({lista['guia']}): países y territorios completos",
			", ".join(sorted(lista["completos"].values())),
		),
		(
			"Países que esa lista nombra solo en parte",
			", ".join(p for x in lista["partes"].values() for p in x),
		),
	]
	for pais in frappe.get_all(CONVENIO, pluck="name", order_by="name"):
		convenio = frappe.get_cached_doc(CONVENIO, pais)
		filas.append(
			(
				f"Convenio con {convenio.nombre}, desde el {getdate(convenio.desde):%d/%m/%Y}",
				"; ".join(f"{f.tipo_de_renta} {flt(f.tasa):g} % ({f.articulo})" for f in convenio.tasas),
			)
		)
	return filas + renta.filas_a_la_vista()
