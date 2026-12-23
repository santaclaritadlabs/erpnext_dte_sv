frappe.ui.form.on("Establecimiento DTE", {
	setup(frm) {
		frm.set_query("direccion", () => ({
			query: "frappe.contacts.doctype.address.address.address_query",
			filters: { link_doctype: "Company", link_name: frm.doc.emisor },
		}));
		frm.set_query("almacenes", () => ({ filters: { company: frm.doc.emisor, is_group: 0, dte_cliente: ["is", "not set"] } }));
	},
	refresh: (frm) => frm.trigger("emisor"),
	// Los almacenes se piden si la empresa emite notas de remisión: lo dice el servidor.
	async emisor(frm) {
		frm.doc.__dte_remision =
			frm.doc.emisor &&
			(await frappe.xcall("erpnext_dte_sv.eventos.empresa_remite", { doctype: frm.doctype, empresa: frm.doc.emisor }));
		frm.refresh_field("seccion_almacenes");
	},
});
