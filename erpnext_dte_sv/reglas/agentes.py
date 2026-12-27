"""Qué puede guardar, validar, cancelar y enviar un usuario con el rol «Agente DTE» (ESP-018). Lo que no está aquí queda cerrado."""

from erpnext_dte_sv.reglas.configuracion import DEL_CONECTOR

ROL = "Agente DTE"
ROLES_INCOMPATIBLES = ("System Manager", "Script Manager", "Administrador DTE", "Accounts Manager")

PIDE_APROBACION = "[DTE-AGENTE-01] Esto necesita el visto bueno de una persona. Pide la aprobación."
OTRO_CORREO = "[DTE-AGENTE-02] Un agente solo puede reenviar el DTE al correo con que se emitió."
NO_PUEDE = "[DTE-AGENTE-03] Un agente no puede hacer esto. Pídelo a una persona."
ROLES_QUE_NO_VAN_JUNTOS = (
	"[DTE-AGENTE-04] Un usuario con el rol Agente DTE no puede ser Administrator ni tener System Manager, Script Manager, "
	"Administrador DTE, Accounts Manager ni un rol que cambie precios."
)
VENTA_DE_CAJA = "[DTE-AGENTE-05] Un agente no puede hacer ventas de caja."
AUTOMATICO = "[DTE-AGENTE-06] Un agente no puede programar documentos ni envíos automáticos."
CORREO_SIN_ENVIAR = (
	"[DTE-AGENTE-07] Un agente no puede enviar correos desde ERPNext. Solo puede reenviar un DTE."
)
COMPRA_PAGADA = "[DTE-AGENTE-08] Un agente no puede guardar una compra ya pagada. Guárdala sin el pago y pide el pago aparte."

GUIA = (
	"Antes de trabajar con facturas, compras, pagos, inventario, precios, clientes, proveedores o artículos, lee la guía "
	"skill://erpnext_dte_sv/facturar-dte/SKILL.md con resources/read."
)

CUENTA_BANCARIA = "Bank Account"
MOVIMIENTO = "Stock Entry"
RECEPCION = "Purchase Receipt"
ARCHIVO = "File"
DTE = "DTE"
# Los guarda, los valida y los cancela sin aprobación. Un movimiento de inventario, solo con estos propósitos.
SIN_APROBACION = frozenset(
	(
		"Quotation",
		"Sales Order",
		"Purchase Order",
		"Material Request",
		"Supplier Quotation",
		"Request for Quotation",
		RECEPCION,
		"Pick List",
		"Packing Slip",
		"Delivery Note",
		MOVIMIENTO,
		# ERPNext los guarda por los anteriores con los permisos del usuario.
		"Serial and Batch Bundle",
		"Stock Reservation Entry",
	)
)
PROPOSITOS_SIN_APROBACION = ("Material Receipt", "Material Transfer")
# Los deja en borrador y pide la aprobación.
CON_APROBACION = frozenset(
	(
		"Sales Invoice",
		"Purchase Invoice",
		"Payment Entry",
		"Payment Request",
		"Payment Order",
		"Journal Entry",
		CUENTA_BANCARIA,
		"Stock Reconciliation",
		*DEL_CONECTOR,
	)
)
# La marca del borrador que hizo o cambió un agente: solo lo valida su aprobador.
MARCA = "dte_de_agente"
MARCADOS = CON_APROBACION | {"Delivery Note", MOVIMIENTO, RECEPCION}
SOLO_GUARDA = frozenset(("Lead", "Opportunity", "ToDo", "Comment", "Documento Recibido", ARCHIVO))
# El rol que puede escribir uno de estos no va con «Agente DTE».
PRECIOS_DE_LISTA = ("Item Price", "Price List", "Pricing Rule")
PRECIOS = frozenset((*PRECIOS_DE_LISTA, "Promotional Scheme", "Coupon Code"))
DE_CAJA = frozenset(("POS Invoice", "POS Invoice Merge Log", "POS Opening Entry", "POS Closing Entry"))
AUTOMATICOS = frozenset(
	(
		"Subscription",
		"Subscription Plan",
		"Auto Repeat",
		"Process Statement Of Accounts",
		"Process Payment Reconciliation",
		"Asset",
	)
)
CONFIGURACION = frozenset(
	(
		"User",
		"Company",
		"Emisor DTE",
		"Establecimiento DTE",
		"Punto de Venta DTE",
		"Correlativo DTE",
		"Convenio de doble tributacion",
	)
)
# Nacen «Sin revisar» si los crea un agente. Revisados, solo cambia por su cuenta estos campos, que no llegan a un DTE, a un precio ni a
# una cuenta.
SIN_REVISAR = "dte_sin_revisar"
LIBRES = {
	"Customer": ("customer_details", "website", "language", "image", "market_segment", "industry"),
	"Supplier": ("supplier_details", "website", "language", "image"),
	"Item": ("image", "safety_stock", "lead_time_days", "min_order_qty", "reorder_levels"),
}
CREA_EL_CONECTOR = ("Supplier", "Item")  # en ERPNext, los roles que los crean también cambian precios
DIRECCIONES = ("Address", "Contact")
FICHAS = frozenset((*LIBRES, *DIRECCIONES))
# Una dirección de otro, por ejemplo la de la empresa, no la cambia.
SIN_REVISION = ("Lead", "Opportunity", "Prospect")
# Se revisan aunque ERPNext los guarde sin mirar los permisos del usuario.
SIEMPRE = CON_APROBACION | PRECIOS | FICHAS | DE_CAJA | AUTOMATICOS | CONFIGURACION | {DTE}
# Herramientas de ERPNext que cambian documentos validados, o mandan mensajes, sin guardar un documento que se pueda revisar.
HERRAMIENTAS = ("Bank Clearance", "Bank Reconciliation Tool", "Payment Reconciliation", "SMS Center")
# Los que ERPNext cambia en un documento validado sin volver a guardarlo.
CAMPOS_DIRECTOS = ("on_hold", "release_date", "clearance_date")


