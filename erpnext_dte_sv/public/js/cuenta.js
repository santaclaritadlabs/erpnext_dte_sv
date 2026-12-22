// «Concepto en la exportación» se muestra si la empresa de la cuenta emite facturas de exportación: lo dice el servidor.
frappe.ui.form.on("Account", {
	async refresh(frm) {
		if (!frm.fields_dict.dte_concepto_exportacion) return;
		frm.doc.__dte_exporta =
			frm.doc.company && (await frappe.xcall("erpnext_dte_sv.eventos.empresa_exporta", { empresa: frm.doc.company }));
		frm.refresh_field("dte_concepto_exportacion");
	},
});
