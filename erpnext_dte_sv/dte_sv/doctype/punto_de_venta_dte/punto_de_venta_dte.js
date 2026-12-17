frappe.ui.form.on("Punto de Venta DTE", {
	setup(frm) {
		frm.set_query("pos_profile", () => ({ filters: { company: frm.doc.empresa, disabled: 0 } }));
	},
});