def error(evento, d):
	"""El mensaje que detiene al agente, o None. evento: el de Frappe. d: doctype, sin_permisos (ERPNext guarda sin mirar los
	permisos), validado (no era un borrador), en_caja, pagada (una compra), proposito, con_dte, es_devolucion, publico, ajeno (lo
	creó otro usuario), cuenta_activa, revisada (la ficha, o la de la
	dirección), cambios (los campos que cambian en ella) y campos_directos (si cambia uno de CAMPOS_DIRECTOS)."""
	doctype = d["doctype"]
	if evento == "before_change":
		return PIDE_APROBACION if doctype in CON_APROBACION and d["campos_directos"] else None
	if evento == "before_rename":
		return NO_PUEDE
	if d["sin_permisos"] and doctype not in SIEMPRE:
		return None
	if doctype in DE_CAJA or d["en_caja"]:
		return VENTA_DE_CAJA
	if d["pagada"]:
		return COMPRA_PAGADA
	if doctype in AUTOMATICOS:
		return AUTOMATICO
	if doctype == DTE or doctype in PRECIOS:
		return PIDE_APROBACION
	for grupo, regla in (
		(CON_APROBACION, _con_aprobacion),
		(SIN_APROBACION, _sin_aprobacion),
		(FICHAS, _ficha),
		(SOLO_GUARDA, _solo_guarda),
	):
		if doctype in grupo:
			return regla(evento, d)
	return NO_PUEDE


def necesita_aprobacion(doctype, proposito, *, con_dte, es_devolucion):
	"""Si validar ese documento de un agente espera a su aprobador. con_dte: si emite o ya tiene un DTE. La devolución de una recepción
	saca existencias sin una venta."""
	otro_proposito = doctype == MOVIMIENTO and proposito not in PROPOSITOS_SIN_APROBACION
	al_proveedor = doctype == RECEPCION and bool(es_devolucion)
	return doctype in CON_APROBACION or bool(con_dte) or otro_proposito or al_proveedor


def _solo_guarda(evento, d):
	return NO_PUEDE if d["ajeno" if evento == "on_trash" else "publico"] else None


def _ficha(evento, d):
	if not d["revisada"]:
		return None
	if evento == "on_trash":
		return NO_PUEDE
	return PIDE_APROBACION if set(d["cambios"]) - set(LIBRES.get(d["doctype"], ())) else None


def _con_aprobacion(evento, d):
	if evento == "on_trash" and not d["validado"] and not d["cuenta_activa"]:
		return None
	guarda_un_borrador = evento == "before_validate" and not d["cuenta_activa"]
	return None if guarda_un_borrador else PIDE_APROBACION


def _sin_aprobacion(evento, d):
	"""Lo que va al MH al validarlo se detiene al crear su registro DTE; aquí, lo que ya lo tiene."""
	if evento in ("before_validate", "on_trash"):
		return None
	necesita = necesita_aprobacion(
		d["doctype"], d["proposito"], con_dte=d["con_dte"], es_devolucion=d["es_devolucion"]
	)
	return PIDE_APROBACION if necesita else None


def error_de_roles(usuario, roles, cambian_precios):
	"""cambian_precios: los roles que en este sitio pueden escribir un precio."""
	if ROL not in roles:
		return None
	incompatibles = {*ROLES_INCOMPATIBLES, *cambian_precios} & set(roles)
	return ROLES_QUE_NO_VAN_JUNTOS if usuario == "Administrator" or incompatibles else None


def error_de_reenvio(pedido, emitido):
	"""pedido: el correo que escribió el agente, o vacío. emitido: el del JSON del DTE."""
	return OTRO_CORREO if not emitido or (pedido and pedido.strip().lower() != emitido.lower()) else None
