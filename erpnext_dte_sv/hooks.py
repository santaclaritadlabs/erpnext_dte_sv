from pathlib import Path
from zlib import crc32

from erpnext_dte_sv.reglas import agentes, aprobacion, carga, configuracion
from erpnext_dte_sv.reglas.respuesta import REVISION_CADA

app_name = "erpnext_dte_sv"
app_title = "DTE SV"
app_publisher = "Santa Clarita Digital Labs"
app_description = (
	"Conector de ERPNext con el Sistema de Transmisión de DTE del Ministerio de Hacienda de El Salvador"
)
app_email = ""
app_license = "gpl-3.0"

required_apps = ["erpnext"]

after_install = "erpnext_dte_sv.install.after_install"
after_migrate = "erpnext_dte_sv.install.after_migrate"
before_uninstall = "erpnext_dte_sv.install.before_uninstall"

# La creación rápida de una dirección, un cliente o un proveedor se abre desde cualquier pantalla. El número cambia con el contenido, para
# que el navegador no use una copia vieja.
_DISTRITO = Path(__file__).parent / "public" / "js" / "distrito.js"
app_include_js = f"/assets/erpnext_dte_sv/js/distrito.js?v={crc32(_DISTRITO.read_bytes())}"

doctype_js = {
	**{
		doctype: [
			"public/js/marcar.js",
			"public/js/dte_acciones.js",
			"public/js/invalidacion.js",
			"public/js/corregir_nre.js",
			"public/js/caja.js",
			"public/js/documento_de_origen.js",
			"public/js/aprobacion.js",
			*(
				["public/js/constancia_renta.js", "public/js/recibidos.js"]
				if doctype == "Purchase Invoice"
				else []
			),
			*(["public/js/carga.js"] if doctype in carga.DOCUMENTOS else []),
		]
		for doctype in configuracion.DOCTYPES_DE_ERPNEXT
	},
	**{
		doctype: [
			"public/js/dte_acciones.js",
			"public/js/invalidacion.js",
			"public/js/corregir_nre.js",
			"public/js/aprobacion.js",
		]
		for doctype in (configuracion.LIQUIDACION_A_MANDANTE, configuracion.DONACION_RECIBIDA, "DTE")
	},
	"Emisor DTE": "public/js/dte_acciones.js",
	"Contingencia DTE": "public/js/dte_acciones.js",
	"Address": "public/js/direccion.js",
	"Customer": ["public/js/persona.js", "public/js/cliente.js", "public/js/sin_revisar.js"],
	"Supplier": ["public/js/persona.js", "public/js/proveedor.js", "public/js/sin_revisar.js"],
	"Account": "public/js/cuenta.js",
	"Item": ["public/js/articulo.js", "public/js/sin_revisar.js"],
	aprobacion.SOLICITUD: "public/js/aprobacion.js",
	"Payment Entry": [
		"public/js/marcar.js",
		"public/js/constancia_renta.js",
		"public/js/pago.js",
		"public/js/aprobacion.js",
		"public/js/carga.js",
	],
	carga.IMPORTACION: "public/js/carga.js",
	**dict.fromkeys(
		(
			"Payment Request",
			"Payment Order",
			"Journal Entry",
			"Bank Account",
			"Stock Reconciliation",
			"Purchase Receipt",
		),
		"public/js/aprobacion.js",
	),
	"Constancia de retencion de renta": "public/js/constancia_renta.js",
	"Warehouse": "public/js/almacen.js",
	"Correlativo DTE": "public/js/subir_dte.js",
}
doctype_list_js = {"Customer": "public/js/persona_lista.js", "Supplier": "public/js/persona_lista.js"}

