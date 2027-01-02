"""Qué pasa de un sitio a su copia sin datos (ESP-025) y qué textos parecen contener un dato personal.

Es una lista de lo permitido: lo que no está aquí no pasa, tampoco lo que agregue una versión nueva u otra aplicación."""

import re

from erpnext_dte_sv.reglas.ambiente import Sitio
from erpnext_dte_sv.reglas.configuracion import PRUEBAS

# DocTypes que pasan con sus tablas hijas.
MARCO = (
	"Address Template|Client Script|Country|Currency|Custom DocPerm|Custom Field|Custom HTML Block|Custom Role|Dashboard|"
	"Dashboard Chart|Dashboard Chart Source|Desktop Icon|DocType|DocType Layout|Dock|Domain|Email Template|Flow Skill|"
	"Flow Tool|Form Tour|Gender|Kanban Board|Language|Letter Head|List View Settings|Module Def|Module Onboarding|"
	"Module Profile|Notification Type|Number Card|Onboarding Step|Page|Patch Log|Permission Type|Print Format|"
	"Print Heading|Print Style|Property Setter|Report|Role|Role Profile|Salutation|Scheduled Job Type|Sidebar|"
	"Sidebar Item Type|Success Action|Translation|User Type|Web Form|Web Template|Website Theme|Workflow|"
	"Workflow Action Master|Workflow State|Workspace"
).split("|")
ERPNEXT = (
	"Account|Account Category|Accounting Dimension|Accounting Dimension Filter|Activity Type|Asset Category|Brand|Company|"
	"Cost Center|Cost Center Allocation|Customer Group|Department|Designation|Finance Book|Financial Report Template|"
	"Fiscal Year|Holiday List|Incoterm|Industry Type|Inventory Dimension|Issue Priority|Item Attribute|Item Group|"
	"Item Tax Template|Location|Market Segment|Mode of Payment|Operation|Opportunity Type|POS Profile|Party Type|"
	"Payment Term|Payment Terms Template|Price List|Pricing Rule|Project Type|Purchase Taxes and Charges Template|"
	"Putaway Rule|Sales Partner Type|Sales Stage|Sales Taxes and Charges Template|Share Type|Shipping Rule|"
	"Stock Entry Type|Supplier Group|Supplier Scorecard Standing|Supplier Scorecard Variable|Tax Category|Tax Rule|"
	"Tax Withholding Category|Tax Withholding Group|Terms and Conditions|Territory|UOM|UOM Category|"
	"UOM Conversion Factor|UTM Source|Warehouse|Warehouse Type|Workstation Operating Component"
).split("|")
EMISOR, ESTABLECIMIENTO = "Emisor DTE", "Establecimiento DTE"
# Los catálogos del MH salen del archivo de datos del conector.
CONECTOR = (EMISOR, ESTABLECIMIENTO, "Punto de Venta DTE", "Convenio de doble tributacion")
PRODUCTOS = ("Item", "Item Price", "Product Bundle")

# De estos DocTypes pasan solo estos campos; las tablas hijas se nombran igual que los campos.
CAMPOS = {
	EMISOR: (
		"empresa nit nrc nombre_empresa actividad_economica gran_contribuyente mediano_contribuyente agente_retencion "
		"activo usuario_api tipos_dte lista_asuetos resolucion_donatario detalle_resolucion cuenta_donaciones "
		"cuenta_propinas numeracion cuenta_iva_retenido cuenta_iva_percibido cuenta_iva_retenido_proveedores "
		"cuenta_iva_retenido_no_inscritos espera_mh color_rg calcular_renta cuenta_renta_retenida cuenta_renta_asumida "
		"cuenta_renta_clientes"
	).split(),
	"User": "enabled user_type language roles".split(),
	"File": "file_name is_private file_type is_home_folder is_attachments_folder file_size file_url folder is_folder content_hash".split(),
}

