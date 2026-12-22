frappe.ui.form.on("Customer", {
	setup(frm) {
		frappe.xcall("erpnext_dte_sv.eventos.tipos_configurados").then((tipos) => {
			frm.set_query("dte_tipo_dte_habitual", () => ({ filters: { name: ["in", tipos] } }));
			// Sin una empresa que emita DTE, el cliente no muestra la sección del MH.
			frm.toggle_display("dte_seccion", tipos.length > 0);
		});
	},
	onload(frm) {
		if (frm.is_new()) frm.trigger("customer_type");
	},
	customer_type(frm) {
		// Valor propuesto, el mismo de erpnext_dte_sv.reglas.formatos.tipo_documento_propuesto.
		if (!frm.fields_dict.dte_tipo_documento_identificacion || !frm.is_new()) return;
		frm.set_value("dte_tipo_documento_identificacion", frm.doc.customer_type === "Company" ? "36" : "13");
	},
});