DOCUMENTO_DE_ORIGEN = {
	"before_validate": "erpnext_dte_sv.eventos.antes_de_guardar_documento",
	"validate": "erpnext_dte_sv.eventos.validar_documento",
	"before_submit": "erpnext_dte_sv.eventos.antes_de_validar_documento",
	"on_submit": "erpnext_dte_sv.eventos.al_validar_documento",
	"before_update_after_submit": "erpnext_dte_sv.eventos.antes_de_cambiar_documento_validado",
	"before_cancel": "erpnext_dte_sv.eventos.antes_de_cancelar_documento",
	"on_cancel": "erpnext_dte_sv.eventos.al_cancelar_documento",
}
CARGA = {
	"before_validate": "erpnext_dte_sv.carga.antes_de_guardar",
	"validate": "erpnext_dte_sv.carga.validar",
	"before_submit": "erpnext_dte_sv.carga.antes_de_validar",
}
CONFIGURACION = {
	"on_update": "erpnext_dte_sv.bitacora.configuracion_guardada",
	"on_trash": "erpnext_dte_sv.bitacora.configuracion_borrada",
}

# Lo que un usuario con el rol «Agente DTE» no puede hacer (ESP-018), en todos los documentos.
LIMITES_DEL_AGENTE = dict.fromkeys(
	(
		"before_validate",
		"before_submit",
		"before_cancel",
		"before_update_after_submit",
		"before_change",
		"before_rename",
		"on_trash",
	),
	"erpnext_dte_sv.agentes.revisar_documento",
)