# De los documentos únicos pasan solo estos campos.
UNICOS = {
	"System Settings": (
		"country language time_zone currency enable_onboarding setup_complete disable_document_sharing date_format "
		"time_format number_format use_number_format_from_currency first_day_of_the_week float_precision "
		"currency_precision rounding_method show_absolute_datetime_in_timeline apply_strict_user_permissions "
		"show_external_link_warning session_expiry document_share_key_expiry deny_multiple_sessions "
		"max_signups_allowed_per_hour allow_login_using_mobile_number allow_login_using_user_name "
		"allow_consecutive_login_attempts allow_login_after_fail logout_on_password_reset force_user_to_reset_password "
		"reset_password_link_expiry_duration password_reset_limit enable_password_policy minimum_password_score "
		"email_footer_address disable_standard_email_footer hide_footer_in_auto_email_reports attach_view_link "
		"store_attached_pdf_document welcome_email_template reset_password_template max_file_size "
		"max_zip_extract_size allow_guests_to_upload_files force_web_capture_mode_for_uploads "
		"strip_exif_metadata_from_uploaded_images only_allow_system_managers_to_upload_public_files "
		"delete_background_exported_reports_after allowed_file_extensions allowed_doctypes_for_guest_uploads "
		"default_app dashboards disable_system_update_notification disable_change_log_notification "
		"hide_empty_read_only_fields disable_product_suggestion use_classic_charts backup_limit "
		"max_auto_email_report_per_user max_report_rows enable_snapshot_reports sync_in_batch frequency sync_timeout "
		"enable_scheduler submission_queue_timeout dormant_days allow_error_traceback link_field_results_limit "
		"allow_clearing_link_fields enable_combobox_link_field log_api_requests enable_mcp agent_instructions "
		"additional_mcp_roles"
	).split(),
	"Global Defaults": (
		"default_company country default_distance_unit default_currency hide_currency_symbol disable_rounded_total "
		"disable_in_words use_posting_datetime_for_naming_documents enable_item_search_index"
	).split(),
	"Accounts Settings": (
		"unlink_payment_on_cancellation_of_invoice unlink_advance_payment_on_cancelation_of_order "
		"delete_linked_ledger_entries enable_immutable_ledger check_supplier_invoice_uniqueness "
		"automatically_fetch_payment_terms enable_subscription enable_common_party_accounting "
		"allow_multi_currency_invoices_against_single_party_account confirm_before_resetting_posting_date "
		"book_stock_expense_gl_entries enable_discounts_and_margin enable_accounting_dimensions "
		"merge_similar_account_heads book_deferred_entries_based_on automatically_process_deferred_accounting_entry "
		"book_deferred_entries_via_journal_entry submit_journal_entries determine_address_tax_category_from "
		"add_taxes_from_item_tax_template add_taxes_from_taxes_and_charges_template book_tax_discount_loss "
		"round_row_wise_tax show_inclusive_tax_in_print show_taxes_as_table_in_print show_payment_schedule_in_print "
		"maintain_same_internal_transaction_rate fetch_valuation_rate_for_internal_transaction "
		"maintain_same_rate_action role_to_override_stop_action allow_stale allow_pegged_currencies_exchange_rates "
		"stale_days auto_reconcile_payments exchange_gain_loss_posting_date auto_reconciliation_job_trigger "
		"reconciliation_queue_size repost_allowed_types fetch_payment_schedule_in_payment_request "
		"enable_loyalty_point_program make_payment_via_journal_entry over_billing_allowance credit_controller "
		"role_allowed_to_over_bill enable_overdue_billing_threshold role_allowed_to_bypass_overdue_billing "
		"book_asset_depreciation_entry_automatically calculate_depr_using_total_days "
		"role_to_notify_on_depreciation_failure ignore_account_closing_balance use_legacy_controller_for_pcv "
		"pcv_job_timeout disable_include_dimensions general_ledger_remarks_length receivable_payable_fetch_method "
		"default_ageing_range receivable_payable_remarks_length ignore_is_opening_check_for_reporting "
		"show_balance_in_coa enable_party_matching automatically_run_rules_on_unreconciled_transactions "
		"enable_fuzzy_matching transfer_match_days create_pr_in_draft_status use_legacy_budget_controller"
	).split(),
	"Selling Settings": (
		"cust_master_name customer_group territory selling_price_list fallback_to_default_price_list "
		"editable_price_list_rate maintain_same_sales_rate maintain_same_rate_action role_to_override_stop_action "
		"validate_selling_price editable_bundle_item_rates allow_negative_rates_for_items so_required dn_required "
		"sales_update_frequency allow_multiple_items allow_against_multiple_purchase_orders hide_tax_id "
		"allow_sales_order_creation_for_expired_quotation dont_reserve_sales_order_qty_on_sales_return "
		"enable_cutoff_date_on_bulk_delivery_note_creation set_zero_rate_for_expired_batch allow_zero_qty_in_quotation "
		"allow_zero_qty_in_sales_order blanket_order_allowance enable_proforma_invoice default_proforma_print_format "
		"proforma_email_template enable_tracking_sales_commissions enable_discount_accounting enable_utm "
		"use_legacy_js_reactivity allow_delivery_of_overproduced_qty deliver_secondary_items"
	).split(),
	"Buying Settings": (
		"supp_master_name supplier_group buying_price_list maintain_same_rate "
		"set_landed_cost_based_on_purchase_invoice_rate maintain_same_rate_action role_to_override_stop_action "
		"po_required pr_required project_update_frequency over_order_allowance allow_multiple_items "
		"allow_negative_rates_for_items set_valuation_rate_for_rejected_materials disable_last_purchase_rate "
		"show_pay_button bill_for_rejected_quantity_in_purchase_invoice use_transaction_date_exchange_rate "
		"allow_zero_qty_in_supplier_quotation allow_zero_qty_in_request_for_quotation allow_zero_qty_in_purchase_order "
		"blanket_order_allowance backflush_raw_materials_of_subcontract_based_on over_transfer_allowance "
		"validate_consumed_qty auto_create_subcontracting_order auto_create_purchase_receipt"
	).split(),
	"Stock Settings": (
		"item_naming_by item_group valuation_method auto_insert_price_list_rate_if_missing "
		"update_existing_price_list_rate update_price_list_based_on stock_uom allow_to_edit_stock_uom_qty_for_sales "
		"allow_to_edit_stock_uom_qty_for_purchase allow_to_edit_stock_uom_qty_for_stock_entry "
		"allow_uom_with_conversion_rate_defined_in_item allow_negative_stock over_delivery_receipt_allowance "
		"mr_qty_allowance over_picking_allowance role_allowed_to_over_deliver_receive show_barcode_field "
		"clean_description_html allow_internal_transfer_at_arms_length_price validate_material_transfer_warehouses "
		"enable_serial_and_batch_no_for_item pick_serial_and_batch_based_on allow_existing_serial_no "
		"use_serial_batch_fields disable_serial_no_and_batch_selector allow_negative_stock_for_batch "
		"do_not_use_batchwise_valuation use_naming_series naming_series_prefix "
		"auto_create_serial_and_batch_bundle_for_outward do_not_update_serial_batch_on_creation_of_auto_bundle "
		"auto_map_raw_materials_to_finished_goods set_serial_and_batch_bundle_naming_based_on_naming_series "
		"enable_stock_reservation auto_reserve_stock allow_partial_reservation "
		"auto_reserve_stock_for_sales_order_on_purchase auto_reserve_serial_and_batch "
		"allow_to_make_quality_inspection_after_purchase_or_delivery action_if_quality_inspection_is_rejected "
		"action_if_quality_inspection_is_not_submitted auto_indent reorder_email_notify stock_frozen_upto_days "
		"stock_frozen_upto stock_auth_role role_allowed_to_create_edit_back_dated_transactions"
	).split(),
	"POS Settings": "invoice_type post_change_gl_entries invoice_fields pos_search_fields".split(),
	"Item Variant Settings": "do_not_update_variants allow_rename_attribute_value allow_different_uom fields".split(),
	"Manufacturing Settings": (
		"material_consumption get_rm_cost_from_consumption_entry backflush_raw_materials_based_on "
		"validate_components_quantities_per_bom update_bom_costs_automatically "
		"allow_editing_of_items_and_quantities_in_work_order overproduction_percentage_for_sales_order "
		"overproduction_percentage_for_work_order complete_work_order_based_on transfer_extra_materials_percentage "
		"enable_operations_and_job_cards add_corrective_operation_cost_in_finished_good_valuation enforce_time_logs "
		"job_card_excess_transfer disable_capacity_planning allow_overtime allow_production_on_holidays "
		"capacity_planning_for_days mins_between_operations set_op_cost_and_secondary_items_from_sub_assemblies "
		"make_serial_no_batch_from_work_order"
	).split(),
	"Print Settings": (
		"send_print_as_pdf repeat_header_footer print_generated_pdf pdf_generator max_bulk_print_docs "
		"max_concurrent_bulk_exports pdf_page_size pdf_page_height pdf_page_width with_letterhead compact_item_print "
		"print_uom_after_quantity allow_print_for_draft add_draft_heading allow_page_break_inside_tables "
		"allow_print_for_cancelled print_taxes_with_zero_amount print_style font font_size"
	).split(),
	"Navbar Settings": (
		"app_logo settings_dropdown help_dropdown announcement_widget announcement_widget_color "
		"dismissible_announcement_widget"
	).split(),
	"Domain Settings": ["active_domains"],
	"Document Naming Settings": "default_amend_naming amend_naming_override".split(),
	"Session Default Settings": ["session_defaults"],
	"Projects Settings": (
		"ignore_user_time_overlap ignore_employee_time_overlap fetch_timesheet_in_sales_invoice"
	).split(),
	"CRM Settings": (
		"campaign_naming_by allow_lead_duplication_based_on_emails auto_creation_of_contact "
		"close_opportunity_after_days default_valid_till carry_forward_communication_and_comments "
		"update_timestamp_on_new_communication"
	).split(),
	"Support Settings": (
		"track_service_level_agreement allow_resetting_service_level_agreement close_issue_after_days"
	).split(),
	"Subscription Settings": "grace_period cancel_after_grace prorate".split(),
	"Delivery Settings": "dispatch_template dispatch_attachment send_with_attachment stop_delay".split(),
	"Stock Reposting Settings": (
		"limit_reposting_timeslot start_time end_time limits_dont_apply_on item_based_reposting "
		"do_not_fetch_incoming_rate_from_serial_no enable_parallel_reposting no_of_parallel_reposting "
		"enable_separate_reposting_for_gl notify_reposting_error_to_role repost_incorrect_valuation_entries"
	).split(),
	"Pegged Currencies": ["pegged_currency_item"],
	"Global Search Settings": ["allowed_in_global_search"],
	"Installed Applications": ["installed_applications"],
	"Desktop Settings": "desktop_page icon_style".split(),
	"Portal Settings": "default_role default_portal_home hide_standard_menu menu custom_menu".split(),
	"Log Settings": ["logs_to_clear"],
}
# Valores por omisión que Frappe y ERPNext guardan aparte. Los demás solo pasan si son de un campo de UNICOS.
OMISIONES = frozenset(
	"app_name company currency lang letter_head default_letter_head_content desktop:home_page installed_apps "
	"dte_sv_convenios_cargados erpnext_dte_sv_version".split()
) | {c for campos in UNICOS.values() for c in campos}

