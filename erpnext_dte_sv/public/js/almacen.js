// El cliente que tiene los bienes de un almacén se pide si la empresa emite notas de remisión: lo dice el servidor.
frappe.ui.form.on("Warehouse", {
	async refresh(frm) {
		if (!frm.fields_dict.dte_seccion) return;
		frm.doc.__dte_remision =
			frm.doc.company &&
			!frm.doc.is_group &&
			(await frappe.xcall("erpnext_dte_sv.eventos.empresa_remite", { doctype: frm.doctype, empresa: frm.doc.company }));
		frm.refresh_field("dte_seccion");
	},
	company: (frm) => frm.trigger("refresh"),
	is_group: (frm) => frm.trigger("refresh"),
});