doc_events = {
	"*": {
		**LIMITES_DEL_AGENTE,
		"before_validate": [
			"erpnext_dte_sv.agentes.marcar",
			LIMITES_DEL_AGENTE["before_validate"],
			"erpnext_dte_sv.aprobacion.poner_al_dia",
		],
		"before_submit": [LIMITES_DEL_AGENTE["before_submit"], "erpnext_dte_sv.aprobacion.antes_de_validar"],
		"on_trash": [LIMITES_DEL_AGENTE["on_trash"], "erpnext_dte_sv.aprobacion.al_borrar"],
	},
	"Bank Account": {"validate": "erpnext_dte_sv.aprobacion.antes_de_guardar_cuenta"},
	"Email Queue": {"before_insert": "erpnext_dte_sv.agentes.revisar_correo"},
	"Company": {
		"validate": "erpnext_dte_sv.eventos.validar_empresa",
		"on_update": "erpnext_dte_sv.bitacora.empresa_guardada",
		"before_rename": "erpnext_dte_sv.eventos.antes_de_renombrar_empresa",
		"after_rename": "erpnext_dte_sv.eventos.al_renombrar_empresa",
	},
	"Customer": {
		"validate": "erpnext_dte_sv.personas.validar_cliente",
		"on_update": "erpnext_dte_sv.personas.al_guardar_cliente",
		"onload": "erpnext_dte_sv.registros.al_abrir",
	},
	"Supplier": {
		"validate": "erpnext_dte_sv.personas.validar_proveedor",
		"on_update": "erpnext_dte_sv.personas.al_guardar_proveedor",
		"onload": "erpnext_dte_sv.registros.al_abrir",
	},
	"Holiday List": {"on_update": "erpnext_dte_sv.asuetos.lista_guardada"},
	"Address": {
		"validate": "erpnext_dte_sv.eventos.validar_direccion",
		"on_update": "erpnext_dte_sv.personas.al_guardar_direccion",
	},
	"Tax Withholding Category": {"before_validate": "erpnext_dte_sv.renta_configuracion.reponer_categoria"},
	"Item": {
		"validate": "erpnext_dte_sv.eventos.validar_item",
		"onload": "erpnext_dte_sv.registros.al_abrir",
	},
	"Item Tax Template": {"validate": "erpnext_dte_sv.eventos.validar_plantilla_de_impuestos"},
	"POS Profile": {"validate": "erpnext_dte_sv.eventos.validar_perfil_de_caja"},
	**dict.fromkeys(configuracion.DOCTYPES_DE_ERPNEXT, DOCUMENTO_DE_ORIGEN),
	"Purchase Invoice": {
		**DOCUMENTO_DE_ORIGEN,
		**{evento: [metodo, DOCUMENTO_DE_ORIGEN[evento]] for evento, metodo in CARGA.items()},
		"before_submit": [
			CARGA["before_submit"],
			"erpnext_dte_sv.cierre.antes_de_validar_compra",
			DOCUMENTO_DE_ORIGEN["before_submit"],
		],
		"on_update": "erpnext_dte_sv.recibidos.al_guardar_compra",
		"on_cancel": [DOCUMENTO_DE_ORIGEN["on_cancel"], "erpnext_dte_sv.recibidos.al_cancelar_compra"],
		"on_trash": "erpnext_dte_sv.recibidos.al_borrar",
	},
	"Sales Invoice": {
		**DOCUMENTO_DE_ORIGEN,
		**{evento: [metodo, DOCUMENTO_DE_ORIGEN[evento]] for evento, metodo in CARGA.items()},
		"on_update": "erpnext_dte_sv.recibidos.al_guardar_venta",
		"on_trash": "erpnext_dte_sv.recibidos.al_borrar",
	},
	"Purchase Receipt": {"on_trash": "erpnext_dte_sv.recibidos.al_borrar"},
	"Journal Entry": {"on_trash": "erpnext_dte_sv.recibidos.al_borrar"},
	"Payment Entry": {
		"before_validate": [
			CARGA["before_validate"],
			"erpnext_dte_sv.renta_compra.antes_de_guardar_pago",
			"erpnext_dte_sv.renta_cobro.antes_de_guardar_pago",
		],
		"validate": [
			CARGA["validate"],
			"erpnext_dte_sv.renta_compra.validar_pago",
			"erpnext_dte_sv.renta_cobro.validar_pago",
		],
		"before_update_after_submit": "erpnext_dte_sv.renta_cobro.antes_de_cambiar_pago_validado",
		"before_submit": [CARGA["before_submit"], "erpnext_dte_sv.renta_compra.antes_de_validar_pago"],
		"before_cancel": "erpnext_dte_sv.renta_compra.antes_de_cancelar_pago",
		"on_submit": "erpnext_dte_sv.constancia_renta.al_validar",
		"on_cancel": [
			"erpnext_dte_sv.renta_compra.al_cancelar_pago",
			"erpnext_dte_sv.constancia_renta.al_cancelar",
		],
	},
	carga.IMPORTACION: {
		"before_validate": "erpnext_dte_sv.carga.antes_de_guardar_importacion",
		"on_trash": "erpnext_dte_sv.carga.al_borrar_importacion",
	},
	"POS Closing Entry": {"validate": "erpnext_dte_sv.caja.revisar_cierre"},
	"Emisor DTE": CONFIGURACION,
	"Establecimiento DTE": CONFIGURACION,
	"Punto de Venta DTE": CONFIGURACION,
	"Correlativo DTE": CONFIGURACION,
	"Convenio de doble tributacion": CONFIGURACION,
	"UOM": {"on_update": "erpnext_dte_sv.bitacora.maestro_guardado"},
	"Mode of Payment": {"on_update": "erpnext_dte_sv.bitacora.maestro_guardado"},
	"Account": {
		"validate": "erpnext_dte_sv.cargos.validar_cuenta",
		"on_update": "erpnext_dte_sv.bitacora.maestro_guardado",
	},
	"POS Settings": {"on_update": "erpnext_dte_sv.bitacora.maestro_guardado"},
	"Warehouse": {
		"validate": "erpnext_dte_sv.traslados.validar_almacen",
		"on_update": "erpnext_dte_sv.bitacora.maestro_guardado",
	},
	"User": {
		"validate": "erpnext_dte_sv.agentes.revisar_roles",
		"on_update": "erpnext_dte_sv.bitacora.roles_del_usuario",
	},
	"Custom DocPerm": {"validate": "erpnext_dte_sv.agentes.revisar_permiso"},
	"File": {
		"validate": "erpnext_dte_sv.archivos.proteger_archivo",
		"on_trash": "erpnext_dte_sv.archivos.proteger_archivo",
	},
}

# Un cierre de caja y una corrección del mismo turno no se cruzan (DTE-CAJA-08), y el cierre deja fuera la venta cuyo
# reemplazo ya cuenta. El reemplazo de una venta de caja toma las unidades que la original tiene reservadas.
extend_doctype_class = {
	"POS Closing Entry": ["erpnext_dte_sv.caja.CierreDeCaja"],
	"POS Invoice": ["erpnext_dte_sv.reemplazo.FacturaDePuntoDeVenta"],
	"Purchase Invoice": ["erpnext_dte_sv.retencion.Compra"],
	"Serial and Batch Bundle": ["erpnext_dte_sv.reemplazo.PaqueteDeLotesYSeries"],
}

