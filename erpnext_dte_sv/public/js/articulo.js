// El servidor dice si alguna empresa del sitio retiene el 13 % de IVA a personas no inscritas (erpnext_dte_sv.personas).
frappe.ui.form.on("Item", {
	async refresh(frm) {
		frm.toggle_display("dte_retencion_no_inscritos", await frappe.xcall("erpnext_dte_sv.personas.se_retiene_a_no_inscritos"));
	},
});
