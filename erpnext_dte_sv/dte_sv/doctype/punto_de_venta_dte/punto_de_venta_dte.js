frappe.ui.form.on("Punto de Venta DTE", {
	setup(frm) {
		frm.set_query("pos_profile", () => ({ filters: { company: frm.doc.empresa, disabled: 0 } }));
	},
	refresh(frm) {
		if (frm.is_new() || !frappe.user.has_role(["System Manager", "Administrador DTE"])) return;
		// Factura ficticia con los ajustes guardados: no crea DTE ni llama al MH.
		frm.add_custom_button("Imprimir página de prueba", () => {
			if (frm.is_dirty()) return frappe.msgprint("Guarda los ajustes antes de imprimir la página de prueba.");
			window.open(`/api/method/erpnext_dte_sv.entrega.pagina_de_prueba?punto_de_venta=${encodeURIComponent(frm.doc.name)}`);
		});
	},
});
