app_name = "erpnext_dte_sv"
app_title = "DTE SV"
app_publisher = "Santa Clarita Digital Labs"
app_description = "Conector de ERPNext con el Sistema de Transmisión de DTE del Ministerio de Hacienda de El Salvador"
app_email = ""
app_license = "gpl-3.0"

required_apps = ["erpnext"]

after_install = "erpnext_dte_sv.install.after_install"
after_migrate = "erpnext_dte_sv.install.after_migrate"
before_uninstall = "erpnext_dte_sv.install.before_uninstall"

doctype_js = {
	"Sales Invoice": "public/js/documento_de_origen.js",
	"POS Invoice": "public/js/documento_de_origen.js",
	"Address": "public/js/direccion.js",
	"Customer": "public/js/cliente.js",
}

doc_events = {
	"Company": {
		"validate": "erpnext_dte_sv.eventos.validar_empresa",
		"before_rename": "erpnext_dte_sv.eventos.antes_de_renombrar_empresa",
		"after_rename": "erpnext_dte_sv.eventos.al_renombrar_empresa",
	},
	"Customer": {"validate": "erpnext_dte_sv.eventos.validar_cliente"},
	"Address": {"validate": "erpnext_dte_sv.eventos.validar_direccion"},
	"Item": {"validate": "erpnext_dte_sv.eventos.proponer_tipo_de_item"},
	"POS Profile": {"validate": "erpnext_dte_sv.eventos.validar_perfil_de_caja"},
	"POS Settings": {"validate": "erpnext_dte_sv.eventos.validar_pos_settings"},
	"Sales Invoice": {
		"validate": "erpnext_dte_sv.eventos.validar_documento",
		"before_submit": "erpnext_dte_sv.eventos.antes_de_validar_documento",
	},
	"POS Invoice": {
		"validate": "erpnext_dte_sv.eventos.validar_documento",
		"before_submit": "erpnext_dte_sv.eventos.antes_de_validar_documento",
	},
}

# Nadie lee las credenciales del Emisor DTE, ni el System Manager (RF-018).
override_whitelisted_methods = {"frappe.client.get_password": "erpnext_dte_sv.conexion.get_password"}

scheduler_events = {"daily": ["erpnext_dte_sv.conexion.revisar_certificados"]}
