// «Se vende por cuenta de» se muestra si alguna empresa del sitio emite el comprobante de liquidación: lo dice el servidor.
frappe.ui.form.on("Item", {
	async refresh(frm) {
		if (!frm.fields_dict.dte_mandante) return;
		frm.doc.__dte_con_mandantes = await frappe.xcall("erpnext_dte_sv.eventos.con_mandantes");
		frm.refresh_field("dte_mandante");
	},
});