USUARIOS = {"Administrator": "admin@example.com", "Guest": "guest@example.com"}
# Valores que la copia lleva en lugar de los del origen.
VALORES = {
	"Company": {
		"total_monthly_sales": 0,
		"sales_monthly_history": None,
		"transactions_annual_history": None,
	},
	ESTABLECIMIENTO: {
		"responsable_nombre": "Responsable de prueba",
		"responsable_documento": "012345678",
		"responsable_tipo_documento": "13",
	},
	"Item": {"image": None, "valuation_rate": 0, "last_purchase_rate": 0, "opening_stock": 0},
}
# Sin su cliente o su proveedor, un precio particular valdría para todos.
PARTICULARES = ("Item Price", "Pricing Rule", "Tax Rule")
SOLO_MARIADB = "DTE-COPIA-01: La copia sin datos solo se puede hacer en un sitio con MariaDB."


def permitidos(catalogos, *, con_productos):
	return {*MARCO, *ERPNEXT, *CONECTOR, *catalogos, *(PRODUCTOS if con_productos else ())}


def sitio_de_la_copia(origen):
	"""De un sitio de Pruebas sale el definitivo, que elige su ambiente. De cualquier otro sale uno que es de Pruebas para siempre."""
	return Sitio() if origen.ambiente == PRUEBAS else Sitio(PRUEBAS, de_pruebas=True)


