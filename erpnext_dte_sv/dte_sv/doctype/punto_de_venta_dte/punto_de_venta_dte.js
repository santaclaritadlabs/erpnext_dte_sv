frappe.ui.form.on("Punto de Venta DTE", {
	setup(frm) {
		frm.set_query("pos_profile", () => ({ filters: { company: frm.doc.empresa, disabled: 0 } }));
		frm.set_query("tipos_dte", () => ({ filters: { name: ["in", frm.__tipos_del_emisor || []] } }));
	},
	empresa(frm) {
		if (!frm.doc.empresa) return;
		frappe
			.xcall("erpnext_dte_sv.dte_sv.doctype.punto_de_venta_dte.punto_de_venta_dte.tipos_del_emisor", {
				empresa: frm.doc.empresa,
			})
			.then((tipos) => (frm.__tipos_del_emisor = tipos));
		// Cobrar propina se ofrece cuando la empresa ya tiene su cuenta.
		frappe.db.get_value("Emisor DTE", frm.doc.empresa, "cuenta_propinas").then(({ message }) => {
			const df = frappe.meta.get_docfield(frm.doctype, "propina");
			frm.set_df_property("propina", "options", message?.cuenta_propinas ? df.options : df.default);
		});
	},
	refresh(frm) {
		frm.trigger("empresa");
		if (frm.is_new() || !frappe.user.has_role(["System Manager", "Administrador DTE"])) return;
		// Factura ficticia con los ajustes guardados: no crea DTE ni llama al MH.
		frm.add_custom_button("Imprimir página de prueba", () => {
			if (frm.is_dirty()) return frappe.msgprint("Guarda los ajustes antes de imprimir la página de prueba.");
			window.open(`/api/method/erpnext_dte_sv.entrega.pagina_de_prueba?punto_de_venta=${encodeURIComponent(frm.doc.name)}`);
		});
	},
});