has_permission = {
	**dict.fromkeys(agentes.HERRAMIENTAS, "erpnext_dte_sv.agentes.puede_usar_herramienta"),
	aprobacion.SOLICITUD: "erpnext_dte_sv.aprobacion.puede_ver",
	carga.IMPORTACION: "erpnext_dte_sv.carga.puede_ver",
}
permission_query_conditions = {
	aprobacion.SOLICITUD: "erpnext_dte_sv.aprobacion.solo_las_suyas",
	carga.IMPORTACION: "erpnext_dte_sv.carga.solo_las_cargas",
}
# La solicitud cuenta lo que se pidió aunque el borrador ya no exista.
ignore_links_on_delete = [aprobacion.SOLICITUD]

# Nadie lee las credenciales del Emisor DTE, ni el System Manager (RF-018).
override_whitelisted_methods = {
	"frappe.client.get_password": "erpnext_dte_sv.conexion.get_password",
	"frappe.core.doctype.sms_settings.sms_settings.send_sms": "erpnext_dte_sv.agentes.send_sms",
	# La lista de ventas de un cierre de caja, sin las que ya tienen su reemplazo en el mismo turno.
	"erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry.get_invoices": "erpnext_dte_sv.caja.facturas_del_turno",
	# Los artículos de la caja, sin los que creó un agente y nadie ha revisado.
	"erpnext.selling.page.point_of_sale.point_of_sale.get_items": "erpnext_dte_sv.registros.articulos_de_la_caja",
}

# La leyenda «Documento interno» en toda impresión de ERPNext de una factura sujeta a DTE.
pdf_body_html = ["erpnext_dte_sv.impresion.pdf_body_html"]

# La liquidación a mandantes y la donación están en el menú solo si alguna empresa emite su comprobante.
extend_bootinfo = ["erpnext_dte_sv.eventos.menu"]

page_js = {
	"point-of-sale": "public/js/punto_de_venta.js",
	**dict.fromkeys(("inicio-dte", "por-atender-dte"), "public/js/asuntos.js"),
}

before_request = ["erpnext_dte_sv.archivos.bloquear_descarga_directa"]

scheduler_events = {
	"cron": {
		f"*/{REVISION_CADA} * * * *": [
			"erpnext_dte_sv.emision.revisar_pendientes",
			"erpnext_dte_sv.originales.revisar_por_comprobar",
			"erpnext_dte_sv.entrega.revisar_constancias",
			"erpnext_dte_sv.entrega.reintentar_representaciones",
			"erpnext_dte_sv.contingencia.revisar",
			"erpnext_dte_sv.invalidacion_revision.revisar",
			"erpnext_dte_sv.constancia_renta.revisar",
			"erpnext_dte_sv.respaldo_correo.revisar",
		],
		"0 6 1 12 *": ["erpnext_dte_sv.asuetos.avisar_ano_siguiente"],
	},
	"hourly": [
		"erpnext_dte_sv.conservacion.reintentar_copias",
		"erpnext_dte_sv.respaldo_correo.reintentar",
		"erpnext_dte_sv.descarga.limpiar",
		"erpnext_dte_sv.resumen.enviar_resumenes",
	],
	"weekly": ["erpnext_dte_sv.verificacion.verificacion_semanal"],
	"daily": [
		"erpnext_dte_sv.conexion.revisar_certificados",
		"erpnext_dte_sv.verificacion.verificacion_diaria",
		"erpnext_dte_sv.conservacion.verificacion_diaria",
		"erpnext_dte_sv.liquidacion.avisar_lo_que_falta",
		"erpnext_dte_sv.relacionados.avisar_sin_factura",
		"erpnext_dte_sv.renta_configuracion.revisar_certificados",
		"erpnext_dte_sv.renta_configuracion.revisar_lista_nueva",
		"erpnext_dte_sv.renta_cobro.recordar",
	],
}

# «Ficha técnica del conector», formato de impresión del Emisor DTE (ESP-007).
jinja = {
	"methods": [
		"erpnext_dte_sv.impresion.ficha_tecnica",
		"erpnext_dte_sv.contingencia_botones.informe_de_contingencia",
	]
}