# Sus textos los trae la aplicación o describen productos: son muchos y solo se muestran los dudosos.
SOLO_DUDOSOS = (
	"Account Category",
	"Address Template",
	"Country",
	"Financial Report Template",
	"Flow Tool",
	"Item",
	"Item Price",
	"Module Onboarding",
	"Onboarding Step",
	"Patch Log",
)


def de_fabrica(fila):
	"""Un documento que trae una aplicación y que el sitio no puede editar."""
	return fila.get("custom") == 0 or any(
		fila.get(c) in (1, "Yes") for c in ("standard", "is_standard", "is_system_generated")
	)


def agregado_que_pasa(campo, tipo):
	"""Si pasa el valor de un campo que no trae el DocType. De otra aplicación o de la empresa, solo una casilla o un
	enlace (el que apunta a algo que no pasa se quita aparte): un texto, un número o una tabla pueden ser un dato."""
	return campo.startswith("dte_") or tipo in ("Check", "Link")


def no_pasa(doctype, fila):
	"""Filas de un DocType permitido que son de un cliente, de un proveedor o de un usuario, o programas del sitio."""
	if doctype in PARTICULARES:
		return bool(fila.get("customer") or fila.get("supplier"))
	if doctype in ("Flow Tool", "Flow Skill"):
		return not de_fabrica(fila)
	return bool(
		fila.get("for_user")
		or fila.get("user")
		or (doctype == "Scheduled Job Type" and fila.get("server_script"))
	)


