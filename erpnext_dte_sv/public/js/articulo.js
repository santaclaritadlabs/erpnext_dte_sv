// El servidor dice si alguna empresa del sitio retiene el 13 % de IVA a personas no inscritas y si alguna vende por cuenta de
// un mandante, porque emite el comprobante de liquidación.
frappe.ui.form.on("Item", {
	async refresh(frm) {
		frm.toggle_display("dte_retencion_no_inscritos", await frappe.xcall("erpnext_dte_sv.personas.se_retiene_a_no_inscritos"));
		frm.toggle_display("dte_tipo_renta", await frappe.xcall("erpnext_dte_sv.personas.se_calcula_la_renta"));
		if (!frm.fields_dict.dte_mandante) return;
		frm.doc.__dte_con_mandantes = await frappe.xcall("erpnext_dte_sv.eventos.con_mandantes");
		frm.refresh_field("dte_mandante");
	},
});
