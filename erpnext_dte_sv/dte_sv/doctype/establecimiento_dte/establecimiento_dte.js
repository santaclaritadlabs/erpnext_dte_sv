frappe.ui.form.on("Establecimiento DTE", {
	setup(frm) {
		frm.set_query("direccion", () => ({
			query: "frappe.contacts.doctype.address.address.address_query",
			filters: { link_doctype: "Company", link_name: frm.doc.emisor },
		}));
	},
});