_DATO = {
	"un correo": r"[\w.+-]+@[\w-]+\.[a-z]",
	"un teléfono": r"(?<![\d-])(?:\+?503[ -]?)?[267]\d{3}[ -]?\d{4}(?![\d-])",
	"un DUI": r"(?<![\d-])\d{8}-\d(?![\d-])",
	"un NIT": r"(?<![\d-])(?:\d{4}-\d{6}-\d{3}-\d|\d{14})(?![\d-])",
}
CONTRASENA = "una contraseña"
_CLAVE = (
	r"(?:contraseña|clave|password|passwd|secret|token|api[_ -]?key)\w*[\"']?\s*(?::|=|es\b|is\b)\s*[\"']?[^\s\"'<;,]{4}"
	r"|\bbearer\s+[\w.-]{8}"
	r"|(?<![\w+=/.-])(?=[\w+=-]*\d)(?=[\w+=-]*[a-z])[\w+=-]{32}"
)
_IMAGEN = r"data:[\w/+.-]+;base64,[\w/+=]+"


def parece(texto):
	"""Lo que el texto parece contener: un correo, un teléfono, un DUI, un NIT o una contraseña."""
	texto = re.sub(_IMAGEN, "", texto, flags=re.I)
	datos = [nombre for nombre, patron in _DATO.items() if re.search(patron, texto, re.I)]
	return [*datos, CONTRASENA] if re.search(_CLAVE, texto, re.I) else datos


def linea(lugar, texto):
	"""Cómo se muestra un texto que pasó. El que parece una contraseña no se enseña."""
	hallado = parece(texto)
	if CONTRASENA in hallado:
		return f"{lugar}: parece contener {', '.join(hallado)}. No se muestra."
	limpio = "".join(c for c in " ".join(re.sub(r"<[^>]*>", " ", texto).split()) if c.isprintable())
	corto = limpio if len(limpio) <= 100 else limpio[:100] + "…"
	return f"{lugar}: «{corto}»" + (f" Parece contener {', '.join(hallado)}." if hallado else "")
